"""GATT connection and device identity reads through Home Assistant Bluetooth."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import re
import time

from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CFG_CHAR_UUID,
    CFG_REPLY_TIMEOUT_SECONDS,
    GATT_CONNECT_ATTEMPTS,
    GATT_CONNECT_TIMEOUT_SECONDS,
    GATT_DISCONNECT_TIMEOUT_SECONDS,
    GATT_READ_TIMEOUT_SECONDS,
    GATT_SETTLE_SECONDS,
    UUID_BATTERY_LEVEL,
    UUID_FIRMWARE_REV,
    UUID_HARDWARE_REV,
    UUID_MANUFACTURER,
    UUID_MODEL_NUMBER,
    UUID_SERIAL_NUMBER,
    UUID_SOFTWARE_REV,
)
from .protocol import bcd_version, parse_config_reply

_LOGGER = logging.getLogger(__name__)
_VERSION_RE = re.compile(r"^V?(\d+)(?:\.(\d+)){1,2}(?:[-+._a-zA-Z0-9]*)?$")
_ROUTE_WAIT_SECONDS = 10.0


def normalize_version(value: str | None) -> str | None:
    """Return "5.9" for "V5.9"; None for empty or non-version strings."""
    if not value:
        return None
    text = value.strip()
    if not _VERSION_RE.match(text):
        return None
    return text[1:] if text[:1].upper() == "V" else text


def version_tuple(value: str | None) -> tuple[int, ...] | None:
    """Return a comparable tuple, padded so 5.9 == 5.9.0."""
    text = normalize_version(value)
    if text is None:
        return None
    match = re.match(r"(\d+(?:\.\d+)*)", text)
    if match is None:
        return None
    parts = [int(part) for part in match.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


@dataclass(slots=True)
class DeviceIdentity:
    """What the device itself reports over GATT in one connection."""

    model: str | None = None
    hardware_revision: str | None = None
    software_revision: str | None = None
    firmware_revision: str | None = None
    serial: str | None = None
    manufacturer: str | None = None
    config_version: int | None = None
    hw_id: int | None = None
    battery: int | None = None

    @property
    def version(self) -> str | None:
        """Installed firmware version, preferring the pvvx config reply."""
        if self.config_version is not None:
            return bcd_version(self.config_version)
        for value in (self.software_revision, self.firmware_revision):
            version = normalize_version(value)
            if version is not None:
                return version
        return None


def _route_diagnostics(hass: HomeAssistant, address: str) -> str | None:
    fn = getattr(bluetooth, "async_address_reachability_diagnostics", None)
    intent_cls = getattr(bluetooth, "BluetoothReachabilityIntent", None)
    if fn is None or intent_cls is None:
        return None
    try:
        return str(fn(hass, address, intent_cls.CONNECTION))
    except Exception:  # noqa: BLE001 - diagnostics must never mask the real error
        return None


async def async_connect(
    hass: HomeAssistant, address: str, name: str, *, use_services_cache: bool = True
) -> BleakClientWithServiceCache:
    """Connect through Home Assistant's route selection and let the link settle."""
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    deadline = time.monotonic() + _ROUTE_WAIT_SECONDS
    while ble_device is None and time.monotonic() < deadline:
        # pvvx advertises every few seconds; give a connectable scanner a chance.
        await asyncio.sleep(0.5)
        ble_device = bluetooth.async_ble_device_from_address(
            hass, address, connectable=True
        )
    if ble_device is None:
        reason = _route_diagnostics(hass, address)
        raise HomeAssistantError(
            f"No connectable Bluetooth route currently sees {address}"
            + (f": {reason}" if reason else "")
        )
    try:
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            name or address,
            max_attempts=GATT_CONNECT_ATTEMPTS,
            timeout=GATT_CONNECT_TIMEOUT_SECONDS,
            use_services_cache=use_services_cache,
        )
    except Exception as exc:  # noqa: BLE001 - re-raised with context
        reason = _route_diagnostics(hass, address)
        raise HomeAssistantError(
            f"Unable to connect to {address}: {type(exc).__name__}: {exc}"
            + (f" ({reason})" if reason else "")
        ) from exc
    # pvvx requests new connection parameters about 1 s after connecting and
    # drops the link if the central refuses; do not write anything before that.
    await asyncio.sleep(GATT_SETTLE_SECONDS)
    return client


async def async_disconnect(client) -> None:
    """Disconnect without letting a slow proxy hang the caller."""
    if client is None or not client.is_connected:
        return
    try:
        await asyncio.wait_for(client.disconnect(), timeout=GATT_DISCONNECT_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - best effort
        _LOGGER.debug("Disconnect failed: %s", exc)


async def _read(client, uuid: str) -> bytes | None:
    characteristic = client.services.get_characteristic(uuid)
    if characteristic is None:
        return None
    try:
        return bytes(
            await asyncio.wait_for(
                client.read_gatt_char(characteristic), timeout=GATT_READ_TIMEOUT_SECONDS
            )
        )
    except Exception as exc:  # noqa: BLE001 - an unreadable field is reported as None
        _LOGGER.debug("Unable to read %s: %s", uuid, exc)
        return None


async def _read_text(client, uuid: str) -> str | None:
    value = await _read(client, uuid)
    if not value:
        return None
    return value.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip() or None


async def _read_config(client) -> tuple[int | None, int | None]:
    """Ask pvvx for (version, hardware id) with config command 0x55."""
    characteristic = client.services.get_characteristic(CFG_CHAR_UUID)
    if characteristic is None:
        return None, None
    loop = asyncio.get_running_loop()
    reply: asyncio.Future[bytes] = loop.create_future()

    def _on_notify(_sender, data: bytearray) -> None:
        if data[:1] == b"\x55" and not reply.done():
            reply.set_result(bytes(data))

    try:
        await asyncio.wait_for(
            client.start_notify(characteristic, _on_notify),
            timeout=GATT_READ_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - fall back to Device Information
        _LOGGER.debug("Config notifications unavailable: %s", exc)
        return None, None
    try:
        for _attempt in range(2):
            try:
                await asyncio.wait_for(
                    client.write_gatt_char(characteristic, b"\x55", response=False),
                    timeout=GATT_READ_TIMEOUT_SECONDS,
                )
                data = await asyncio.wait_for(
                    asyncio.shield(reply), timeout=CFG_REPLY_TIMEOUT_SECONDS
                )
            except TimeoutError:
                continue
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Config request failed: %s", exc)
                return None, None
            return parse_config_reply(data)
        return None, None
    finally:
        try:
            await asyncio.wait_for(
                client.stop_notify(characteristic), timeout=GATT_READ_TIMEOUT_SECONDS
            )
        except Exception:  # noqa: BLE001 - the link may already be gone
            pass


async def async_read_identity(client) -> DeviceIdentity:
    """Read model, revisions, pvvx config and battery in the current connection."""
    identity = DeviceIdentity(
        model=await _read_text(client, UUID_MODEL_NUMBER),
        hardware_revision=await _read_text(client, UUID_HARDWARE_REV),
        software_revision=await _read_text(client, UUID_SOFTWARE_REV),
        firmware_revision=await _read_text(client, UUID_FIRMWARE_REV),
        serial=await _read_text(client, UUID_SERIAL_NUMBER),
        manufacturer=await _read_text(client, UUID_MANUFACTURER),
    )
    identity.config_version, identity.hw_id = await _read_config(client)
    battery = await _read(client, UUID_BATTERY_LEVEL)
    if battery:
        identity.battery = max(0, min(100, battery[0]))
    return identity
