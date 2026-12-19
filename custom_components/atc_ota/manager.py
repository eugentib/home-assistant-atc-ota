"""Inventory, metadata refresh and OTA orchestration for ATC OTA."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .bthome_inventory import configured_lywsd03mmc
from .const import (
    CATALOG_REFRESH_SECONDS,
    CONF_LOW_BATTERY_THRESHOLD,
    DEFAULT_LOW_BATTERY_THRESHOLD,
    DOMAIN,
    GATT_LOCK_TIMEOUT_SECONDS,
    INVENTORY_REFRESH_SECONDS,
    OTA_REBOOT_WAIT_SECONDS,
    OTA_SESSION_ATTEMPTS,
    OTA_TOTAL_TIMEOUT_SECONDS,
    OTA_VERIFY_ATTEMPTS,
    OTA_VERIFY_RETRY_SECONDS,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .firmware import (
    FirmwareChoice,
    FirmwarePayload,
    FirmwareSelectionError,
    catalog_version_for,
    fetch_catalog,
    get_firmware,
    resolve_hw_id,
    select_firmware,
)
from .gatt import (
    DeviceIdentity,
    async_connect,
    async_disconnect,
    async_read_identity,
    version_tuple,
)
from .ota import OtaStartError, async_transfer
from .readiness import Readiness, evaluate_readiness

_LOGGER = logging.getLogger(__name__)

def signal_device_added(entry_id: str) -> str:
    return f"{DOMAIN}_{entry_id}_device_added"


def signal_device_updated(entry_id: str, address: str) -> str:
    return f"{DOMAIN}_{entry_id}_{address}_updated"


_DURABLE_FIELDS = (
    "address",
    "name",
    "model",
    "hardware_revision",
    "software_revision",
    "firmware_revision",
    "serial",
    "manufacturer",
    "hw_id",
    "current_version",
    "latest_version",
    "battery",
    "gatt_battery",
    "gatt_battery_at",
    "last_metadata_success",
    "last_metadata_error",
    "firmware_source",
    "firmware_cache_file",
    "firmware_sha256",
    "last_ota_proxy",
    "last_ota_rssi",
    "last_ota_result",
    "last_ota_at",
    "last_ota_detail",
    "ha_name",
    "ha_area",
    "ha_area_id",
)


@dataclass(slots=True)
class DeviceState:
    """Everything known about one thermometer."""

    address: str
    name: str = "ATC thermometer"
    bthome_entry_id: str | None = None
    model: str | None = None
    hardware_revision: str | None = None
    software_revision: str | None = None
    firmware_revision: str | None = None
    serial: str | None = None
    manufacturer: str | None = None
    hw_id: int | None = None
    current_version: str | None = None
    latest_version: str | None = None
    # Battery shown in the UI comes from the native BTHome sensor; the GATT
    # reading is kept apart and only an in-session GATT read authorises OTA.
    battery: int | None = None
    gatt_battery: int | None = None
    gatt_battery_at: float | None = None
    last_metadata_success: float | None = None
    last_metadata_error: str | None = None
    refresh_status: str = "idle"
    firmware_source: str | None = None
    firmware_cache_file: str | None = None
    firmware_sha256: str | None = None
    last_ota_proxy: str | None = None
    last_ota_rssi: int | None = None
    last_ota_result: str | None = None
    last_ota_at: float | None = None
    last_ota_detail: str | None = None
    ha_name: str | None = None
    ha_area: str | None = None
    ha_area_id: str | None = None
    ota_in_progress: bool = False
    ota_progress: int | None = None
    ota_message: str | None = None

    def persistent(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in _DURABLE_FIELDS}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DeviceState:
        """Restore durable fields; older stores may carry extra keys."""
        return cls(**{key: raw[key] for key in _DURABLE_FIELDS if key in raw})

    @property
    def update_available(self) -> bool | None:
        installed = version_tuple(self.current_version)
        latest = version_tuple(self.latest_version)
        if installed is None or latest is None:
            return None
        return installed < latest


class AtcManager:
    """Own the integration state; Home Assistant owns every Bluetooth link."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        self.hass = hass
        self.entry = entry
        self.devices: dict[str, DeviceState] = {}
        self.catalog: dict[str, Any] | None = None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # One GATT session at a time keeps proxy slots free for the OTA.
        self._gatt_lock = asyncio.Lock()
        self._installing: set[str] = set()
        self._announced: set[str] = set()
        self._install_tasks: dict[str, asyncio.Task] = {}
        self._unsubs: list[Any] = []
        self._shutting_down = False

    # ----------------------------------------------------------------- setup

    @property
    def low_battery_threshold(self) -> int:
        return int(
            self.entry.options.get(CONF_LOW_BATTERY_THRESHOLD, DEFAULT_LOW_BATTERY_THRESHOLD)
        )

    async def async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        for address, raw in (stored.get("devices") or {}).items():
            try:
                state = DeviceState.from_dict(raw)
            except (TypeError, ValueError):
                _LOGGER.warning("Ignoring invalid stored ATC OTA device %s", address)
                continue
            state.address = address.upper()
            if state.last_ota_result == "running":
                # Home Assistant stopped during a transfer. The thermometer keeps
                # its previous firmware unless the end command was accepted.
                state.last_ota_result = "interrupted"
                state.last_ota_detail = "Home Assistant stopped while the OTA was running"
            if state.last_ota_result == "success":
                state.ota_progress = 100
            self.devices[state.address] = state

        self._sync_inventory(prune=True)

        self._unsubs.append(
            async_track_time_interval(
                self.hass,
                self._async_inventory_timer,
                timedelta(seconds=INVENTORY_REFRESH_SECONDS),
            )
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass,
                self._async_catalog_timer,
                timedelta(seconds=CATALOG_REFRESH_SECONDS),
            )
        )
        self._unsubs.append(self.entry.add_update_listener(self._async_options_updated))
        self.entry.async_on_unload(self.async_shutdown)
        self.entry.async_create_background_task(
            self.hass, self.async_refresh_catalog(), "ATC OTA catalog refresh"
        )

    @callback
    def async_shutdown(self) -> None:
        self._shutting_down = True
        for task in tuple(self._install_tasks.values()):
            task.cancel()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    async def _async_options_updated(self, _hass, _entry) -> None:
        for address in self.devices:
            self._notify(address)

    # ------------------------------------------------------------- inventory

    @callback
    def _async_inventory_timer(self, _now) -> None:
        self._sync_inventory()

    @callback
    def _sync_inventory(self, *, prune: bool = False) -> None:
        """Mirror the BTHome devices; no radio work is done here."""
        snapshots = configured_lywsd03mmc(self.hass)
        if prune:
            self.devices = {
                address: state
                for address, state in self.devices.items()
                if address in snapshots
            }
        for address, snapshot in snapshots.items():
            new = address not in self.devices
            state = self.devices.setdefault(address, DeviceState(address=address))
            before = (state.name, state.battery, state.ha_name, state.ha_area)
            state.name = snapshot.name
            state.bthome_entry_id = snapshot.bthome_entry_id
            if snapshot.battery is not None:
                # Keep the last known value while BTHome is briefly unavailable.
                state.battery = snapshot.battery
            self._refresh_identity(state)
            if new:
                state.latest_version = catalog_version_for(self.catalog, state.hw_id)
                self._schedule_save()
            elif before != (state.name, state.battery, state.ha_name, state.ha_area):
                self._notify(address)
                self._schedule_save()
            if address not in self._announced and self.bthome_device(address) is not None:
                self._announced.add(address)
                async_dispatcher_send(
                    self.hass, signal_device_added(self.entry.entry_id), address
                )

    def bthome_device(self, address: str) -> dr.DeviceEntry | None:
        """Return the native BTHome device that owns this thermometer."""
        state = self.devices.get(address)
        if state is None or state.bthome_entry_id is None:
            return None
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, state.bthome_entry_id):
            identifiers = {value.upper() for _domain, value in device.identifiers}
            connections = {
                value.upper()
                for kind, value in device.connections
                if kind == dr.CONNECTION_BLUETOOTH
            }
            if address in identifiers or address in connections:
                return device
        return None

    def _refresh_identity(self, state: DeviceState) -> None:
        device = self.bthome_device(state.address)
        if device is None:
            return
        state.ha_name = device.name_by_user or device.name or state.name
        state.ha_area_id = device.area_id
        area = ar.async_get(self.hass).async_get_area(device.area_id) if device.area_id else None
        state.ha_area = area.name if area is not None else None

    # --------------------------------------------------------------- catalog

    @callback
    def _async_catalog_timer(self, _now) -> None:
        self.entry.async_create_background_task(
            self.hass, self.async_refresh_catalog(), "ATC OTA catalog refresh"
        )

    async def async_refresh_catalog(self, *, raise_errors: bool = False) -> None:
        try:
            self.catalog = await fetch_catalog(self.hass)
        except Exception as exc:  # noqa: BLE001 - network errors are expected
            _LOGGER.warning("Unable to refresh the pvvx firmware catalog: %s", exc)
            if raise_errors:
                raise HomeAssistantError(
                    f"The pvvx firmware catalog is not available: {exc}"
                ) from exc
            return
        for state in self.devices.values():
            latest = catalog_version_for(self.catalog, state.hw_id)
            if latest is not None and latest != state.latest_version:
                state.latest_version = latest
                self._notify(state.address)
        self._schedule_save()

    # ------------------------------------------------------------ live views

    def readiness(self, state: DeviceState) -> Readiness:
        proxy, rssi = self.connectable_route(state.address)
        return evaluate_readiness(
            in_progress=state.ota_in_progress,
            battery=state.battery,
            low_battery_threshold=self.low_battery_threshold,
            proxy=proxy,
            rssi=rssi,
        )

    def connectable_route(self, address: str) -> tuple[str | None, int | None]:
        """Best connectable scanner/proxy Home Assistant currently has for address."""
        try:
            info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
        except Exception:  # noqa: BLE001 - diagnostics only
            return None, None
        if info is None:
            return None, None
        proxy = str(getattr(info, "source", None) or "unknown")
        try:
            for item in bluetooth.async_scanner_devices_by_address(
                self.hass, address, connectable=True
            ):
                scanner = getattr(item, "scanner", None)
                if str(getattr(scanner, "source", "")) == proxy:
                    proxy = str(getattr(scanner, "name", None) or proxy)
                    break
        except Exception:  # noqa: BLE001 - diagnostics only
            pass
        return proxy, info.rssi

    @staticmethod
    def _connected_route(client, address: str) -> tuple[str | None, int | None]:
        """Proxy Home Assistant actually used for a link (best effort)."""
        try:
            scanner = getattr(client, "_connected_scanner", None) or getattr(
                getattr(client, "_backend", None), "_connected_scanner", None
            )
            if scanner is None:
                return None, None
            proxy = str(getattr(scanner, "name", None) or getattr(scanner, "source", None))
            rssi = None
            get_adv = getattr(scanner, "get_discovered_device_advertisement_data", None)
            if callable(get_adv) and (found := get_adv(address)) is not None:
                rssi = getattr(found[1], "rssi", None)
            return proxy, rssi
        except Exception:  # noqa: BLE001 - diagnostics only
            return None, None

    # ---------------------------------------------------------- GATT session

    @asynccontextmanager
    async def _gatt_session(self, *, timeout: float) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(timeout):
                await self._gatt_lock.acquire()
        except TimeoutError as exc:
            raise HomeAssistantError(
                "Another ATC OTA Bluetooth operation is still running; try again shortly"
            ) from exc
        try:
            yield
        finally:
            self._gatt_lock.release()

    async def _read_device(self, state: DeviceState, *, fresh_services: bool) -> DeviceIdentity:
        client = await async_connect(
            self.hass,
            state.address,
            state.name,
            use_services_cache=not fresh_services,
        )
        try:
            identity = await async_read_identity(client)
        finally:
            await async_disconnect(client)
        self._apply_identity(state, identity)
        return identity

    def _apply_identity(self, state: DeviceState, identity: DeviceIdentity) -> None:
        for field_name in (
            "model",
            "hardware_revision",
            "software_revision",
            "firmware_revision",
            "serial",
            "manufacturer",
            "hw_id",
        ):
            value = getattr(identity, field_name)
            if value is not None:
                setattr(state, field_name, value)
        if identity.version is not None:
            state.current_version = identity.version
            state.last_metadata_success = time.time()
            state.last_metadata_error = None
        if identity.battery is not None:
            state.gatt_battery = identity.battery
            state.gatt_battery_at = time.time()
        latest = catalog_version_for(self.catalog, state.hw_id)
        if latest is not None:
            state.latest_version = latest

    async def async_refresh(self, address: str) -> None:
        """Read firmware details over Bluetooth (button "Refresh firmware info")."""
        state = self._state(address)
        if address in self._installing:
            raise HomeAssistantError("An OTA update is running for this thermometer")
        state.refresh_status = "running"
        self._notify(address)
        try:
            async with self._gatt_session(timeout=GATT_LOCK_TIMEOUT_SECONDS):
                identity = await self._read_device(state, fresh_services=False)
            if identity.version is None:
                raise HomeAssistantError(
                    "Connected, but the thermometer reported no valid firmware version"
                )
            state.refresh_status = "success"
        except Exception as exc:
            state.refresh_status = "failed"
            state.last_metadata_error = str(exc) or type(exc).__name__
            _LOGGER.warning("Refresh failed for %s: %s", address, state.last_metadata_error)
            if isinstance(exc, HomeAssistantError):
                raise
            raise HomeAssistantError(state.last_metadata_error) from exc
        finally:
            self._notify(address)
            self._schedule_save()

    # ------------------------------------------------------------------- OTA

    def start_install(self, address: str) -> None:
        """Start an install in the background (button press)."""
        self._reserve_install(address)
        task = self.entry.async_create_background_task(
            self.hass, self._run_install(address), f"ATC OTA install {address}"
        )
        # The outcome is shown on the entities; do not leave an unretrieved
        # exception for asyncio to log.
        task.add_done_callback(
            lambda done: done.cancelled() or done.exception()
        )

    async def async_install(self, address: str) -> None:
        """Install and wait for the result (update entity / update.install)."""
        self._reserve_install(address)
        await self._run_install(address)

    def _reserve_install(self, address: str) -> None:
        """Synchronously claim the device so repeated presses cannot queue twice."""
        state = self._state(address)
        if self._shutting_down:
            raise HomeAssistantError("ATC OTA is shutting down")
        if address in self._installing:
            raise HomeAssistantError("An OTA update is already running for this thermometer")
        self._installing.add(address)
        state.ota_in_progress = True
        state.ota_progress = 0
        state.ota_message = "Waiting for other Bluetooth operations to finish"
        state.last_ota_result = "running"
        state.last_ota_detail = "OTA started"
        self._notify(address)

    async def _run_install(self, address: str) -> None:
        state = self.devices[address]
        task = asyncio.current_task()
        if task is not None:
            self._install_tasks[address] = task
        deadline: asyncio.Timeout | None = None
        try:
            # Persist "running" now: if Home Assistant stops or the entry reloads,
            # the next start reports "interrupted" instead of an older result.
            await self._store.async_save(self._data_to_save())
            # Installs queue here one after another; the time limit starts once
            # this install owns the Bluetooth session.
            await self._gatt_lock.acquire()
            try:
                async with asyncio.timeout(OTA_TOTAL_TIMEOUT_SECONDS) as deadline:
                    detail = await self._install(state)
            finally:
                self._gatt_lock.release()
        except asyncio.CancelledError:
            self._finish(state, "interrupted", "OTA interrupted: the integration was stopped")
            raise
        except Exception as exc:
            if deadline is not None and deadline.expired():
                message = f"OTA did not finish within {OTA_TOTAL_TIMEOUT_SECONDS // 60} minutes"
            elif isinstance(exc, HomeAssistantError):
                message = str(exc)
            else:
                message = f"{type(exc).__name__}: {exc}"
            self._finish(state, "failed", message)
            _LOGGER.warning("Firmware update failed for %s: %s", address, message)
            if isinstance(exc, HomeAssistantError) and not isinstance(exc, TimeoutError):
                raise
            raise HomeAssistantError(message) from exc
        else:
            self._finish(state, "success", detail)
        finally:
            self._installing.discard(address)
            if self._install_tasks.get(address) is task:
                self._install_tasks.pop(address, None)
            state.ota_in_progress = False
            self._notify(address)
            self._schedule_save()

    def _finish(self, state: DeviceState, result: str, detail: str) -> None:
        state.last_ota_result = result
        state.last_ota_detail = detail
        state.last_ota_at = time.time()
        state.ota_message = detail
        if result == "success":
            state.ota_progress = 100

    def _progress(self, state: DeviceState, percent: int, message: str) -> None:
        state.ota_progress = percent
        state.ota_message = message
        self._notify(state.address)

    def _choose_firmware(self, identity: DeviceIdentity) -> FirmwareChoice:
        """Refuse anything that is not a confirmed, safe upgrade or reinstall."""
        if self.catalog is None:
            raise HomeAssistantError("The pvvx firmware catalog is not available")
        try:
            hw_id = resolve_hw_id(
                hw_id=identity.hw_id,
                model=identity.model,
                hardware_revision=identity.hardware_revision,
            )
            choice = select_firmware(self.catalog, hw_id)
        except FirmwareSelectionError as exc:
            raise HomeAssistantError(f"OTA refused: {exc}") from exc

        installed = version_tuple(identity.version)
        if installed is None:
            raise HomeAssistantError(
                "OTA refused: the installed firmware version could not be read"
            )
        if installed > version_tuple(choice.version):
            raise HomeAssistantError(
                f"OTA refused: installed firmware {identity.version} is newer than "
                f"the stable release {choice.version}"
            )
        if identity.battery is None:
            raise HomeAssistantError(
                "OTA refused: the battery level could not be read over Bluetooth"
            )
        if identity.battery < self.low_battery_threshold:
            raise HomeAssistantError(
                f"OTA refused: battery is {identity.battery}%, below the configured "
                f"minimum of {self.low_battery_threshold}%"
            )
        return choice

    async def _prepare_payload(self, state: DeviceState) -> tuple[FirmwareChoice, FirmwarePayload] | None:
        """Fetch the image before connecting when the board is already known."""
        try:
            hw_id = resolve_hw_id(
                hw_id=state.hw_id,
                model=state.model,
                hardware_revision=state.hardware_revision,
            )
            choice = select_firmware(self.catalog, hw_id)
        except FirmwareSelectionError:
            return None
        return choice, await get_firmware(self.hass, choice)

    async def _install(self, state: DeviceState) -> str:
        """Runs while holding the GATT lock, from the first connection to verification."""
        if self.catalog is None:
            self._progress(state, 1, "Downloading the pvvx firmware catalog")
            await self.async_refresh_catalog(raise_errors=True)

        self._progress(state, 2, "Preparing firmware")
        prepared = await self._prepare_payload(state)

        for attempt in range(1, OTA_SESSION_ATTEMPTS + 1):
            try:
                choice, same_version = await self._ota_session(state, prepared)
                break
            except OtaStartError as exc:
                if attempt == OTA_SESSION_ATTEMPTS:
                    raise HomeAssistantError(str(exc)) from exc
                _LOGGER.info("OTA start failed for %s, reconnecting: %s", state.address, exc)
                self._progress(state, 3, "OTA start failed; reconnecting")
                await asyncio.sleep(OTA_VERIFY_RETRY_SECONDS)

        return await self._verify(state, choice.version, same_version=same_version)

    async def _ota_session(
        self,
        state: DeviceState,
        prepared: tuple[FirmwareChoice, FirmwarePayload] | None,
    ) -> tuple[FirmwareChoice, bool]:
        """One connection: identify, check, transfer. OtaStartError means retry."""
        self._progress(state, 3, "Connecting")
        client = None
        try:
            try:
                # Fresh services: stale cached handles could point the OTA
                # writes at another characteristic after an external reflash.
                client = await async_connect(
                    self.hass, state.address, state.name, use_services_cache=False
                )
            except HomeAssistantError as exc:
                raise OtaStartError(str(exc)) from exc
            state.last_ota_proxy, state.last_ota_rssi = self._connected_route(
                client, state.address
            )
            self._progress(state, 4, "Checking model, firmware and battery")
            identity = await async_read_identity(client)
            if not client.is_connected or (
                identity.model is None and identity.version is None and identity.battery is None
            ):
                raise OtaStartError("The Bluetooth link was lost while reading the thermometer")
            self._apply_identity(state, identity)
            choice = self._choose_firmware(identity)
            same_version = version_tuple(identity.version) == version_tuple(choice.version)
            if prepared is not None and prepared[0] == choice:
                payload = prepared[1]
            else:
                payload = await get_firmware(self.hass, choice)
            state.firmware_source = payload.source
            state.firmware_cache_file = payload.cache_file
            state.firmware_sha256 = payload.sha256

            self._progress(state, 5, f"Sending firmware {choice.version}")

            def _on_progress(sent: int, total: int) -> None:
                self._progress(state, 5 + int(sent * 90 / total), f"Sending block {sent}/{total}")

            await async_transfer(client, payload.data, on_progress=_on_progress)
            return choice, same_version
        finally:
            await async_disconnect(client)

    async def _verify(self, state: DeviceState, target: str, *, same_version: bool) -> str:
        """Only a fresh read after the reboot counts (the GATT lock is still held)."""
        self._progress(state, 96, "Waiting for the thermometer to restart")
        await asyncio.sleep(OTA_REBOOT_WAIT_SECONDS)
        problem = "no answer"
        for attempt in range(1, OTA_VERIFY_ATTEMPTS + 1):
            self._progress(
                state, 97, f"Verifying firmware {target} ({attempt}/{OTA_VERIFY_ATTEMPTS})"
            )
            try:
                identity = await self._read_device(state, fresh_services=True)
            except HomeAssistantError as exc:
                problem = str(exc)
            else:
                if version_tuple(identity.version) == version_tuple(target):
                    if same_version:
                        return (
                            f"Firmware {target} sent with no device errors; the version "
                            "is unchanged, so the read-back cannot prove the new image"
                        )
                    return f"Firmware {target} installed and verified over Bluetooth"
                problem = f"the thermometer reports {identity.version or 'no version'}"
            if attempt < OTA_VERIFY_ATTEMPTS:
                await asyncio.sleep(OTA_VERIFY_RETRY_SECONDS)
        raise HomeAssistantError(f"The firmware was sent but could not be verified: {problem}")

    # -------------------------------------------------------------- plumbing

    def _state(self, address: str) -> DeviceState:
        state = self.devices.get(address)
        if state is None:
            raise HomeAssistantError(f"Unknown thermometer {address}")
        return state

    def _notify(self, address: str) -> None:
        async_dispatcher_send(self.hass, signal_device_updated(self.entry.entry_id, address))

    def _schedule_save(self) -> None:
        # Home Assistant flushes pending delayed saves when it stops.
        self._store.async_delay_save(self._data_to_save, 1.0)

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            "devices": {
                address: state.persistent() for address, state in self.devices.items()
            }
        }
