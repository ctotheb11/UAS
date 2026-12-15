"""RF tab: live 2.4 GHz picture from the ESP32 scanner (Wi-Fi busy time per
channel, Bluetooth, CC2500 spectrum when fitted, Remote ID) and a wide sweep
from the RTL-SDR (24 MHz - 1.77 GHz: control links, video, telemetry radios,
cellular, broadcast...). The full survey with its graded report is one click
away and uses the same hardware (the tab lets go of it while the survey runs).

Live numbers are for the last ~20 s, not since start, so you can walk around,
point antennas or switch transmitters on and off and see the change.
"""

from __future__ import annotations
import os
import subprocess
import sys
import threading
import time

import pygame

from rfsurvey.identify import DeviceBook, download_oui, have_vendor_list, identify_peak
from rfsurvey.remoteid import RemoteIdTracker
from rfsurvey.scanner import ScannerCollector, ScannerError, ScannerNotFound, LANE_WIFI_CHANNELS
from rfsurvey import sdr as sdrmod

from .ism import IsmDecoder
from .ui import (FG, DIM, GRID, GREEN, RED, AMBER, BLUE, CYAN, PURPLE, text, panel, Button, bar_color, font,
                 sparkline)

WINDOW_S = 20.0
WIFI_BUSY = (30, 60)     # % airtime: amber / red (same thresholds as the survey report)
RF_SURVEY_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rf_survey")


