"""The RF sensors and the RF SPECTRUM overview.

RfService runs the ESP32 kit (Wi-Fi, Bluetooth, the CC2500 when fitted, Remote ID) and holds the
RTL-SDR's RadioService. Both start listening by themselves as soon as they're plugged in.

The overview is one page: a light per sensor (green = listening, red = not listening, grey = not plugged
in) with an on/off switch, one chart of everything on the air from 24 MHz to 2.5 GHz coloured by the sensor
that heard it, and a count of each kind of signal. Click anything to open it in RF IDENTIFY."""

from __future__ import annotations
import os
import subprocess
import sys
import threading
import time

import pygame

from rfsurvey.identify import DeviceBook, download_oui, have_vendor_list
from rfsurvey.remoteid import RemoteIdTracker
from rfsurvey.scanner import ScannerCollector, ScannerError, ScannerNotFound, candidate_ports
from rfsurvey.signals import service_at

from . import spectrum as sp
from .radio import RadioService
from .ui import FG, DIM, GRID, GREEN, RED, AMBER, BLUE, PANEL, text, panel, dot

WINDOW_S = 20.0
RF_SURVEY_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rf_survey")
GREY = (105, 111, 120)
LIGHT = {"on": GREEN, "off": RED, "absent": GREY}
WORD = {"on": "LISTENING", "off": "NOT LISTENING", "absent": "NOT PLUGGED IN"}


class RfService:
    def __init__(self, scanner_port=None, exclude_ports=None):
        self.port = scanner_port
        self.exclude = exclude_ports or (lambda: set())
        self.tracker = RemoteIdTracker()
        self.book = DeviceBook()
        self.radio = RadioService()
        self.vendor_status = "" if have_vendor_list() else "vendor names: not downloaded yet"
        self.cur = self._new()
        self.prev = None
        self.scanner_on = True
        self.scanner_plugged = False
        self.scanner_status = "looking for it..."
        self.scanner_live = False
        self._stop = threading.Event()
        self._halt = threading.Event()      # set to make the scanner let go of its port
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

    def _find_port(self) -> bool:
        try:
            skip = {p.upper() for p in self.exclude()}
            return bool(self.port) or any(d.upper() not in skip for d, _ in candidate_ports())
        except Exception:
            return False

    def _scanner_loop(self):
        import serial
        while not self._stop.is_set():
            if self._halt.is_set():
                self.scanner_live = False
                self.scanner_plugged = self._find_port()
                if self.survey_proc is not None and self.survey_proc.poll() is not None:
                    self.survey_proc = None
                    self.radio.set_hold(False)
                if self.survey_proc is None and self.scanner_on:
                    self._halt.clear()
                    continue
                self.scanner_status = "paused: the full survey is using it" if self.survey_proc else "turned off"
                self._stop.wait(0.5)
                continue
            self.scanner_plugged = self._find_port()
            if not self.scanner_plugged:
                self.scanner_status = "not plugged in"
                self._halt.wait(2.0)
                continue
            self.scanner_status = "connecting..."
            c = self._new()
            self.cur, self.prev = c, None
            try:
                ser = c._open(self._halt, attempts=1)
            except (ScannerNotFound, ScannerError) as e:
                self.scanner_status = str(e)
                self._halt.wait(5.0)
                continue
            self.scanner_live = True
            self.scanner_status = f"on {c.port.split(' ')[0]}"
            try:
                while not self._stop.is_set() and not self._halt.is_set():
                    try:
                        raw = ser.readline()
                    except serial.SerialException:
                        self.scanner_status = "lost the connection"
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

    def set_scanner(self, on: bool):
        self.scanner_on = on
        if not on:
            self._halt.set()

    # -- the lights ----------------------------------------------------------
    def sensors(self) -> list[dict]:
        """[{id, name, covers, state: on/off/absent, line, switch: True/False/None}]"""
        r = self.radio
        rtl = "on" if r.receiving else "off" if (r.plugged or r.running) else "absent"
        esp = "on" if self.scanner_live else "off" if self.scanner_plugged else "absent"
        c = self.cur
        cc_live = self.scanner_live and c.cc2500 and c.last_sweep_t is not None and \
            time.monotonic() - c.last_sweep_t < 15
        if cc_live:
            cc, line = "on", "sweeping 2400-2483 MHz"
        elif self.scanner_live and not c.cc2500:
            cc, line = "absent", "not fitted on the ESP32"
        else:
            cc, line = ("off" if c.cc2500 else "absent"), "runs with the ESP32 kit"
        return [
            dict(id="rtl", name="RTL-SDR", covers="24 MHz - 1.77 GHz: radio, TV, cell, sensors, aircraft", state=rtl,
                 line=r.status(), switch=r.on),
            dict(id="esp", name="ESP32 kit", covers="2.4 GHz: Wi-Fi, Bluetooth, drone Remote ID", state=esp,
                 line=self.scanner_status, switch=self.scanner_on),
            dict(id="cc", name="CC2500 add-on", covers="2.4 GHz: everything, including non-Wi-Fi", state=cc, line=line,
                 switch=None),
        ]

    def toggle(self, sensor: str) -> str:
        if sensor == "rtl":
            self.radio.set_on(not self.radio.on)
            return "RTL-SDR " + ("listening" if self.radio.on else "turned off")
        if sensor == "esp":
            self.set_scanner(not self.scanner_on)
            return "ESP32 kit " + ("listening" if self.scanner_on else "turned off")
        return ""

    # -- the rest ------------------------------------------------------------
    def download_vendors(self):
        self.vendor_status = "vendor names: downloading the IEEE list (~3 MB)..."

        def run():
            try:
                n = download_oui()
                self.vendor_status = f"vendor names: {n:,} manufacturers loaded"
            except Exception as e:
                self.vendor_status = f"vendor names: download failed ({e})"
        threading.Thread(target=run, daemon=True).start()

    def open_full_survey(self) -> str:
        if self.survey_proc is not None and self.survey_proc.poll() is None:
            return "the full survey is already open in your browser"
        self.radio.set_hold(True)
        self._halt.set()            # scanner lets go of its port
        time.sleep(1.0)
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        self.survey_proc = subprocess.Popen([sys.executable, "-m", "rfsurvey", "live"], cwd=RF_SURVEY_DIR,
                                            creationflags=flags)
        return "full survey opening in a new window + your browser; listening resumes when it closes"

    def reset(self):
        self.prev, self.cur = None, self._new(like=self.cur)
        self.radio.clear()

    def close(self):
        self._stop.set()
        self._halt.set()
        self.radio.close()


