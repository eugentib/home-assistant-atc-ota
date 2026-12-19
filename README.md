# ATC OTA for Home Assistant

Firmware updates over Bluetooth for Xiaomi **LYWSD03MMC** thermometers running
the [pvvx ATC_MiThermometer](https://github.com/pvvx/ATC_MiThermometer) custom
firmware. It uses Home Assistant's shared Bluetooth stack, so local adapters and
ESPHome Bluetooth proxies both work.

The thermometers themselves are managed by Home Assistant's native **BTHome**
integration. ATC OTA adds firmware controls to those same devices; it does not
create devices or decode advertisements of its own.

## Requirements

- Home Assistant 2026.9 or newer.
- Each thermometer added to the **BTHome** integration (pvvx firmware in BTHome mode).
- A connectable Bluetooth route to it: a local adapter or an ESPHome Bluetooth
  proxy with active connections enabled.

## Installation

HACS: add this repository as a custom repository of type **Integration**,
install **ATC OTA** and restart Home Assistant. Manually: copy
`custom_components/atc_ota/` to `/config/custom_components/atc_ota/` and restart.

Then add it under **Settings → Devices & services → Add integration → ATC OTA**.

## What appears on each thermometer

On the BTHome device page:

| Entity | Purpose |
| --- | --- |
| `button.*_install_firmware_update` | Install the latest stable pvvx release (reinstalling the same version is allowed) |
| `button.*_refresh_firmware_info` | Read model, firmware version and battery over Bluetooth |
| `sensor.*_firmware_update` | `Update available`, `Up-to-date` or `Unknown` |
| `sensor.*_ota_status` | `idle`, `running`, `success`, `failed` or `interrupted` |
| `sensor.*_ota_progress` | Transfer progress in % |
| `sensor.*_ota_readiness` | Diagnostic: battery, signal and proxy right now |
| `update.*_firmware` | Standard update entity (hidden by default, usable from automations) |

The battery itself is the BTHome battery sensor.

## How an update runs

1. The image for the board is taken from the pvvx `firmware.json` and checked
   like the pvvx flasher does (size, header, CRC-32), then cached in
   `.storage/atc_ota_firmware`.
2. One Bluetooth connection is opened. After it settles, the thermometer is
   asked for its hardware id, firmware version and battery level.
3. The update is refused, before anything is written, when:
   - the board is not a confirmed LYWSD03MMC;
   - the installed firmware is newer than the stable release;
   - the battery cannot be read or is below the minimum (30% by default,
     changeable in the integration options).
4. The image is sent in 16-byte blocks. The thermometer's status is read every
   8 blocks and before the end command; any error stops the transfer and the
   thermometer keeps its current firmware.
5. After the reboot the version is read again. Only a matching fresh read
   counts as success.

## Troubleshooting

- **`OTA readiness: no_route`**: no connectable adapter or proxy hears the
  thermometer. Move it closer to a proxy or check that the proxy has active
  connections enabled.
- **`failed` with "could not be verified"**: the transfer finished but the new
  version was not read back. Press **Refresh firmware info** after a minute.
- **Diagnostics**: Settings → Devices & services → ATC OTA → ⋮ → Download diagnostics.

See [CHANGELOG.md](CHANGELOG.md) for the release history and
[ARCHITECTURE.md](ARCHITECTURE.md) for how the code is organised.
