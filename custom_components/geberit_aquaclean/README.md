# Geberit AquaClean — Home Assistant custom integration

Local-push integration for Geberit AquaClean shower toilets (and other
Geberit BLE devices using the 559eb000 series service). Talks the native
Geberit protocol: COBS+CRC framing, HDLC flow control, and an
X25519+HKDF+AES-128-CTR encrypted session — no cloud, no pairing PIN
needed (the PIN is checked app-side, not by the device).

## Install

```fish
cp -r custom_components/geberit_aquaclean <ha-config>/custom_components/
```

Restart Home Assistant, then **Settings → Devices & Services → Add
Integration → Geberit AquaClean** and enter the seat's BLE MAC address
(e.g. `E4:85:01:CC:15:A4`). Requires working Bluetooth in HA (local
adapter or ESPHome BLE proxy with `active` connections).

## What it does

On setup it connects, performs the encrypted handshake, sends `Unlock`,
and runs a datapoint inventory. Every readable, non-internal datapoint
becomes a sensor — named via the manufacturer's own text table
(e.g. `DP_SEAT_HEATER_STATE` → "Seat Heater State"):

- **Status datapoints** get `NotifyEnable` subscriptions — changes push
  instantly (seat heater state, user detection, fan, spray arm position…)
- Enum values decode to the manufacturer's option texts
- Units are set for %/‰/ms/s/min/h and timestamps
- Non-notifiable datapoints are polled every 60 s
- The integration reconnects automatically on BLE disconnect

## Layout

```
geberit_aquaclean/
├── manifest.json
├── config_flow.py     # address entry
├── __init__.py
├── coordinator.py     # BLE link, handshake, inventory, subscriptions
├── sensor.py          # one entity per datapoint instance
├── const.py
└── protocol/          # vendored protocol stack (cobs/hdlc/security/commands)
```

## Known datapoints worth watching (AC250)

| DP | Name | Notes |
|----|------|-------|
| 607 | User Detection Status | occupancy |
| 32539 | Seat Heater State | Idle/PowerUp/BoosterHeat/NormalHeat/FailSafe |
| 726 | Spray Arm Drive Position | position |
| 15 | RTC Time | device clock |
| 12 | Pairing Secret | the "PIN" (readable!) |
| 18 | Battery Level | % |
| 19 | Supply Voltage | mV |

The exact set depends on firmware — the inventory reports what your unit
actually exposes.
