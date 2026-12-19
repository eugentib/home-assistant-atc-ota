"""Telink framing and image checks."""

from __future__ import annotations

import pytest

from custom_components.atc_ota.protocol import (
    FirmwareImageError,
    MAX_BLE_OTA_SIZE,
    crc16_modbus,
    make_block,
    make_finish,
    pad_firmware,
    parse_config_reply,
    validate_firmware,
)

from .conftest import make_image


def test_crc16_modbus_check_value() -> None:
    assert crc16_modbus(b"123456789") == 0x4B37


def test_block_layout() -> None:
    packet = make_block(0x0102, bytes(range(16)))
    assert packet[:2] == b"\x02\x01"
    assert packet[2:18] == bytes(range(16))
    assert int.from_bytes(packet[18:], "little") == crc16_modbus(packet[:18])


def test_finish_matches_upstream_for_atc_v59() -> None:
    # ATC_v59.bin is 86,340 bytes -> 5,397 blocks; value seen from the pvvx flasher.
    assert make_finish(5397) == bytes.fromhex("02ff1415ebea")


def test_last_block_padded_with_ff() -> None:
    assert pad_firmware(b"\x00" * 17)[17:] == b"\xff" * 15


def test_valid_image_accepted() -> None:
    validate_firmware(make_image())


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d[:1000],  # too small
        lambda d: d[:8] + b"XXXX" + d[12:],  # no KNLT
        lambda d: d[:2000],  # truncated: size field beyond the data
        lambda d: d[:3000] + bytes([d[3000] ^ 1]) + d[3001:],  # corrupted body
    ],
)
def test_invalid_images_refused(mutate) -> None:
    with pytest.raises(FirmwareImageError):
        validate_firmware(mutate(make_image()))


def test_oversized_image_refused() -> None:
    with pytest.raises(FirmwareImageError):
        validate_firmware(b"\x00" * (MAX_BLE_OTA_SIZE + 1))


def test_config_reply() -> None:
    reply = bytes([0x55, 0x59]) + bytes(9) + bytes([0x05])
    assert parse_config_reply(reply) == (0x59, 5)
    assert parse_config_reply(b"\x55\x59") == (None, None)
    assert parse_config_reply(bytes([0x33]) + bytes(11)) == (None, None)
