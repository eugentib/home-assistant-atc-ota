"""OTA orchestration: every refusal happens before a single block is sent."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from custom_components.atc_ota import manager as manager_module
from custom_components.atc_ota.const import DOMAIN, STORAGE_KEY
from custom_components.atc_ota.firmware import FirmwarePayload
from custom_components.atc_ota.gatt import DeviceIdentity
from custom_components.atc_ota.ota import OtaStartError

from .conftest import CATALOG, make_image

MAC = "A4:C1:38:11:22:33"


class FakeClient:
    is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False


def identity(version: str = "5.8", *, hw_id: int | None = 0, battery: int | None = 80):
    major, minor = (int(part) for part in version.split("."))
    return DeviceIdentity(
        model="LYWSD03MMC",
        hardware_revision="B1.4",
        config_version=(major << 4) | minor,
        hw_id=hw_id,
        battery=battery,
    )


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(manager_module, "OTA_REBOOT_WAIT_SECONDS", 0)
    monkeypatch.setattr(manager_module, "OTA_VERIFY_RETRY_SECONDS", 0)


@pytest.fixture
async def manager(hass: HomeAssistant, mock_bluetooth, device_registry):
    bthome = MockConfigEntry(domain="bthome", unique_id=MAC, title="Living room")
    bthome.add_to_hass(hass)
    device_registry.async_get_or_create(
        config_entry_id=bthome.entry_id,
        identifiers={("bluetooth", MAC)},
        connections={(dr.CONNECTION_BLUETOOTH, MAC)},
    )
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="ATC OTA")
    entry.add_to_hass(hass)
    with patch.object(manager_module, "fetch_catalog", return_value=CATALOG):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry.runtime_data


@pytest.fixture
def radio():
    """Patch every Bluetooth and download call the manager makes."""
    payload = FirmwarePayload(make_image(), "cache", "5.9__bin__ATC_v59.bin", "0" * 64)
    with (
        patch.object(manager_module, "async_connect", AsyncMock(side_effect=lambda *a, **k: FakeClient())) as connect,
        patch.object(manager_module, "async_read_identity", AsyncMock()) as read_identity,
        patch.object(manager_module, "async_transfer", AsyncMock(return_value=100)) as transfer,
        patch.object(manager_module, "get_firmware", AsyncMock(return_value=payload)),
    ):
        yield connect, read_identity, transfer


async def test_upgrade_verified(manager, radio) -> None:
    connect, read_identity, transfer = radio
    read_identity.side_effect = [identity("5.8"), identity("5.9")]
    await manager.async_install(MAC)
    state = manager.devices[MAC]
    assert state.last_ota_result == "success"
    assert state.current_version == "5.9"
    assert "installed and verified" in state.last_ota_detail
    assert transfer.await_count == 1
    assert connect.await_args_list[-1].kwargs["use_services_cache"] is False


async def test_same_version_reinstall_allowed(manager, radio) -> None:
    _connect, read_identity, transfer = radio
    read_identity.side_effect = [identity("5.9"), identity("5.9")]
    await manager.async_install(MAC)
    assert manager.devices[MAC].last_ota_result == "success"
    assert "cannot prove" in manager.devices[MAC].last_ota_detail
    assert transfer.await_count == 1


@pytest.mark.parametrize(
    ("device", "reason"),
    [
        (identity("6.0"), "newer"),
        (identity("5.8", hw_id=6), "not a LYWSD03MMC"),
        (identity("5.8", battery=12), "below the configured minimum"),
        (identity("5.8", battery=None), "battery level could not be read"),
    ],
)
async def test_refused_before_transfer(manager, radio, device, reason) -> None:
    _connect, read_identity, transfer = radio
    read_identity.side_effect = [device]
    with pytest.raises(HomeAssistantError, match=reason):
        await manager.async_install(MAC)
    assert transfer.await_count == 0
    assert manager.devices[MAC].last_ota_result == "failed"
    assert manager.devices[MAC].ota_in_progress is False


async def test_bthome_battery_does_not_authorise_ota(manager, radio, hass) -> None:
    """A full BTHome battery is irrelevant if the in-session GATT read is low."""
    _connect, read_identity, transfer = radio
    manager.devices[MAC].battery = 100
    read_identity.side_effect = [identity("5.8", battery=10)]
    with pytest.raises(HomeAssistantError):
        await manager.async_install(MAC)
    assert transfer.await_count == 0


async def test_start_failure_reconnects_once(manager, radio) -> None:
    connect, read_identity, transfer = radio
    read_identity.side_effect = [identity("5.8"), identity("5.8"), identity("5.9")]
    transfer.side_effect = [OtaStartError("link lost"), 100]
    await manager.async_install(MAC)
    assert transfer.await_count == 2
    assert connect.await_count == 3  # two sessions + verification
    assert manager.devices[MAC].last_ota_result == "success"


async def test_verification_mismatch_fails(manager, radio) -> None:
    _connect, read_identity, _transfer = radio
    read_identity.side_effect = [identity("5.8")] + [identity("5.8")] * 3
    with pytest.raises(HomeAssistantError, match="could not be verified"):
        await manager.async_install(MAC)
    assert manager.devices[MAC].last_ota_result == "failed"


async def test_second_install_refused_while_running(manager, radio, hass) -> None:
    _connect, read_identity, transfer = radio
    gate = asyncio.Event()

    async def slow_transfer(*_args, **_kwargs):
        await gate.wait()
        return 100

    transfer.side_effect = slow_transfer
    read_identity.side_effect = [identity("5.8"), identity("5.9")]
    manager.start_install(MAC)
    await asyncio.sleep(0)
    with pytest.raises(HomeAssistantError, match="already running"):
        manager.start_install(MAC)
    with pytest.raises(HomeAssistantError, match="OTA update is running"):
        await manager.async_refresh(MAC)
    gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert manager.devices[MAC].last_ota_result == "success"


async def test_unload_during_transfer_marks_interrupted(manager, radio, hass) -> None:
    _connect, read_identity, transfer = radio

    async def hang(*_args, **_kwargs):
        await asyncio.Event().wait()

    transfer.side_effect = hang
    read_identity.side_effect = [identity("5.8")]
    manager.start_install(MAC)
    for _ in range(5):
        await asyncio.sleep(0)
    assert await hass.config_entries.async_unload(manager.entry.entry_id)
    await hass.async_block_till_done()
    assert manager.devices[MAC].last_ota_result == "interrupted"
    assert manager.devices[MAC].ota_in_progress is False


async def test_button_failure_is_reported_on_entities(manager, radio, hass) -> None:
    _connect, read_identity, _transfer = radio
    read_identity.side_effect = [identity("5.8", battery=5)]
    manager.start_install(MAC)
    await hass.async_block_till_done(wait_background_tasks=True)
    state = manager.devices[MAC]
    assert state.last_ota_result == "failed"
    assert "battery is 5%" in state.ota_message


async def test_link_lost_while_identifying_reconnects(manager, radio) -> None:
    """A dropped link reads as all-None; that is a start failure, not a refusal."""
    connect, read_identity, transfer = radio
    read_identity.side_effect = [DeviceIdentity(), identity("5.8"), identity("5.9")]
    await manager.async_install(MAC)
    assert manager.devices[MAC].last_ota_result == "success"
    assert transfer.await_count == 1
    assert connect.await_count == 3


async def test_connect_failure_reconnects(manager, radio) -> None:
    connect, read_identity, _transfer = radio
    connect.side_effect = [HomeAssistantError("no route"), FakeClient(), FakeClient()]
    read_identity.side_effect = [identity("5.8"), identity("5.9")]
    await manager.async_install(MAC)
    assert manager.devices[MAC].last_ota_result == "success"


async def test_ota_connection_bypasses_services_cache(manager, radio) -> None:
    connect, read_identity, _transfer = radio
    read_identity.side_effect = [identity("5.8"), identity("5.9")]
    await manager.async_install(MAC)
    assert all(call.kwargs["use_services_cache"] is False for call in connect.await_args_list)


async def test_inner_timeout_is_not_reported_as_total_timeout(manager, radio) -> None:
    _connect, read_identity, transfer = radio
    read_identity.side_effect = [identity("5.8")]
    transfer.side_effect = TimeoutError()
    with pytest.raises(HomeAssistantError) as err:
        await manager.async_install(MAC)
    assert "15 minutes" not in str(err.value)
    assert "TimeoutError" in manager.devices[MAC].last_ota_detail


async def test_installs_on_two_thermometers_run_one_after_another(
    manager, radio, hass, device_registry
) -> None:
    other = "A4:C1:38:44:55:66"
    entry = MockConfigEntry(domain="bthome", unique_id=other, title="Kitchen")
    entry.add_to_hass(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("bluetooth", other)}
    )
    manager._sync_inventory()
    _connect, read_identity, transfer = radio
    read_identity.side_effect = [identity("5.8"), identity("5.9")] * 2
    await asyncio.gather(manager.async_install(MAC), manager.async_install(other))
    assert manager.devices[MAC].last_ota_result == "success"
    assert manager.devices[other].last_ota_result == "success"
    assert transfer.await_count == 2


async def test_reload_during_ota_reports_interrupted(manager, radio, hass, hass_storage) -> None:
    _connect, read_identity, transfer = radio

    async def hang(*_args, **_kwargs):
        await asyncio.Event().wait()

    transfer.side_effect = hang
    manager.devices[MAC].last_ota_result = "success"
    read_identity.side_effect = [identity("5.8")]
    manager.start_install(MAC)
    for _ in range(10):
        await asyncio.sleep(0)
    saved = hass_storage[STORAGE_KEY]["data"]["devices"][MAC]
    assert saved["last_ota_result"] == "running"

    entry_id = manager.entry.entry_id
    with patch.object(manager_module, "fetch_catalog", return_value=CATALOG):
        assert await hass.config_entries.async_reload(entry_id)
        await hass.async_block_till_done()
    new_manager = hass.config_entries.async_get_entry(entry_id).runtime_data
    assert new_manager is not manager
    assert new_manager.devices[MAC].last_ota_result == "interrupted"
