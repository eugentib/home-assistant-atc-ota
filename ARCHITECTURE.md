# ATC OTA architecture (v0.5)

```text
BTHome integration ──(config entries, devices, battery sensor)──┐
                                                                ▼
HA Bluetooth (adapters, ESPHome proxies) ◀── gatt.py ◀── manager.py ──▶ entities
                                              ota.py ◀──┘    │
                                   firmware.py / protocol.py ◀┘
```

| Module | Responsibility |
| --- | --- |
| `bthome_inventory.py` | Read-only list of BTHome thermometers (A4:C1:38 prefix) and their battery sensor |
| `manager.py` | Device state, persistence, catalog refresh, refresh and install orchestration |
| `gatt.py` | Connect through HA route selection; read Device Information, pvvx config (0x55) and battery |
| `ota.py` | Telink transfer on a connected client: start, blocks, status checks, end command |
| `protocol.py` | Pure framing, CRC16/CRC32, image validation, config reply parsing |
| `firmware.py` | Board → image selection from `firmware.json`, download, cache |
| `readiness.py` | Advisory readiness summary for the UI |
| `entity.py` and platforms | Entities attached to the BTHome device via `device_entry` |

## Rules

- **One GATT session at a time** (`_gatt_lock`); refresh and OTA never overlap.
- **Everything that authorises an OTA is read in the OTA connection**: hardware
  id or exact model, installed version, battery. Values from BTHome or from an
  earlier refresh are only for display.
- **Refusals happen before the first write.** Failures before the first block
  may reconnect once (`OtaStartError`); after that the transfer is never
  restarted automatically.
- **Success requires a fresh read** of the new version after the reboot, with
  the services cache bypassed.
- **No device of our own.** Entities set `device_entry` to the BTHome device and
  return no `device_info`; leftovers from older versions are removed at setup.
- **Entity updates run on the event loop**: dispatcher targets are `@callback`.

## Tests

`tests/` runs against a real Home Assistant through
`pytest-homeassistant-custom-component`, with the BTHome entry, device and
battery sensor created in the registries and the Bluetooth calls patched.
