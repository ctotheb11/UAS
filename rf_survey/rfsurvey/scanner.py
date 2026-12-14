"""ESP32 2.4 GHz scanner, read over the ESP32's USB serial port.

The ESP32 runs firmware/esp32_scanner (upload it with Arduino IDE) and reports:
  * Wi-Fi traffic per channel 1-13: every packet, not just network
    announcements, so it shows how busy each channel really is.
  * Bluetooth advertisements, heard continuously (far more than Windows hears).
  * With a CC2500 wired on: raw signal level across 2400-2483 MHz, 1 MHz at a
    time, which also sees non-Wi-Fi interference (video links, cameras, ...).
"""
from __future__ import annotations

import statistics
import threading
import time
from typing import Callable, Optional

from .identify import DeviceBook
from .remoteid import RemoteIdTracker

BAUD = 460800
BUSY_DBM = -75          # a 1 MHz slice counts as "in use" in a sweep when at or above this
START_MHZ, STEPS = 2400, 84
LANES = {37: 2402, 38: 2426, 39: 2480}
WIFI_CHANNELS = range(1, 14)
# Wi-Fi channels whose 20 MHz overlaps each drone lane.
LANE_WIFI_CHANNELS = {37: [1], 38: [2, 3, 4, 5], 39: [13]}
STRONG_BLE_DBM = -70

# USB-serial chips found on ESP32 boards: (vendor id, product id or None for any)
KNOWN_USB = [
    (0x10C4, 0xEA60, "Silicon Labs CP210x"),
    (0x1A86, 0x7523, "WCH CH340"),
    (0x1A86, 0x55D4, "WCH CH9102"),
    (0x0403, 0x6001, "FTDI"),
    (0x303A, None, "Espressif native USB"),
]


class ScannerNotFound(RuntimeError):
    """No scanner plugged in (skip, don't fail)."""


class ScannerError(RuntimeError):
    pass


def candidate_ports() -> list[tuple[str, str]]:
    """(port, description) for every connected USB serial device that looks like an ESP32."""
    try:
        from serial.tools import list_ports
    except ImportError as exc:
        raise ScannerError("The 'pyserial' package is not installed. Run: pip install -r requirements.txt") from exc
    found = []
    for p in list_ports.comports():
        for vid, pid, name in KNOWN_USB:
            if p.vid == vid and (pid is None or p.pid == pid):
                found.append((p.device, name))
                break
    return found


def _int(v: str) -> int:
    return int(v.strip())


