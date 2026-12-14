"""UAS Ground Station - one window for the whole fleet.

Run from the repo root:   python -m station
                          python -m station --tab rf
Tabs (click them, or Ctrl+1..5):
  FLY     cockpit HUD + the aircraft's own video + controller + position
  VIDEO   every video feed: single view or grid, record, snapshot
  RF      live interference picture: Wi-Fi/Bluetooth/2.4 GHz (ESP32) and
          24 MHz-1.77 GHz (RTL-SDR), plus the full graded survey
  IDENTIFY what is transmitting: Wi-Fi networks, airtime hogs, Bluetooth devices,
          433/915 MHz sensors (rtl_433) and labelled RTL-SDR peaks
  DETECT  Remote ID drones, ADS-B aircraft and your own aircraft on one map

Flying keys work on every tab (Backspace always disarms). On the VIDEO tab,
Tab / 1-9 / G / R / P / F / H drive the video instead of the aircraft.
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
from cockpit.sticks import Sticks
from receiver.feeds import load_feeds
from receiver.sources import decoder_name
from receiver import view
from receiver.__main__ import Manager, REC_DIR, SNAP_DIR

from .adsb import AdsbClient
from .detect import draw_detect, RANGES
from .identify_tab import draw_identify
from .fly import draw_fly
from .rf import RfService, draw_rf
from .ui import BG, FG, DIM, GRID, GREEN, RED, AMBER, BLUE, PANEL, text, Button

TABS = ["fly", "video", "rf", "identify", "detect"]
TAB_LABELS = {"fly": "FLY", "video": "VIDEO", "rf": "RF", "identify": "IDENTIFY", "detect": "DETECT"}
BAR_H = 38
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

        self.feeds, self.feed_order, vactive = load_feeds()
        self.vidx = self.feed_order.index(vactive)
        self.grid = False
        self.overlay = True
        self.mgr = Manager(self.feeds, self.feed_order)

        self.tab = args.tab or self.cfg.get("start_tab", "fly")
        h = self.cfg.get("home")
        self.home = (float(h["lat"]), float(h["lon"])) if h and h.get("lat") is not None else None

        sc = self.cfg.get("scanner") or {}
        flight_ports = {p for m in self.models.values() if (p := serial_port_of(m.backend, m.backend_opts))}
        self.rf = RfService(sc.get("port"), lambda: flight_ports) if sc.get("enabled", True) else None
        ad = self.cfg.get("adsb") or {}
        self.adsb = AdsbClient(ad.get("host", "127.0.0.1"), int(ad.get("port", 30003))) \
            if ad.get("enabled", True) else None

        self.buttons = {
            "sdr_start": Button("Start RTL-SDR sweep", "sdr_start"),
            "sdr_stop": Button("Stop RTL-SDR", "sdr_stop"),
            "rf_reset": Button("Reset", "rf_reset"),
            "survey": Button("Full survey + report", "survey"),
            "vendors": Button("Download vendor names", "vendors"),
            "ism_start": Button("Decode 433/915 sensors", "ism_start"),
            "ism_stop": Button("Stop 433/915 decoder", "ism_stop"),
            "home_own": Button("Home = my aircraft", "home_own"),
            "range": Button("Range", "range"),
        }
        self.buttons["range"].value = None
        self.tab_rects = {}
        self.quit_armed_at = 0.0
        self.fullscreen = False
        self.flash(f"aircraft: {self.model.name}   video decoder: {decoder_name()}")

    # -- helpers ---------------------------------------------------------
    def flash(self, msg, secs=3.0):
        self.flash_msg, self.flash_until = msg, time.time() + secs

    def _open_backend(self, model):
        be = make_backend(model.backend, **model.backend_opts)
        try:
            be.connect()
        except Exception as e:
            self.flash(f"{model.name}: {e}", 6)
        return be

    def next_model(self):
        self.eng.disarm()
        self.backend.send(self.eng.channels_us(), False)
        try:
            self.backend.close()
        except Exception:
            pass
        self.mi = (self.mi + 1) % len(self.order)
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
                pygame.display.set_mode((1280, 800), pygame.RESIZABLE)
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
        for t, r in self.tab_rects.items():
            if r.collidepoint(pos):
                self.tab = t
                return
        on_tab = {"rf": ("sdr_stop" if self.rf and self.rf.sdr is not None else "sdr_start", "rf_reset", "survey"),
                  "identify": ("vendors", "ism_stop" if self.rf and self.rf.ism.running else "ism_start"),
                  "detect": ("home_own", "range")}.get(self.tab, ())
        for name in on_tab:
            b = self.buttons[name]
            if not b.clicked(pos):
                continue
            if name == "sdr_start" and self.rf:
                self.rf.start_sdr()
            elif name == "sdr_stop" and self.rf:
                self.rf.stop_sdr()
            elif name == "rf_reset" and self.rf:
                self.rf.reset()
            elif name == "vendors" and self.rf:
                self.rf.download_vendors()
            elif name == "ism_start" and self.rf:
                self.rf.start_ism()
                self.flash(self.rf.ism.status, 6)
            elif name == "ism_stop" and self.rf:
                self.rf.stop_ism()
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
            return

    def handle(self, ev) -> bool:
        if ev.type == pygame.QUIT:
            return not self.try_quit()
        if ev.type == pygame.VIDEORESIZE and not self.fullscreen:
            pygame.display.set_mode((max(1000, ev.w), max(640, ev.h)), pygame.RESIZABLE)
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.click(ev.pos)
        elif ev.type == pygame.KEYDOWN:
            if ev.mod & pygame.KMOD_CTRL and pygame.K_1 <= ev.key <= pygame.K_5:
                self.tab = TABS[ev.key - pygame.K_1]
                self.held.clear()
                return True
            if ev.key == pygame.K_ESCAPE:
                return not self.try_quit()
            action = self.code2action.get(ev.key)
            if action == "disarm":                       # always, on every tab
                self.do_action("disarm")
                return True
            if self.tab == "video" and ev.key in VIDEO_KEYS:
                self.video_key(ev)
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
                self.do_action(msg[7:])
            elif msg:
                self.flash(msg, 5)
        return True

    # -- frame -----------------------------------------------------------
    def fly_step(self, dt):
        sw = self.sticks.arm_switch()
        if sw:
            self.do_action(sw)
        self.eng.update(dt, self.held, self.sticks.read())
        ok = self.backend.send(self.eng.channels_us(), self.eng.armed)
        return ok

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
        x = 8
        self.tab_rects = {}
        for i, t in enumerate(TABS):
            label = f"{TAB_LABELS[t]}"
            w = 96
            r = pygame.Rect(x, 5, w, BAR_H - 10)
            sel = t == self.tab
            pygame.draw.rect(screen, BLUE if sel else BG, r, border_radius=6)
            text(screen, label, (r.centerx, r.y + 6), FG if sel else DIM, 15, True, center=True)
            text(screen, f"^{i + 1}", (r.right - 4, r.y + 15), FG if sel else GRID, 10, right=True)
            self.tab_rects[t] = r
            x += w + 6
        armed = self.eng.armed
        tag = "ARMED" if armed else "disarmed"
        x = W - 10
        x -= text(screen, tag, (x, 9), RED if armed else DIM, 17, True, right=True) + 14
        status = self.backend.status + ("" if ok else "  [SEND FAIL]")
        text(screen, f"{self.model.name}  |  {status}", (x, 11), AMBER if not ok else FG, 13, right=True,
             maxw=x - 470)
        msg = self.flash_msg if time.time() < self.flash_until else ""
        return msg

    def draw(self, screen, ok):
        msg = self.draw_bar(screen, ok)
        W, H = screen.get_size()
        body = screen.subsurface((0, BAR_H, W, H - BAR_H - (22 if msg else 0)))
        body.fill(BG)
        off = (0, BAR_H)
        if self.tab == "fly":
            k = self.model.key
            draw_fly(body, self.eng, self.model, self.backend.read_telemetry(), self.backend.status, "",
                     self.feeds.get(k), self.mgr.sources.get(k), self.sticks, self.models, self.order, self.mi)
        elif self.tab == "video":
            if self.grid:
                view.draw_grid(body, [(self.feeds[k], self.mgr.sources.get(k)) for k in self.feed_order],
                               self.vidx, self.overlay, "")
            else:
                k = self.feed_order[self.vidx]
                view.draw_single(body, self.feeds[k], self.mgr.sources.get(k), self.vidx, len(self.feed_order),
                                 self.overlay, "")
        elif self.tab == "rf":
            if self.rf:
                draw_rf(body, self.rf, self.buttons, off)
            else:
                text(body, "RF scanner disabled in station/config/station.yaml", (20, 20), DIM, 15)
        elif self.tab == "identify":
            if self.rf:
                draw_identify(body, self.rf, self.buttons, off)
            else:
                text(body, "RF scanner disabled in station/config/station.yaml", (20, 20), DIM, 15)
        elif self.tab == "detect":
            drones = self.rf.tracker.drones() if self.rf else []
            aircraft = self.adsb.aircraft() if self.adsb else []
            t = self.backend.read_telemetry()
            own = dict(t, name=self.model.name) if t.get("lat") is not None else None
            draw_detect(body, drones, aircraft, own, self.home,
                        self.adsb.status if self.adsb else "ADS-B off", self.buttons, off,
                        rid_note=f"{self.rf.tracker.messages} msgs" if self.rf else "")
        if msg:
            pygame.draw.rect(screen, (10, 30, 18), (0, H - 22, W, 22))
            text(screen, msg, (10, H - 19), GREEN, 14, maxw=W - 20)

    def close(self):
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
    pygame.display.init()
    pygame.font.init()
    pygame.joystick.init()
    screen = pygame.display.set_mode((1280, 800), pygame.RESIZABLE)
    pygame.display.set_caption("UAS Ground Station")
    clock = pygame.time.Clock()
    st = Station(args)

    running, last, n = True, time.perf_counter(), 0
    try:
        while running:
            now = time.perf_counter()
            dt, last = now - last, now
            for ev in pygame.event.get():
                if not st.handle(ev):
                    running = False
            ok = st.fly_step(dt)
            st.video_sources()
            st.draw(pygame.display.get_surface(), ok)
            pygame.display.flip()
            clock.tick(LOOP_HZ)
            n += 1
            if args.frames and n >= args.frames:
                running = False
    finally:
        st.close()
        pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