# ---------------------------------------------------------------------------
# the overview page

def switch(surf, rect, on):
    """A small on/off slider."""
    r = pygame.Rect(rect)
    pygame.draw.rect(surf, (36, 110, 70) if on else (70, 74, 82), r, border_radius=r.h // 2)
    pygame.draw.circle(surf, FG, (r.right - r.h // 2 if on else r.x + r.h // 2, r.centery), r.h // 2 - 3)
    text(surf, "ON" if on else "OFF", (r.x + 8 if on else r.right - 8, r.y + 5), FG, 11, True, right=not on)


def draw_sensors(surf, svc, rect, hit):
    r = pygame.Rect(rect)
    cards = svc.sensors()
    w = (r.w - 8 * (len(cards) - 1)) // len(cards)
    for i, s in enumerate(cards):
        c = pygame.Rect(r.x + i * (w + 8), r.y, w, r.h)
        col = LIGHT[s["state"]]
        pygame.draw.rect(surf, PANEL, c, border_radius=8)
        pygame.draw.rect(surf, col if s["state"] == "on" else GRID, c, 1, border_radius=8)
        pygame.draw.circle(surf, sp.dim(col, 0.35), (c.x + 24, c.y + 24), 13)
        dot(surf, (c.x + 24, c.y + 24), col, 8)
        nw = text(surf, s["name"], (c.x + 46, c.y + 8), FG, 16, True)
        text(surf, WORD[s["state"]], (c.x + 56 + nw, c.y + 11), col, 12, True)
        text(surf, s["line"], (c.x + 46, c.y + 29), FG if s["state"] == "on" else DIM, 13, maxw=w - 130)
        text(surf, s["covers"], (c.x + 46, c.y + 47), DIM, 11, maxw=w - 56)
        if s["switch"] is not None:
            sw = pygame.Rect(c.right - 66, c.y + 12, 54, 24)
            switch(surf, sw, s["switch"])
            hit(sw.inflate(10, 12), ("sensor", s["id"]))


def draw_overview(surf, svc: RfService, buttons, offset, hits, labels: bool, scale=1.0):
    """hits collects (window rect, target): ("sensor", id), ("labels", None), ("signal", sig),
    ("page", (page, kind)), ("chart", function of x -> target)."""
    ox, oy = offset

    def hit(rect, target):
        hits.append((pygame.Rect(rect).move(ox, oy), target))
    W, H = surf.get_size()
    draw_sensors(surf, svc, (8, 8, W - 16, 70), hit)

    tiles_h = 132
    top = 86
    inner = panel(surf, (8, top, W - 16, H - top - tiles_h - 16), "Everything on the air around you")
    x = W - 20
    for name in ("survey", "rf_reset", "labels"):
        b = buttons[name]
        if name == "labels":
            b.label = "Labels: on" if labels else "Labels: off"
        bw = sp.font(14, True).size(b.label)[0] + 24
        b.draw(surf, (x - bw, top + 5), offset, active=name == "labels" and labels)
        x -= bw + 8

    sigs = svc.radio.signals()
    wifi = sp.wifi_levels(svc)
    snap = svc.snapshot()
    ble = svc.book.bluetooth()
    db_max = 50.0
    lx = inner.x + 270
    for key, name in (("rtl", "RTL-SDR"), ("wifi", "ESP32 Wi-Fi"), ("ble", "ESP32 Bluetooth"), ("cc", "CC2500")):
        lx = sp.bar_label(surf, lx, top + 11, sp.SENSOR_COL[key], name)
    plot_y = inner.y + (48 if labels else 18)
    plot_h = inner.bottom - plot_y - 20
    gap = 34
    wl = (inner.w - gap) * 72 // 100
    left = pygame.Rect(inner.x, plot_y, wl, plot_h)
    right = pygame.Rect(inner.x + wl + gap, plot_y, inner.w - wl - gap, plot_h)
    a1, a2 = sp.Axis(left.x, left.w, 24, 1766, log=True), sp.Axis(right.x, right.w, 2395, 2490)

    sp.frame(surf, left, a1, db_max)
    if labels:
        sp.bands(surf, left, a1, inner.y)
    sp.trace(surf, left, a1, svc.radio.above, db_max, coloured=False)
    if not svc.radio.sigs:
        st = svc.sensors()[0]
        msg = "First sweep: signals fill in from the left (about 35 s)" if st["state"] == "on" else \
            "The RTL-SDR isn't listening: " + st["line"]
        text(surf, msg, (left.centerx, left.centery), DIM, 14, center=True)
    # the break between the two scales
    bx = left.right + gap // 2
    for k in (-3, 3):
        pygame.draw.line(surf, DIM, (bx + k - 3, left.bottom - 8), (bx + k + 3, left.bottom + 6), 2)

    sp.frame(surf, right, a2, db_max)
    if labels:
        text(surf, "2.4 GHz: Wi-Fi and Bluetooth", (right.centerx, right.y - 16), sp.SENSOR_COL["wifi"], 11, True, center=True)
    for ch, lv in sorted(wifi.items(), key=lambda c: -c[1]):
        if ch in sp.CHANNEL_MHZ:
            sp.hump(surf, right, a2, sp.CHANNEL_MHZ[ch], 20, lv, db_max, sp.SENSOR_COL["wifi"])
    if snap.get("max_dbm") and snap.get("sweeps"):
        pts = [(a2.px(snap["start_mhz"] + i), right.bottom - 1 - max(0, min(db_max, v + 100)) / db_max * (right.h - 1))
               for i, v in enumerate(snap["max_dbm"]) if v is not None]
        if len(pts) > 1:
            pygame.draw.lines(surf, sp.SENSOR_COL["cc"], False, pts)
    if ble:
        lv = max(d["rssi"] for d in ble) + 95
        for f in (2402, 2426, 2480):
            sp.hump(surf, right, a2, f, 2, lv, db_max, sp.SENSOR_COL["ble"])
    if not wifi and not ble:
        st = svc.sensors()[1]
        msg = ["Listening..."] if st["state"] == "on" else ["ESP32 kit:", st["line"]]
        for i, m in enumerate(msg):
            text(surf, m, (right.centerx, right.centery - 8 + 17 * i), DIM, 13, center=True, maxw=right.w - 10)
    text(surf, "dB above the noise (higher = stronger or closer)", (left.x + 34, left.y + 3), DIM, 11)

    mouse = sp.mouse_in(offset, scale)
    if left.collidepoint(mouse):
        f = a1.mhz(mouse[0])
        s = sp.nearest(sigs, a1, mouse[0])
        sp.cursor(surf, left, a1, mouse, [f"{s['freq_mhz']:.3f} MHz  {s['name'] or s['what']}", "click for details"]
                  if s else [f"{f:.1f} MHz", service_at(f).label])
    elif right.collidepoint(mouse):
        f = a2.mhz(mouse[0])
        ch = max(1, min(13, round((f - 2407) / 5)))
        n = sum(1 for a in svc.book.networks() if a["channel"] == ch)
        sp.cursor(surf, right, a2, mouse, [f"{f:.0f} MHz  Wi-Fi channel {ch}", f"{n} access points  - click for details"])
    hit(left, ("chart", lambda x: ("signal", s) if (s := sp.nearest(sigs, a1, x - ox)) else None))
    hit(right, ("chart", lambda x: ("page", ("wifi", None))))

    draw_tiles(surf, svc, sigs, ble, pygame.Rect(8, H - tiles_h - 8, W - 16, tiles_h), hit)


def draw_tiles(surf, svc, sigs, ble, rect, hit):
    """What's around, by kind: how many, and the strongest."""
    groups: dict[str, list] = {}
    for s in sigs:
        k = {"air": "air", "adsb": "adsb", "gps": "other", "sat": "other", "data": "other"}.get(s["kind"], s["kind"])
        groups.setdefault(k, []).append(s)
    tiles = []
    for k in ("fm", "tv", "weather", "air", "adsb", "twoway", "safety", "cell", "sensor", "ham", "mil", "marine", "paging",
              "video", "other"):
        rows = groups.get(k)
        if rows:
            best = max(rows, key=lambda s: s["above_floor_db"] or 0)
            tiles.append((sp.KINDS[k][1], len(rows), sp.kind_col(k),
                          (best["name"] or f"strongest {best['freq_mhz']:.3f}".rstrip("0").rstrip(".") + " MHz"), ("rtl", k)))
    nets = {a["ssid"] or a["bssid"] for a in svc.book.networks()}
    if nets:
        tiles.append(("Wi-Fi networks", len(nets), sp.SENSOR_COL["wifi"], "names, channels, addresses", ("wifi", None)))
    if ble:
        n = sum(1 for d in ble if d["kind"] == "tracker")
        tiles.append(("Bluetooth devices", len(ble), sp.SENSOR_COL["ble"],
                      f"{n} trackers" if n else "phones, watches, PCs...", ("ble", None)))
    drones = len(svc.tracker.drones())
    if drones:
        tiles.insert(0, ("Drones (Remote ID)", drones, AMBER, "click for the map", ("drones", None)))
    if not tiles:
        text(surf, "What's found is counted here: FM stations, TV channels, cell towers, sensors, aircraft, Wi-Fi...",
             (rect.centerx, rect.centery - 8), DIM, 13, center=True)
        return
    cols = max(1, min(8, (len(tiles) + 1) // 2 if len(tiles) > 6 else len(tiles)))
    rows = -(-len(tiles) // cols)
    w, h = (rect.w - 8 * (cols - 1)) // cols, (rect.h - 8 * (rows - 1)) // max(rows, 2)
    for i, (name, n, col, note, target) in enumerate(tiles):
        t = pygame.Rect(rect.x + i % cols * (w + 8), rect.y + i // cols * (h + 8), w, h)
        pygame.draw.rect(surf, PANEL, t, border_radius=7)
        pygame.draw.rect(surf, col, (t.x, t.y + 6, 4, t.h - 12), border_radius=2)
        nw = text(surf, str(n), (t.x + 14, t.y + 7), FG, 22, True)
        text(surf, name, (t.x + 22 + nw, t.y + 13), col, 13, True, maxw=w - 30 - nw)
        text(surf, note, (t.x + 14, t.y + 37), DIM, 12, maxw=w - 22)
        hit(t, ("page", target))


__all__ = ["RfService", "draw_overview", "draw_sensors", "LIGHT", "BLUE"]
