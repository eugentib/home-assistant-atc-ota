"""Diagnostics for ATC OTA."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data

TO_REDACT = {"serial"}


async def async_get_config_entry_diagnostics(hass, entry) -> dict[str, Any]:
    manager = entry.runtime_data
    devices: dict[str, Any] = {}
    for address, state in manager.devices.items():
        data = state.persistent()
        readiness = manager.readiness(state)
        proxy, rssi = manager.connectable_route(address)
        data.update(
            {
                "bthome_entry_id": state.bthome_entry_id,
                "bthome_device_found": manager.bthome_device(address) is not None,
                "ota_in_progress": state.ota_in_progress,
                "ota_progress": state.ota_progress,
                "ota_message": state.ota_message,
                "refresh_status": state.refresh_status,
                "readiness": readiness.state,
                "readiness_reason": readiness.reason,
                "connectable_proxy": proxy,
                "connectable_rssi": rssi,
            }
        )
        devices[address] = async_redact_data(data, TO_REDACT)
    return {
        "options": dict(entry.options),
        "low_battery_threshold": manager.low_battery_threshold,
        "catalog_loaded": manager.catalog is not None,
        "catalog_version": (manager.catalog or {}).get("version"),
        "devices": devices,
    }
