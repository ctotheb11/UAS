# UAS Ground Station

One window that combines everything in this repo:

| Module | What it does | Built from |
|---|---|---|
| **RF SPECTRUM** | The overview: a light and an on/off switch for each sensor, one chart of everything on the air (24 MHz-2.5 GHz, coloured by the sensor that heard it), and a count of each kind of signal. Click anything to open it | `rf_survey/` + `station/` |
| **RF SCANNER** | A page per sensor with its chart and a list: names, exact frequencies, addresses, strength, encrypted or not. Click a signal to **hear, read or look at it live**, and to record it | `rf_survey/` + `station/` |
| **DETECT** | Everything flying nearby on one offline map: drones broadcasting Remote ID (ID, position, height, speed, pilot location), manned aircraft from ADS-B, and your own aircraft | `rf_survey/` + `station/` |
| **FLY** | Fly the aircraft you click in its list: gauges, the aircraft's own video beside it, attitude, compass, telemetry | `cockpit/` |
| **VIDEO** | Every video feed: click one in the list (or All feeds), record (`R`), snapshot (`P`) | `receiver/` |

### The workflow

1. **Open the app.** Every sensor that's plugged in starts listening by itself.
   Green light = listening, red = not listening, grey = not plugged in. The
   switches stop and restart a sensor.
2. **RF SPECTRUM** fills in with what's around you (the first sweep takes ~35 s).
3. Click a signal, or a tile such as *FM radio*, to open **RF SCANNER**.
4. Click a signal there to open it **live**: its spectrum, the sound or decoded
   data, what it is, and whether it's encrypted and why. **Start recording**
   saves everything until you press **Stop recording**; go through it later on *Recordings*.

FLY and VIDEO, on the right of the header, are for when an aircraft is built.

## Start it

Double-click **UAS Ground Station** on the desktop (or `UAS Ground Station.bat`
in the repo). The first run on a new PC sets itself up (needs internet once).
From a terminal: `python -m station` (`--tab rf` to open on a tab).

Switch modules by clicking them along the top: **RF SPECTRUM, RF SCANNER, DETECT** on the
left, **FLY, VIDEO** on the right.

### On every tab

- **Status strip** (bottom): the sensors' lights and what each is doing. FLY and
  VIDEO add the video and aircraft link. Click one to jump to its module.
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

The flying keys work only on **FLY**, but **Backspace disarms on every module**. The app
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
`Tab`, `1`-`9`, `G`, `R`, `P`, `F`, `H` control the video.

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

- The chart's left part is the RTL-SDR (24-1766 MHz), the right part 2.4 GHz from
  the ESP32 kit. Height is dB above the noise. **Labels** shows or hides what each
  band is used for.
- **ESP32 kit** (`rf_survey/firmware/esp32_scanner`): found automatically. It never
  opens a COM port that an aircraft profile uses, because opening a port resets the
  ESP32 on it. The CC2500 is an add-on that runs with it.
- **RTL-SDR**: one program (`rfsurvey/radio.py`) owns the dongle. It sweeps over and
  over, and in between takes short turns reading FM station names, 433/915 MHz sensors
  (rtl_433) and aircraft (ADS-B). It needs the RTL-SDR library in
  `rf_survey/tools/rtl_433/` and the WinUSB driver (Zadig).
- **Full survey + report** opens the graded survey in your browser and hands it the
  sensors; listening resumes when its window closes.

## RF SCANNER

- **RTL-SDR**: filter by kind, zoom the chart with the mouse wheel, click a column
  title to sort. Steady tones at multiples of 49.5 MHz are listed as a probable
  monitor / HDMI cable: move the antenna away from the screen.
- **Wi-Fi**: networks on their channels, and the devices using the most airtime
  (firmware 2.3 or later). *Download maker names* fetches the IEEE's list once.
- **Bluetooth**: devices by strength, type, maker and address. Phones change address
  about every 15 minutes.
- Click a Wi-Fi or Bluetooth row for details and its signal over the last 10 minutes.
  **Mark as mine** shows your own devices in blue at the top of the list and stops their alerts.

### Distance

