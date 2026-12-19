"""Sensors for ATC OTA."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.util import dt as dt_util

from .entity import AtcOtaEntity, async_setup_device_entities


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_setup_device_entities(
        hass,
        entry,
        async_add_entities,
        lambda manager, address: (
            AtcFirmwareVersionSensor(manager, address),
            AtcFirmwareAvailabilitySensor(manager, address),
            AtcOtaProgressSensor(manager, address),
            AtcOtaStatusSensor(manager, address),
            AtcOtaReadinessSensor(manager, address),
        ),
    )


class AtcFirmwareVersionSensor(AtcOtaEntity, SensorEntity):
    """Installed firmware version, last read from the thermometer."""

    _attr_name = "Firmware version"
    _attr_icon = "mdi:chip"

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "firmware_version")

    @property
    def native_value(self) -> str | None:
        return self.state_data.current_version

    @property
    def extra_state_attributes(self):
        state = self.state_data
        return {
            "latest_version": state.latest_version,
            "last_read": (
                dt_util.utc_from_timestamp(state.last_metadata_success)
                if state.last_metadata_success
                else None
            ),
        }


class AtcFirmwareAvailabilitySensor(AtcOtaEntity, SensorEntity):
    """Whether a newer stable pvvx firmware exists."""

    _attr_name = "Firmware update"
    _attr_icon = "mdi:cellphone-arrow-down"

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "firmware_update_status")

    @property
    def native_value(self) -> str:
        available = self.state_data.update_available
        if available is None:
            return "Unknown"
        return "Update available" if available else "Up-to-date"

    @property
    def extra_state_attributes(self):
        state = self.state_data
        return {
            "installed_version": state.current_version,
            "latest_version": state.latest_version,
            "last_metadata_success": state.last_metadata_success,
            "last_metadata_error": state.last_metadata_error,
        }


class AtcOtaProgressSensor(AtcOtaEntity, SensorEntity):
    _attr_name = "OTA progress"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_icon = "mdi:progress-upload"

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "ota_progress")

    @property
    def native_value(self) -> int | None:
        return self.state_data.ota_progress

    @property
    def extra_state_attributes(self):
        state = self.state_data
        return {"in_progress": state.ota_in_progress, "message": state.ota_message}


class AtcOtaStatusSensor(AtcOtaEntity, SensorEntity):
    _attr_name = "OTA status"
    _attr_icon = "mdi:update"

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "ota_status")

    @property
    def native_value(self) -> str:
        state = self.state_data
        if state.ota_in_progress:
            return "running"
        return state.last_ota_result or "idle"

    @property
    def extra_state_attributes(self):
        state = self.state_data
        return {
            "message": state.ota_message,
            "last_detail": state.last_ota_detail,
            "last_at": state.last_ota_at,
            "last_route": state.last_ota_proxy,
            "last_route_rssi": state.last_ota_rssi,
            "firmware_source": state.firmware_source,
            "firmware_sha256": state.firmware_sha256,
        }


class AtcOtaReadinessSensor(AtcOtaEntity, SensorEntity):
    """Advisory summary, recomputed every 30 s from live Bluetooth data."""

    _attr_name = "OTA readiness"
    _attr_icon = "mdi:bluetooth-settings"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = True

    def __init__(self, manager, address: str) -> None:
        super().__init__(manager, address, "ota_readiness")

    @property
    def native_value(self) -> str:
        return self.manager.readiness(self.state_data).state

    @property
    def extra_state_attributes(self):
        state = self.state_data
        proxy, rssi = self.manager.connectable_route(self.address)
        return {
            "reason": self.manager.readiness(state).reason,
            "battery": state.battery,
            "battery_minimum": self.manager.low_battery_threshold,
            "last_gatt_battery": state.gatt_battery,
            "last_gatt_battery_at": state.gatt_battery_at,
            "proxy": proxy,
            "rssi": rssi,
        }
