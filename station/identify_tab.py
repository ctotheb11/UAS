"""RF SCANNER: each sensor on its own page, with its chart and a list of what it hears.

  RTL-SDR     every signal from 24 MHz to 1.77 GHz: exact frequency, name, what it is, whether it's open.
              Click one to hear it, read it or look at it live, and to record it. The Scan button runs through
              the chosen category and stops 5 s on each thing that can be heard or read.
  Wi-Fi       networks and the devices using the airtime, with channels, makers and addresses
  Bluetooth   phones, trackers, headphones... with their addresses
  CC2500      the raw 2.4 GHz spectrum (when fitted)
  Recordings  saved captures; tune to anything inside them

Everything comes from what devices send openly; nothing is decrypted."""

from __future__ import annotations
import math
import time

import pygame

from rfsurvey import signals
from rfsurvey.identify import network_groups
from rfsurvey.scan import plan as can_scan

from . import spectrum as sp
from . import ranging, viewable
from .radio import delete_recording, recordings, rename_recording
from .rf import LIGHT
from .ui import (BG, FG, DIM, GRID, GREEN, RED, AMBER, BLUE, CYAN, PURPLE, PANEL, text, panel, Button, sparkline,
                 fmt_age, dot)
from .viewer import Viewer, button, open_folder, wrap

KIND_COL = {"drone": CYAN, "tracker": AMBER, "hotspot": PURPLE, "camera": PURPLE}
MINE_COL = (95, 165, 255)          # your own devices
PAGES = [("rtl", "RTL-SDR"), ("wifi", "Wi-Fi"), ("ble", "Bluetooth"), ("cc", "CC2500"), ("rec", "Recordings")]
FILTERS = [   # name, kinds (None = all), MHz shown on the chart (None = everything)
    ("All", None, None), ("FM radio", {"fm"}, (87, 109)), ("Television", {"tv"}, (52, 612)),
    ("Aircraft", {"air", "adsb"}, None),
    ("Two-way / weather", {"twoway", "weather", "marine", "ham", "safety", "mil"}, None),
    ("Cell phones", {"cell"}, (610, 900)), ("Sensors", {"sensor"}, (430, 930)),
    ("Other", {"other", "paging", "gps", "sat", "video", "data"}, None)]
NO_SCAN = {
    "Television": "TV is digital, and wider than this radio can capture: it needs an ATSC TV tuner. Click a channel to see its spectrum.",
    "Cell phones": "Cell phone signals are encrypted and private by law, so there's nothing to hear. Click one to see its spectrum."}
ACCESS = {"open": ("open", GREEN), "undecoded": ("open, no decoder here", AMBER), "mixed": ("some encrypted", AMBER),
          "encrypted": ("encrypted", RED), "private": ("private by law", RED)}
ACTION = {"wfm": "LISTEN", "nfm": "LISTEN", "am": "LISTEN", "ism": "DECODE", "adsb": "DECODE", None: "LOOK"}
FULL = (24.0, 1766.0)
ROW = 19


def _sig_col(rssi):
    return GREEN if rssi >= -60 else AMBER if rssi >= -80 else DIM


def current_lists(svc, mine: set[str]):
    """The tab's rows, with keys that match the history and the 'mine' list."""
    book = svc.book
    nets = network_groups(book.networks())
    for g in nets:
        g["mine"] = g["key"] in mine
    talk = book.airtime_users()
    for t in talk:
        t["key"] = f"mac:{t['mac']}"
        t["mine"] = t["key"] in mine or (f"wifi:{t['network']}" in mine if t["network"] else False)
    ble = book.bluetooth()
    for d in ble:
        d["key"] = f"ble:{d['mac']}"
        d["mine"] = d["key"] in mine
    mine_first = lambda rows: sorted(rows, key=lambda r: not r["mine"])      # stable: keeps each list's order
    ble.sort(key=lambda d: (d["kind"] != "drone", -d["rssi"]))      # strongest first, so what you hold close is on top
    return mine_first(nets), mine_first(talk), mine_first(ble)


def heard_now(nets, talk, ble) -> dict[str, int]:
    """{history key: rssi} for everything in the lists."""
    out = {g["key"]: g["rssi"] for g in nets}
    out.update({t["key"]: t["rssi"] for t in talk})
    out.update({d["key"]: d["rssi"] for d in ble})
    return out


