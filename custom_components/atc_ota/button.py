"""Buttons for ATC OTA."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity

from .entity import AtcOtaEntity, async_setup_device_entities


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_setup_device_entities(
        hass,
        entry,
        async_add_entities,
        lambda manager, address: (
            AtcRefreshInfoButton(manager, address),
            AtcInstallFirmwareButton(manager, address),
        ),
    )


class AtcRefreshInfoButton(AtcOtaEntity, ButtonEntity):
    """Read model, firmware version and battery over Bluetooth."""

    _attr_name = "Refresh firmware info"
    _attr_icon = "mdi:bluetooth-connect"

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "refresh_firmware_info")

    async def async_press(self) -> None:
        await self.manager.async_refresh(self.address)

    @property
    def extra_state_attributes(self):
        state = self.state_data
        return {
            "refresh_status": state.refresh_status,
            "last_success": state.last_metadata_success,
            "last_error": state.last_metadata_error,
        }


class AtcInstallFirmwareButton(AtcOtaEntity, ButtonEntity):
    """Install the latest stable firmware; reinstalling the same version is allowed."""

    _attr_name = "Install firmware update"
    _attr_icon = "mdi:cellphone-arrow-down"

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "install_firmware_update")

    async def async_press(self) -> None:
        self.manager.start_install(self.address)

    @property
    def extra_state_attributes(self):
        state = self.state_data
        return {
            "installed_version": state.current_version,
            "latest_version": state.latest_version,
            "ota_status": "running" if state.ota_in_progress else state.last_ota_result or "idle",
            "ota_progress": state.ota_progress,
            "ota_message": state.ota_message,
        }
