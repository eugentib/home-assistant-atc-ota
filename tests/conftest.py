"""Shared fixtures."""

from __future__ import annotations

import struct

import pytest

from custom_components.atc_ota.protocol import telink_crc32


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every Home Assistant test."""
    return


def make_image(size: int = 4100) -> bytes:
    """A synthetic but valid Telink image: KNLT marker, size field, CRC-32."""
    assert size & 0x0F == 4
    data = bytearray((index * 7) & 0xFF for index in range(size))
    data[8:12] = b"KNLT"
    struct.pack_into("<I", data, 0x18, size)
    struct.pack_into("<I", data, size - 4, telink_crc32(bytes(data[: size - 4])))
    return bytes(data)


CATALOG = {
    "version": 0x59,
    "custom": [
        "bin/ATC_v59.bin", "", "", "bin/ATC_v59.bin", "bin/ATC_v59.bin",
        "bin/ATC_v59.bin", "bin/CGDK2_v59.bin", "", "", "",
        "bin/ATC_v59.bin", "", "", "", "bin/ATC_v59.bin",
    ],
}
