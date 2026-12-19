"""Shared entity base for ATC OTA."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .manager import AtcManager, DeviceState, signal_device_added, signal_device_updated

# Every unique_id suffix this version creates; anything else is a leftover.
UNIQUE_ID_SUFFIXES = (
    "firmware",
    "firmware_version",
    "firmware_update_status",
    "ota_progress",
    "ota_status",
    "ota_readiness",
    "refresh_firmware_info",
    "install_firmware_update",
)


class AtcOtaEntity(Entity):
    """Entity attached to the thermometer's native BTHome device."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: AtcManager, address: str, suffix: str) -> None:
        self.manager = manager
        self.address = address
        self._attr_unique_id = f"{address}_{suffix}"
        # No device_info: the BTHome device belongs to the BTHome config entry,
        # and a DeviceInfo here would create a second device for the same MAC.
        self.device_entry = manager.bthome_device(address)

    @property
    def state_data(self) -> DeviceState:
        return self.manager.devices[self.address]

    @property
    def available(self) -> bool:
        return self.address in self.manager.devices

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_device_updated(self.manager.entry.entry_id, self.address),
                self._handle_manager_update,
            )
        )

    @callback
    def _handle_manager_update(self) -> None:
        self.async_write_ha_state()


def async_setup_device_entities(
    hass: HomeAssistant,
    entry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[AtcManager, str], Iterable[Entity]],
) -> None:
    """Add entities for every known thermometer and for ones found later."""
    manager: AtcManager = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add(address: str) -> None:
        # Wait until BTHome has created its device; the manager announces the
        # thermometer again once it exists.
        if address in known or manager.bthome_device(address) is None:
            return
        known.add(address)
        async_add_entities(list(factory(manager, address)))

    for address in tuple(manager.devices):
        _add(address)
    entry.async_on_unload(
        async_dispatcher_connect(hass, signal_device_added(entry.entry_id), _add)
    )
