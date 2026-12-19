"""pvvx firmware catalog, image selection, download and persistent cache."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    LYWSD03MMC_HW_IDS,
    LYWSD03MMC_HW_REVISIONS,
    PVVX_CATALOG_URL,
    PVVX_RAW_BASE_URL,
)
from .firmware_cache import (
    firmware_cache_filename,
    read_cached_firmware,
    sha256_hex,
    write_cached_firmware,
)
from .protocol import MAX_BLE_OTA_SIZE, bcd_version, validate_firmware


class FirmwareSelectionError(Exception):
    """No firmware image can be chosen safely for this device."""


@dataclass(frozen=True, slots=True)
class FirmwareChoice:
    version: str
    hw_id: int
    path: str
    filename: str
    url: str


@dataclass(frozen=True, slots=True)
class FirmwarePayload:
    """Firmware bytes plus where they came from."""

    data: bytes
    source: str
    cache_file: str
    sha256: str


def resolve_hw_id(
    *, hw_id: int | None, model: str | None, hardware_revision: str | None
) -> int:
    """Return the pvvx hardware id of a LYWSD03MMC, or refuse.

    The id reported by the firmware itself is authoritative. Without it, the
    Device Information model must read exactly LYWSD03MMC and the hardware
    revision must be a known board. A Telink MAC prefix is never enough: other
    pvvx devices share it.
    """
    if hw_id is not None:
        if hw_id not in LYWSD03MMC_HW_IDS:
            raise FirmwareSelectionError(
                f"Hardware id {hw_id} is not a LYWSD03MMC board; automatic OTA refused"
            )
        return hw_id
    if (model or "").strip().upper() != "LYWSD03MMC":
        raise FirmwareSelectionError(
            f"Device model {model or 'unknown'} was not confirmed as LYWSD03MMC; "
            "automatic OTA refused"
        )
    revision = (hardware_revision or "").strip().upper()
    if revision not in LYWSD03MMC_HW_REVISIONS:
        raise FirmwareSelectionError(
            f"Unknown LYWSD03MMC hardware revision {hardware_revision or 'unknown'}; "
            "automatic OTA refused"
        )
    return LYWSD03MMC_HW_REVISIONS[revision]


def select_firmware(catalog: dict[str, Any], hw_id: int) -> FirmwareChoice:
    """Pick the stable image firmware.json lists for this hardware id."""
    custom = catalog.get("custom")
    if not isinstance(custom, list):
        raise FirmwareSelectionError("Unexpected pvvx firmware catalog")
    if hw_id not in LYWSD03MMC_HW_IDS or hw_id >= len(custom):
        raise FirmwareSelectionError(f"No catalog entry for hardware id {hw_id}")
    path = custom[hw_id]
    if not isinstance(path, str) or not path.endswith(".bin"):
        raise FirmwareSelectionError(
            f"pvvx lists no BLE OTA image for hardware id {hw_id}"
        )
    try:
        version = bcd_version(int(catalog["version"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise FirmwareSelectionError("pvvx catalog has no valid version") from exc
    return FirmwareChoice(
        version=version,
        hw_id=hw_id,
        path=path,
        filename=path.rsplit("/", 1)[-1],
        url=PVVX_RAW_BASE_URL + path,
    )


def catalog_version_for(catalog: dict[str, Any] | None, hw_id: int | None) -> str | None:
    """Latest version for display; None when it cannot be determined."""
    if catalog is None:
        return None
    try:
        if hw_id is not None:
            return select_firmware(catalog, hw_id).version
        # All LYWSD03MMC boards share the release version number.
        return bcd_version(int(catalog["version"]))
    except (FirmwareSelectionError, KeyError, TypeError, ValueError):
        return None


async def fetch_catalog(hass) -> dict[str, Any]:
    """Download pvvx firmware.json through Home Assistant's HTTP session."""
    session = async_get_clientsession(hass)
    async with session.get(PVVX_CATALOG_URL, timeout=20) as response:
        response.raise_for_status()
        data = await response.json(content_type=None)
    if not isinstance(data, dict) or not isinstance(data.get("custom"), list):
        raise RuntimeError("Unexpected pvvx firmware.json format")
    return data


async def _download_firmware(hass, choice: FirmwareChoice) -> bytes:
    session = async_get_clientsession(hass)
    async with session.get(choice.url, timeout=30) as response:
        response.raise_for_status()
        data = await response.read()
    validate_firmware(data)
    return data


async def get_firmware(hass, choice: FirmwareChoice) -> FirmwarePayload:
    """Return a validated image from the persistent cache, downloading on a miss."""
    cache_dir = Path(hass.config.path(".storage", "atc_ota_firmware"))
    cache_name = firmware_cache_filename(choice.version, choice.path)
    cache_path = cache_dir / cache_name

    cached = await hass.async_add_executor_job(
        partial(
            read_cached_firmware,
            cache_path,
            max_size=MAX_BLE_OTA_SIZE,
            validator=validate_firmware,
        )
    )
    if cached is not None:
        return FirmwarePayload(cached, "cache", cache_name, sha256_hex(cached))

    data = await _download_firmware(hass, choice)
    await hass.async_add_executor_job(write_cached_firmware, cache_path, data)
    return FirmwarePayload(data, "download", cache_name, sha256_hex(data))
