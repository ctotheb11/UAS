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

from rfsurvey.remoteid import RemoteIdTracker
from rfsurvey.scanner import ScannerCollector, ScannerError, ScannerNotFound, LANE_WIFI_CHANNELS
from rfsurvey import sdr as sdrmod

from .ui import (FG, DIM, GRID, GREEN, RED, AMBER, BLUE, CYAN, PURPLE, text, panel, Button, bar_color, font)

WINDOW_S = 20.0
WIFI_BUSY = (30, 60)     # % airtime: amber / red (same thresholds as the survey report)
RF_SURVEY_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rf_survey")


class RfService:
    def __init__(self, scanner_port=None, exclude_ports=None):
        self.port = scanner_port
        self.exclude = exclude_ports or (lambda: set())
        self.tracker = RemoteIdTracker()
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
        if like is not None:
            c.port, c.device, c.cc2500 = like.port, like.device, like.cc2500
        c.start = time.monotonic()
        return c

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
    def start_sdr(self):
        if self.sdr is not None:
            return
        self._sdr_stop.clear()
        self.sdr = sdrmod.SdrCollector()
        self.sdr_status = "RTL-SDR: starting sweep 24-1766 MHz..."

        def run():
            try:
                self.sdr.run(None, self._sdr_stop, progress=lambda m: setattr(self, "sdr_status", m))
                self.sdr_status = "RTL-SDR: stopped"
            except (sdrmod.SdrNotFound, sdrmod.SdrError) as e:
                self.sdr_status = f"RTL-SDR: {e}"
                self.sdr = None
        threading.Thread(target=run, name="rf-sdr", daemon=True).start()

    def stop_sdr(self):
        self._sdr_stop.set()
        self.sdr = None
        self.sdr_status = "RTL-SDR: off"

    # -- full survey -------------------------------------------------------
    def open_full_survey(self) -> str:
        if self.survey_proc is not None and self.survey_proc.poll() is None:
            return "the full survey is already open in your browser"
        self.stop_sdr()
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
        self._stop.set()
        self._halt.set()
        self._sdr_stop.set()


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


def draw_rf(surf, svc: RfService, buttons: dict, offset):
    W, H = surf.get_size()
    snap = svc.snapshot()

    # --- status strip + buttons ---
    col = GREEN if svc.scanner_live else AMBER
    text(surf, svc.scanner_status, (12, 8), col, 14, maxw=W // 2 - 20)
    fw = snap.get("fw")
    if fw and fw < "2.2":
        text(surf, f"firmware {fw}: upload 2.2 for Remote ID positions", (12, 26), AMBER, 12)
    x = W // 2
    sdr_btn = buttons["sdr_stop"] if svc.sdr is not None else buttons["sdr_start"]
    x = sdr_btn.draw(surf, (x, 6), offset) + 8
    x = buttons["rf_reset"].draw(surf, (x, 6), offset) + 8
    buttons["survey"].draw(surf, (x, 6), offset)

    top = 46
    h1 = (H - top) * 52 // 100
    # --- Wi-Fi channels ---
    wifi = snap.get("wifi")
    inner = panel(surf, (8, top, W * 60 // 100 - 12, h1 - 8), "Wi-Fi channels - % of time busy (ESP32)",
                  f"last {WINDOW_S:.0f} s")
    if wifi:
        chans = wifi["channels"]
        bw = inner.w // len(chans)
        base = inner.bottom - 34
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
        text(surf, f"busiest: ch {wifi['busiest_channel']} {wifi['busiest_pct']}%   "
                   "BT37/38/39 = channels that sit on the Bluetooth Remote ID lanes   cyan dot = Remote ID",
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
        text(surf, "loudest talkers        dBm   per s", (inner.x, y), DIM, 12)
        y += 16
        for d in ble["top"]:
            if y > inner.bottom - 14:
                break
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
    s = svc.sdr.snapshot() if svc.sdr is not None else None
    if s and s.get("spectrum"):
        sp = s["spectrum"]
        vals = [v for v in sp["max"] if v is not None]
        lo, hi = (min(vals) - 3, max(vals) + 3) if vals else (-40, 20)
        plot = pygame.Rect(inner.x, inner.y, inner.w * 62 // 100, inner.h - 14)
        _spectrum(surf, plot, [sp["max"], sp["avg"]], lo, hi, sp["start_mhz"], sp["step_mhz"], [AMBER, BLUE],
                  marks=[(433, "433"), (915, "900"), (1090, "ADS-B"), (1280, "1.2G vid"), (1575, "GPS")])
        text(surf, f"{sp['start_mhz']:.0f}", (plot.x, plot.bottom + 1), DIM, 11)
        text(surf, "1766 MHz", (plot.right, plot.bottom + 1), DIM, 11, right=True)
        px = plot.right + 10
        y = inner.y
        text(surf, f"floor {s['floor_db']} dB  sweeps {s['sweeps']}", (px, y), DIM, 12)
        y += 16
        for p in s["peaks"]:
            if y > inner.bottom - 14:
                break
            col = RED if p["above_floor_db"] >= 30 else AMBER
            text(surf, f"{p['freq_mhz']:8.2f} +{p['above_floor_db']:.0f}dB {p['band']}", (px, y), col, 12,
                 maxw=inner.right - px)
            y += 15
    else:
        _wrap(surf, svc.sdr_status, inner, AMBER if "RTL-SDR:" in svc.sdr_status and "off" not in svc.sdr_status
              else DIM)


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
