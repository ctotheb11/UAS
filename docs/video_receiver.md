# Video receiver: live view from every aircraft in one window

The receiver is the downlink half of the ground station. Like the cockpit, it is
**decoupled from the radio and the aircraft**: a *source* turns one kind of
video link into frames, and the same window, overlay, recording and snapshot
keys work for all of them. Add an aircraft by adding a feed to
`receiver/config/feeds.yaml`, never by changing the viewer.

```
Aircraft video link ──► ground hardware ──► laptop ──► source ──► Receiver window
                                                                  (HUD, grid, REC, PNG)
 analog 5.8 GHz VTX ──► USB "UVC OTG" 5.8 GHz receiver ─► /dev/videoN ─► uvc
 DJI / Walksnail / HDZero ─► their goggles' HDMI out ─► HDMI→USB dongle ─► uvc
 OpenIPC camera ──► wfb-ng (USB Wi-Fi in monitor mode) ─► UDP 5600 RTP ─► rtp
 Wi-Fi toy drone (Sky Rider) ──► laptop joins drone Wi-Fi ─► RTSP/UDP ─► rtsp / udp
 ESP32-CAM / IP camera ──► Wi-Fi/LAN ─► HTTP MJPEG / RTSP ─► http / rtsp
```

## Run it

```bash
python -m receiver                  # starts on `active:` in feeds.yaml
python -m receiver --feed analog58  # pick a feed
python -m receiver --grid           # every feed at once (multi-aircraft ops)
python -m receiver --list
uas-receiver                        # after install.sh
```

| Key | Action |
|---|---|
| `Tab` / `Shift+Tab`, `1`–`9` | next / previous feed, jump to feed |
| `G` | grid of all feeds |
| `R` | record on/off: stream copy to `recordings/<feed>_<time>.mkv` (no re-encode, starts at the next keyframe) |
| `P` | snapshot: `snapshots/<feed>_<time>.png` at the stream's native resolution |
| `F` / `H` | fullscreen / hide overlay |
| `Esc` | quit |

The overlay shows link state (**LIVE**, **FROZEN n s** when frames stop
arriving, **NO SIGNAL** while it retries with back-off), codec, resolution, fps,
bitrate and a count of corrupt packets that were skipped. A dead link never
crashes the window; it keeps reconnecting.

Single view runs only the active feed's decoder. Grid view runs all of them, so
feeds that share a device or port (e.g. two analog feeds on `/dev/video0`) will
show an error in all but one tile: give each its own device or port.

## Prove it works with no hardware

```bash
python tools/send_test_stream.py &        # synthetic H.264 -> udp 127.0.0.1:5000
python -m receiver --feed loopback
# RTP/H.265 like an OpenIPC link:
python tools/send_test_stream.py --rtp --port 5600 --codec hevc &
python -m receiver --feed longrange900
```

`--host <laptop-ip>` sends across your LAN instead, which also tests the network.

---

## Per platform

### 1. Analog 5.8 GHz (simplest, lowest latency, any analog VTX)

Buy a **USB "UVC OTG" 5.8 GHz receiver** (the small phone-type receivers with a
USB-C/micro-USB plug; diversity versions have two antennas). On Linux it shows up
as a webcam:

```bash
ls /dev/video*
v4l2-ctl --list-formats-ext -d /dev/video0     # apt install v4l-utils
```

Set `device`, `size` and `input_format` in the `analog58` feed from that list
(MJPEG is usually the lowest latency; NTSC is 720x480, PAL 720x576). Pick the
band/channel with the receiver's button or its auto-scan.

Alternative: any analog receiver or goggles with **AV out** → a composite-to-USB
capture stick → same `uvc` feed.

> These receivers add some delay over goggles (USB capture + MJPEG). Fine for a
> spotter or ground screen and for recording; for flying fast, use goggles and
> put this on a second screen.

### 2. Closed digital systems: DJI, Walksnail, HDZero

The air units' radio protocols are proprietary; no laptop can receive them
directly. Receive with the system's own goggles, then capture the goggles'
**HDMI output** with a cheap **HDMI→USB capture dongle** (MS2109/MS2130-based).
That dongle is a UVC device, so it's the same `uvc` source — copy `analog58`,
set `size: 1920x1080` (or what `v4l2-ctl` reports) and `input_format: mjpeg`.

HDZero and Walksnail goggles have HDMI out. Many DJI goggles don't: check your
model; without HDMI out, use DJI's own phone/app re-streaming instead.

