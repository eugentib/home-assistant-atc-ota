"""Device identity read over GATT."""

from __future__ import annotations

from custom_components.atc_ota import gatt
from custom_components.atc_ota.const import (
    CFG_CHAR_UUID,
    UUID_BATTERY_LEVEL,
    UUID_HARDWARE_REV,
    UUID_MODEL_NUMBER,
    UUID_SOFTWARE_REV,
)


class FakeServices:
    def __init__(self, uuids) -> None:
        self._uuids = set(uuids)

    def get_characteristic(self, uuid):
        return uuid if uuid in self._uuids else None


class FakeClient:
    def __init__(self, values: dict[str, bytes], *, config_reply: bytes | None) -> None:
        uuids = set(values)
        if config_reply is not None:
            uuids.add(CFG_CHAR_UUID)
        self.services = FakeServices(uuids)
        self._values = values
        self._reply = config_reply
        self._callback = None
        self.notifying = False

    async def read_gatt_char(self, uuid):
        return self._values[uuid]

    async def start_notify(self, _uuid, callback):
        self._callback = callback
        self.notifying = True

    async def stop_notify(self, _uuid):
        self.notifying = False

    async def write_gatt_char(self, _uuid, data, response=False):
        if data == b"\x55" and self._callback is not None:
            self._callback(None, bytearray(self._reply))


VALUES = {
    UUID_MODEL_NUMBER: b"LYWSD03MMC\x00",
    UUID_HARDWARE_REV: b"B1.7",
    UUID_SOFTWARE_REV: b"V5.8",
    UUID_BATTERY_LEVEL: b"\x4d",
}


async def test_config_reply_wins() -> None:
    reply = bytes([0x55, 0x59]) + bytes(9) + bytes([0x05])
    client = FakeClient(VALUES, config_reply=reply)
    identity = await gatt.async_read_identity(client)
    assert identity.model == "LYWSD03MMC"
    assert identity.hw_id == 5
    assert identity.version == "5.9"
    assert identity.battery == 77
    assert client.notifying is False


async def test_device_information_fallback() -> None:
    identity = await gatt.async_read_identity(FakeClient(VALUES, config_reply=None))
    assert identity.hw_id is None
    assert identity.version == "5.8"
    assert identity.hardware_revision == "B1.7"


def test_version_helpers() -> None:
    assert gatt.normalize_version("V5.9") == "5.9"
    assert gatt.normalize_version("github.com/pvvx") is None
    assert gatt.version_tuple("5.9") == gatt.version_tuple("5.9.0")
    assert gatt.version_tuple("5.10") > gatt.version_tuple("5.9")
