"""Persistent firmware cache."""

from __future__ import annotations

from custom_components.atc_ota.firmware_cache import (
    firmware_cache_filename,
    read_cached_firmware,
    write_cached_firmware,
)
from custom_components.atc_ota.protocol import validate_firmware

from .conftest import make_image


def test_round_trip(tmp_path) -> None:
    path = tmp_path / firmware_cache_filename("5.9", "bin/ATC_v59.bin")
    image = make_image()
    write_cached_firmware(path, image)
    assert read_cached_firmware(path, max_size=0x20000, validator=validate_firmware) == image


def test_corrupt_cache_is_deleted(tmp_path) -> None:
    path = tmp_path / "5.9__bin__ATC_v59.bin"
    image = bytearray(make_image())
    image[2000] ^= 0xFF
    path.write_bytes(bytes(image))
    assert read_cached_firmware(path, max_size=0x20000, validator=validate_firmware) is None
    assert not path.exists()
