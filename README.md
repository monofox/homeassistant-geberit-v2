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

### HACS (recommended)

The canonical repository lives on GitLab; HACS can only install from
github.com, so use the GitHub mirror:

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=<github-user>&repository=homeassistant-geberit-v2&category=integration)

Or manually: **HACS → ⋮ → Custom repositories** → add
`https://github.com/<github-user>/homeassistant-geberit-v2` as
category **Integration** → install **Geberit AquaClean** → restart
Home Assistant.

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

## GitHub mirror (for HACS)

The repo is developed on GitLab and mirrored to github.com for HACS
distribution. One-time setup:

1. Create an empty public repo `homeassistant-geberit-v2` on github.com.
2. **GitLab project → Settings → Repository → Mirroring repositories** →
   add `https://github.com/<github-user>/homeassistant-geberit-v2.git`,
   method **Push**, authenticate with a GitHub PAT (scope `repo`).
   Mirroring replicates all branches and tags automatically on push.
3. `.github/workflows/` (hassfest + HACS validation) run on the mirror
   side.

For clean versioned updates in HACS, cut a GitHub release per tag on the
mirror (no assets needed — HACS installs `custom_components/geberit_aquaclean`
straight from the source archive).

## License

MIT — see [LICENSE](LICENSE).