class IdentifyView:
    def __init__(self):
        self.page = "rtl"
        self.viewer = Viewer()
        self.viewing = False
        self.filter = 0
        self.zoom = FULL
        self.bar = sp.ScrollBar()         # under the RTL-SDR chart
        self.sort = "freq_mhz"
        self.scroll: dict[str, int] = {}
        self.scale = 1.0
        self.origin = (0, 0)              # where the page starts in the window
        self.sel = None                   # (kind, key) of the Wi-Fi / Bluetooth row whose details are open
        self.channel = None               # only this Wi-Fi channel
        self.mine_btn = Button("Mark as mine", "mine")
        self.close_btn = Button("Close", "close")
        self.near_btn = Button("It's 3 ft away now", "near")
        self.near_now = None              # strength to remember when that's pressed
        self.near_type = ""               # and the type of device it's remembered for
        self.view_btn = Button("VIEW", "view")
        self.current_view = None
        self.hits = []                    # (window rect, do(pos))
        self.wheels = []                  # (window rect, do(steps, pos))
        self.box_hit = pygame.Rect(0, 0, 0, 0)
        self._recs, self._recs_t = [], -10.0
        self.dialog = None                # {"do": "rename" / "delete", "rec", "text", "error"} on Recordings
        self.svc = None

    # -- input -------------------------------------------------------------
    def click(self, pos, state):
        """A message to flash, '' if handled quietly, ("action", action) to perform, None if not ours."""
        if self.sel:
            if self.current_view and self.current_view.action and self.view_btn.clicked(pos):
                act, self.sel = self.current_view.action, None
                return ("action", act)
            if self.mine_btn.clicked(pos):
                now_mine = state.toggle_mine(self.sel[1])
                return "marked as yours: blue, listed first, no alerts" if now_mine else "no longer marked as yours"
            if self.near_now is not None and self.near_btn.clicked(pos):
                key, known = self.sel[1], self.sel[1] in state["at_3ft"]
                for k in (key, self.near_type):
                    if k:
                        state.set_3ft(k, None if known else self.near_now)
                return "measurement cleared" if known else "measured: its distance is more accurate now"
            if self.close_btn.clicked(pos) or not self.box_hit.collidepoint(pos):
                self.sel = None
            return ""
        for r, do in reversed(self.hits):
            if r.collidepoint(pos):
                do(pos)
                return ""
        return None

    def release(self, pos):
        """Mouse button up: finishes a drag on the live chart."""
        if self.viewing and self.svc is not None:
            self.viewer.release(self.svc.radio, pos[0] - self.origin[0])
        self.viewer.drag = None
        self.bar.held = self.viewer.bar.held = None

    def grab(self, pos):
        """Right button down: take hold of the live chart."""
        if self.viewing:
            self.viewer.grab((pos[0] - self.origin[0], pos[1] - self.origin[1]))

    def drop(self):
        self.viewer.drop()

    @property
    def typing(self) -> bool:
        return bool(self.dialog) and self.page == "rec" and not self.viewing

    def key(self, ev):
        """Keys while a recording's dialog is open."""
        d = self.dialog
        if ev.key == pygame.K_ESCAPE:
            self._dialog(None)
        elif ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if d["do"] == "rename":                  # deleting takes a click
                self._apply()
        elif d["do"] == "rename":
            if ev.key == pygame.K_BACKSPACE:
                d["text"] = "" if d.pop("fresh", False) else d["text"][:-1]
            elif ev.unicode and ev.unicode.isprintable() and not ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                d["text"] = (ev.unicode if d.pop("fresh", False) else d["text"] + ev.unicode)[:80]
            d["error"] = ""

    def _dialog(self, do, rec=None):
        self.dialog = do and dict(do=do, rec=rec, text=rec.get("label") or "", fresh=True, error="")
        pygame.key.set_repeat(*((400, 35) if do == "rename" else (0, 0)))

    def _apply(self):
        d = self.dialog
        err = rename_recording(d["rec"], d["text"]) if d["do"] == "rename" else delete_recording(d["rec"])
        self._recs_t = -10.0
        if err:
            d["error"] = err
        else:
            self._dialog(None)

    def wheel(self, steps, pos):
        if self.sel:
            return
        for r, do in self.wheels:
            if r.collidepoint(pos):
                do(steps, pos)
                return

    def open(self, sel):
        """Wi-Fi / Bluetooth details from elsewhere (an alert)."""
        self.leave()
        self.sel, self.page = sel, "ble" if sel[0] == "ble" else "wifi"

    def open_signal(self, svc, sig):
        self.svc, self.sel, self.page, self.viewing = svc, None, "rtl", True
        self.viewer.open(svc.radio, sig)

    def show(self, page, kind=None, channel=None):
        self.leave()
        self.sel, self.page, self.channel = None, page, channel
        if page == "rtl" and kind is not None:
            self._set_filter(next((i for i, f in enumerate(FILTERS) if f[1] and kind in f[1]), 0))

    def leave(self):
        """Close the live viewer; the radio goes back to listening to everything."""
        if self.svc is not None and (self.viewing or self.svc.radio.scan_on):
            self.svc.radio.back()
        self.viewing = False
        self.viewer.drag = self.viewer.pan = self.viewer.bar.held = None
        if self.dialog:
            self._dialog(None)

    def escape(self) -> bool:
        if self.sel:
            self.sel = None
            return True
        if self.viewing or (self.svc is not None and self.svc.radio.scan_on):
            self.leave()
            return True
        return False

    def _category(self, i):
        """A category was clicked: only show it. A scan never starts by itself, and one of another category ends."""
        if self.svc.radio.scan_on:
            self.svc.radio.back()
        self._set_filter(i)

    def _scan(self):
        """Run through the category that's shown."""
        name, kinds, _z = FILTERS[self.filter]
        self.svc.radio.scan(name, kinds)

    def _scan_bar(self, surf, radio, r, offset):
        """What the scanner is doing, with its buttons."""
        pygame.draw.rect(surf, PANEL, r, border_radius=8)
        pygame.draw.rect(surf, BLUE if radio.scan_on else GRID, r, 1, border_radius=8)
        y, name = r.y + 5, FILTERS[self.filter][0]
        add = lambda x, label, do, **kw: button(surf, self.hits, offset, x, y, label, do, **kw)
        if not radio.scan_on:
            if not can_scan(FILTERS[self.filter][1]):
                text(surf, NO_SCAN.get(name, "Nothing here can be played or read."), (r.x + 12, r.y + 12), AMBER, 12, maxw=r.w - 24)
                return
            x = add(r.x + 8, f"Scan {name}" if self.filter else "Scan everything", self._scan, active=True)
            text(surf, "Press to start. It stops 5 seconds on each thing you can hear or read, then moves on.",
                 (x + 6, r.y + 12), DIM, 12, maxw=r.right - x - 14)
            return
        at, stop = radio.scanning, radio.scanning.get("stop")
        x = r.right - 8
        for label, do, show in (("Stop scanning", radio.back, True), ("Mute" if not radio.muted else "Unmute", radio.toggle_mute, True),
                                ("Open live view", lambda: self._open_stop(at), stop), ("Skip", radio.skip, stop)):
            if show:
                w = sp.font(13, True).size(label)[0] + 22
                x -= w
                add(x, label, do, w=w, col=(120, 42, 48) if label == "Stop scanning" else None)
                x -= 8
        left = r.x + 8
        if not stop:
            dot(surf, (left + 10, r.centery), BLUE if time.time() % 1 < 0.6 else GRID, 5)
            msg = f"Scanning {radio.job['name']}" + (f"   {at['mhz']:.1f} MHz   {signals.service_at(at['mhz']).label}" if at else "...")
            text(surf, msg, (left + 24, r.y + 11), FG, 14, maxw=x - left - 30)
            return
        held = stop["held"]
        left = add(left, "Continue scanning" if held else "Stay on this", lambda: radio.hold_scan(not held), active=True, w=150)
        sig = next((s for s in radio.signals() if abs(s["freq_mhz"] - stop["mhz"]) < 0.006), None) or signals.spot(stop["mhz"])
        left += 6 + text(surf, f"{stop['mhz']:.4f}".rstrip("0").rstrip(".") + " MHz", (left + 6, r.y + 10), FG, 16, True) + 12
        when = "staying here" if held else f"next in {stop['left']:.0f} s"
        tail = when if radio.live.get("sound") != "none" or stop["mode"] in ("ism", "adsb") else when + "   (no speaker found)"
        w = sp.font(12).size(tail)[0]
        if x - left > w + 60:
            text(surf, sig["name"] or sig["what"], (left, r.y + 12), sp.kind_col(sig["kind"]), 13, True, maxw=x - left - w - 20)
            text(surf, tail, (x - 4, r.y + 12), GREEN if held else DIM, 12, right=True)

    def _open_stop(self, at):
        s = next((s for s in self.svc.radio.signals() if abs(s["freq_mhz"] - at["mhz"]) < 0.006), None)
        self.open_signal(self.svc, s or signals.spot(at["mhz"]))

    def _set_filter(self, i):
        self.filter, self.zoom = i, FILTERS[i][2] or FULL
        self.scroll["rtl"] = 0

    def _go(self, mhz):
        """Centre the chart there, keeping its zoom. When it shows everything, zoom in on that part first."""
        k = math.sqrt(self.zoom[1] / self.zoom[0])
        most = math.sqrt(FULL[1] / FULL[0])
        if k > most ** 0.95:
            k = most ** (1 / 6)
        f = max(FULL[0] * k, min(FULL[1] / k, mhz))
        self.zoom = (max(FULL[0], f / k), min(FULL[1], f * k))

    def _step(self, n):
        lo, hi = self.zoom
        self._go(math.sqrt(lo * hi) * (hi / lo) ** (0.25 * n))

    def _zoom(self, axis, steps, x):
        """Mouse wheel over the chart: zoom around the pointer."""
        f = axis.mhz(x)
        lo, hi = self.zoom
        k = 0.8 ** steps
        if axis.log:
            lo, hi = f * (lo / f) ** k, f * (hi / f) ** k
        else:
            lo, hi = f - (f - lo) * k, f + (hi - f) * k
        if hi - lo >= 1:
            self.zoom = (max(FULL[0], lo), min(FULL[1], hi))

    # -- drawing -------------------------------------------------------------
    def draw(self, surf, svc, offset, state, history, scale=1.0):
        self.hits, self.wheels, self.svc, self.scale = [], [], svc, scale
        self.state, self.history = state, history
        self.box_hit = pygame.Rect(0, 0, 0, 0)
        labels = bool(state["labels"])
        if self.viewing and svc.radio.job is None:       # switched off meanwhile
            self.viewing = False
        if self.viewing:
            self.viewer.wheels = []
            self.viewer.draw(surf, svc, offset, self.hits, scale, self.leave)
            self.wheels, self.origin = self.viewer.wheels, offset
            return
        W, H = surf.get_size()
        lights = {s["id"]: s for s in svc.sensors()}
        x = 10
        for key, name in PAGES:
            r = pygame.Rect(x, 8, 132, 30)
            sel = self.page == key
            pygame.draw.rect(surf, (36, 66, 92) if sel else PANEL, r, border_radius=6)
            pygame.draw.rect(surf, BLUE if sel else GRID, r, 1, border_radius=6)
            s = lights.get({"wifi": "esp", "ble": "esp"}.get(key, key))
            if s:
                dot(surf, (r.x + 15, r.centery), LIGHT[s["state"]], 5)
            text(surf, name, (r.x + (26 if s else 14), r.y + 7), FG if sel else DIM, 14, True)
            self.hits.append((r.move(offset), lambda _p, k=key: self.show(k)))
            x += 138
        button(surf, self.hits, offset, W - 112, 9, "Labels: on" if labels else "Labels: off",
               lambda: state.__setitem__("labels", not labels), active=labels, w=102)
        nets, talk, ble = self.all_lists = current_lists(svc, state.mine_set())
        body = pygame.Rect(8, 46, W - 16, H - 54)
        if self.page == "rtl":
            self._rtl(surf, svc, body, offset, labels, lights["rtl"])
        elif self.page == "wifi":
            self._wifi(surf, svc, body, offset, labels, lights["esp"], nets, talk)
        elif self.page == "ble":
            self._ble(surf, body, offset, labels, lights["esp"], ble, history)
        elif self.page == "cc":
            self._cc(surf, svc, body, lights["cc"])
        else:
            self._recordings(surf, svc, body, offset)
        if self.sel:
            self._details(surf, offset, state, history, nets, talk, ble)
        else:
            self.current_view = None

    def _far(self, r, kind):
        """Likely distance in feet (nearest, farthest)."""
        kind = "drone" if r.get("kind") == "drone" and kind == "wifi" else kind
        return ranging.feet(ranging.steady(self.history.device_series(r["key"]), r["rssi"]), kind,
                            *ranging.measured(r, self.state["at_3ft"]))

    # -- a list with columns --------------------------------------------------
    def _table(self, surf, rect, name, cols, rows, offset, empty, sort=None, tools=()):
        """cols: (title, width share, sort key or None); rows: (cells [(text, colour)], do, badge or None).
        tools: (label, do(row number)) small buttons after the badge."""
        r = pygame.Rect(rect)
        total = sum(c[1] for c in cols)
        xs, x = [], float(r.x)
        for title, share, key in cols:
            w = (r.w - 14) * share / total
            xs.append((int(x), int(w) - 10))
            on = sort is not None and key == sort
            text(surf, title + (" v" if on else ""), (int(x), r.y), FG if on else DIM, 12, on, maxw=int(w) - 6)
            if key:
                self.hits.append((pygame.Rect(int(x), r.y - 2, int(w), 17).move(offset),
                                  lambda _p, k=key: setattr(self, "sort", k)))
            x += w
        area = pygame.Rect(r.x, r.y + 19, r.w, r.bottom - r.y - 19)
        if not rows:
            for i, ln in enumerate(wrap(empty, area.w, 13)):
                text(surf, ln, (area.x, area.y + 4 + 17 * i), DIM, 13)
            return
        fit = max(1, area.h // ROW)
        top = self.scroll[name] = max(0, min(self.scroll.get(name, 0), len(rows) - fit))
        mouse = sp.mouse_in(offset, self.scale)
        for i, (cells, do, badge) in enumerate(rows[top:top + fit]):
            y = area.y + i * ROW
            line = pygame.Rect(area.x - 4, y, area.w - 8, ROW)
            if line.collidepoint(mouse) and not self.sel:
                pygame.draw.rect(surf, (36, 44, 54), line, border_radius=4)
            for (cx, cw), (s, col) in zip(xs, cells):
                text(surf, s, (cx, y + 2), col, 13, maxw=cw)
            if badge:
                bx, bw = xs[-1]
                b = pygame.Rect(bx, y + 2, min(72, bw + 6), ROW - 4)
                pygame.draw.rect(surf, (20, 70, 80) if badge != "LOOK" else GRID, b, border_radius=4)
                text(surf, badge, (b.centerx, b.y + 1), CYAN if badge != "LOOK" else DIM, 11, True, center=True)
            self.hits.append((line.move(offset), lambda _p, d=do: d()))
            for k, (label, act) in enumerate(tools):
                b = pygame.Rect(xs[-1][0] + 80 + 72 * k, y + 2, 66, ROW - 4)
                pygame.draw.rect(surf, (90, 40, 46) if label == "DELETE" else GRID, b, border_radius=4)
                text(surf, label, (b.centerx, b.y + 1), FG, 11, True, center=True)
                self.hits.append((b.move(offset), lambda _p, act=act, i=i: act(top + i)))
        if len(rows) > fit:
            bar = pygame.Rect(area.right - 7, area.y, 4, fit * ROW)
            pygame.draw.rect(surf, GRID, bar, border_radius=2)
            h = max(16, bar.h * fit // len(rows))
            pygame.draw.rect(surf, DIM, (bar.x, bar.y + (bar.h - h) * top // (len(rows) - fit), 4, h), border_radius=2)
            self.wheels.append((area.move(offset), lambda n, _p: self.scroll.__setitem__(name, top - 3 * n)))

    # -- RTL-SDR ------------------------------------------------------------------
    def _rtl(self, surf, svc, body, offset, labels, light):
        x = body.x
        sigs = svc.radio.signals()
        for i, (name, kinds, _z) in enumerate(FILTERS):
            n = sum(1 for s in sigs if not kinds or s["kind"] in kinds)
            x = button(surf, self.hits, offset, x, body.y, f"{name} {n}" if n else name,
                       lambda i=i: self._category(i), active=self.filter == i)
        kinds = FILTERS[self.filter][1]
        sigs = [s for s in sigs if not kinds or s["kind"] in kinds]
        ch = max(190, body.h * 38 // 100)
        box = pygame.Rect(body.x, body.y + 36, body.w, ch)
        panel(surf, box)
        head = 46 if labels else 22
        plot = pygame.Rect(box.x + 10, box.y + 6 + head, box.w - 20, ch - head - 46)
        mouse = sp.mouse_in(offset, self.scale)
        self.bar.follow(mouse, self._go)
        if self.zoom != (FILTERS[self.filter][2] or FULL):
            button(surf, self.hits, offset, body.right - 100, body.y, "Reset zoom",
                   lambda: self._set_filter(self.filter), col=(80, 66, 30), w=100)
        lo, hi = self.zoom
        ax = sp.Axis(plot.x, plot.w, lo, hi, log=hi / lo > 8)
        sp.frame(surf, plot, ax, 50)
        if labels:
            sp.bands(surf, plot, ax, box.y + 6)
        else:
            text(surf, light["line"], (plot.x, box.y + 7), LIGHT[light["state"]], 12)
        sp.trace(surf, plot, ax, svc.radio.above, 50, coloured=labels)
        last = -99
        if labels and hi - lo < 60:                  # room for names on the chart itself
            for s in sigs:
                px = ax.px(s["freq_mhz"])
                if s["name"] and plot.x + 30 < px < plot.right - 30 and px - last > 64:
                    text(surf, s["name"], (int(px), plot.y + 4), FG, 11, True, center=True, maxw=62)
                    last = px
        m = sp.mouse_in(offset, self.scale)
        if plot.collidepoint(m):
            s = sp.pick(sigs, ax, m[0])
            sp.cursor(surf, plot, ax, m, [f"{s['freq_mhz']:.3f} MHz  {s['name'] or s['what']}", "click: open   wheel: zoom"])
        ox = offset[0]

        def pick(pos):
            self.open_signal(svc, sp.pick(sigs, ax, pos[0] - ox))
        self.hits.append((plot.move(offset), pick))
        self.wheels.append((plot.move(offset), lambda n, pos: self._zoom(ax, n, pos[0] - ox)))
        self.bar.draw(surf, (plot.x, plot.bottom + 20, plot.w, sp.ScrollBar.H), lo, hi, FULL, mouse, offset, self.hits,
                      self.wheels, self._go, self._step)

        now = time.time()
        if self.sort == "above_floor_db":
            sigs = sorted(sigs, key=lambda s: -(s["above_floor_db"] or 0))
        rows = []
        for s in sigs:
            word, acol = ACCESS[s["access"]]
            db, width = s["above_floor_db"], s["width_mhz"]
            rows.append(([(f"{s['freq_mhz']:.4f}", FG), (s["name"] or "-", CYAN if s["name"] else DIM),
                          (s["what"], sp.kind_col(s["kind"])),
                          (f"{width:.1f} MHz" if width >= 1 else f"{width * 1000:.0f} kHz", DIM),
                          (f"+{db:.0f} dB" if db is not None else "-", GREEN if (db or 0) >= 25 else FG),
                          (word, acol), (fmt_age(max(0, now - s["seen"])) + " ago", DIM), ("", DIM)],
                         lambda s=s: self.open_signal(svc, s), ACTION[s["mode"]]))
        at = svc.radio.scanning
        if svc.radio.scan_on and at and lo <= at["mhz"] <= hi:              # where the scanner is
            px, col2 = int(ax.px(at["mhz"])), GREEN if at.get("stop") else BLUE
            pygame.draw.line(surf, col2, (px, plot.y), (px, plot.bottom), 2)
            pygame.draw.polygon(surf, col2, [(px - 6, plot.y), (px + 6, plot.y), (px, plot.y + 8)])
        self._scan_bar(surf, svc.radio, pygame.Rect(body.x, box.bottom + 8, body.w, 38), offset)
        y = box.bottom + 56
        empty = (f"The RTL-SDR isn't listening ({light['line']}). Its switch is on RF SPECTRUM." if light["state"] != "on"
                 else "Nothing of this kind heard yet." if svc.radio.sweeps else
                 "Nothing here yet. The first sweep takes about 35 s.")
        self._table(surf, (body.x + 8, y, body.w - 8, body.bottom - y), "rtl",
                    [("Frequency, MHz", 11, "freq_mhz"), ("Name", 22, None), ("What it is", 27, None), ("Width", 8, None),
                     ("Strength", 8, "above_floor_db"), ("Encrypted?", 15, None), ("Heard", 8, None), ("", 8, None)],
                    rows, offset, empty, sort=self.sort)

    # -- ESP32 Wi-Fi ----------------------------------------------------------------
    @staticmethod
    def _waiting(light):
        return "Listening: the first list arrives within about 5 s." if light["state"] == "on" else \
            f"The ESP32 kit isn't listening ({light['line']}). Plug it into USB, and check its switch on RF SPECTRUM."

    def _wifi(self, surf, svc, body, offset, labels, light, nets, talk):
        ch = max(190, body.h * 36 // 100)
        busy = {c["channel"]: c["busy_pct"] for c in ((svc.snapshot().get("wifi") or {}).get("channels") or [])}
        inner = panel(surf, (body.x, body.y, body.w, ch), "2.4 GHz Wi-Fi: each network on its channel",
                      "click a channel to show only that one")
        plot = pygame.Rect(inner.x, inner.y, inner.w, inner.h - 30)
        ax = sp.Axis(plot.x, plot.w, 2399, 2485)
        sp.frame(surf, plot, ax, 70, marks=False, unit=False)
        pal = [(70, 205, 130), (90, 170, 245), (235, 180, 60), (180, 130, 240), (235, 110, 120), (80, 210, 220)]
        named = []                                   # where names already are, so they don't overlap
        for g in sorted(nets, key=lambda g: -g["rssi"]):
            col = MINE_COL if g["mine"] else KIND_COL.get(g["kind"]) or pal[sum(map(ord, g["key"])) % len(pal)]
            for c in g["channels"]:
                if c not in sp.CHANNEL_MHZ:
                    continue
                sp.hump(surf, plot, ax, sp.CHANNEL_MHZ[c], 20, g["rssi"] + 100, 70, col, fill=False)
                if labels and g["ssid"] and c == g["channel"] and g["rssi"] > -80:
                    y = plot.bottom - int((g["rssi"] + 100) / 70 * (plot.h - 4)) - 13
                    spot = pygame.Rect(int(ax.px(sp.CHANNEL_MHZ[c])) - 62, max(plot.y, y), 124, 13)
                    while spot.collidelist(named) >= 0:
                        spot.y += 13
                    if spot.bottom < plot.bottom:
                        named.append(spot)
                        text(surf, g["ssid"], (spot.centerx, spot.y), col, 11, center=True, maxw=120)
        step = ax.px(2405) - ax.px(2400)
        for c, f in sp.CHANNEL_MHZ.items():
            x, on, b = int(ax.px(f)), self.channel == c, busy.get(c)
            text(surf, f"ch {c}", (x, plot.bottom + 2), AMBER if on else FG, 12, on, center=True)
            text(surf, f"{b:.0f}% busy" if b is not None else f"{f}", (x, plot.bottom + 16), DIM, 10,
                 center=True)
            self.hits.append((pygame.Rect(x - step // 2, plot.y, step, plot.h + 30).move(offset),
                              lambda _p, c=c: setattr(self, "channel", None if self.channel == c else c)))
        if self.channel:
            nets = [g for g in nets if self.channel in g["channels"]]
            talk = [t for t in talk if t["channel"] == self.channel]
        y = body.y + ch + 10
        lw = body.w * 64 // 100
        only = f" on channel {self.channel}  (click the channel again for all)" if self.channel else ""
        text(surf, f"Networks{only}", (body.x + 8, y), FG, 14, True)
        rows = [([(", ".join(map(str, g["channels"])), FG), (str(sp.CHANNEL_MHZ.get(g["channel"], "")), DIM),
                  (g["ssid"] or "(hidden)", MINE_COL if g["mine"] else KIND_COL.get(g["kind"], FG)),
                  (f"{g['rssi']} dBm", _sig_col(g["rssi"])), (ranging.words(self._far(g, "wifi")), FG),
                  ("encrypted" if g["secured"] else "NOT encrypted", DIM if g["secured"] else AMBER),
                  (g["bssids"][0] + (f"  +{g['aps'] - 1}" if g["aps"] > 1 else ""), DIM), (g["vendor"] or g["what"], DIM)],
                 lambda g=g: setattr(self, "sel", ("wifi", g["key"])), None) for g in nets]
        self._table(surf, (body.x + 8, y + 22, lw - 16, body.bottom - y - 22), "wifi",
                    [("Channel", 8, None), ("MHz", 7, None), ("Name", 20, None), ("Signal", 10, None),
                     ("Distance?", 13, None), ("Security", 15, None), ("Address", 19, None), ("Maker", 11, None)], rows, offset, self._waiting(light))
        x = body.x + lw + 8
        text(surf, "Who is using the airtime", (x, y), FG, 14, True)
        if "download" in svc.vendor_status or "fail" in svc.vendor_status:
            if "downloading" in svc.vendor_status:
                text(surf, "getting maker names...", (body.right, y + 1), DIM, 12, right=True)
            else:
                button(surf, self.hits, offset, body.right - 164, y - 7, "Download maker names", svc.download_vendors,
                       w=164)
        rows = [([(f"{t['busy_pct']:.1f}%", RED if t["busy_pct"] >= 20 else AMBER if t["busy_pct"] >= 5 else GREEN),
                  (f"ch {t['channel']}", DIM), (t["network"] or t["vendor"] or "unknown", MINE_COL if t["mine"] else FG),
                  (t["mac"], DIM)], lambda t=t: setattr(self, "sel", ("talker", t["key"])), None) for t in talk]
        self._table(surf, (x, y + 22, body.right - x, body.bottom - y - 22), "talk",
                    [("Airtime", 15, None), ("", 11, None), ("Device", 34, None), ("Address", 36, None)], rows, offset,
                    "Listening..." if light["state"] == "on" else "")

    # -- ESP32 Bluetooth ---------------------------------------------------------------
    def _ble(self, surf, body, offset, labels, light, ble, history):
        ch = max(170, body.h * 30 // 100)
        inner = panel(surf, (body.x, body.y, body.w, ch), "Bluetooth: every device by how strong it is",
                      "they announce themselves on 2402, 2426 and 2480 MHz")
        plot = pygame.Rect(inner.x, inner.y, inner.w, inner.h - 18)
        ax = sp.Axis(plot.x, plot.w, -100, -30)
        sp.frame(surf, plot, ax, 70, marks=False, unit=False)
        for v in range(-100, -29, 10):
            text(surf, f"{v} dBm" + (" (far)" if v == -100 else " (near)" if v == -30 else ""),
                 (min(plot.right - 42, max(plot.x + 42, int(ax.px(v)))), plot.bottom + 3), DIM, 11, center=True)
        stack: dict[int, int] = {}
        for d in sorted(ble, key=lambda d: d["kind"] not in ("drone", "tracker")):
            x = int(ax.px(max(-99, min(-31, d["rssi"])))) // 12 * 12
            k = stack[x] = stack.get(x, 0) + 1
            if k * 9 < plot.h - 4:
                col = MINE_COL if d["mine"] else KIND_COL.get(d["kind"], sp.SENSOR_COL["ble"])
                pygame.draw.circle(surf, col, (x + 6, plot.bottom - k * 9 + 3), 4)
        if labels:
            lx = plot.x + 8
            for c, n in ((CYAN, "drone"), (AMBER, "tracker"), (sp.SENSOR_COL["ble"], "phones, PCs, wearables...")):
                lx = sp.bar_label(surf, lx, plot.y + 2, c, n)
        y = body.y + ch + 12
        rows = []
        for d in ble:
            here, mine = history.present_for(d["key"]), d["mine"]
            rows.append(([(f"{d['rssi']} dBm", MINE_COL if mine else _sig_col(d["rssi"])),
                          (ranging.words(self._far(d, "ble")) + (" *" if ranging.measured(d, self.state["at_3ft"])[0] is not None else ""),
                           MINE_COL if mine else FG),
                          (d.get("name") or "-", MINE_COL if mine else FG if d.get("name") else DIM),
                          (d["what"], MINE_COL if mine else KIND_COL.get(d["kind"], FG)), (d["maker"] or "-", DIM),
                          (d["mac"], DIM), (fmt_age(here) if here else "-", DIM)],
                         lambda d=d: setattr(self, "sel", ("ble", d["key"])), None))
        self._table(surf, (body.x + 8, y, body.w - 8, body.bottom - y), "ble",
                    [("Signal", 9, None), ("Distance?", 11, None), ("Name", 18, None), ("What it is", 29, None), ("Maker", 16, None),
                     ("Address", 16, None), ("Here for", 8, None)], rows, offset, self._waiting(light))

    # -- CC2500 ----------------------------------------------------------------------------
    @staticmethod
    def _cc(surf, svc, body, light):
        snap = svc.snapshot()
        inner = panel(surf, body, "Raw 2.4 GHz spectrum (CC2500)", light["line"])
        if light["state"] != "on" or not snap.get("sweeps"):
            msg = ("The CC2500 is a small radio that wires onto the ESP32. It shows everything in 2.4 GHz, including "
                   "things that aren't Wi-Fi or Bluetooth: analog video, cordless gear, microwave ovens. ")
            msg += "It isn't fitted yet: the part and its wiring are in rf_survey/PARTS.md." \
                if light["state"] == "absent" else light["line"]
            for i, ln in enumerate(wrap(msg, min(inner.w, 640), 14)):
                text(surf, ln, (inner.x, inner.y + 10 + 20 * i), DIM, 14)
            return
        plot = pygame.Rect(inner.x, inner.y, inner.w, inner.h - 22)
        ax = sp.Axis(plot.x, plot.w, snap["start_mhz"], snap["start_mhz"] + len(snap["max_dbm"]))
        sp.frame(surf, plot, ax, 80, unit=False)
        for vals, col in ((snap["max_dbm"], sp.SENSOR_COL["cc"]), (snap["avg_dbm"], BLUE)):
            pts = [(ax.px(snap["start_mhz"] + i), plot.bottom - 1 - max(0, min(80, v + 110)) / 80 * (plot.h - 1))
                   for i, v in enumerate(vals) if v is not None]
            if len(pts) > 1:
                pygame.draw.lines(surf, col, False, pts, 2)

    # -- recordings ---------------------------------------------------------------------------
    def _recordings(self, surf, svc, body, offset):
        if time.monotonic() - self._recs_t > 2:
            self._recs, self._recs_t = recordings(), time.monotonic()
        text(surf, "Saved captures: open one and tune to any signal inside it", (body.x + 8, body.y + 8), FG, 15, True)
        button(surf, self.hits, offset, body.right - 110, body.y, "Show files", open_folder, w=110)

        def go(rec):
            self.viewing = True
            self.viewer.open_recording(svc.radio, rec)
        rows = [([(r["started"], FG), (f"{r['freq_mhz']:.3f}", FG), (r.get("label") or "-", CYAN),
                  (f"{r['seconds']:.0f} s", DIM), (f"{r['size'] / 1e6:.0f} MB", DIM),
                  ("yes (WAV)" if r["wav"] else "-", DIM), ("", DIM)], lambda r=r: go(r), "OPEN") for r in self._recs]
        self._table(surf, (body.x + 8, body.y + 42, body.w - 8, body.h - 42), "rec",
                    [("Recorded", 18, None), ("MHz", 9, None), ("Name", 34, None), ("Length", 8, None), ("Size", 9, None),
                     ("Sound file", 10, None), ("", 21, None)], rows, offset,
                    "Nothing recorded yet. Open a signal on the RTL-SDR page and press Start recording.",
                    tools=(("RENAME", lambda i: self._dialog("rename", self._recs[i])),
                           ("DELETE", lambda i: self._dialog("delete", self._recs[i]))))
        if self.dialog:
            self._draw_dialog(surf, offset)

    def _draw_dialog(self, surf, offset):
        d, (W, H) = self.dialog, surf.get_size()
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        surf.blit(shade, (0, 0))
        box = pygame.Rect(W // 2 - 260, H // 2 - 100, 520, 178)
        pygame.draw.rect(surf, PANEL, box, border_radius=10)
        pygame.draw.rect(surf, BLUE, box, 1, border_radius=10)
        self.wheels = []
        self.hits = [(surf.get_rect().move(offset), lambda _p: None)]         # nothing behind it can be clicked
        x, y, rec = box.x + 20, box.y + 16, d["rec"]
        if d["do"] == "rename":
            text(surf, "Rename recording", (x, y), FG, 18, True)
            field = pygame.Rect(x, y + 36, box.w - 40, 30)
            pygame.draw.rect(surf, BG, field, border_radius=5)
            pygame.draw.rect(surf, BLUE, field, 1, border_radius=5)
            shown = d["text"]
            while shown and sp.font(15).size(shown)[0] > field.w - 24:        # keep the end in view
                shown = shown[1:]
            if d.get("fresh") and shown:                                      # typing replaces it
                pygame.draw.rect(surf, (36, 66, 92), (field.x + 6, field.y + 5, sp.font(15).size(shown)[0] + 4, 20))
            w = text(surf, shown, (field.x + 8, field.y + 7), FG, 15)
            if time.time() % 1 < 0.6:
                pygame.draw.line(surf, FG, (field.x + 10 + w, field.y + 6), (field.x + 10 + w, field.y + 23))
            note, go = "Renames the files in the RF Recordings folder too.", "Rename"
        else:
            text(surf, "Delete this recording?", (x, y), FG, 18, True)
            text(surf, f"{rec.get('label') or '-'}   {rec['started']}   {rec['size'] / 1e6:,.0f} MB", (x, y + 40), CYAN, 14,
                 maxw=box.w - 40)
            note, go = "It goes to the Recycle Bin. Empty that to free the space.", "Delete"
        text(surf, d["error"] or note, (x, y + 78), RED if d["error"] else DIM, 12, maxw=box.w - 40)
        bx = button(surf, self.hits, offset, x, box.bottom - 44, go, self._apply, active=go == "Rename",
                    col=(170, 40, 48) if go == "Delete" else None, w=100)
        button(surf, self.hits, offset, bx, box.bottom - 44, "Cancel", lambda: self._dialog(None), w=100)

    def _details(self, surf, offset, state, history, nets, talk, ble):
        kind, key = self.sel
        src = dict(zip(("wifi", "talker", "ble"), self.all_lists))[kind]
        item = next((r for r in src if r["key"] == key), None)
        W, H = surf.get_size()
        bw, bh = min(680, W - 80), min(500, H - 40)
        box = pygame.Rect((W - bw) // 2, (H - bh) // 2, bw, bh)
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        surf.blit(shade, (0, 0))
        pygame.draw.rect(surf, PANEL, box, border_radius=10)
        pygame.draw.rect(surf, BLUE, box, 1, border_radius=10)
        self.box_hit = box.move(offset)
        x, y = box.x + 18, box.y + 14
        series = history.device_series(key)
        now = time.time()
        if kind == "wifi":
            title = (item["ssid"] or "(hidden network)") if item else key[5:]
        elif kind == "talker":
            title = (f"network \"{item['network']}\"" if item and item["network"] else
                     (item["vendor"] if item and item["vendor"] else "Wi-Fi transmitter")) if item else key[4:]
        else:
            title = (item["what"] + (f' "{item["name"]}"' if item.get("name") else "")) if item else key[4:]
        col = KIND_COL.get(item["kind"], FG) if item and "kind" in item else FG
        text(surf, title, (x, y), col, 20, True, maxw=bw - 36)
        y += 30
        lines = []
        if item is None:
            lines.append(("status", "not heard in the last minute or two"))
        elif kind == "wifi":
            lines += [("what it is", item["what"]),
                      ("maker", item["vendor"] or "unknown"),
                      ("security", "secured (WPA)" if item["secured"] else "OPEN - no password"),
                      ("channels", ", ".join(f"{c} ({sp.CHANNEL_MHZ.get(c, '?')} MHz)" for c in item["channels"][:5])),
                      ("access points", f"{item['aps']}: " + "  ".join(item["bssids"][:4]) +
                       (" ..." if item["aps"] > 4 else ""))]
        elif kind == "talker":
            lines += [("address", item["mac"]), ("maker", item["vendor"] or "unknown"),
                      ("channel", f"{item['channel']}, {item['busy_pct']:.1f}% of its airtime"),
                      ("frames", f"{item['frames']} in its last 200 ms visit")]
        else:
            lines += [("type", item["what"]), ("maker", item["maker"] or "unknown"), ("address", item["mac"]),
                      ("services", ", ".join(f"{u:04X}" for u in item.get("svcs", [])) or "-")]
        vals = [r for _, r in series]
        if vals:
            lines.append(("signal", f"now {vals[-1]} dBm, range {min(vals)} to {max(vals)} dBm"))
        if item is not None:
            known = key in state["at_3ft"]
            lines.append(("distance", f"about {ranging.words(self._far(item, kind))}" +
                          ("  (measured at 3 ft)" if known else "  (one like it was measured at 3 ft)"
                           if ranging.measured(item, state["at_3ft"])[0] is not None else "  (rough guess: walls count as distance)")))
        here = history.present_for(key, now)
        if here:
            lines.append(("heard for", fmt_age(here) + " (this session, continuously)"))
        for lab, val in lines:
            text(surf, lab, (x, y), DIM, 13)
            text(surf, val, (x + 120, y), FG, 13, maxw=bw - 150)
            y += 18
        # encrypted or not, and why
        v = {"wifi": viewable.for_network, "ble": viewable.for_ble, "talker": viewable.for_talker}[kind](item) if item \
            else viewable.View(False, "")
        self.current_view = v
        if item is not None and item.get("kind") == "drone":
            word, vcol, why = ("OPEN" if v.can else "PRIVATE"), (GREEN if v.can else AMBER), v.how
        elif kind == "ble":
            word, vcol, why = "ANNOUNCEMENT OPEN, CONNECTION ENCRYPTED", AMBER, signals.BLE_WHY
        elif kind == "talker":
            word, vcol, why = "USUALLY ENCRYPTED", AMBER, v.how or signals.WIFI_WHY[True]
        else:
            sec = item["secured"] if item else True
            word, vcol, why = ("ENCRYPTED" if sec else "NOT ENCRYPTED"), (RED if sec else AMBER), signals.WIFI_WHY[sec]
        y += 6
        lines_v = wrap(why, bw - 60, 12)
        vr = pygame.Rect(x - 6, y - 4, bw - 24, 28 + len(lines_v) * 15)
        pygame.draw.rect(surf, (30, 35, 41), vr, border_radius=6)
        pygame.draw.rect(surf, vcol, (vr.x, vr.y + 6, 3, vr.h - 12))
        text(surf, word, (x + 6, y + 2), vcol, 13, True)
        for i, ln in enumerate(lines_v):
            text(surf, ln, (x + 6, y + 20 + i * 15), FG, 12)
        y = vr.bottom + 4
        # signal over the last 10 minutes
        chart = pygame.Rect(x, y + 8, bw - 36, max(40, box.bottom - y - 64))
        pygame.draw.rect(surf, BG, chart, border_radius=6)
        text(surf, "signal, last 10 min (higher = closer / stronger)", (chart.x + 8, chart.y + 4), DIM, 11)
        if len(series) >= 2:
            t0 = now - 600
            pts = [None] * 300
            for t, r in series:
                i = int((t - t0) / 2)
                if 0 <= i < 300:
                    pts[i] = r
            sparkline(surf, chart.inflate(-16, -24).move(0, 6), pts, -100, -30, col if col != FG else BLUE)
            text(surf, "-30", (chart.right - 6, chart.y + 4), DIM, 10, right=True)
            text(surf, "-100 dBm", (chart.right - 6, chart.bottom - 14), DIM, 10, right=True)
        else:
            text(surf, "collecting... (a point every 2 s)", (chart.centerx, chart.centery), DIM, 12, center=True)
        by = box.bottom - 42
        bx = x
        if v.action:
            self.view_btn.label = v.label
            bx = self.view_btn.draw(surf, (bx, by), offset, active=True) + 10
        self.mine_btn.label = "Not mine" if state.is_mine(key) else "Mark as mine"
        bx = self.mine_btn.draw(surf, (bx, by), offset, active=state.is_mine(key)) + 10
        self.near_type = ranging.type_key(item) if item else ""
        self.near_now = ranging.steady(series, item["rssi"], now, 10) if item else None
        if item:
            self.near_btn.label = "Clear 3 ft measurement" if key in state["at_3ft"] else "It's 3 ft away now"
            bx = self.near_btn.draw(surf, (bx, by), offset) + 10
        self.close_btn.draw(surf, (bx, by), offset)
        text(surf, "Esc to close", (box.right - 18, by + 7), DIM, 12, right=True)
