"""Setup inside a real Home Assistant with a BTHome device."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.atc_ota import manager as manager_module  # noqa: F401 - patch target
from custom_components.atc_ota.const import DOMAIN, STORAGE_KEY

from .conftest import CATALOG

MAC = "A4:C1:38:11:22:33"


@pytest.fixture
def bthome(hass: HomeAssistant, device_registry, entity_registry):
    """A BTHome entry, its device and its battery sensor, as the native integration makes them."""
    entry = MockConfigEntry(domain="bthome", unique_id=MAC, title="Living room")
    entry.add_to_hass(hass)
    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("bluetooth", MAC)},
        connections={(dr.CONNECTION_BLUETOOTH, MAC)},
        name="Living room",
    )
    battery = entity_registry.async_get_or_create(
        "sensor",
        "bthome",
        f"{MAC}-battery",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="living_room_battery",
    )
    hass.states.async_set(battery.entity_id, "87", {"device_class": "battery"})
    return device, battery.entity_id


@pytest.fixture
def atc_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="ATC OTA")
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with patch("custom_components.atc_ota.manager.fetch_catalog", return_value=CATALOG):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


def _entity_id(entity_registry, platform: str, suffix: str) -> str:
    entity_id = entity_registry.async_get_entity_id(platform, DOMAIN, f"{MAC}_{suffix}")
    assert entity_id is not None
    return entity_id


async def test_entities_attach_to_the_bthome_device(
    hass: HomeAssistant, mock_bluetooth, bthome, atc_entry, device_registry, entity_registry
) -> None:
    device, _battery = bthome
    await _setup(hass, atc_entry)

    for platform, suffix in (
        ("update", "firmware"),
        ("sensor", "ota_status"),
        ("button", "install_firmware_update"),
    ):
        entry = entity_registry.async_get(_entity_id(entity_registry, platform, suffix))
        assert entry.device_id == device.id
    # No second device for the same thermometer.
    assert dr.async_entries_for_config_entry(device_registry, atc_entry.entry_id) == []


async def test_entities_follow_manager_updates(
    hass: HomeAssistant, mock_bluetooth, bthome, atc_entry, entity_registry
) -> None:
    await _setup(hass, atc_entry)
    sensor = _entity_id(entity_registry, "sensor", "firmware_update_status")
    version = _entity_id(entity_registry, "sensor", "firmware_version")
    assert hass.states.get(sensor).state == "Unknown"
    assert hass.states.get(version).state == "unknown"

    manager = atc_entry.runtime_data
    state = manager.devices[MAC]
    state.current_version = "5.8"
    manager._notify(MAC)
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "Update available"
    assert hass.states.get(version).state == "5.8"


async def test_battery_mirrors_bthome(
    hass: HomeAssistant, mock_bluetooth, bthome, atc_entry, entity_registry
) -> None:
    _device, battery_entity = bthome
    await _setup(hass, atc_entry)
    readiness = _entity_id(entity_registry, "sensor", "ota_readiness")
    assert hass.states.get(readiness).attributes["battery"] == 87

    hass.states.async_set(battery_entity, "55", {"device_class": "battery"})
    atc_entry.runtime_data._sync_inventory()
    await hass.async_block_till_done()
    assert atc_entry.runtime_data.devices[MAC].battery == 55

    # A briefly unavailable BTHome sensor keeps the last known value.
    hass.states.async_set(battery_entity, "unavailable", {"device_class": "battery"})
    atc_entry.runtime_data._sync_inventory()
    assert atc_entry.runtime_data.devices[MAC].battery == 55


async def test_leftovers_from_older_versions_are_removed(
    hass: HomeAssistant, mock_bluetooth, bthome, atc_entry, device_registry, entity_registry, caplog
) -> None:
    bthome_device, _battery = bthome
    old_v03 = device_registry.async_get_or_create(
        config_entry_id=atc_entry.entry_id, identifiers={(DOMAIN, MAC)}, name="ATC OTA"
    )
    old_v04 = device_registry.async_get_or_create(
        config_entry_id=atc_entry.entry_id, identifiers={("bluetooth", MAC)}, name="ATC OTA"
    )
    old_battery = entity_registry.async_get_or_create(
        "sensor", DOMAIN, f"{MAC}_battery", config_entry=atc_entry, device_id=old_v03.id
    )
    firmware = entity_registry.async_get_or_create(
        "update", DOMAIN, f"{MAC}_firmware", config_entry=atc_entry, device_id=old_v04.id
    )

    await _setup(hass, atc_entry)

    assert entity_registry.async_get(old_battery.entity_id) is None
    moved = entity_registry.async_get(firmware.entity_id)
    assert moved is not None  # same entity_id kept
    assert moved.device_id == bthome_device.id
    assert device_registry.async_get(old_v03.id) is None
    assert device_registry.async_get(old_v04.id) is None
    assert device_registry.async_get(bthome_device.id) is not None
    assert "Detected that custom integration" not in caplog.text


async def test_interrupted_ota_is_not_left_running(
    hass: HomeAssistant, mock_bluetooth, bthome, atc_entry, hass_storage, entity_registry
) -> None:
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "key": STORAGE_KEY,
        "data": {"devices": {MAC: {"address": MAC, "last_ota_result": "running"}}},
    }
    await _setup(hass, atc_entry)
    status = hass.states.get(_entity_id(entity_registry, "sensor", "ota_status"))
    assert status.state == "interrupted"


async def test_unload(hass: HomeAssistant, mock_bluetooth, bthome, atc_entry) -> None:
    await _setup(hass, atc_entry)
    assert await hass.config_entries.async_unload(atc_entry.entry_id)
    await hass.async_block_till_done()
    assert atc_entry.state is ConfigEntryState.NOT_LOADED


async def test_thermometer_added_later_waits_for_its_bthome_device(
    hass: HomeAssistant, mock_bluetooth, bthome, atc_entry, device_registry, entity_registry
) -> None:
    await _setup(hass, atc_entry)
    other = "A4:C1:38:44:55:66"
    entry = MockConfigEntry(domain="bthome", unique_id=other, title="Kitchen")
    entry.add_to_hass(hass)
    manager = atc_entry.runtime_data

    manager._sync_inventory()
    await hass.async_block_till_done()
    assert entity_registry.async_get_entity_id("update", DOMAIN, f"{other}_firmware") is None

    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("bluetooth", other)}, name="Kitchen"
    )
    manager._sync_inventory()
    await hass.async_block_till_done()
    entity_id = entity_registry.async_get_entity_id("update", DOMAIN, f"{other}_firmware")
    assert entity_id is not None
    assert entity_registry.async_get(entity_id).device_id == device.id
