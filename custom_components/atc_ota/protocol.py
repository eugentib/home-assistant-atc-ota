"""Pure Telink OTA framing and image checks (no Home Assistant imports).

Mirrors the pvvx web flasher (TelinkMiFlasher.html) and utils/ble_ota.py.
"""

from __future__ import annotations

import struct

BLOCK_SIZE = 16
TELINK_MAGIC = b"KNLT"
TELINK_MAGIC_OFFSET = 8
TELINK_SIZE_OFFSET = 0x18
MIN_FIRMWARE_SIZE = 1024
# Plain BLE OTA writes the inactive 128 KiB bank; bigger images need the
# flasher's Ext.OTA preparation and are refused here.
MAX_BLE_OTA_SIZE = 0x20000

START_PHASE_1 = b"\x00\xff"
START_PHASE_2 = b"\x01\xff"

OTA_STATUS_TEXT = (
    "success",
    "lost one or more packets",
    "CRC error in data",
    "error writing data to flash",
    "lost last one or more packets",
    "timeout",
    "firmware CRC check failed",
)


class FirmwareImageError(ValueError):
    """The bytes are not a flashable Telink BLE OTA image."""


def describe_ota_status(code: int) -> str:
    """Return the pvvx text for a Telink OTA status byte."""
    if 0 <= code < len(OTA_STATUS_TEXT):
        return OTA_STATUS_TEXT[code]
    return f"unknown status {code}"


def crc16_modbus(data: bytes) -> int:
    """Return CRC16/MODBUS for data."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def _build_crc32_table() -> tuple[int, ...]:
    table = []
    for index in range(256):
        value = index
        for _ in range(8):
            value = (value >> 1) ^ 0xEDB88320 if value & 1 else value >> 1
        table.append(value)
    return tuple(table)


_CRC32_TABLE = _build_crc32_table()


def telink_crc32(data: bytes) -> int:
    """CRC-32 as Telink stores it: reflected, init 0xFFFFFFFF, no final XOR."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc = (crc >> 8) ^ _CRC32_TABLE[(crc ^ byte) & 0xFF]
    return crc


def validate_firmware(data: bytes) -> None:
    """Refuse anything the device would reject or that could not fit its OTA bank."""
    size = len(data)
    if size < MIN_FIRMWARE_SIZE:
        raise FirmwareImageError(f"Firmware image is too small ({size} bytes)")
    if size > MAX_BLE_OTA_SIZE:
        raise FirmwareImageError(
            f"Firmware image is {size} bytes; BLE OTA supports at most {MAX_BLE_OTA_SIZE}"
        )
    if data[TELINK_MAGIC_OFFSET : TELINK_MAGIC_OFFSET + 4] != TELINK_MAGIC:
        raise FirmwareImageError("Not a Telink firmware image: KNLT marker missing")
    (declared,) = struct.unpack_from("<I", data, TELINK_SIZE_OFFSET)
    if declared > size or declared & 0x0F != 4:
        raise FirmwareImageError(f"Invalid size field 0x{declared:x} in the image header")
    (stored_crc,) = struct.unpack_from("<I", data, declared - 4)
    if telink_crc32(data[: declared - 4]) != stored_crc:
        raise FirmwareImageError("Firmware image CRC-32 does not match")


def pad_firmware(data: bytes) -> bytes:
    """Pad firmware with 0xFF to a 16-byte boundary."""
    remainder = len(data) % BLOCK_SIZE
    return data if not remainder else data + b"\xff" * (BLOCK_SIZE - remainder)


def make_block(block_number: int, payload: bytes) -> bytes:
    """Create one Telink OTA packet: index LE16, 16 data bytes, CRC16 LE16."""
    if not 0 <= block_number <= 0xFFFF:
        raise ValueError("Block number out of range")
    if len(payload) != BLOCK_SIZE:
        raise ValueError(f"Payload must be exactly {BLOCK_SIZE} bytes")
    body = block_number.to_bytes(2, "little") + payload
    return body + crc16_modbus(body).to_bytes(2, "little")


def make_finish(block_count: int) -> bytes:
    """Create the Telink end command: 02ff, last index, inverted last index."""
    if not 1 <= block_count <= 0x10000:
        raise ValueError("Invalid block count")
    last = block_count - 1
    return b"\x02\xff" + last.to_bytes(2, "little") + ((~last) & 0xFFFF).to_bytes(2, "little")


def parse_config_reply(reply: bytes) -> tuple[int | None, int | None]:
    """Parse the reply to pvvx config command 0x55 -> (BCD version, hardware id).

    Same rules as CustomBlkParse() in the web flasher.
    """
    if len(reply) < 10 or reply[0] != 0x55:
        return None, None
    version = reply[1]
    if len(reply) < 12:
        return version, None
    hver = reply[11] & 0x87 if version < 0x36 else reply[11]
    if version >= 0x48:
        return version, hver
    hw = hver & 0x0F
    return version, (16 + (reply[10] & 0x7F) if hw == 0x0F else hw)


def bcd_version(value: int) -> str:
    """Convert a pvvx BCD version byte, e.g. 0x59 -> "5.9"."""
    if not isinstance(value, int) or not 0 <= value <= 0xFF:
        raise ValueError("Invalid pvvx version")
    return f"{(value >> 4) & 0x0F}.{value & 0x0F}"