class RfService:
    def __init__(self, scanner_port=None, exclude_ports=None):
        self.port = scanner_port
        self.exclude = exclude_ports or (lambda: set())
        self.tracker = RemoteIdTracker()
        self.book = DeviceBook()
        self.ism = IsmDecoder()
        self.vendor_status = "" if have_vendor_list() else "vendor names: not downloaded yet"
        self.cur = self._new()
        self.prev = None
        self.scanner_status = "ESP32 scanner: looking for it..."
        self.scanner_live = False
        self._stop = threading.Event()
        self._halt = threading.Event()      # set to make the scanner let go of its port
        self.sdr = None
        self.sdr_status = "RTL-SDR: off (press Start sweep)"
        self._sdr_stop = threading.Event()
        self.survey_proc = None
        threading.Thread(target=self._scanner_loop, name="rf-scanner", daemon=True).start()

    # -- ESP32 scanner -----------------------------------------------------
    def _new(self, like=None):
        c = ScannerCollector(self.port, self.exclude)
        c.remote_id = self.tracker
        c.book = self.book
        if like is not None:
            c.port, c.device, c.cc2500 = like.port, like.device, like.cc2500
            c.last_wifi, c.last_ble_t, c.last_sweep_t = like.last_wifi, like.last_ble_t, like.last_sweep_t
        c.start = time.monotonic()
        return c

    def esp32_now(self):
        """What the ESP32 is listening to right now: ('wifi', channel), ('ble', None) or (None, None).
        Firmware order per round: Wi-Fi ch 1..13 (200 ms each), Bluetooth (2 s), repeat. Each W line
        arrives when a channel finishes, so the radio is then on the next one."""
        c = self.cur
        if not self.scanner_live:
            return None, None
        now = time.monotonic()
        w = c.last_wifi
        b = c.last_ble_t
        if b is not None and (w is None or b >= w[1]):
            return ("wifi", 1) if now - b < 1.0 else (None, None)
        if w is None or now - w[1] > 3.0:
            return None, None
        ch, _t = w
        return ("ble", None) if ch >= 13 else ("wifi", ch + 1)

    def _scanner_loop(self):
        import serial
        while not self._stop.is_set():
            if self._halt.is_set():
                self.scanner_status = "ESP32 scanner: paused (the full survey is using it)"
                self.scanner_live = False
                self._stop.wait(1.0)
                if self.survey_proc is not None and self.survey_proc.poll() is not None:
                    self.survey_proc = None
                    self._halt.clear()
                continue
            c = self._new()
            self.cur, self.prev = c, None
            try:
                ser = c._open(self._halt, attempts=1)
            except ScannerNotFound as e:
                self.scanner_status = f"ESP32 scanner: {e}"
                self._halt.wait(8.0) if not self._stop.is_set() else None
                continue
            except ScannerError as e:
                self.scanner_status = f"ESP32 scanner: {e}"
                self._halt.wait(8.0)
                continue
            self.scanner_live = True
            self.scanner_status = f"ESP32 scanner on {c.port}"
            try:
                while not self._stop.is_set() and not self._halt.is_set():
                    try:
                        raw = ser.readline()
                    except serial.SerialException as e:
                        self.scanner_status = f"ESP32 scanner: lost it ({e})"
                        break
                    if raw:
                        self.cur.feed_line(raw.decode("ascii", "replace"))
                    if time.monotonic() - self.cur.start >= WINDOW_S:
                        self.prev, self.cur = self.cur, self._new(like=self.cur)
            finally:
                ser.close()
                self.scanner_live = False

    def snapshot(self):
        c = self.cur
        if self.prev is not None and time.monotonic() - c.start < WINDOW_S / 2:
            c = self.prev
        snap = c.snapshot()
        snap["fw"] = c.device.split(",")[2] if c.device.count(",") >= 2 else ""
        return snap

    # -- RTL-SDR -----------------------------------------------------------
    def start_ism(self):
        self.stop_sdr()                  # one program at a time on the RTL-SDR
        self.ism.start()

    def stop_ism(self):
        self.ism.stop()

    def download_vendors(self):
        self.vendor_status = "vendor names: downloading the IEEE list (~3 MB)..."

        def run():
            try:
                n = download_oui()
                self.vendor_status = f"vendor names: {n:,} manufacturers loaded"
            except Exception as e:
                self.vendor_status = f"vendor names: download failed ({e})"
        threading.Thread(target=run, daemon=True).start()

    def start_sdr(self):
        if self.ism.running:
            self.ism.stop()
        if self.sdr is not None:
            return
        stop = self._sdr_stop = threading.Event()      # one per run, so an old run can't miss its stop
        sdr = self.sdr = sdrmod.SdrCollector()
        self.sdr_status = "RTL-SDR: starting sweep 24-1766 MHz (about 35 s per sweep)..."

        def say(msg):
            if self.sdr is sdr:
                self.sdr_status = msg

        def run():
            try:
                sdr.run(None, stop, progress=say)
                say("RTL-SDR: the sweep stopped (unplugged?)")
            except (sdrmod.SdrNotFound, sdrmod.SdrError) as e:
                say(f"RTL-SDR: {e}")
            if self.sdr is sdr:
                self.sdr = None
        self._sdr_thread = threading.Thread(target=run, name="rf-sdr", daemon=True)
        self._sdr_thread.start()

    def sdr_snapshot(self):
        """The sweep so far, or None. Recomputed twice a second at most (it's asked for every frame)."""
        sdr = self.sdr
        if sdr is None:
            return None
        if self._sdr_cache[0] is not sdr or time.monotonic() - self._sdr_cache[1] > 0.5:
            self._sdr_cache = (sdr, time.monotonic(), sdr.snapshot())
        return self._sdr_cache[2]

    _sdr_cache = (None, 0.0, None)
    _sdr_thread = None

    def stop_sdr(self):
        self._sdr_stop.set()
        self.sdr = None
        if self._sdr_thread is not None:
            self._sdr_thread.join(3)     # wait until the dongle is free for the next program
            self._sdr_thread = None
        self.sdr_status = "RTL-SDR: off"

    # -- full survey -------------------------------------------------------
    def open_full_survey(self) -> str:
        if self.survey_proc is not None and self.survey_proc.poll() is None:
            return "the full survey is already open in your browser"
        self.stop_sdr()
        self.stop_ism()
        self._halt.set()            # scanner lets go of its port
        time.sleep(1.0)
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        self.survey_proc = subprocess.Popen([sys.executable, "-m", "rfsurvey", "live"], cwd=RF_SURVEY_DIR,
                                            creationflags=flags)
        return "full survey opening in a new window + your browser; this tab resumes when it closes"

    def reset(self):
        self.prev, self.cur = None, self._new(like=self.cur)
        if self.sdr is not None:
            self.stop_sdr()
            self.start_sdr()

    def close(self):
        self.ism.stop()
        self._stop.set()
        self._halt.set()
        self.stop_sdr()


