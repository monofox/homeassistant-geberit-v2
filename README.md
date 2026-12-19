# Geberit AquaClean — Home Assistant custom integration

Local-push integration for Geberit AquaClean shower toilets (and other
Geberit BLE devices using the `559eb000` series service). Talks the native
Geberit protocol: COBS+CRC framing, HDLC flow control, and an
X25519+HKDF+AES-128-CTR encrypted session — no cloud, no pairing PIN
needed (the PIN is checked app-side, not by the device).

Unofficial, reverse-engineered — not affiliated with Geberit AG.

## Features

- **Automatic discovery** — the seat advertises service UUID `FD48` /
  `559eb000-…` and shows up under discovered devices
- **A sensor per datapoint** — on setup the integration performs an encrypted
  handshake, sends `Unlock`, and runs a datapoint inventory. Every readable,
  non-internal datapoint becomes a sensor named via the manufacturer's own
  text table (e.g. `DP_SEAT_HEATER_STATE` → "Seat Heater State")
- **Push updates** — status datapoints get `NotifyEnable` subscriptions, so
  changes arrive instantly (seat heater state, user detection, fan, spray
  arm position…)
- Enum values decode to the manufacturer's option texts; units are set for
  %/‰/ms/s/min/h and timestamps
- Non-notifiable datapoints are polled every 60 s
- Automatic reconnect on BLE disconnect

## Requirements

- Home Assistant 2024.11.0 or newer
- Working Bluetooth in HA — local adapter or ESPHome BLE proxy with
  `active` connections

## Installation

### HACS (custom repository)

HACS only supports repositories hosted on github.com. If you use a GitHub
mirror of this repository:

1. **HACS → ⋮ → Custom repositories** → add the repository URL as
   category **Integration**
2. Install **Geberit AquaClean**, restart Home Assistant

### Manual

Copy the component into your HA config, or grab `geberit_aquaclean.zip`
from a tagged pipeline's artifacts:

```sh
cp -r custom_components/geberit_aquaclean <ha-config>/custom_components/
```

Restart Home Assistant, then **Settings → Devices & Services → Add
Integration → Geberit AquaClean** — or just confirm the discovered device.
For manual setup, enter the seat's BLE MAC address (e.g.
`E4:85:01:CC:15:A4`).

## What gets created

One device per seat; one sensor per readable datapoint. Known datapoints
worth watching (AC250):

| DP    | Name                  | Notes                                          |
|-------|-----------------------|------------------------------------------------|
| 607   | User Detection Status | occupancy                                       |
| 32539 | Seat Heater State     | Idle/PowerUp/BoosterHeat/NormalHeat/FailSafe   |
| 726   | Spray Arm Drive Position | position                                    |
| 15    | RTC Time              | device clock                                    |
| 12    | Pairing Secret        | the "PIN" (readable!)                           |
| 18    | Battery Level         | %                                               |
| 19    | Supply Voltage        | mV                                              |

The exact set depends on firmware — the inventory reports what your unit
actually exposes.

## Repository layout

```
custom_components/geberit_aquaclean/
├── manifest.json
├── config_flow.py     # user + bluetooth discovery steps
├── __init__.py
├── coordinator.py     # BLE link, handshake, inventory, subscriptions
├── sensor.py          # one entity per datapoint instance
├── const.py
└── protocol/          # vendored protocol stack (cobs/hdlc/security/commands)
```

The same repository also contains the standalone development tooling this
integration was reverse-engineered with:

- `geberitv2/` — asyncio BLE library + `geberit-cli` entry point
  (`pyproject.toml`). The integration vendors its own copy of the protocol
  stack (`geberitv2/protocol/` → `custom_components/geberit_aquaclean/protocol/`)
  so the component stays self-contained; keep the two in sync when changing
  protocol code.
- `tests/replay_capture.py` — offline verification of the protocol stack:
  replays a real HCI capture and runs a full encrypted loopback handshake.
  Run with `pyenv/bin/python tests/replay_capture.py`. The replay needs
  `../debug/2025_08_16/capture1.json` (not committed); without it only the
  loopback part runs.

## CI

`.gitlab-ci.yml` runs hassfest against the component on every push
(`ghcr.io/home-assistant/hassfest`), runs the replay/loopback test, and
builds `geberit_aquaclean.zip` on tags.

## License

MIT — see [LICENSE](LICENSE).
