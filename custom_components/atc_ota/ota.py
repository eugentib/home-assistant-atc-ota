"""Telink OTA transfer over an already connected GATT client.

The sequence matches the pvvx web flasher and utils/ble_ota.py: two start
commands, 16-byte blocks written without response, a status read every 8
blocks, a final status read, then the end command. Any non-zero status from
the device aborts the transfer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time

from .const import (
    OTA_BLOCK_PACING_SECONDS,
    OTA_CHAR_UUID,
    OTA_FINAL_LINGER_SECONDS,
    OTA_IO_TIMEOUT_SECONDS,
    OTA_START_COMMAND_GAP_SECONDS,
    OTA_START_SETTLE_SECONDS,
    OTA_STATUS_EVERY_BLOCKS,
    OTA_WRITE_RETRY_ATTEMPTS,
    OTA_WRITE_RETRY_BASE_SECONDS,
)
from .protocol import (
    BLOCK_SIZE,
    START_PHASE_1,
    START_PHASE_2,
    describe_ota_status,
    make_block,
    make_finish,
    pad_firmware,
    validate_firmware,
)

_LOGGER = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int], None]


class OtaError(Exception):
    """The OTA transfer failed."""


class OtaStartError(OtaError):
    """Failure before any firmware block was sent; a new session may retry."""


class OtaDeviceError(OtaError):
    """The thermometer reported a non-zero OTA status."""

    def __init__(self, code: int, block: int) -> None:
        self.code = code
        self.block = block
        super().__init__(
            f"Thermometer reported OTA error {code} ({describe_ota_status(code)}) "
            f"after block {block}"
        )


def _is_congested(exc: Exception) -> bool:
    """ESP-IDF rejects a write with ESP_GATT_CONGESTED (0x8F) when its queue is full."""
    text = f"{type(exc).__name__}: {exc}".lower()
    return "congested" in text or "error=143" in text or "error 143" in text or "0x8f" in text


async def _write(client, characteristic, payload: bytes) -> None:
    """Write without response; resend only a write the proxy explicitly rejected."""
    delay = OTA_WRITE_RETRY_BASE_SECONDS
    for attempt in range(1, OTA_WRITE_RETRY_ATTEMPTS + 1):
        try:
            await asyncio.wait_for(
                client.write_gatt_char(characteristic, payload, response=False),
                timeout=OTA_IO_TIMEOUT_SECONDS,
            )
            return
        except Exception as exc:
            if not _is_congested(exc) or attempt == OTA_WRITE_RETRY_ATTEMPTS:
                raise
            await asyncio.sleep(delay)
            delay = min(delay * 2.0, 1.0)


async def _read_status(client, characteristic, block: int) -> None:
    """Read the OTA status byte; the read also drains queued writes."""
    value = bytes(
        await asyncio.wait_for(
            client.read_gatt_char(characteristic), timeout=OTA_IO_TIMEOUT_SECONDS
        )
    )
    if value and value[0] != 0:
        raise OtaDeviceError(value[0], block)


async def async_transfer(
    client, firmware: bytes, *, on_progress: ProgressCallback | None = None
) -> int:
    """Send one validated image. Returns the number of blocks sent."""
    validate_firmware(firmware)
    padded = pad_firmware(firmware)
    block_count = len(padded) // BLOCK_SIZE

    characteristic = client.services.get_characteristic(OTA_CHAR_UUID)
    if characteristic is None:
        raise OtaStartError("The Telink OTA characteristic was not found")

    try:
        await _write(client, characteristic, START_PHASE_1)
        await asyncio.sleep(OTA_START_COMMAND_GAP_SECONDS)
        await _write(client, characteristic, START_PHASE_2)
        await asyncio.sleep(OTA_START_SETTLE_SECONDS)
        # Writes without response cannot detect a dead link; a read does. Its
        # value is not judged: upstream only reads status after data blocks.
        await asyncio.wait_for(
            client.read_gatt_char(characteristic), timeout=OTA_IO_TIMEOUT_SECONDS
        )
    except Exception as exc:
        raise OtaStartError(f"OTA start failed: {type(exc).__name__}: {exc}") from exc

    last_report = 0.0
    for index in range(block_count):
        start = index * BLOCK_SIZE
        await _write(client, characteristic, make_block(index, padded[start : start + BLOCK_SIZE]))
        await asyncio.sleep(OTA_BLOCK_PACING_SECONDS)
        sent = index + 1
        if sent % OTA_STATUS_EVERY_BLOCKS == 0:
            await _read_status(client, characteristic, sent)
        now = time.monotonic()
        if on_progress is not None and (now - last_report >= 1.0 or sent == block_count):
            last_report = now
            on_progress(sent, block_count)

    if block_count % OTA_STATUS_EVERY_BLOCKS:
        # Make sure the last blocks arrived before asking the device to commit.
        await _read_status(client, characteristic, block_count)
    await _write(client, characteristic, make_finish(block_count))

    # The device checks the image CRC and reboots, dropping the link itself.
    # Disconnecting at once could discard the end command still queued in a proxy.
    deadline = time.monotonic() + OTA_FINAL_LINGER_SECONDS
    while client.is_connected and time.monotonic() < deadline:
        await asyncio.sleep(0.25)
    return block_count