# ---------------------------------------------------------------------------
# drawing

def _spectrum(surf, rect, series, lo, hi, x0_mhz, step_mhz, colors, marks=()):
    r = pygame.Rect(rect)
    pygame.draw.rect(surf, (14, 16, 19), r)
    for k in range(5):                                   # dB grid
        y = r.y + k * r.h // 4
        pygame.draw.line(surf, GRID, (r.x, y), (r.right, y))
        text(surf, f"{hi - k * (hi - lo) / 4:.0f}", (r.x + 2, y + 1), DIM, 11)
    for vals, col in zip(series, colors):
        if not vals:
            continue
        n = len(vals)
        pts = []
        for i, v in enumerate(vals):
            if v is None:
                if len(pts) > 1:
                    pygame.draw.lines(surf, col, False, pts)
                pts = []
                continue
            x = r.x + int(i * (r.w - 1) / max(1, n - 1))
            y = r.bottom - int((min(max(v, lo), hi) - lo) / (hi - lo) * r.h)
            pts.append((x, y))
        if len(pts) > 1:
            pygame.draw.lines(surf, col, False, pts)
    span = step_mhz * max(1, len(series[0] or [0]) - 1)
    for f, label in marks:
        if x0_mhz <= f <= x0_mhz + span:
            x = r.x + int((f - x0_mhz) / span * (r.w - 1))
            pygame.draw.line(surf, PURPLE, (x, r.y), (x, r.bottom))
            text(surf, label, (x + 3, r.y + 2), PURPLE, 11)


