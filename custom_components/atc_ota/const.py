"""Constants for ATC OTA."""

from __future__ import annotations

DOMAIN = "atc_ota"
NAME = "ATC OTA"

# Telink OTA characteristic used by pvvx firmware.
OTA_CHAR_UUID = "00010203-0405-0607-0809-0a0b0c0d2b12"
# pvvx configuration characteristic (service 0x1F10). Command 0x55 returns the
# installed version and the hardware id that indexes firmware.json "custom".
CFG_CHAR_UUID = "00001f1f-0000-1000-8000-00805f9b34fb"

UUID_MODEL_NUMBER = "00002a24-0000-1000-8000-00805f9b34fb"
UUID_SERIAL_NUMBER = "00002a25-0000-1000-8000-00805f9b34fb"
UUID_FIRMWARE_REV = "00002a26-0000-1000-8000-00805f9b34fb"
UUID_HARDWARE_REV = "00002a27-0000-1000-8000-00805f9b34fb"
UUID_SOFTWARE_REV = "00002a28-0000-1000-8000-00805f9b34fb"
UUID_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
UUID_BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"

CONF_LOW_BATTERY_THRESHOLD = "low_battery_threshold"
DEFAULT_LOW_BATTERY_THRESHOLD = 30

STORAGE_KEY = f"{DOMAIN}.inventory"
STORAGE_VERSION = 1

CATALOG_REFRESH_SECONDS = 6 * 60 * 60
INVENTORY_REFRESH_SECONDS = 30

# GATT timing. pvvx asks for new connection parameters about 1 s after a
# connection is made and drops the link if the central refuses them, so
# nothing is written before that settles.
GATT_CONNECT_TIMEOUT_SECONDS = 20.0
GATT_CONNECT_ATTEMPTS = 3
GATT_SETTLE_SECONDS = 1.5
GATT_READ_TIMEOUT_SECONDS = 8.0
GATT_LOCK_TIMEOUT_SECONDS = 15.0
GATT_DISCONNECT_TIMEOUT_SECONDS = 8.0
CFG_REPLY_TIMEOUT_SECONDS = 3.0

# Telink OTA transfer.
OTA_START_COMMAND_GAP_SECONDS = 0.15
OTA_START_SETTLE_SECONDS = 0.30
OTA_BLOCK_PACING_SECONDS = 0.012
OTA_STATUS_EVERY_BLOCKS = 8
OTA_IO_TIMEOUT_SECONDS = 10.0
OTA_WRITE_RETRY_ATTEMPTS = 5
OTA_WRITE_RETRY_BASE_SECONDS = 0.10
OTA_SESSION_ATTEMPTS = 2
OTA_FINAL_LINGER_SECONDS = 5.0
OTA_REBOOT_WAIT_SECONDS = 6.0
OTA_VERIFY_ATTEMPTS = 3
OTA_VERIFY_RETRY_SECONDS = 4.0
# The whole install (connect, ~5,400 blocks, verification) must end.
OTA_TOTAL_TIMEOUT_SECONDS = 15 * 60

PVVX_CATALOG_URL = "https://raw.githubusercontent.com/pvvx/ATC_MiThermometer/master/firmware.json"
PVVX_RAW_BASE_URL = "https://raw.githubusercontent.com/pvvx/ATC_MiThermometer/master/"
PVVX_REPO_URL = "https://github.com/pvvx/ATC_MiThermometer"

# pvvx hardware ids (indices into firmware.json "custom") of LYWSD03MMC boards.
LYWSD03MMC_HW_IDS = frozenset({0, 3, 4, 5, 10, 14})
# Device Information "Hardware Revision" -> pvvx hardware id (id2hwver in
# pvvx app.c). Used only when the configuration reply is unavailable.
LYWSD03MMC_HW_REVISIONS = {
    "B1.4": 0,
    "B1.9": 3,
    "B1.6": 4,
    "B1.7": 5,
    "B2.0": 5,
    "B1.5": 10,
    "B1.1": 14,
}
