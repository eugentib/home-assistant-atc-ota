"""Telink transfer sequence against a fake GATT client."""

from __future__ import annotations

import pytest

from custom_components.atc_ota import ota
from custom_components.atc_ota.const import OTA_CHAR_UUID
from custom_components.atc_ota.protocol import (
    FirmwareImageError,
    START_PHASE_1,
    START_PHASE_2,
    make_finish,
)

from .conftest import make_image


class FakeServices:
    def __init__(self, has_ota: bool = True) -> None:
        self._has_ota = has_ota

    def get_characteristic(self, uuid):
        return uuid if self._has_ota and uuid == OTA_CHAR_UUID else None


class FakeClient:
    """Records writes; status reads return queued values, then 0."""

    def __init__(self, *, statuses=None, write_errors=None, has_ota=True) -> None:
        self.services = FakeServices(has_ota)
        self.is_connected = True
        self.writes: list[bytes] = []
        self.reads = 0
        self._statuses = list(statuses or [])
        self._write_errors = dict(write_errors or {})

    async def write_gatt_char(self, _char, data, response=False):
        index = len(self.writes)
        error = self._write_errors.pop(index, None)
        if error is not None:
            raise error
        self.writes.append(bytes(data))
        if data[:2] == b"\x02\xff":
            self.is_connected = False  # the thermometer reboots

    async def read_gatt_char(self, _char):
        self.reads += 1
        return bytes([self._statuses.pop(0)]) if self._statuses else b"\x00"


@pytest.fixture(autouse=True)
def no_delays(monkeypatch):
    for name in (
        "OTA_BLOCK_PACING_SECONDS",
        "OTA_START_COMMAND_GAP_SECONDS",
        "OTA_START_SETTLE_SECONDS",
        "OTA_WRITE_RETRY_BASE_SECONDS",
    ):
        monkeypatch.setattr(ota, name, 0)


async def test_full_sequence() -> None:
    image = make_image(4100)  # 257 blocks: not a multiple of 8
    client = FakeClient()
    progress = []
    blocks = await ota.async_transfer(client, image, on_progress=lambda s, t: progress.append(s))
    assert blocks == 257
    assert client.writes[0] == START_PHASE_1
    assert client.writes[1] == START_PHASE_2
    assert client.writes[2][:2] == b"\x00\x00"
    assert client.writes[-1] == make_finish(257)
    assert len(client.writes) == 2 + 257 + 1
    # 1 link check after start, 32 polls every 8 blocks, 1 before the end command.
    assert client.reads == 1 + 32 + 1
    assert progress[-1] == 257


async def test_device_error_aborts_before_end_command() -> None:
    # First read is the start link check (value ignored); the second is block 8.
    client = FakeClient(statuses=[0, 1])
    with pytest.raises(ota.OtaDeviceError) as err:
        await ota.async_transfer(client, make_image())
    assert err.value.code == 1
    assert err.value.block == 8
    assert all(not write.startswith(b"\x02\xff") for write in client.writes)


async def test_link_lost_at_start_is_retryable() -> None:
    client = FakeClient(write_errors={1: RuntimeError("Not connected")})
    with pytest.raises(ota.OtaStartError):
        await ota.async_transfer(client, make_image())
    assert len(client.writes) == 1  # no firmware block was sent


async def test_congestion_resends_the_same_block() -> None:
    client = FakeClient(write_errors={5: RuntimeError("ESP_GATT_CONGESTED error=143")})
    await ota.async_transfer(client, make_image())
    blocks = [w for w in client.writes if w[:2] not in (b"\x00\xff", b"\x01\xff", b"\x02\xff")]
    indices = [int.from_bytes(b[:2], "little") for b in blocks]
    assert indices == list(range(len(indices)))  # nothing skipped or duplicated


async def test_invalid_image_sends_nothing() -> None:
    client = FakeClient()
    with pytest.raises(FirmwareImageError):
        await ota.async_transfer(client, b"\x00" * 2048)
    assert client.writes == []


async def test_missing_characteristic() -> None:
    with pytest.raises(ota.OtaStartError):
        await ota.async_transfer(FakeClient(has_ota=False), make_image())
