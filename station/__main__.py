"""UAS Ground Station - one window for the sensors now, and the aircraft later.

Run from the repo root:   python -m station
                          python -m station --tab rf
Modules:
  RF SPECTRUM  the overview: a light and a switch for each sensor, one chart of everything on the air,
               and how much of each kind is around. Listening starts by itself.
  RF IDENTIFY  a page per sensor: its chart and a list of names, exact frequencies and addresses.
               Click a signal to hear, read or look at it live, see whether it's encrypted, and record it.
  DETECT       Remote ID drones and ADS-B aircraft on one map
  FLY, VIDEO   (right side) for when an aircraft is built: flying, and its video feeds

Flying keys work only on FLY (Backspace disarms everywhere). On VIDEO, Tab / 1-9 / G / R / P / F / H
drive the video. On the charts the mouse wheel zooms, and in lists it scrolls.

The strip at the bottom shows the sensors on every module. Alerts (drones, trackers that stay close,
busy channels) pop up at the top with a sound. Ctrl+M mutes them, Ctrl+= / Ctrl+- change the text size.
The module, labels, window size and devices marked as yours are remembered (station/config/ui_state.yaml).
"""

from __future__ import annotations
import argparse
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "rf_survey"))     # the rfsurvey package

import pygame
import yaml

from cockpit.model import load_models, load_keymap
from cockpit.inputengine import InputEngine
from cockpit.backends import make_backend, serial_port_of
from cockpit.backends.base import OfflineBackend
from cockpit.sticks import Sticks
from receiver.feeds import load_feeds
from receiver import view
from receiver.__main__ import Manager, REC_DIR, SNAP_DIR

from .adsb import AdsbClient
from .alerts import Alerts, LEVEL_COL
from .detect import draw_detect, RANGES
from .history import History
from .identify_tab import IdentifyView, current_lists, heard_now
from .fly import draw_fly
from .rf import LIGHT, RfService, draw_overview
from .state import UiState, SCALES
from .ui import BG, FG, DIM, GRID, GREEN, RED, AMBER, BLUE, PANEL, text, Button, dot, fmt_age

TABS = ["rf", "identify", "detect", "fly", "video"]
TAB_LABELS = {"rf": "RF SPECTRUM", "identify": "RF IDENTIFY", "detect": "DETECT", "fly": "FLY", "video": "VIDEO"}
FEED_LIST_W = 250
BAR_H = 38
STRIP_H = 24
BANNER_H = 32
OFF_COL = (90, 96, 104)
CYAN_COL = (80, 210, 220)
LOOP_HZ = 60
CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config")
VIDEO_KEYS = {pygame.K_TAB, pygame.K_g, pygame.K_r, pygame.K_p, pygame.K_f, pygame.K_h,
              *range(pygame.K_1, pygame.K_9 + 1)}


def load_config():
    with open(os.path.join(CONFIG_DIR, "station.yaml")) as f:
        cfg = yaml.safe_load(f) or {}
    local = os.path.join(CONFIG_DIR, "local.yaml")
    if os.path.exists(local):
        with open(local) as f:
            cfg.update(yaml.safe_load(f) or {})
    return cfg


def save_home(lat, lon):
    path = os.path.join(CONFIG_DIR, "local.yaml")
    data = {}
    if os.path.exists(path):
        with open(path) as f:
            data = yaml.safe_load(f) or {}
    data["home"] = {"lat": round(lat, 6), "lon": round(lon, 6)}
    with open(path, "w") as f:
        yaml.safe_dump(data, f)


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