The Wi-Fi and Bluetooth lists guess how far away each device is from its strength. It's a range, because walls, bodies and
each device's own power matter as much as distance. To narrow it for one device, hold it 3 ft (1 m) from the ESP32,
click its row and press **It's 3 ft away now** (marked * in the list). Phones never show the address from
their settings: they broadcast a made-up one that changes about every 15 minutes. A measurement is therefore also used, a
little less precisely, for other devices of the same type. To find your phone, hold it against the ESP32: it jumps to the top. Radio signals on the RTL-SDR page have no distance: their transmitters range from
milliwatts to a million watts. Drones with Remote ID and aircraft send their position, so DETECT shows the real one.

### Scanning

Choose a category (*All, FM radio, Aircraft, Two-way / weather...*) and press **Scan**. Nothing scans until you do,
and choosing another category ends a scan. The dongle runs through it from the bottom up, over
and over. It stops **5 seconds** on anything it can play or decode: voice, music, a sensor, an aircraft.
Hiss, steady tones, interference and digital data are passed over, and left alone for a few minutes.

- **Stay on this** keeps listening there; **Continue scanning** carries on.
- **Skip** moves on at once. **Open live view** ends the scan and opens that frequency with its spectrum and recording.
- **Stop scanning** (or Escape, or leaving the page) goes back to sweeping everything.

Television and cell phones have nothing to play, so they aren't scanned. Two-way radio is only heard if somebody is
talking in the instant the scanner passes.

### What can be heard or read

| Signal | What you get |
|---|---|
| FM radio | sound (stereo, or mono with the switch; weak stations fade to mono), station name and song text (RDS) |
| NOAA weather, aircraft voice, marine, ham, two-way radio | sound, when someone is talking and it isn't digital |
| 433 / 915 MHz sensors and remotes | names and readings (rtl_433) |
| Aircraft (ADS-B) | flight, height, speed, position; also on DETECT |
| Television | spectrum only: a channel is 6 MHz wide and the RTL-SDR captures 2.4 MHz. It isn't encrypted; an ATSC TV tuner can show it |
| Cell phones, Wi-Fi and Bluetooth data | encrypted: identified, never decoded |
| Pagers, cellular | listening is barred by US law: no sound and no recording |

**Any frequency.** Click anywhere on the RTL-SDR charts, with or without a signal there, to open that
frequency live (24 to 1766 MHz).

**Choosing the band.** A click on the live chart listens with the usual width (Wide FM 200 kHz,
Narrow FM 12.5 kHz, AM 9 kHz). To set your own, press on one side of a signal, drag across it and
release: anything from 2 to 230 kHz. It can't include cell phone or pager frequencies.

**Scroll bar.** The strip under the numbers, on the RTL-SDR page and in the live view, stands for the whole
24-1766 MHz. Drag its handle or click a place to go there; the wheel over it moves in small steps.

**Moving and zooming.** Hold the right button and drag to slide the live chart along the frequencies; the dongle
retunes as you go. The mouse wheel zooms around the pointer, from 2.2 MHz down to 10 kHz. If the signal
you're listening to leaves the chart, its sound pauses until you come back (*Reset view*) or click another.
Recordings, recording in progress and the 433/915 MHz and aircraft pages zoom, but stay on their frequencies.

### Recordings

**RENAME** and **DELETE** are on each row; deleted recordings go to the Recycle Bin.

Saved in `RF Recordings` in your user folder (outside OneDrive), about 290 MB a minute. Recording
stops by itself only if the disk gets down to 5 GB free.
A recording holds everything in the 2.4 MHz shown, so you can tune to any signal inside
it afterwards. The sound of the signal you were on is also saved as a `.wav`. They play
without the dongle.

## DETECT

- **Remote ID** needs the ESP32 kit with firmware **2.2 or later** (ASTM F3411 / Open
  Drone ID over Wi-Fi beacons and Bluetooth).
- **ADS-B** aircraft come from the RTL-SDR, which checks 1090 MHz for a few seconds every
  couple of minutes; open *Aircraft* on RF SCANNER to stay on it. If dump1090 / readsb runs
  elsewhere, its SBS output (TCP 30003) is merged in.
- **Home** (the map centre) is set in `station/config/local.yaml`
  (`home: {lat: .., lon: ..}`, kept out of git), or with *Home = my aircraft*
  while the selected aircraft has a GPS fix.

The map works offline (no tiles), which suits rooftops with no internet.
