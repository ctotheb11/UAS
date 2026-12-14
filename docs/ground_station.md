# UAS Ground Station

One window that combines everything in this repo:

| Tab | What it does | Built from |
|---|---|---|
| **FLY** | Fly any aircraft in the fleet: HUD, the aircraft's own video beside it, controller, GPS/telemetry | `cockpit/` |
| **VIDEO** | Every video feed, single or grid, record (`R`) and snapshot (`P`) | `receiver/` |
| **RF** | Live interference picture: Wi-Fi busy time per channel, Bluetooth load, 2.4 GHz spectrum (ESP32 + CC2500), wide sweep 24 MHz-1.77 GHz (RTL-SDR); one click to the full graded survey | `rf_survey/` |
| **DETECT** | Everything flying nearby on one offline map: drones broadcasting Remote ID (ID, position, height, speed, pilot location), manned aircraft from ADS-B, and your own aircraft | `rf_survey/` + `station/` |

## Start it

Double-click **UAS Ground Station** on the desktop (or `UAS Ground Station.bat`
in the repo). The first run on a new PC sets itself up (needs internet once).
From a terminal: `python -m station` (`--tab rf` to open on a tab).

Switch tabs by clicking them or with **Ctrl+1..4**.

## Flying

The flying keys work on **every tab**, and **Backspace always disarms**. The app
won't quit while armed unless you ask twice within 3 s.

| Keys | Action |
|---|---|
| `W`/`S`, `A`/`D` | throttle, yaw |
| arrows | pitch, roll |
| `Space` / `Backspace` | arm toggle / disarm |
| `X` | throttle cut |
| `1` `2` `3` | flight mode channel low/mid/high |
| `F1` / `F2` | ELRS band 2.4 / 900 |
| `Tab` | next aircraft (disarms first) |

On the VIDEO tab, `Tab`, `1`-`9`, `G`, `R`, `P`, `F`, `H` control the video
instead; everything else still flies.

### Controllers

Plug in a **gamepad** (Xbox-style) or an **RC transmitter** in USB joystick mode
(EdgeTX/OpenTX: plug in USB, choose "USB Joystick (HID)"). It's picked up live;
the Fly tab shows every axis so you can check the mapping, which lives in
`cockpit/config/sticks.yaml`. With an RC transmitter, the arm switch on CH5
arms/disarms (still refused with throttle up). If the controller is unplugged
in flight, the keyboard takes over and a latched throttle holds its value.

### Aircraft profiles (`cockpit/config/models.yaml`)

| Profile | Link | Notes |
|---|---|---|
| `sim` | none | practice; shows the test pattern as its video |
| `skyrider` | Wi-Fi UDP | packet format still to be captured (`docs/skyrider_capture.md`) |
| `micro24`, `longrange900` | USB -> ESP32 CRSF bridge -> ELRS | set `port: COMn` |
| `tello` | Tello SDK over its Wi-Fi | arm = take off, disarm = land; throttle springs to "hold height"; video on the `tello` feed |
| `ardupilot` | MAVLink (telemetry radio on `COMn`, or UDP) | RC override + arm command; mode/battery/GPS on the HUD and map |
| `px4` | MAVLink over UDP | MANUAL_CONTROL; set `COM_RC_IN_MODE` on the vehicle to accept it |

**Commercial drones:** ArduPilot/PX4-based aircraft fly through MAVLink, and
the Tello through its SDK. DJI (other than the Tello) and Autel consumer drones
only accept control from their own apps, so they can't be flown from here; you can
still watch their video (goggles HDMI out -> capture dongle -> a `uvc` feed)
and see them on the DETECT map through their Remote ID broadcast.

Each aircraft's video feed in `receiver/config/feeds.yaml` uses the same key as
its profile, so the Fly tab shows the right picture automatically.

## Video on Windows

Windows **Smart App Control** blocks PyAV's FFmpeg DLLs, so on Windows video is
decoded with OpenCV instead (`UAS_VIDEO_DECODER=av|opencv` to force one).
Same feeds and keys. The differences: recordings are re-encoded to Motion-JPEG
`.avi` instead of a stream copy, and per-feed FFmpeg `options` don't apply (one
low-latency set is used for all; see `receiver/video_env.py`). USB video
receivers and HDMI capture dongles are cameras: `device: 0` is the first one.

Test with no hardware: `python tools/mjpeg_test_server.py`, then pick the
`mjpeg_test` feed.

## RF tab

- **ESP32 scanner** (`rf_survey/firmware/esp32_scanner`): found automatically.
  It never opens a COM port that an aircraft profile uses, because opening
  a port resets the ESP32 on it. Numbers are for the last ~20 s, so you can walk
  around or switch transmitters on and off and watch the change.
- **RTL-SDR**: *Start RTL-SDR sweep* runs `rtl_power` across 24-1766 MHz and
  lists the strongest signals with their band (900 MHz control links, 1.2 GHz
  video, GPS, cellular...). It needs the RTL-SDR Blog Windows release unzipped
  into `rf_survey/tools/` (see `rf_survey/README.md`).
- **Full survey + report** opens the graded survey (live dashboard in your
  browser, saved HTML report). The tab hands its hardware over and picks it
  back up when the survey window closes.

## DETECT tab

- **Remote ID** needs the ESP32 scanner with firmware **2.2 or later**. That
  firmware passes on the actual Remote ID messages, which are decoded here
  (ASTM F3411 / Open Drone ID, Wi-Fi beacon and Bluetooth). Older firmware only
  says that a Remote ID transmitter is present.
- **ADS-B** reads any program that outputs SBS-1 "BaseStation" data on TCP
  30003 (dump1090 / readsb with networking on), using the RTL-SDR at
  1090 MHz. Only one program can use the RTL-SDR at a time, so it's either the
  wide sweep or ADS-B.
- **Home** (the map centre) is set in `station/config/local.yaml`
  (`home: {lat: .., lon: ..}`, kept out of git), or with *Home = my aircraft*
  while the selected aircraft has a GPS fix.

The map works offline (no tiles), which suits rooftops with no internet.
