"""Firmware selection must never guess the board."""

from __future__ import annotations

import pytest

from custom_components.atc_ota.firmware import (
    FirmwareSelectionError,
    catalog_version_for,
    resolve_hw_id,
    select_firmware,
)

from .conftest import CATALOG


def test_hw_id_from_device_is_authoritative() -> None:
    assert resolve_hw_id(hw_id=10, model=None, hardware_revision=None) == 10


def test_non_lywsd03mmc_hw_id_refused() -> None:
    # 6 is the CGDK2 slot in firmware.json; never flash it automatically.
    with pytest.raises(FirmwareSelectionError):
        resolve_hw_id(hw_id=6, model="LYWSD03MMC", hardware_revision="B1.4")


def test_fallback_needs_exact_model_and_known_revision() -> None:
    assert resolve_hw_id(hw_id=None, model="LYWSD03MMC", hardware_revision="B1.6") == 4
    with pytest.raises(FirmwareSelectionError):
        resolve_hw_id(hw_id=None, model=None, hardware_revision="B1.4")
    with pytest.raises(FirmwareSelectionError):
        resolve_hw_id(hw_id=None, model="MHO-C401", hardware_revision="B1.4")
    with pytest.raises(FirmwareSelectionError):
        resolve_hw_id(hw_id=None, model="LYWSD03MMC", hardware_revision="B9.9")


def test_select_uses_catalog_slot() -> None:
    choice = select_firmware(CATALOG, 5)
    assert choice.version == "5.9"
    assert choice.path == "bin/ATC_v59.bin"
    assert choice.url.endswith("/bin/ATC_v59.bin")


def test_select_refuses_empty_slot() -> None:
    catalog = {"version": 0x59, "custom": ["?"] * 15}
    with pytest.raises(FirmwareSelectionError):
        select_firmware(catalog, 0)


def test_catalog_version_for() -> None:
    assert catalog_version_for(None, 0) is None
    assert catalog_version_for(CATALOG, None) == "5.9"
    assert catalog_version_for(CATALOG, 3) == "5.9"