class Station:
    def __init__(self, args):
        self.cfg = load_config()
        self.models, self.order, active = load_models()
        keymap = load_keymap()
        self.code2action = {pygame.key.key_code(str(k)): a for a, k in keymap.items()}
        self.mi = self.order.index(active)
        self.model = self.models[self.order[self.mi]]
        self.eng = InputEngine(self.model)
        self.held: set[str] = set()
        self.flash_msg, self.flash_until = "", 0.0
        self.backend = self._open_backend(self.model)
        self.sticks = Sticks()

        self.state = UiState()
        self.feeds, self.feed_order, vactive = load_feeds()
        self.vidx = self.feed_order.index(vactive)
        if 0 < (self.state["video_index"] or 0) < len(self.feed_order):
            self.vidx = self.state["video_index"]
        self.grid = bool(self.state["grid"])
        self.overlay = bool(self.state["overlay"])
        self.mgr = Manager(self.feeds, self.feed_order)

        saved_tab = self.state["tab"] if self.state["tab"] in TABS else None
        self.tab = args.tab or saved_tab or self.cfg.get("start_tab", "rf")
        self.scale = self.state["scale"] if self.state["scale"] in SCALES else 1.0
        self.eff_scale = 1.0          # what's actually used: never squeezes the layout below 1000x600
        self.history = History()
        self.alerts = Alerts()
        self.alerts.sound = bool(self.state["sound"])
        self.idv = IdentifyView()
        self.show_alerts = False
        self.strip_rects = {}
        self.banner_rect = pygame.Rect(0, 0, 0, 0)
        self.alert_box = pygame.Rect(0, 0, 0, 0)
        self.hits = []                 # (window rect, target) clickable things drawn this frame
        h = self.cfg.get("home")
        self.home = (float(h["lat"]), float(h["lon"])) if h and h.get("lat") is not None else None

        sc = self.cfg.get("scanner") or {}
        flight_ports = {p for m in self.models.values() if (p := serial_port_of(m.backend, m.backend_opts))}
        self.rf = RfService(sc.get("port"), lambda: flight_ports) if sc.get("enabled", True) else None
        if self.rf:
            self.rf.radio.set_stereo(bool(self.state["stereo"]))
        ad = self.cfg.get("adsb") or {}
        self.adsb = AdsbClient(ad.get("host", "127.0.0.1"), int(ad.get("port", 30003))) \
            if ad.get("enabled", True) else None

        self.buttons = {
            "labels": Button("Labels: on", "labels"),
            "rf_reset": Button("Clear", "rf_reset"),
            "survey": Button("Full survey + report", "survey"),
            "home_own": Button("Home = my aircraft", "home_own"),
            "range": Button("Range", "range"),
        }
        self.buttons["range"].value = self.state["range_m"] if self.state["range_m"] in RANGES else None
        self.tab_rects = {}
        self.quit_armed_at = 0.0
        self.fullscreen = False

    # -- helpers ---------------------------------------------------------
    def flash(self, msg, secs=3.0):
        self.flash_msg, self.flash_until = msg, time.time() + secs

    def _open_backend(self, model):
        try:
            be = make_backend(model.backend, **model.backend_opts)
            be.connect()
            return be
        except Exception as e:
            reason = str(e).splitlines()[0][:120] if str(e) else type(e).__name__
            if getattr(self, "tab", None) == "fly":
                self.flash(f"{model.name}: couldn't connect ({reason})", 8)
            try:
                be.close()
            except Exception:
                pass
            return OfflineBackend(reason, model.backend)

    def next_model(self):
        self.select_model((self.mi + 1) % len(self.order))

    def select_model(self, i):
        if i == self.mi:
            return
        self.eng.disarm()
        self.backend.send(self.eng.channels_us(), False)
        try:
            self.backend.close()
        except Exception:
            pass
        self.mi = i
        self.model = self.models[self.order[self.mi]]
        self.eng.set_model(self.model)
        self.eng.armed = False
        self.backend = self._open_backend(self.model)
        self.flash(f"aircraft: {self.model.name}")

    def do_action(self, action):
        """Discrete flight actions from keys or controller buttons."""
        if action == "arm_toggle":
            self.flash(self.eng.toggle_arm())
        elif action == "arm":
            if not self.eng.armed:
                self.flash(self.eng.toggle_arm())
        elif action == "disarm":
            self.eng.disarm()
            self.flash("DISARMED")
        elif action == "throttle_cut":
            self.eng.throttle_cut()
            self.flash("throttle cut")
        elif action in ("mode_1", "mode_2", "mode_3"):
            self.eng.set_mode(int(action[-1]))
        elif action == "band_24":
            self.backend.set_band(0)
            self.flash("band 2.4 GHz")
        elif action == "band_900":
            self.backend.set_band(1)
            self.flash("band 900 MHz")
        elif action == "model_next":
            self.next_model()
        else:
            return False
        return True

    def try_quit(self) -> bool:
        if not self.eng.armed:
            return True
        if time.time() - self.quit_armed_at < 3:
            return True
        self.quit_armed_at = time.time()
        self.flash("ARMED - disarm first (Backspace), or quit again within 3 s", 3)
        return False

    # -- input -----------------------------------------------------------
    def video_key(self, ev):
        key = self.feed_order[self.vidx]
        src = self.mgr.sources.get(key)
        if ev.key == pygame.K_TAB:
            self.vidx = (self.vidx + (-1 if ev.mod & pygame.KMOD_SHIFT else 1)) % len(self.feed_order)
            self.flash(f"feed: {self.feeds[self.feed_order[self.vidx]].name}")
        elif pygame.K_1 <= ev.key <= pygame.K_9:
            n = ev.key - pygame.K_1
            if n < len(self.feed_order):
                self.vidx, self.grid = n, False
                self.flash(f"feed: {self.feeds[self.feed_order[n]].name}")
        elif ev.key == pygame.K_g:
            self.grid = not self.grid
        elif ev.key == pygame.K_h:
            self.overlay = not self.overlay
        elif ev.key == pygame.K_f:
            self.fullscreen = not self.fullscreen
            pygame.display.set_mode((0, 0), pygame.FULLSCREEN) if self.fullscreen else \
                pygame.display.set_mode(tuple(self.state["window"]), pygame.RESIZABLE)
        elif ev.key == pygame.K_r and src:
            if src.recording:
                src.stop_recording()
                self.flash(f"recording stopped: {os.path.relpath(src.record_path, REPO)}")
            elif src.start_recording(os.path.join(REC_DIR, f"{key}_{_stamp()}.mkv")):
                self.flash("recording")
            else:
                self.flash("this source can't record")
        elif ev.key == pygame.K_p and src:
            fr = src.latest()
            if fr:
                os.makedirs(SNAP_DIR, exist_ok=True)
                path = os.path.join(SNAP_DIR, f"{key}_{_stamp()}.png")
                pygame.image.save(view.frame_surface(fr), path)
                self.flash(f"snapshot: {os.path.relpath(path, REPO)}")
            else:
                self.flash("no picture to snapshot")

    def click(self, pos):
        if self.show_alerts:
            for r, a in getattr(self, "alert_rows", []):
                if r.collidepoint(pos) and a.action:
                    self.show_alerts = False
                    self.perform(a.action, a.msg)
                    return
            if not self.alert_box.collidepoint(pos):
                self.show_alerts = False
            return
        if self.banner_rect.collidepoint(pos):
            a = self.alerts.banner()
            self.alerts.dismiss()
            if a is not None and a.action:
                self.perform(a.action, a.msg)
            return
        for name, r in self.strip_rects.items():
            if r.collidepoint(pos):
                self.strip_click(name)
                return
        for t, r in self.tab_rects.items():
            if r.collidepoint(pos):
                self.set_tab(t)
                return
        if self.tab == "identify" and self.rf:
            msg = self.idv.click(pos, self.state)
            if isinstance(msg, tuple):
                self.perform(msg[1])
                return
            if msg is not None:
                if msg:
                    self.flash(msg, 4)
                return
        for r, target in self.hits:
            if r.collidepoint(pos):
                if target[0] == "chart":
                    target = target[1](pos[0])
                if target:
                    self.click_target(target)
                return
        on_tab = {"rf": ("labels", "rf_reset", "survey"),
                  "detect": ("home_own", "range")}.get(self.tab, ())
        for name in on_tab:
            b = self.buttons[name]
            if not b.clicked(pos):
                continue
            if name == "labels":
                self.state["labels"] = not self.state["labels"]
            elif name == "rf_reset" and self.rf:
                self.rf.reset()
            elif name == "survey" and self.rf:
                self.flash(self.rf.open_full_survey(), 6)
            elif name == "home_own":
                t = self.backend.read_telemetry()
                if t.get("lat") is not None:
                    self.home = (t["lat"], t["lon"])
                    save_home(*self.home)
                    self.flash("home set to the aircraft's position (saved in station/config/local.yaml)")
                else:
                    self.flash("the selected aircraft has no GPS position")
            elif name == "range":
                b.value = RANGES[(RANGES.index(b.value) + 1) % len(RANGES)]
                self.state["range_m"] = b.value
            return

    def click_target(self, target):
        kind, val = target
        if kind == "sensor":
            self.flash(self.rf.toggle(val))
        elif kind == "signal":
            self.idv.open_signal(self.rf, val)
            self.set_tab("identify", keep=True)
        elif kind == "page":
            page, what = val
            if page == "drones":
                self.set_tab("detect")
            else:
                self.idv.show(page, what)
                self.set_tab("identify", keep=True)
        elif kind == "channel":
            self.idv.show("wifi", channel=val)
            self.set_tab("identify", keep=True)
        elif kind == "model":
            if self.eng.armed:
                self.flash("disarm first (Backspace) to change aircraft", 4)
            else:
                self.select_model(val)
        elif kind == "feed":
            self.vidx, self.grid = val, False
        elif kind == "grid":
            self.grid = not self.grid

    def perform(self, action, why=""):
        """What a VIEW button or an alert click does."""
        kind, val = action
        if kind == "video":
            if val in self.feed_order:
                self.vidx, self.grid = self.feed_order.index(val), False
            self.set_tab("video")
            feed = self.feeds.get(val)
            self.flash(f"showing {feed.name if feed else val}" + (f" - {why}" if why else ""), 8)
        elif kind == "detect":
            self.set_tab("detect")
        elif kind == "identify":
            self.idv.channel = None
            self.idv.open(val)
            self.set_tab("identify", keep=True)
        elif kind == "channel":
            self.click_target(("channel", val))

    def set_tab(self, t, keep=False):
        """Leaving the live viewer (or clicking RF IDENTIFY again) puts the radio back to hearing everything."""
        if not keep:
            self.idv.leave()
        self.tab = t
        self.held.clear()
        self.state["tab"] = t

    def strip_click(self, name):
        if name == "alerts":
            self.show_alerts = True
            self.alerts.read_all()
        elif name == "sound":
            self.toggle_sound()
        elif name == "scale":
            self.change_scale(+1, wrap=True)
        elif name in ("esp", "rtl", "cc"):
            self.set_tab("rf")
        elif name == "adsb":
            self.set_tab("detect")
        elif name == "video":
            self.set_tab("video")

    def toggle_sound(self):
        self.alerts.sound = not self.alerts.sound
        self.state["sound"] = self.alerts.sound
        self.flash("alert sound " + ("on" if self.alerts.sound else "muted (Ctrl+M)"))

    def change_scale(self, step, wrap=False):
        i = SCALES.index(self.scale) + step
        i = i % len(SCALES) if wrap else max(0, min(len(SCALES) - 1, i))
        self.scale = SCALES[i]
        self.state["scale"] = self.scale
        self.flash(f"text size {int(self.scale * 100)}%  (Ctrl+= / Ctrl+-)" +
                   ("  - make the window bigger or fullscreen (F on VIDEO) for the full size"
                    if self.scale > 1 and self.scale > self.eff_scale + 0.01 else ""), 5)

    def handle(self, ev) -> bool:
        if ev.type == pygame.QUIT:
            return not self.try_quit()
        if ev.type == pygame.VIDEORESIZE and not self.fullscreen:
            size = (max(1000, ev.w), max(640, ev.h))
            pygame.display.set_mode(size, pygame.RESIZABLE)
            self.state["window"] = list(size)
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.click((int(ev.pos[0] / self.eff_scale), int(ev.pos[1] / self.eff_scale)))
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            self.idv.release((int(ev.pos[0] / self.eff_scale), int(ev.pos[1] / self.eff_scale)))
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 3:
            if self.tab == "identify" and not self.show_alerts:
                self.idv.grab((int(ev.pos[0] / self.eff_scale), int(ev.pos[1] / self.eff_scale)))
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 3:
            self.idv.drop()
        elif ev.type == pygame.MOUSEWHEEL:
            if self.tab == "identify" and not self.show_alerts:
                m = pygame.mouse.get_pos()
                self.idv.wheel(ev.y, (int(m[0] / self.eff_scale), int(m[1] / self.eff_scale)))
        elif ev.type == pygame.KEYDOWN:
            if self.tab == "identify" and self.idv.typing and not self.eng.armed:
                self.idv.key(ev)
                return True
            if ev.mod & pygame.KMOD_CTRL:
                if ev.key == pygame.K_m:
                    self.toggle_sound()
                    return True
                if ev.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
                    self.change_scale(+1)
                    return True
                if ev.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                    self.change_scale(-1)
                    return True
            if ev.key == pygame.K_ESCAPE:
                if self.show_alerts:
                    self.show_alerts = False
                    return True
                if self.tab == "identify" and self.idv.escape():
                    return True
                return not self.try_quit()
            action = self.code2action.get(ev.key)
            if action == "model_next":                   # aircraft are picked with the mouse on FLY
                action = None
            if action == "disarm":                       # always, on every tab
                self.do_action("disarm")
                return True
            if self.tab == "video" and ev.key in VIDEO_KEYS:
                self.video_key(ev)
                return True
            if self.tab != "fly":                        # the other modules never fly anything
                return True
            if action and action != "quit" and not self.do_action(action):
                self.held.add(action)                    # momentary / throttle keys
        elif ev.type == pygame.KEYUP:
            action = self.code2action.get(ev.key)
            if action:
                self.held.discard(action)
        else:
            msg = self.sticks.handle_event(ev)
            if msg and msg.startswith("action:"):
                if self.tab == "fly" or msg == "action:disarm":
                    self.do_action(msg[7:])
            elif msg:
                self.flash(msg, 5)
        return True

    # -- frame -----------------------------------------------------------
    def fly_step(self, dt):
        sw = self.sticks.arm_switch()
        if sw and (self.tab == "fly" or sw == "disarm"):
            self.do_action(sw)
        self.eng.update(dt, self.held, self.sticks.read())
        ok = self.backend.send(self.eng.channels_us(), self.eng.armed)
        return ok

    def tick(self):
        """Background bookkeeping, once per frame (the work happens every 2 s)."""
        if self.rf and self.history.due():
            nets, talk, ble = current_lists(self.rf, self.state.mine_set())
            snap = self.rf.snapshot()
            self.history.sample(snap, heard_now(nets, talk, ble))
            self.alerts.check(self.rf.tracker.drones(), nets, ble, snap, self.history, self.state.mine_set(),
                              peaks=self.rf.radio.signals())
        if self.rf:
            self.state["stereo"] = self.rf.radio.stereo
        self.state["grid"] = self.grid
        self.state["video_index"] = self.vidx
        self.state["overlay"] = self.overlay
        self.state.maybe_save()

    def video_sources(self):
        wanted = []
        if self.tab == "video":
            wanted = list(self.feed_order) if self.grid else [self.feed_order[self.vidx]]
        elif self.tab == "fly" and self.model.key in self.feeds:
            wanted = [self.model.key]
        wanted += [k for k, s in self.mgr.sources.items() if s and s.recording and k not in wanted]
        self.mgr.keep_only(wanted)
        for k in wanted:
            self.mgr.source(k)

    def draw_bar(self, screen, ok):
        W = screen.get_width()
        pygame.draw.rect(screen, PANEL, (0, 0, W, BAR_H))
        pygame.draw.line(screen, GRID, (0, BAR_H - 1), (W, BAR_H - 1))
        self.tab_rects = {}

        def tab(t, r):
            sel = t == self.tab
            pygame.draw.rect(screen, BLUE if sel else BG, r, border_radius=6)
            text(screen, TAB_LABELS[t], (r.centerx, r.y + 6), FG if sel else DIM, 15, True, center=True)
            self.tab_rects[t] = r
        for i, t in enumerate(TABS[:3]):
            tab(t, pygame.Rect(8 + i * 156, 5, 150, BAR_H - 10))
        for i, t in enumerate(TABS[:2:-1]):                  # the aircraft modules, on the right
            tab(t, pygame.Rect(W - 8 - 90 - i * 96, 5, 90, BAR_H - 10))
        x = self.tab_rects["fly"].x
        pygame.draw.line(screen, GRID, (x - 10, 8), (x - 10, BAR_H - 9))
        if self.eng.armed or self.tab == "fly":              # only FLY shows "disarmed"; armed is never hidden
            text(screen, "ARMED" if self.eng.armed else "disarmed", (x - 22, 9), RED if self.eng.armed else DIM, 17,
                 True, right=True)

    def statuses(self, ok):
        """(name, label, colour) for the strip at the bottom."""
        out = []
        if self.rf is not None:
            for s in self.rf.sensors():
                if s["id"] != "cc" or s["state"] != "absent":
                    word = {"on": s["line"], "off": "not listening", "absent": "not plugged in"}[s["state"]]
                    out.append((s["id"], f"{s['name']}: {word}", LIGHT[s["state"]]))
            n = len(self.aircraft())
            if n:
                out.append(("adsb", f"{n} aircraft", GREEN))
        if self.tab not in ("fly", "video"):
            return out
        running = {k: s for k, s in self.mgr.sources.items() if s}
        real = [s for k, s in running.items() if self.feeds[k].source != "test"]   # test patterns aren't video
        live = sum(1 for s in real if s.status == "live")
        if live:
            out.append(("video", f"video: {live} live feed" + ("s" if live > 1 else ""), GREEN))
        elif real:
            out.append(("video", "video: no signal", AMBER))
        elif running:
            out.append(("video", "video: test pattern", OFF_COL))
        else:
            out.append(("video", "video off", OFF_COL))
        bs = self.backend.status.lower()
        if isinstance(self.backend, OfflineBackend):
            out.append(("link", "aircraft: not connected", AMBER))
        elif not ok:
            out.append(("link", "aircraft link: SEND FAIL", RED))
        elif "no hardware" in bs:
            out.append(("link", "aircraft: simulator", OFF_COL))
        else:
            bad = any(w in bs for w in ("lost", "no ", "not connected", "error", "refused", "waiting"))
            out.append(("link", "aircraft link", AMBER if bad else GREEN))
        return out

    def aircraft(self):
        """Manned aircraft from our own RTL-SDR, plus dump1090 if it's running."""
        own = self.rf.radio.aircraft() if self.rf else []
        seen = {a["icao"].lower() for a in own}
        return own + [a for a in (self.adsb.aircraft() if self.adsb else []) if a["icao"].lower() not in seen]

    def draw_strip(self, screen, ok):
        W, H = screen.get_size()
        y = H - STRIP_H
        pygame.draw.rect(screen, PANEL, (0, y, W, STRIP_H))
        pygame.draw.line(screen, GRID, (0, y), (W, y))
        self.strip_rects = {}
        x = 10
        for name, label, col in self.statuses(ok):
            dot(screen, (x + 5, y + 12), col)
            w = text(screen, label, (x + 14, y + 5), FG if col not in (OFF_COL,) else DIM, 12)
            self.strip_rects[name] = pygame.Rect(x, y, w + 18, STRIP_H)
            x += w + 30
        # right side: alerts, sound, text size
        rx = W - 10
        for name, label, col in (
                ("scale", f"text {int(self.scale * 100)}%", DIM),
                ("sound", "sound on" if self.alerts.sound else "muted", DIM if self.alerts.sound else AMBER),
                ("alerts", f"{self.alerts.unread} new alert" + ("s" if self.alerts.unread != 1 else "")
                 if self.alerts.unread else f"alerts ({len(self.alerts.log)})",
                 AMBER if self.alerts.unread else DIM)):
            w = text(screen, label, (rx, y + 5), col, 12, bold=name == "alerts" and bool(self.alerts.unread),
                     right=True)
            self.strip_rects[name] = pygame.Rect(rx - w - 6, y, w + 12, STRIP_H)
            rx -= w + 22
        msg = self.flash_msg if time.time() < self.flash_until else ""
        if msg:
            mx = x + 10
            pygame.draw.rect(screen, (10, 30, 18), (mx - 6, y + 1, rx - mx, STRIP_H - 1))
            text(screen, msg, (mx, y + 5), GREEN, 13, maxw=rx - mx - 12)

    def draw_feed_list(self, body, off):
        """VIDEO module: every feed, click to watch it."""
        H = body.get_height()
        pygame.draw.rect(body, PANEL, (0, 0, FEED_LIST_W - 4, H))
        text(body, "Video feeds (click)", (12, 10), DIM, 14, True)
        y = 36
        for i, k in enumerate(self.feed_order):
            if y + 26 > H - 44:
                break
            f = self.feeds[k]
            src = self.mgr.sources.get(k)
            sel = i == self.vidx and not self.grid
            r = pygame.Rect(8, y, FEED_LIST_W - 20, 24)
            pygame.draw.rect(body, (30, 60, 80) if sel else (32, 36, 42), r, border_radius=5)
            live = src is not None and src.status == "live"
            dot(body, (r.x + 10, r.centery), GREEN if live else (AMBER if src else OFF_COL), 4)
            text(body, f.name, (r.x + 20, r.y + 4), CYAN_COL if sel else FG, 12, sel, maxw=r.w - 24)
            self.hits.append((r.move(off), ("feed", i)))
            y += 28
        r = pygame.Rect(8, H - 38, FEED_LIST_W - 20, 28)
        pygame.draw.rect(body, BLUE if self.grid else GRID, r, border_radius=6)
        text(body, "All feeds (grid)", (r.centerx, r.y + 6), FG, 13, True, center=True)
        self.hits.append((r.move(off), ("grid", None)))

    def draw_banner(self, screen, y):
        a = self.alerts.banner()
        if not a:
            self.banner_rect = pygame.Rect(0, 0, 0, 0)
            return 0
        W = screen.get_width()
        col = LEVEL_COL.get(a.level, AMBER)
        r = pygame.Rect(0, y, W, BANNER_H)
        pygame.draw.rect(screen, tuple(c // 4 for c in col), r)
        pygame.draw.rect(screen, col, (0, y, 6, BANNER_H))
        text(screen, {"drone": "DRONE", "tracker": "TRACKER", "busy": "INTERFERENCE",
                      "video": "VIDEO SIGNAL"}.get(a.level, "ALERT"),
             (16, y + 7), col, 15, True)
        text(screen, a.msg, (150, y + 8), FG, 14, maxw=W - 330)
        text(screen, "click to view" if a.action else "click to dismiss", (W - 12, y + 9),
             FG if a.action else DIM, 12, a.action is not None, right=True)
        self.banner_rect = r
        return BANNER_H

    def draw_alert_list(self, screen):
        W, H = screen.get_size()
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        screen.blit(shade, (0, 0))
        bw, bh = min(760, W - 80), min(460, H - 120)
        box = pygame.Rect((W - bw) // 2, (H - bh) // 2, bw, bh)
        pygame.draw.rect(screen, PANEL, box, border_radius=10)
        pygame.draw.rect(screen, BLUE, box, 1, border_radius=10)
        self.alert_box = box
        text(screen, "Alerts this session", (box.x + 18, box.y + 14), FG, 18, True)
        text(screen, "click an alert to view it  -  Esc or click outside to close", (box.right - 18, box.y + 18),
             DIM, 12, right=True)
        y = box.y + 48
        now = time.time()
        self.alert_rows = []
        if not self.alerts.log:
            text(screen, "None yet. Drones, trackers that stay close and busy channels show up here.",
                 (box.x + 18, y), DIM, 13)
        for a in reversed(self.alerts.log):
            if y + 20 > box.bottom - 10:
                break
            col = LEVEL_COL.get(a.level, AMBER)
            dot(screen, (box.x + 24, y + 8), col)
            text(screen, f"{fmt_age(now - a.t)} ago", (box.x + 36, y), DIM, 12)
            text(screen, a.msg, (box.x + 130, y), FG, 13, maxw=bw - 150 - (50 if a.action else 0))
            if a.action:
                text(screen, "view >", (box.right - 18, y), CYAN_COL, 12, True, right=True)
                self.alert_rows.append((pygame.Rect(box.x + 10, y - 2, bw - 20, 20), a))
            y += 21

    def draw(self, screen, ok):
        screen.fill(BG)
        self.draw_bar(screen, ok)
        W, H = screen.get_size()
        bh = self.draw_banner(screen, BAR_H)
        top = BAR_H + bh
        body = screen.subsurface((0, top, W, H - top - STRIP_H))
        body.fill(BG)
        off = (0, top)
        self.hits = []
        if self.tab == "fly":
            k = self.model.key
            draw_fly(body, self.eng, self.model, self.backend.read_telemetry(), self.backend.status, "",
                     self.feeds.get(k), self.mgr.sources.get(k), self.sticks, self.models, self.order, self.mi,
                     self.hits, off)
        elif self.tab == "video":
            self.draw_feed_list(body, off)
            vbody = body.subsurface((FEED_LIST_W, 0, body.get_width() - FEED_LIST_W, body.get_height()))
            if self.grid:
                view.draw_grid(vbody, [(self.feeds[k], self.mgr.sources.get(k)) for k in self.feed_order],
                               self.vidx, self.overlay, "")
            else:
                k = self.feed_order[self.vidx]
                view.draw_single(vbody, self.feeds[k], self.mgr.sources.get(k), self.vidx, len(self.feed_order),
                                 self.overlay, "")
        elif self.tab == "rf":
            if self.rf:
                draw_overview(body, self.rf, self.buttons, off, self.hits, bool(self.state["labels"]), self.eff_scale)
            else:
                text(body, "RF scanner disabled in station/config/station.yaml", (20, 20), DIM, 15)
        elif self.tab == "identify":
            if self.rf:
                self.idv.draw(body, self.rf, off, self.state, self.history, self.eff_scale)
            else:
                text(body, "RF scanner disabled in station/config/station.yaml", (20, 20), DIM, 15)
        elif self.tab == "detect":
            drones = self.rf.tracker.drones() if self.rf else []
            aircraft = self.aircraft()
            t = self.backend.read_telemetry()
            own = dict(t, name=self.model.name) if t.get("lat") is not None else None
            draw_detect(body, drones, aircraft, own, self.home,
                        f"RTL-SDR: {self.rf.radio.status()}" if self.rf else "RTL-SDR disabled", self.buttons, off,
                        rid_note=f"{self.rf.tracker.messages} msgs" if self.rf else "",
                        esp_ok=bool(self.rf and self.rf.scanner_live))
        self.draw_strip(screen, ok)
        if self.show_alerts:
            self.draw_alert_list(screen)

    def close(self):
        self.state.save()
        try:
            self.eng.disarm()
            self.backend.send(self.eng.channels_us(), False)
            self.backend.close()
        except Exception:
            pass
        self.mgr.close()
        if self.rf:
            self.rf.close()
        if self.adsb:
            self.adsb.stop()


LOG_DIR = os.path.join(REPO, "logs")


class ErrorLog:
    """Writes each distinct error (with its traceback) to logs/station.log once, and shows it in the strip."""

    def __init__(self):
        self.seen = set()

    def record(self, e, st, note=""):
        import traceback
        tb = traceback.format_exc()
        key = tb.strip().splitlines()[-1] + (tb.strip().splitlines()[-3] if len(tb.splitlines()) > 2 else "")
        if key not in self.seen:
            self.seen.add(key)
            try:
                os.makedirs(LOG_DIR, exist_ok=True)
                with open(os.path.join(LOG_DIR, "station.log"), "a", encoding="utf-8") as f:
                    f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} tab={st.tab} {note}\n{tb}")
            except OSError:
                pass
            print(tb, file=sys.stderr)
        st.flash(f"{note or 'error'}: {type(e).__name__}: {e}  (logs/station.log)"[:160], 8)


def _start_crash_log():
    """Native crashes (graphics/video libraries) can't be caught; at least record where they happened."""
    import faulthandler
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        f = open(os.path.join(LOG_DIR, "native_crash.log"), "a", encoding="utf-8")
        f.write(f"\n--- started {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.flush()
        faulthandler.enable(f)
        return f
    except OSError:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m station", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tab", choices=TABS, help="tab to open on")
    ap.add_argument("--frames", type=int, default=0, help=argparse.SUPPRESS)   # self-test: quit after N frames
    args = ap.parse_args(argv)
    if argv is None:
        from receiver.video_env import relaunch_with_video_env
        relaunch_with_video_env("station")

    os.chdir(REPO)
    _crash_file = _start_crash_log()   # noqa: F841  (kept open for the life of the process)
    pygame.display.init()
    pygame.font.init()
    pygame.joystick.init()
    w, h = UiState()["window"] or (1280, 800)
    pygame.display.set_mode((max(1000, int(w)), max(640, int(h))), pygame.RESIZABLE)
    pygame.display.set_caption("UAS Ground Station")
    clock = pygame.time.Clock()
    st = Station(args)
    canvas = None

    running, last, n = True, time.perf_counter(), 0
    errors = ErrorLog()
    try:
        while running:
            now = time.perf_counter()
            dt, last = now - last, now
            for ev in pygame.event.get():
                try:
                    if not st.handle(ev):
                        running = False
                except Exception as e:
                    errors.record(e, st)
            try:
                ok = st.fly_step(dt)
            except Exception as e:                  # flying must never take the window down
                st.eng.disarm()
                errors.record(e, st, "flight step failed - DISARMED")
                ok = False
            try:
                st.tick()
                st.video_sources()
            except Exception as e:
                errors.record(e, st)
            win = pygame.display.get_surface()
            st.eff_scale = max(1.0, min(st.scale, win.get_width() / 1000, win.get_height() / 600))
            if st.eff_scale < 1.01:
                st.eff_scale = 1.0
            try:
                if st.eff_scale == 1.0:
                    st.draw(win, ok)
                else:                               # draw smaller, then enlarge: bigger text, same layout
                    size = (int(win.get_width() / st.eff_scale), int(win.get_height() / st.eff_scale))
                    if canvas is None or canvas.get_size() != size:
                        canvas = pygame.Surface(size)
                    st.draw(canvas, ok)
                    pygame.transform.smoothscale(canvas, win.get_size(), win)
            except Exception as e:
                errors.record(e, st)
                win.fill(BG)
                text(win, "Display error - the details are in logs/station.log. Backspace disarms.",
                     (20, 20), RED, 16, True)
                text(win, "Click another module to carry on.", (20, 44), FG, 15)
            pygame.display.flip()
            clock.tick(LOOP_HZ if st.eng.armed or st.tab in ("fly", "video") else 20)      # charts change slower
            n += 1
            if args.frames and n >= args.frames:
                running = False
    finally:
        st.close()
        pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
