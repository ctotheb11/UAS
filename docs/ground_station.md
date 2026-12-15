# UAS Ground Station

One window that combines everything in this repo:

| Module | What it does | Built from |
|---|---|---|
| **RF SPECTRUM** | What's on the air: Wi-Fi busy time per channel, Bluetooth load, 2.4 GHz spectrum (ESP32 + CC2500), wide sweep 24 MHz-1.77 GHz (RTL-SDR), and what each receiver covers; one click to the full graded survey. **Click a channel, Bluetooth device or signal** to identify it | `rf_survey/` |
| **RF IDENTIFY** | What each signal is and **whether you can view it**: Wi-Fi networks (and which are drones), who's using each channel's airtime, Bluetooth devices by type, 433/915 MHz sensors (rtl_433), RTL-SDR signals. Viewable signals get a **VIEW** button | `rf_survey/` + `station/` |
| **DETECT** | Everything flying nearby on one offline map: drones broadcasting Remote ID (ID, position, height, speed, pilot location), manned aircraft from ADS-B, and your own aircraft | `rf_survey/` + `station/` |
| **FLY** | Fly the aircraft you click in its list: gauges, the aircraft's own video beside it, attitude, compass, telemetry | `cockpit/` |
| **VIDEO** | Every video feed: click one in the list (or All feeds), record (`R`), snapshot (`P`) | `receiver/` |

### The workflow: see it, identify it, view it

1. **RF SPECTRUM** shows what's transmitting. Click a Wi-Fi channel, a Bluetooth
   device, or a signal in the RTL-SDR sweep (its list or the plot).
2. **RF IDENTIFY** opens on it: what it probably is, and **can I view it?**
   - **VIEW VIDEO**: analog FPV video (unencrypted). Tune an analog receiver
     to the frequency shown, plug its USB video out into the PC, click VIEW:
     the VIDEO module opens on the *Analog receiver* feed. Your own Wi-Fi
     drones (marked as yours) open their camera feed.
   - **OPEN MAP**: drones broadcasting Remote ID, and ADS-B aircraft: their
     positions are public, shown on DETECT.
   - **DECODE**: 433/915 MHz sensors and remotes: the rtl_433 decoder names
     them with their readings.
   - **No**: encrypted links (Wi-Fi data, cellular, DJI/ELRS control links),
     and someone else's drone Wi-Fi: it carries the video to its pilot, and
     joining it without permission isn't allowed. These are identified only.
3. When a viewable signal appears (a video transmitter, a Remote ID drone) you
   get an **alert**; click it to go straight there.

## Start it

Double-click **UAS Ground Station** on the desktop (or `UAS Ground Station.bat`
in the repo). The first run on a new PC sets itself up (needs internet once).
From a terminal: `python -m station` (`--tab rf` to open on a tab).

Switch modules by clicking them along the top: **RF SPECTRUM → RF IDENTIFY → DETECT → FLY → VIDEO**.

### On every tab

- **Status strip** (bottom): a dot for each part, green = working, amber =
  needs attention, grey = off: ESP32 scanner, RTL-SDR (sweep / 433-915
  decoder), ADS-B, video, aircraft link. Click one to jump to its tab.
- **Alerts** pop up at the top with a sound:
  - a drone broadcasting Remote ID, or a drone's own Wi-Fi network;
  - a Bluetooth tracker (AirTag, Tile, SmartTag...) that has stayed close
    (stronger than -70 dBm) for 10 minutes. That's a hint, not proof: on a
    busy street plenty of trackers just sit nearby;
  - a Wi-Fi channel going over 60 % busy.

  Click the banner to dismiss it. Click "alerts" in the strip to see the
  session's list. Each thing alerts once. Devices you've marked as yours
  never alert.
- **Ctrl+M** mutes the alert sound. **Ctrl+=** / **Ctrl+-** (or click "text" in
  the strip) make everything 125 % / 150 % bigger for outdoor use. The app only
  enlarges as far as the window allows, so make it fullscreen for the full size.
- **Remembered between runs** (in `station/config/ui_state.yaml`, not in git):
  the tab, video feed and layout, map range, window size, text size, sound,
  and the devices marked as yours.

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