def draw_rf(surf, svc: RfService, buttons: dict, offset, history=None, hits=None):
    """hits (optional list) collects (window rect, target) for clicks: ("channel", ch), ("ble", key),
    ("peak", peak dict)."""
    hits = [] if hits is None else hits
    ox, oy = offset

    def hit(rect, target):
        hits.append((pygame.Rect(rect).move(ox, oy), target))

    W, H = surf.get_size()
    snap = svc.snapshot()

    # --- status strip + buttons ---
    col = GREEN if svc.scanner_live else AMBER
    text(surf, svc.scanner_status, (12, 8), col, 14, maxw=W // 2 - 20)
    fw = snap.get("fw")
    if fw and fw < "2.3":
        text(surf, f"firmware {fw}: upload 2.3 for Remote ID positions and device names", (12, 26), AMBER, 12)
    x = W // 2
    sdr_btn = buttons["sdr_stop"] if svc.sdr is not None else buttons["sdr_start"]
    x = sdr_btn.draw(surf, (x, 6), offset) + 8
    x = buttons["rf_reset"].draw(surf, (x, 6), offset) + 8
    buttons["survey"].draw(surf, (x, 6), offset)

    top = 46
    cov_h = 204
    draw_coverage(surf, pygame.Rect(8, top, W - 16, cov_h - 8), svc, snap)
    top += cov_h
    h1 = (H - top) * 52 // 100
    # --- Wi-Fi channels ---
    wifi = snap.get("wifi")
    inner = panel(surf, (8, top, W * 60 // 100 - 12, h1 - 8), "Wi-Fi channels - % of time busy (ESP32)",
                  f"click a channel: who's on it   last {WINDOW_S:.0f} s")
    if wifi:
        chans = wifi["channels"]
        bw = inner.w // len(chans)
        spark_h = 26 if history is not None and inner.h > 200 else 0
        base = inner.bottom - 34 - (spark_h + 6 if spark_h else 0)
        lane_of = {ch: lane for lane, chs in LANE_WIFI_CHANNELS.items() for ch in chs}
        for i, c in enumerate(chans):
            pct = c["busy_pct"] or 0.0
            bx = inner.x + i * bw + 4
            bh = int((base - inner.y - 18) * min(pct, 100) / 100)
            pygame.draw.rect(surf, GRID, (bx, inner.y + 18, bw - 8, base - inner.y - 18), border_radius=3)
            pygame.draw.rect(surf, bar_color(c["busy_pct"], *WIFI_BUSY), (bx, base - bh, bw - 8, bh), border_radius=3)
            text(surf, f"{pct:.0f}%", (bx + (bw - 8) // 2, inner.y), FG, 12, center=True)
            text(surf, str(c["channel"]), (bx + (bw - 8) // 2, base + 2), FG, 13, True, center=True)
            if c["channel"] in lane_of:
                text(surf, f"BT{lane_of[c['channel']]}", (bx + (bw - 8) // 2, base + 17), PURPLE, 11, center=True)
            if c["remote_id_frames"]:
                pygame.draw.circle(surf, CYAN, (bx + (bw - 8) // 2, base - bh - 6), 4)
            hit((bx, inner.y, bw - 8, base - inner.y + 30), ("channel", c["channel"]))
            if spark_h:
                sr = pygame.Rect(bx, base + 32, bw - 8, spark_h)
                pygame.draw.rect(surf, (22, 24, 28), sr)
                series = history.channel_series(c["channel"])
                peak = max((v for v in series if v is not None), default=0)
                sparkline(surf, sr, series, 0, 100, bar_color(peak, *WIFI_BUSY), baseline=WIFI_BUSY[0])
        text(surf, f"busiest: ch {wifi['busiest_channel']} {wifi['busiest_pct']}%   "
                   + ("small charts = last 10 min   " if spark_h else "")
                   + "BT37/38/39 = on the Bluetooth Remote ID lanes   cyan dot = Remote ID",
             (inner.x, inner.bottom - 2), DIM, 11, maxw=inner.w)
    else:
        text(surf, "waiting for the ESP32 scanner...", (inner.x, inner.y + 10), DIM, 14)

    # --- Bluetooth ---
    ble = snap.get("ble")
    bx0 = W * 60 // 100
    inner = panel(surf, (bx0, top, W - bx0 - 8, h1 - 8), "Bluetooth (ESP32)")
    if ble:
        y = inner.y
        rate_col = RED if ble["adv_per_s"] >= 400 else AMBER if ble["adv_per_s"] >= 150 else GREEN
        text(surf, f"{ble['adv_per_s']:.0f} adverts/s", (inner.x, y), rate_col, 20, True)
        text(surf, f"{ble['devices']} devices  {ble['strong']} strong  {ble['remote_id']} Remote ID",
             (inner.x, y + 26), FG, 13)
        y += 50
        text(surf, "loudest talkers (click one)  dBm  per s", (inner.x, y), DIM, 12)
        y += 16
        for d in ble["top"]:
            if y > inner.bottom - 14:
                break
            hit((inner.x, y, inner.w, 15), ("ble", f"ble:{d['address']}"))
            col = CYAN if d["remote_id"] else FG
            text(surf, f"{d['address']}  {d['rssi_max']:>4}  {d['per_s']:>5.1f}" + ("  RID" if d["remote_id"] else ""),
                 (inner.x, y), col, 12)
            y += 15
    else:
        text(surf, "waiting for a Bluetooth window (~5 s)...", (inner.x, inner.y + 4), DIM, 13)

    # --- 2.4 GHz spectrum (CC2500) ---
    y2 = top + h1
    h2 = H - y2 - 8
    inner = panel(surf, (8, y2, W * 40 // 100 - 12, h2), "2.4 GHz spectrum (CC2500)", "dBm, max + avg")
    if snap.get("sweeps"):
        _spectrum(surf, inner.inflate(0, -14).move(0, -7), [snap["max_dbm"], snap["avg_dbm"]], -110, -20,
                  2400, 1, [AMBER, BLUE], marks=[(2402, "37"), (2426, "38"), (2480, "39")])
        text(surf, "2400", (inner.x, inner.bottom - 12), DIM, 11)
        text(surf, "2483 MHz", (inner.right, inner.bottom - 12), DIM, 11, right=True)
    else:
        msg = ("No CC2500 fitted: Wi-Fi + Bluetooth above still work. Add a CC2500 to see non-Wi-Fi "
               "2.4 GHz signals (video links, analog cameras, microwave leaks).")
        _wrap(surf, msg, inner, DIM)

    # --- wide sweep (RTL-SDR) ---
    sx = W * 40 // 100
    inner = panel(surf, (sx, y2, W - sx - 8, h2), "Wide sweep 24-1766 MHz (RTL-SDR)", "dB, max-hold")
    s = svc.sdr_snapshot()
    if s and s.get("spectrum"):
        sp = s["spectrum"]
        vals = [v for v in sp["max"] if v is not None]
        lo, hi = (min(vals) - 3, max(vals) + 3) if vals else (-40, 20)
        plot = pygame.Rect(inner.x, inner.y, inner.w * 62 // 100, inner.h - 14)
        for p in s["peaks"]:                       # clicking the plot picks the nearest signal
            x = plot.x + int((p["freq_mhz"] - sp["start_mhz"]) / (sp["step_mhz"] * max(1, len(sp["max"]) - 1))
                             * plot.w)
            hit((x - 8, plot.y, 16, plot.h), ("peak", p))
        _spectrum(surf, plot, [sp["max"], sp["avg"]], lo, hi, sp["start_mhz"], sp["step_mhz"], [AMBER, BLUE],
                  marks=[(433, "433"), (915, "900"), (1090, "ADS-B"), (1280, "1.2G vid"), (1575, "GPS")])
        text(surf, f"{sp['start_mhz']:.0f}", (plot.x, plot.bottom + 1), DIM, 11)
        text(surf, "1766 MHz", (plot.right, plot.bottom + 1), DIM, 11, right=True)
        px = plot.right + 10
        y = inner.y
        text(surf, f"click a signal: what it is   floor {s['floor_db']} dB  sweeps {s['sweeps']}", (px, y), DIM, 12,
             maxw=inner.right - px)
        y += 16
        for p in s["peaks"]:
            if y > inner.bottom - 14:
                break
            col = RED if p["above_floor_db"] >= 30 else AMBER
            hit((px, y, inner.right - px, 15), ("peak", p))
            text(surf, f"{p['freq_mhz']:8.2f} +{p['above_floor_db']:.0f}dB "
                       f"{identify_peak(p['freq_mhz'], p.get('width_mhz', 0))}", (px, y), col, 12,
                 maxw=inner.right - px)
            y += 15
    else:
        msg, col = svc.sdr_status, AMBER if "RTL-SDR:" in svc.sdr_status and "off" not in svc.sdr_status else DIM
        if svc.sdr is None and "off" in msg:
            if not _have_rtl_power():
                msg, col = ("The RTL-SDR library isn't installed: unzip the rtl_433 Windows release into "
                            "rf_survey/tools/rtl_433/ (see rf_survey/README.md)."), AMBER
            else:
                msg = ("Plug in the RTL-SDR and press Start RTL-SDR sweep: it shows everything from 24 MHz to "
                       "1.77 GHz (900 MHz control links, 1.2 GHz video, GPS, cellular), with what each peak "
                       "probably is.")
            if svc.ism.running:
                msg = "The RTL-SDR is busy decoding 433/915 MHz sensors (IDENTIFY tab). Stop that to sweep."
        _wrap(surf, msg, inner, col)


_rtl_power_cache = [0.0, False]


def _have_rtl_power():
    now = time.monotonic()
    if now - _rtl_power_cache[0] > 10:
        _rtl_power_cache[:] = [now, sdrmod.find_rtl_power() is not None]
    return _rtl_power_cache[1]


def _wrap(surf, msg, rect, col, size=13):
    f = font(size)
    words, line, y = msg.split(), "", rect.y + 4
    for w in words:
        trial = (line + " " + w).strip()
        if f.size(trial)[0] > rect.w and line:
            text(surf, line, (rect.x, y), col, size)
            y += size + 4
            line = w
        else:
            line = trial
    if line:
        text(surf, line, (rect.x, y), col, size)


# ---------------------------------------------------------------------------
# coverage map: which frequencies each receiver listens to, and what it's on now

WIFI_CENTER = {ch: 2407 + 5 * ch for ch in range(1, 14)}       # MHz; each channel is ~22 MHz wide
BLE_LANES = {37: 2402, 38: 2426, 39: 2480}
LOG_LO, LOG_HI = 20.0, 6500.0
BANDS = [  # (lo, hi, label) - things the fleet / a rooftop cares about; labels go on 3 staggered lines
    (433, 435, "433"), (863, 928, "900"), (1088, 1092, "ADS-B"),
    (1200, 1300, "1.2G"), (1574, 1577, "GPS"), (2400, 2483, "2.4G"), (5150, 5850, "5.8G"),
]
OFF = (60, 64, 72)


def _logx(rect, mhz):
    import math
    f = min(max(mhz, LOG_LO), LOG_HI)
    return rect.x + int((math.log10(f) - math.log10(LOG_LO)) / (math.log10(LOG_HI) - math.log10(LOG_LO)) * rect.w)


def draw_coverage(surf, rect, svc, snap):
    inner = panel(surf, rect, "What's being scanned", "green = listening now   grey = not running   red = no receiver   Wi-Fi box outline = how busy")
    now = time.monotonic()
    sdr = svc.sdr
    sdr_on = sdr is not None and sdr.last_data_t is not None and now - sdr.last_data_t < 30
    sdr_starting = sdr is not None and not sdr_on
    esp_on = svc.scanner_live
    cc_fitted = snap.get("cc2500")
    cc_on = bool(cc_fitted) and svc.cur.last_sweep_t is not None and now - svc.cur.last_sweep_t < 3
    mode, ch = svc.esp32_now()

    # ---- left: whole spectrum, log scale ----
    left = pygame.Rect(inner.x + 92, inner.y, inner.w * 56 // 100 - 92, inner.h - 46)
    rows = [
        ("RTL-SDR", 24, 1766, GREEN if sdr_on else AMBER if sdr_starting else OFF,
         f"sweep #{sdr.sweeps}" if sdr_on else "starting" if sdr_starting else "off"),
        ("ESP32 Wi-Fi", 2401, 2483, GREEN if esp_on else OFF, "ch 1-13"),
        ("ESP32 BT", 2402, 2480, GREEN if esp_on else OFF, "lanes 37/38/39"),
        ("CC2500", 2400, 2483, GREEN if cc_on else OFF, "1 MHz steps" if cc_fitted else "not fitted"),
    ]
    rh = left.h // (len(rows) + 1)
    for i, (name, lo, hi, col, note) in enumerate(rows):
        y = left.y + i * rh
        text(surf, name, (inner.x, y + 1), FG if col != OFF else DIM, 12, True)
        x0, x1 = _logx(left, lo), _logx(left, hi)
        if x1 - x0 < 6:
            x0 -= 3
            x1 = x0 + 6
        pygame.draw.rect(surf, col, (x0, y + 2, x1 - x0, rh - 6), border_radius=3)
        lx = x1 + 6 if x1 + 6 + 90 < left.right + 60 else x0 - 6
        text(surf, note, (lx, y + 2), DIM, 11, right=lx < x0)
    # not covered by anything
    y = left.y + len(rows) * rh
    text(surf, "no receiver", (inner.x, y + 1), RED, 12, True)
    for lo, hi in ((LOG_LO, 24), (1766, 2400), (2483, LOG_HI)):
        x0, x1 = _logx(left, lo), _logx(left, hi)
        for k in range(x0, x1, 6):                                   # hatched
            pygame.draw.line(surf, (110, 50, 50), (k, y + rh - 4), (min(k + 5, x1), y + 2))
    # axis + bands
    ay = left.bottom + 2
    pygame.draw.line(surf, GRID, (left.x, ay), (left.right, ay))
    for f in (25, 50, 100, 250, 500, 1000, 2500, 5000):
        x = _logx(left, f)
        pygame.draw.line(surf, GRID, (x, left.y), (x, ay + 3))
        text(surf, f"{f}" if f < 1000 else f"{f / 1000:g}G", (x, ay + 4), DIM, 10, center=True)
    row_end = [-10**6] * 3                     # right edge of the last label on each line
    f10 = font(11)
    for lo, hi, label in BANDS:
        x0, x1 = _logx(left, lo), max(_logx(left, hi), _logx(left, lo) + 2)
        covered = (24 <= lo and hi <= 1766) or (2400 <= lo and hi <= 2483)
        col = PURPLE if covered else RED
        xm = (x0 + x1) // 2
        w = f10.size(label)[0]
        lx = xm + 2 if xm + 2 + w <= left.right + 20 else xm - 2 - w     # keep clear of the zoom
        row = next((r for r in range(3) if lx > row_end[r] + 4), min(range(3), key=lambda r: row_end[r]))
        row_end[row] = lx + w
        ly = ay + 16 + row * 12
        pygame.draw.rect(surf, col, (x0, ay - 3, x1 - x0, 3))
        pygame.draw.line(surf, (70, 60, 95) if covered else (110, 50, 50), (xm, ay), (xm, ly + 1))
        text(surf, label, (lx, ly), col, 11)

    # ---- right: 2.4 GHz zoom, linear ----
    zx = inner.x + inner.w * 56 // 100 + 16
    z = pygame.Rect(zx, inner.y, inner.right - zx, inner.h - 40)
    lo, hi = 2396.0, 2489.0

    def fx(mhz):
        return z.x + int((mhz - lo) / (hi - lo) * z.w)
    busy = {c["channel"]: c["busy_pct"] for c in (snap.get("wifi") or {}).get("channels", [])}
    lane_h = 11
    for n in range(1, 14):
        c = WIFI_CENTER[n]
        row = (n - 1) % 4
        y = z.y + row * (lane_h + 3)
        x0, x1 = fx(c - 11), fx(c + 11)
        now_on = mode == "wifi" and ch == n
        b = busy.get(n)
        col = GREEN if now_on else bar_color(b, *WIFI_BUSY) if b is not None else GRID
        if now_on:
            pygame.draw.rect(surf, GREEN, (x0, y, x1 - x0, lane_h), border_radius=3)
            pygame.draw.rect(surf, (30, 90, 60), (x0, z.y + 4 * (lane_h + 3), x1 - x0, z.h - 4 * (lane_h + 3)))
        else:
            pygame.draw.rect(surf, col, (x0, y, x1 - x0, lane_h), 1, border_radius=3)
        text(surf, str(n), (fx(c), y - 1), (10, 12, 14) if now_on else FG, 10, True, center=True)
    ble_now = mode == "ble"
    for lane, f in BLE_LANES.items():
        x = fx(f)
        pygame.draw.line(surf, GREEN if ble_now else PURPLE, (x, z.y + 4 * (lane_h + 3)), (x, z.bottom),
                         3 if ble_now else 1)
        text(surf, f"BT{lane}", (x + 3, z.bottom - 12), GREEN if ble_now else PURPLE, 10)
    if cc_fitted:
        pygame.draw.rect(surf, GREEN if cc_on else OFF, (fx(2400), z.bottom + 1, fx(2483) - fx(2400), 3))
    pygame.draw.line(surf, GRID, (z.x, z.bottom + 5), (z.right, z.bottom + 5))
    for f in (2400, 2420, 2440, 2460, 2480):
        text(surf, str(f), (fx(f), z.bottom + 7), DIM, 10, center=True)

    if mode == "wifi":
        c = WIFI_CENTER[ch]
        now_txt = f"ESP32 now: Wi-Fi channel {ch} ({c - 11}-{c + 11} MHz), 200 ms per channel"
    elif mode == "ble":
        now_txt = "ESP32 now: Bluetooth lanes 37/38/39 (2402, 2426, 2480 MHz), 2 s"
    else:
        now_txt = "ESP32 not scanning"
    text(surf, now_txt, (z.x, inner.bottom - 12), GREEN if mode else DIM, 12, True, maxw=z.w)
