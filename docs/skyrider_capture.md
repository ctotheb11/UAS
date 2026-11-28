# Decoding the Sky Rider (Eagle 3 Pro / DRW328) control packets

The cockpit's `skyrider_wifi` backend needs the drone's real UDP control format.
This is how to capture and decode it, then fill in `cockpit/backends/skyrider_wifi.py`.

## 1. Find the drone's address
Connect the PC to the drone's Wi-Fi, then:

```bash
ip route            # the "default via <IP>" on the drone interface is the drone
nmap -sT -sU --top-ports 200 <drone-ip>   # note open UDP ports (control) and 554/8080 (video)
```

Put the drone IP and the control port into `config/models.yaml` under the
`skyrider` model's `backend_opts`.

## 2. Record the app controlling the drone
Keep **props off** or the drone held down.

- **Android (easiest):** install **PCAPdroid**, capture only the Sky Rider app,
  fly it, export a `.pcap`.
- **Emulator on the PC:** run the app in Waydroid / Android Studio emulator and
  capture with Wireshark on the drone interface (`udp` filter).

While recording, move **one stick at a time**, slowly, end to end:
throttle, then yaw, then pitch, then roll — then press takeoff, land, stop.

## 3. Decode
Open the capture, filter to the drone IP. You're looking for a short UDP packet
repeating ~20–50x/second. Watch which byte changes as each stick moves:

- 4 bytes usually track the sticks (0–255, ~128 center).
- 1+ bytes are flags (takeoff / land / emergency / calibrate bits).
- Often a fixed header byte and a trailing checksum (XOR or sum of the body).

Note the byte **offsets**, the **center/min/max** values per stick, which bits do
what, and how the checksum is computed.

## 4. Fill in the backend
Edit `cockpit/backends/skyrider_wifi.py` → `build_packet()` to match: byte order,
header/footer, flag bits, and the checksum. Set the stick-byte mapping so
`_us_to_byte()` output lands in the right slots. Then run the cockpit, select the
Sky Rider model (Tab), and verify in a low, safe test.

> Tip: start disarmed, confirm the drone's motors respond to throttle only when
> you expect, and keep the `disarm` (Backspace) key under your finger.
