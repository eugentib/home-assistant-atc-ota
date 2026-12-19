"""Firmware update entity for pvvx thermometers."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)

from .const import PVVX_REPO_URL
from .entity import AtcOtaEntity, async_setup_device_entities
from .gatt import version_tuple

# Installs are serialised by the manager anyway; keep service calls in order.
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_setup_device_entities(
        hass,
        entry,
        async_add_entities,
        lambda manager, address: (AtcFirmwareUpdate(manager, address),),
    )


class AtcFirmwareUpdate(AtcOtaEntity, UpdateEntity):
    _attr_name = "Firmware"
    _attr_title = "pvvx ATC firmware"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    # Functional, but kept out of the Settings "updates" alert.
    _attr_entity_registry_visible_default = False
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )
    _attr_release_url = PVVX_REPO_URL

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "firmware")

    @property
    def installed_version(self) -> str | None:
        return self.state_data.current_version

    @property
    def latest_version(self) -> str | None:
        return self.state_data.latest_version

    @property
    def in_progress(self) -> bool:
        return self.state_data.ota_in_progress

    @property
    def update_percentage(self) -> int | None:
        state = self.state_data
        return state.ota_progress if state.ota_in_progress else None

    @property
    def release_summary(self) -> str:
        state = self.state_data
        readiness = self.manager.readiness(state)
        return f"Stable pvvx firmware. {readiness.reason}."

    async def async_release_notes(self) -> str:
        state = self.state_data
        readiness = self.manager.readiness(state)
        battery = f"{state.battery}%" if state.battery is not None else "unknown"
        return (
            f"- **Readiness:** {readiness.state} ({readiness.reason})\n"
            f"- **Battery (BTHome):** {battery}; minimum for OTA "
            f"{self.manager.low_battery_threshold}%, read again over Bluetooth at start\n"
            f"- **Board:** {state.model or 'unknown'} {state.hardware_revision or ''}\n"
            f"- **Last OTA:** {state.last_ota_result or 'none'}"
            f"{f' ({state.last_ota_detail})' if state.last_ota_detail else ''}\n\n"
            "The image comes from the official pvvx/ATC_MiThermometer repository and "
            "is checked (header, size, CRC-32) before it is sent. The model, firmware "
            "version and battery are read from the thermometer in the same Bluetooth "
            "connection as the transfer."
        )

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        latest = version_tuple(latest_version)
        installed = version_tuple(installed_version)
        if latest is None or installed is None:
            return latest_version != installed_version
        return latest > installed

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        await self.manager.async_install(self.address)