Pick the aircraft by clicking it in FLY's aircraft list (disarm first). On VIDEO,
`Tab`, `1`-`9`, `G`, `R`, `P`, `F`, `H` also control the video; everything else still flies.

The FLY tab shows big stick gauges and the channels the aircraft uses, the
aircraft's own video, an **attitude indicator** and a **compass**. Attitude comes
from the aircraft (MAVLink ATTITUDE, Tello state) when it sends it; otherwise
the indicator shows what the sticks command, and says so.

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

## RF SPECTRUM

- Each Wi-Fi channel's bar has a small chart under it: its busy % over the
  last 10 minutes, so you can see whether moving an antenna helped.
- **ESP32 scanner** (`rf_survey/firmware/esp32_scanner`): found automatically.
  It never opens a COM port that an aircraft profile uses, because opening
  a port resets the ESP32 on it. Numbers are for the last ~20 s, so you can walk
  around or switch transmitters on and off and watch the change.
- **RTL-SDR**: *Start RTL-SDR sweep* sweeps 24-1766 MHz and
  lists the strongest signals with their band (900 MHz control links, 1.2 GHz
  video, GPS, cellular...). The sweep (`rfsurvey/pysweep.py`) uses the RTL-SDR
  library in `rf_survey/tools/rtl_433/`; the dongle needs the WinUSB driver (Zadig).
- **Full survey + report** opens the graded survey (live dashboard in your
  browser, saved HTML report). The tab hands its hardware over and picks it
  back up when the survey window closes.

## RF IDENTIFY

Everything here comes from what devices broadcast openly (network names,
manufacturer codes, service types) or from where a signal sits in the band
plan. Nothing is decrypted, and the contents of encrypted links (Wi-Fi data,
DJI/Autel control and video, ELRS with a bind phrase) can't be read.

- **Click any row** for its details (maker, address, channels, security) and
  its signal over the last 10 minutes; a rising signal means it's getting
  closer. **Mark as mine** greys your own devices out, lists them last and
  stops their alerts.
- **Wi-Fi networks** are listed one row per name: a building's Wi-Fi often has
  many access points with the same name ("x5" = five). They and **Who is using
  the Wi-Fi airtime** need ESP32 firmware **2.3 or later**. Drone networks (DJI, Tello, Parrot, Autel,
  Skydio, toy drones, OpenIPC, ELRS setup Wi-Fi) are shown in cyan, phone
  hotspots in purple. The airtime list is the real interference picture: the
  few devices keeping a channel busy, by maker or by the network they run.
- **Vendor names**: press *Download vendor names* once to fetch the IEEE's
  public list of MAC address prefixes (~4 MB, saved to `rf_survey/data/`).
  Phones and many gadgets use randomized "private" addresses, which have no
  maker.
- **Bluetooth devices**: counted by type (Apple, Google, Samsung, Microsoft
  devices, Find My beacons, AirPods, trackers, headphones, wearables, drone
  Remote ID), then listed strongest (closest) first.
- **433 / 915 MHz devices**: *Decode 433/915 sensors* runs
  [rtl_433](https://github.com/merbanan/rtl_433) on the RTL-SDR, hopping
  between 433.92 and 915 MHz every 30 s. It names 200+ kinds of device that
  broadcast in the open (weather stations, tire-pressure sensors, door and
  motion sensors, doorbells, remotes, utility meters) with their readings.
  It lives in `rf_survey/tools/rtl_433/` (the Windows x64 zip from its
  releases page, not in git); the ground station uses the self-contained
  `rtl_433_64bit_static.exe`, because the standard `rtl_433.exe` needs the
  Microsoft C++ runtime. Or set `RTL_433` to another copy's path. If the
  RTL-SDR is missing or needs its WinUSB driver (Zadig), the panel says so. The RTL-SDR does one job at a time:
  this stops the wide sweep, and starting the sweep stops this. If Windows
  Smart App Control blocks it, the panel says so.
- When the decoder is off and the RF tab's sweep is running, the same panel
  lists the sweep's strongest signals with a best guess at what each one is
  (FM radio, TV, cellular tower, ELRS/Crossfire hopping, 1.2 GHz FPV video,
  ADS-B...). The RF tab's peak list uses the same labels.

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
