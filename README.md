# UAS

> **Start here: the UAS Ground Station** (`python -m station`, or double-click
> `UAS Ground Station.bat` on Windows) puts everything below in one window,
> in five modules: **RF SPECTRUM** (what's on the air, plus the full RF survey) → **RF IDENTIFY**
> (what each signal is, and a VIEW button when it's something you can watch) → **DETECT**
> (Remote ID drones, ADS-B aircraft and your own aircraft on one offline map) → **FLY** (any
> aircraft in the fleet, keyboard/gamepad/RC transmitter, with its video) → **VIDEO** (every feed).
> See [`docs/ground_station.md`](docs/ground_station.md).

A build-it-yourself uncrewed aircraft ecosystem: one laptop **keyboard cockpit**
that flies a whole fleet — from a Wi-Fi toy drone to custom ELRS 2.4 GHz and
900 MHz builds, micro to macro — plus the firmware and (later) printed parts.

The design principle: **the controller is decoupled from the radio and the
aircraft.** The cockpit turns your keyboard into channel values; a *backend*
delivers them over whatever link a given aircraft uses. Add an aircraft by
adding a profile — never by rebuilding the controller.

```
Keyboard ─► Cockpit (channels + HUD + model profiles)
                │
                ├─ dummy          → no hardware, for tuning the feel
                ├─ skyrider_wifi  → UDP to the Sky Rider Eagle 3 Pro you own
                ├─ esp32_bridge   → USB → ESP32 → ELRS 2.4/900 module → aircraft
                ├─ mavlink        → ArduPilot / PX4 (telemetry radio or UDP)
                └─ tello          → DJI/Ryze Tello SDK over its Wi-Fi

Aircraft video ─► Receiver (live view + grid + record/snapshot, one window)
                │
                ├─ uvc   → analog 5.8 GHz USB receiver, or HDMI capture of goggles
                ├─ rtp   → OpenIPC + wfb-ng digital (UDP 5600)
                ├─ rtsp / udp → Wi-Fi drones (Sky Rider), IP cameras
                └─ http / test → ESP32-CAM, built-in test pattern
```

## Contents

| Path | What |
|---|---|
| `station/` | **The ground station**: one tabbed window for flying, video, RF and detection |
| `cockpit/` | The Python keyboard cockpit (HUD, input engine, backends, profiles; gamepad/RC transmitter in `sticks.py`) |
| `cockpit/backends/` | Pluggable output transports (`dummy`, `skyrider_wifi`, `esp32_bridge`) |
| `cockpit/config/` | `models.yaml` (aircraft profiles) and `keymap.yaml` (key bindings) |
| `receiver/` | The video receiver: live view from any aircraft's video link |
| `receiver/sources/` | Pluggable video sources (`test`, `uvc`, `rtsp`, `udp`, `rtp`, `http`, `url`, `file`) |
| `receiver/config/feeds.yaml` | One feed per aircraft video link |
| `tools/send_test_stream.py` | Synthetic H.264/H.265 sender to test the receiver without hardware |
| `firmware/esp32_crsf_bridge/` | ESP32 sketch: USB channel frames → CRSF → ELRS module(s), band-switched |
| `rf_survey/` | RF interference survey (Wi-Fi, Bluetooth, ESP32 scanner, RTL-SDR) with graded HTML reports; the ESP32 scanner firmware also decodes drone Remote ID |
| `tests/` | Ground station tests (`python -m pytest -q tests`); the survey has its own in `rf_survey/tests` |
| `docs/` | How-tos (e.g. decoding the Sky Rider packets) |

## Quick start (no hardware)

```bash
pip install -r requirements.txt
python -m cockpit            # run from the repo root; a HUD window opens
```

The `sim` profile is active by default — fly the dummy backend to learn the
keys and watch the HUD. Channel values print once a second in the terminal.

### Keys (all remappable in `cockpit/config/keymap.yaml`)

| Keys | Action |
|---|---|
| `W` / `S` | throttle up / down (latched) |
| `A` / `D` | yaw left / right |
| arrows | pitch / roll (spring back to center) |
| `Space` | arm toggle · `Backspace` disarm · `X` throttle cut |
| `1` `2` `3` | flight mode (channel low/mid/high) |
| `F1` / `F2` | band 2.4 / 900 (ELRS bridge only) |
| `Tab` | next aircraft profile |
| `Esc` | quit |

Safety: throttle is forced to idle while disarmed, and arming is blocked unless
throttle is at idle (per-profile).

## Flying the aircraft you already own (Sky Rider)

The Sky Rider is a Wi-Fi drone, so it uses the `skyrider_wifi` backend — no ELRS
hardware needed. You first decode its control packet once: see
[`docs/skyrider_capture.md`](docs/skyrider_capture.md), then fill in
`cockpit/backends/skyrider_wifi.py` and set the IP/port in `models.yaml`.

## The ELRS fleet (2.4 GHz now, 900 MHz later, no part-swapping)

1. Flash `firmware/esp32_crsf_bridge` to an ESP32.
2. Wire a 2.4 GHz ELRS TX module to UART1 (and, later, a 900 MHz module to
   UART2 — both stay installed; the cockpit's `F1`/`F2` picks which transmits).
3. Give each module a solid 5 V supply (not the ESP32's 3V3 regulator).
4. Bind each aircraft's ELRS receiver (same binding phrase per band to start),
   point its profile at the bridge's serial port, and fly.

Both the TX and the aircraft RX use **omni** antennas — they cover the whole sky
so the control link never depends on where the aircraft is. For pushing
kilometers later (directional antennas, diversity, a GPS antenna tracker), see
[`docs/long_range.md`](docs/long_range.md) — a ground-station add-on that leaves
the cockpit and wiring unchanged.

## Live video (the receiver)

```bash
python -m receiver            # test pattern by default; Tab cycles feeds, G = grid
python tools/send_test_stream.py & python -m receiver --feed loopback   # end-to-end test
```

One window for every aircraft's video: analog 5.8 GHz via a USB receiver,
DJI/Walksnail/HDZero via their goggles' HDMI out, OpenIPC/wfb-ng digital, Wi-Fi
drones like the Sky Rider, ESP32-CAM and RTSP cameras. `R` records (stream copy,
no re-encode), `P` saves a snapshot. Feeds live in `receiver/config/feeds.yaml`;
per-platform hardware and setup (including decoding the Sky Rider's video
stream) is in [`docs/video_receiver.md`](docs/video_receiver.md).

## Profiles (the fleet)

Edit `cockpit/config/models.yaml`. Shipped examples: `sim`, `skyrider`,
`micro24` (2.4 ELRS), `longrange900` (900 ELRS). Each sets its backend, channel
map (AETR), rates/expo and arming rule. `Tab` cycles them in flight.

## Status

Early scaffold. Working: cockpit, HUD, input engine, dummy backend, ESP32 CRSF
bridge firmware, profile/band switching, video receiver (tested end to end with
synthetic UDP H.264 and RTP H.264/H.265 streams, recording and snapshots).
Needs hardware to finish: the Sky Rider control packet format and video URL,
UVC receiver settings, and bench bring-up of the ELRS bridge + telemetry readback.

> Legal: operate only aircraft and links you're authorized to. ELRS 900 MHz /
> higher-power 2.4 GHz use is under your amateur licence (US Part 97.215: model
> telecommand ≤ 1 W, callsign on the transmitter). Follow FAA rules for the
> aircraft (registration/Remote ID at ≥ 250 g, TRUST, line of sight).
