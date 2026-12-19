"""ATC OTA integration."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

if TYPE_CHECKING:
    from .manager import AtcManager

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.UPDATE, Platform.BUTTON]

type AtcOtaConfigEntry = ConfigEntry["AtcManager"]


async def async_setup_entry(hass: HomeAssistant, entry: AtcOtaConfigEntry) -> bool:
    """Set up ATC OTA from a config entry."""
    # Bluetooth imports stay out of module import so the config flow always loads.
    from .manager import AtcManager  # noqa: PLC0415

    manager = AtcManager(hass, entry)
    entry.runtime_data = manager
    await manager.async_setup()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_remove_leftovers(hass, entry, manager)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AtcOtaConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: AtcOtaConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Let the user delete devices left behind by older versions."""
    return True


@callback
def _async_remove_leftovers(
    hass: HomeAssistant, entry: AtcOtaConfigEntry, manager: AtcManager
) -> None:
    """Drop entities and devices that older versions created and this one does not.

    v0.3 created its own devices and battery/RSSI entities; v0.4 created a
    separate "ATC OTA" device per thermometer. Entities are now attached to the
    native BTHome device, so those devices end up empty.
    """
    from .entity import UNIQUE_ID_SUFFIXES  # noqa: PLC0415

    expected = {
        f"{address}_{suffix}" for address in manager.devices for suffix in UNIQUE_ID_SUFFIXES
    }
    entity_registry = er.async_get(hass)
    for registry_entry in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if registry_entry.unique_id not in expected:
            _LOGGER.info("Removing leftover entity %s", registry_entry.entity_id)
            entity_registry.async_remove(registry_entry.entity_id)

    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        # Only devices that belong to this entry alone and no longer hold entities.
        if getattr(device, "config_entry_id", entry.entry_id) != entry.entry_id:
            continue
        if er.async_entries_for_device(
            entity_registry, device.id, include_disabled_entities=True
        ):
            continue
        _LOGGER.info("Removing empty ATC OTA device %s", device.name)
        device_registry.async_remove_device(device.id)