### 3. Open digital: OpenIPC + wfb-ng (the build-it-yourself digital link)

For your own builds this is the digital path that fits the project: an OpenIPC
camera on the aircraft, and on the ground a USB Wi-Fi adapter that supports
monitor mode and packet injection (RTL8812AU / RTL8812EU are the common ones)
running the **wfb-ng** ground station on this laptop. wfb-ng forwards the video
as RTP to UDP **5600**, which is exactly the `longrange900` feed:

```yaml
source: rtp
opts: {port: 5600, codec: h265, payload: 96}   # codec: h264 if the camera is set to it
```

The receiver writes the SDP for you. If you run wfb-ng on a separate ground box
(e.g. a Pi with the antenna), point its output at the laptop's IP instead.

> Licensing: like the ELRS 900 MHz link, higher-power 5.8 GHz video and
> wfb-ng operation fall under your amateur licence where they exceed unlicensed
> limits, which also means station ID (your callsign) on the video, e.g. in
> the OSD. Check the band plan and power limits for your setup.

### 4. Wi-Fi toy drones (the Sky Rider)

The drone is a Wi-Fi access point; the laptop joins it and pulls video the way
the phone app does. Same detective work as the control packets
([`skyrider_capture.md`](skyrider_capture.md)), in the other direction:

1. Join the drone's Wi-Fi. `ip route` gives the drone IP (`172.16.10.1` on many).
2. `nmap -sT -p 554,7070,8080,8554,8888 <drone-ip>` and
   `nmap -sU --top-ports 200 <drone-ip>`. An open **554/8554** is RTSP: try
   `ffplay rtsp://<ip>:554/` (also `/live`, `/webcam`, `/11`) and put the
   working URL into the `skyrider` feed.
3. Otherwise capture the app streaming video (PCAPdroid on the phone, or
   Wireshark on a PC running the app) and look for the **big flow coming from
   the drone**:
   - payload containing `00 00 00 01 67` (H.264) or `00 00 00 01 40 01`
     (H.265) → raw elementary stream over UDP → `source: udp`, `port:` its
     destination port, `codec: h264` / `h265`;
   - payload with `FF D8 FF` → **MJPEG** → `source: udp, codec: mjpeg`, or
     `http` if it's an HTTP response;
   - starts with `RTSP/1.0` or RTP headers (`80 60 ...`) → `rtsp` / `rtp`.
4. Many drones only send video while the app keeps **poking** them: a small
   packet the phone sends to the drone every second or so (often right before the
   video flow starts). Copy its bytes as hex into the feed's `keepalive`:
   ```yaml
   keepalive: {host: 172.16.10.1, port: 8080, proto: udp, hex: "ef 00 04 00", interval: 1.0}
   ```
5. If the H.264 is wrapped in a vendor header per packet (you'll see a few
   fixed bytes before each `00 00 00 01`), FFmpeg can't open it directly: add a
   small source that strips the header and feeds the bytes to a decoder (see
   "Adding a link type" below).

Keep the cockpit and receiver on the same Wi-Fi connection: control and video
both come from the drone's access point.

### 5. ESP32-CAM, IP cameras, phones

- ESP32-CAM (CameraWebServer sketch): `source: http`,
  `url: http://<ip>:81/stream`.
- IP cameras and OpenIPC's own RTSP server: `source: rtsp`, `transport: tcp`
  if UDP is lossy.
- Anything else FFmpeg can open: `source: url` with your own `url`, `format`
  and `options`.

---

## Latency notes

- The decoder keeps only the newest frame and never queues; low-delay FFmpeg
  flags are on by default (`fflags=nobuffer`, `flags=low_delay`). Override
  per feed under `opts.options`.
- `rtsp` defaults to UDP transport (lower latency); switch to `tcp` on a lossy link.
- Turn off B-frames and use short GOPs (keyframe every 0.5–1 s) on encoders you
  control (OpenIPC): faster join and recovery after interference.
- Corrupt packets from a weak link are skipped and counted (`bad pkts`), not fatal.

## Adding a link type

A source is a `VideoSource` subclass with one method, `run()`: open the link,
call `self.publish(rgb_bytes, width, height, nbytes)` per frame, return or raise
when the link drops (the base class reconnects with back-off). Register it in
`receiver/sources/__init__.py`, then use it in `feeds.yaml`. For anything
FFmpeg can already open, prefer a new `kind` preset in
`receiver/sources/ffmpeg_src.py`, which gives you recording for free.