class ScannerCollector:
    def __init__(self, port: Optional[str] = None, exclude_ports: Optional[Callable[[], set]] = None) -> None:
        self.requested_port = port
        # Ports never to open (opening a port resets the ESP32 on it, e.g. a flight-control bridge).
        self.exclude_ports = exclude_ports or (lambda: set())
        self.remote_id = RemoteIdTracker()
        self.book = DeviceBook()          # who/what is transmitting (firmware 2.3+)
        self._dwell: dict[int, int] = {}
        self.port = ""
        self.device = ""
        self.cc2500: Optional[bool] = None  # None until the firmware says
        self.lock = threading.Lock()
        # CC2500
        self.sum = [0.0] * STEPS
        self.cnt = [0] * STEPS
        self.max = [-999] * STEPS
        self.busy = [0] * STEPS
        self.sweeps = 0
        # Wi-Fi, per channel
        self.w = {ch: {"dwell_ms": 0, "visits": 0, "frames": 0, "mgmt": 0, "data": 0, "ctrl": 0, "airtime_us": 0,
                       "rssi_max": None, "transmitters_max": 0, "rid": 0} for ch in WIFI_CHANNELS}
        self.rid_wifi: dict[str, dict] = {}
        # Bluetooth
        self.ble_window_ms = 0
        self.ble_windows = 0
        self.ble_adv = 0
        self.ble_devs: dict[str, dict] = {}
        self.start: Optional[float] = None
        self.firmware_error: Optional[str] = None
        # What the radio is doing right now (monotonic times), for live displays:
        self.last_wifi: Optional[tuple[int, float]] = None   # (channel just finished, when)
        self.last_ble_t: Optional[float] = None              # end of the last Bluetooth window
        self.last_sweep_t: Optional[float] = None            # last CC2500 sweep

    # --- input -----------------------------------------------------------
    def feed_line(self, line: str) -> bool:
        """Handle one line from the firmware. Returns True if it was a scanner line."""
        line = line.strip()
        parts = line.split(",")
        kind = parts[0]
        try:
            if kind == "HELLO" and len(parts) >= 2:
                self.device = line
                if parts[1] == "CC2500":  # firmware 1.x
                    self.cc2500 = True
                for p in parts[2:]:
                    if p.startswith("cc2500="):
                        self.cc2500 = p[7:] != "none"
                return True
            if kind == "ERR":
                self.firmware_error = line[4:]
                return True
            if kind == "S":
                return self._feed_sweep(parts)
            if kind == "W" and len(parts) >= 12:
                ch = _int(parts[1])
                if ch not in self.w:
                    return False
                vals = [_int(v) for v in parts[2:12]]
                dwell, frames, mgmt, data, ctrl, air, rmax, _ravg, tx, rid = vals
                self.last_wifi = (ch, time.monotonic())
                self._dwell[ch] = dwell
                with self.lock:
                    c = self.w[ch]
                    c["dwell_ms"] += dwell
                    c["visits"] += 1
                    c["frames"] += frames
                    c["mgmt"] += mgmt
                    c["data"] += data
                    c["ctrl"] += ctrl
                    c["airtime_us"] += air
                    c["rid"] += rid
                    c["transmitters_max"] = max(c["transmitters_max"], tx)
                    if frames and rmax > -127 and (c["rssi_max"] is None or rmax > c["rssi_max"]):
                        c["rssi_max"] = rmax
                return True
            if kind == "RW" and len(parts) >= 4:
                mac, ch, rssi = parts[1], _int(parts[2]), _int(parts[3])
                with self.lock:
                    d = self.rid_wifi.setdefault(mac, {"mac": mac, "channel": ch, "rssi_max": rssi})
                    d["rssi_max"] = max(d["rssi_max"], rssi)
                return True
            if kind == "AP" and len(parts) >= 6:
                self.book.feed_ap(parts[1], _int(parts[2]), _int(parts[3]), parts[4].strip() == "1", parts[5].strip())
                return True
            if kind == "WT" and len(parts) >= 6:
                ch = _int(parts[2])
                self.book.feed_talker(parts[1], ch, _int(parts[3]), _int(parts[4]), self._dwell.get(ch, 200),
                                      _int(parts[5]))
                return True
            if kind == "DI" and len(parts) >= 7:
                company = None if parts[3] in ("-", "") else int(parts[3], 16)
                mtype = None if parts[4] in ("-", "") else int(parts[4], 16)
                svcs = [int(u, 16) for u in parts[5].split(";") if u]
                try:
                    name = bytes.fromhex(parts[6].strip()).decode("utf-8", "replace")
                except ValueError:
                    name = ""
                self.book.feed_ble(parts[1], _int(parts[2]), company, mtype, svcs,
                                   "".join(c for c in name if c.isprintable()))
                return True
            if kind == "RM" and len(parts) >= 5:
                self.remote_id.feed(parts[1], parts[2], _int(parts[3]), parts[4])
                return True
            if kind == "B" and len(parts) >= 4:
                window, adv = _int(parts[1]), _int(parts[2])
                self.last_ble_t = time.monotonic()
                with self.lock:
                    self.ble_window_ms += window
                    self.ble_windows += 1
                    self.ble_adv += adv
                return True
            if kind == "D" and len(parts) >= 5:
                mac, rssi, count, rid = parts[1], _int(parts[2]), _int(parts[3]), parts[4].strip() == "1"
                with self.lock:
                    d = self.ble_devs.get(mac)
                    if d is None:
                        d = self.ble_devs[mac] = {"address": mac, "rssi_max": rssi, "count": 0, "remote_id": False}
                    d["rssi_max"] = max(d["rssi_max"], rssi)
                    d["count"] += count
                    d["remote_id"] = d["remote_id"] or rid
                return True
        except (ValueError, IndexError):
            return False
        return False

    def _feed_sweep(self, parts: list[str]) -> bool:
        try:
            start_mhz, step_khz = int(parts[1]), int(parts[2])
            values = [int(v) for v in parts[3:]]
        except (ValueError, IndexError):
            return False
        with self.lock:
            for i, v in enumerate(values):
                idx = round(start_mhz + i * step_khz / 1000 - START_MHZ)
                if 0 <= idx < STEPS:
                    self.sum[idx] += v
                    self.cnt[idx] += 1
                    self.max[idx] = max(self.max[idx], v)
                    if v >= BUSY_DBM:
                        self.busy[idx] += 1
            self.sweeps += 1
            self.cc2500 = True
            self.last_sweep_t = time.monotonic()
        return True

    @property
    def records(self) -> int:
        return self.sweeps + sum(c["visits"] for c in self.w.values()) + self.ble_windows

    def _try_port(self, device: str, name: str, listen_s: float):
        """Open one port and wait for a firmware line. Returns (serial, None) or (None, reason)."""
        import serial  # pyserial

        try:
            ser = serial.Serial(device, BAUD, timeout=0.5)
        except (serial.SerialException, OSError) as exc:
            text = str(exc).lower()
            if "access is denied" in text or "permissionerror" in text or "busy" in text:
                return None, "busy"
            return None, f"could not open {device}: {exc}"
        t0 = time.monotonic()
        while time.monotonic() - t0 < listen_s:  # opening the port resets most ESP32 boards
            try:
                raw = ser.readline()
            except serial.SerialException as exc:
                ser.close()
                return None, f"lost {device}: {exc}"
            if raw and self.feed_line(raw.decode("ascii", "replace")):
                self.port = f"{device} ({name})"
                return ser, None
        ser.close()
        return None, "no firmware"

    def _open(self, stop: Optional[threading.Event] = None, attempts: int = 4):
        ports = [(self.requested_port, "requested port")] if self.requested_port else candidate_ports()
        skip = {p.upper() for p in self.exclude_ports()}
        ports = [(d, n) for d, n in ports if d.upper() not in skip]
        if not ports:
            raise ScannerNotFound("2.4 GHz scanner (ESP32) not plugged in.")
        reasons: dict[str, str] = {}
        for attempt in range(attempts):  # a port can be briefly busy or the board still booting
            for device, name in ports:
                ser, reason = self._try_port(device, name, 6)
                if ser:
                    return ser
                reasons[device] = reason
            if stop is not None and stop.wait(3):
                break
            if stop is None and attempt < attempts - 1:
                time.sleep(3)
        busy = [d for d, r in reasons.items() if r == "busy"]
        if busy:
            raise ScannerError(f"{', '.join(busy)} is being used by another program. Close Arduino IDE (or its "
                               "Serial Monitor) and any other serial tool, then start the survey again.")
        if all(r == "no firmware" for r in reasons.values()):
            raise ScannerNotFound("Found a USB serial device, but it isn't sending scanner data. Unplug the ESP32 "
                                  "and plug it back in; if that doesn't help, upload firmware/esp32_scanner (see README).")
        raise ScannerError("; ".join(f"{d}: {r}" for d, r in reasons.items()))

    def run(
        self,
        duration_s: Optional[float],
        stop: Optional[threading.Event] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> None:
        import serial  # pyserial

        say = progress or (lambda _msg: None)
        stop = stop or threading.Event()
        say("ESP32 scanner: connecting...")
        ser = self._open(stop)
        self.start = time.monotonic()
        deadline = None if duration_s is None else self.start + duration_s
        next_report = self.start + 10
        try:
            while not stop.is_set() and (deadline is None or time.monotonic() < deadline):
                try:
                    raw = ser.readline()
                except serial.SerialException as exc:
                    if self.records:
                        return  # unplugged mid-survey: keep what we have
                    raise ScannerError(f"Lost the scanner on {self.port}: {exc}") from exc
                if raw:
                    self.feed_line(raw.decode("ascii", "replace"))
                if self.firmware_error and not self.records:
                    raise ScannerError(f"The scanner reports a problem: {self.firmware_error}.")
                if time.monotonic() >= next_report:
                    next_report += 10
                    say(f"ESP32 scanner: {self.ble_windows} Bluetooth windows, {self.sweeps} CC2500 sweeps so far")
        finally:
            ser.close()

    # --- output ----------------------------------------------------------
    def _wifi_snapshot(self) -> Optional[dict]:
        chans = []
        for ch, c in self.w.items():
            secs = c["dwell_ms"] / 1000
            chans.append({
                "channel": ch,
                "listened_s": round(secs, 1),
                "busy_pct": round(min(100.0, 100 * c["airtime_us"] / 1000 / c["dwell_ms"]), 1) if c["dwell_ms"] else None,
                "frames_per_s": round(c["frames"] / secs, 1) if secs else None,
                "data_per_s": round(c["data"] / secs, 1) if secs else None,
                "rssi_max": c["rssi_max"],
                "transmitters": c["transmitters_max"],
                "remote_id_frames": c["rid"],
            })
        if not any(c["listened_s"] for c in chans):
            return None
        by_ch = {c["channel"]: c for c in chans}
        lanes = {}
        for lane, chs in LANE_WIFI_CHANNELS.items():
            vals = [(by_ch[ch]["busy_pct"], ch) for ch in chs if by_ch[ch]["busy_pct"] is not None]
            if vals:
                pct, ch = max(vals)
                lanes[str(lane)] = {"busy_pct": pct, "channel": ch}
        busiest = max((c for c in chans if c["busy_pct"] is not None), key=lambda c: c["busy_pct"])
        return {"channels": chans, "lanes": lanes, "busiest_channel": busiest["channel"],
                "busiest_pct": busiest["busy_pct"], "remote_id": sorted(self.rid_wifi.values(), key=lambda d: d["mac"])}

    def _ble_snapshot(self) -> Optional[dict]:
        if not self.ble_windows:
            return None
        secs = self.ble_window_ms / 1000
        devs = sorted(self.ble_devs.values(), key=lambda d: -d["count"])
        return {
            "listened_s": round(secs, 1),
            "adv_per_s": round(self.ble_adv / secs, 1) if secs else 0.0,
            "devices": len(devs),
            "strong": sum(1 for d in devs if d["rssi_max"] >= STRONG_BLE_DBM),
            "remote_id": sum(1 for d in devs if d["remote_id"]),
            "top": [dict(d, per_s=round(d["count"] / secs, 1) if secs else 0.0) for d in devs[:15]],
        }

    def snapshot(self) -> dict:
        with self.lock:
            avg = [round(self.sum[i] / self.cnt[i], 1) if self.cnt[i] else None for i in range(STEPS)]
            mx = [self.max[i] if self.cnt[i] else None for i in range(STEPS)]
            busy = [round(100 * self.busy[i] / self.cnt[i], 1) if self.cnt[i] else None for i in range(STEPS)]
            sweeps = self.sweeps
            wifi = self._wifi_snapshot()
            ble = self._ble_snapshot()
        seen = [a for a in avg if a is not None]
        lanes = {}
        for ch, f in LANES.items():
            i = f - START_MHZ
            lanes[str(ch)] = {"freq_mhz": f, "avg_dbm": avg[i], "max_dbm": mx[i], "busy_pct": busy[i]}
        busy_seen = [b for b in busy if b is not None]
        return {
            "port": self.port,
            "device": self.device,
            "cc2500": self.cc2500,
            "sweeps": sweeps,
            "elapsed_s": round(0.0 if self.start is None else time.monotonic() - self.start, 1),
            "start_mhz": START_MHZ,
            "step_mhz": 1,
            "busy_dbm": BUSY_DBM,
            "avg_dbm": avg,
            "max_dbm": mx,
            "busy_pct": busy,
            "floor_dbm": round(statistics.median(seen), 1) if seen else None,
            "band_busy_pct": round(sum(busy_seen) / len(busy_seen), 1) if busy_seen else None,
            "loudest_dbm": max((m for m in mx if m is not None), default=None),
            "lanes": lanes,
            "wifi": wifi,
            "ble": ble,
        }
