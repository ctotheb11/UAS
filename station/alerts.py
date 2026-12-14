"""Alerts: tell the operator when something changes, without them watching.

  drone     a drone broadcasting Remote ID, or a drone's own Wi-Fi network
  tracker   a Bluetooth tracker (AirTag, Tile, SmartTag...) that has stayed close
            (stronger than -70 dBm) for 10 minutes or more - a hint, not proof:
            on a busy street plenty of trackers just sit nearby
  busy      a Wi-Fi channel crossing 60 % busy (the RF tab's red line)

Devices marked as yours never alert. Each thing alerts once per run (channels
again after they calm down). Sound can be muted (Ctrl+M).
"""

from __future__ import annotations
import time
from collections import deque

TRACKER_RSSI = -70
TRACKER_S = 600.0
BUSY_RED, BUSY_CALM = 60.0, 30.0
BANNER_S = 10.0

LEVEL_COL = {"drone": (80, 210, 220), "tracker": (235, 180, 60), "busy": (230, 80, 80), "video": (60, 200, 120)}


class Alert:
    def __init__(self, level, msg, key, t, action=None):
        self.level, self.msg, self.key, self.t, self.action = level, msg, key, t, action


class Alerts:
    def __init__(self):
        self.log: deque[Alert] = deque(maxlen=50)
        self.seen: set[str] = set()
        self.channel_hot: set[int] = set()
        self.dismissed_at = 0.0
        self.unread = 0
        self.sound = True
        self._tones = None

    # -- rules -------------------------------------------------------------
    def check(self, drones, networks, ble, snap, history, mine: set[str], now: float | None = None, peaks=()):
        from . import viewable
        now = time.time() if now is None else now
        for p in peaks:                        # signals you can actually watch (analog video...)
            v = viewable.for_peak(p["freq_mhz"], p.get("width_mhz", 0))
            if v.alert and v.can:
                self._once("video", f"peak:{round(p['freq_mhz'] / 10) * 10}",
                           f"Video transmitter on {p['freq_mhz']:.0f} MHz - analog, viewable with a receiver tuned "
                           "there", now, v.action)
        for d in drones:
            key = f"rid:{d.get('uas_id') or d['mac']}"
            if f"ble:{d['mac']}" in mine or key in mine:
                continue
            ident = d.get("uas_id") or d["mac"]
            h = d.get("height_m")
            where = f", {h:.0f} m up" if h is not None else ""
            self._once("drone", key, f"Drone broadcasting Remote ID: {ident}{where} - see it on the map", now,
                       ("detect", None))
        for n in networks:
            if n["kind"] == "drone" and not n.get("mine"):
                self._once("drone", f"wifi:{n['ssid']}",
                           f"Drone Wi-Fi network: \"{n['ssid']}\" ({n['what']}), ch {n['channel']}, "
                           f"{n['rssi']} dBm", now, ("identify", ("wifi", n.get("key", f"wifi:{n['ssid']}"))))
        long_trackers = [d for d in ble if d["kind"] == "tracker" and not d.get("mine")
                         and d["rssi"] >= TRACKER_RSSI and history.present_for(f"ble:{d['mac']}", now) >= TRACKER_S]
        fresh = [d for d in long_trackers if f"trk:{d['mac']}" not in self.seen]
        if len(fresh) > 3:
            for d in fresh:
                self.seen.add(f"trk:{d['mac']}")
            self._add("tracker", "trk:many",
                      f"{len(fresh)} Bluetooth trackers have stayed close for 10+ min (see RF IDENTIFY)", now)
        else:
            for d in fresh:
                self._once("tracker", f"trk:{d['mac']}",
                           f"Tracker close by for 10+ min: {d['what']}, {d['rssi']} dBm", now,
                           ("identify", ("ble", f"ble:{d['mac']}")))
        wifi = (snap or {}).get("wifi")
        for c in (wifi["channels"] if wifi else []):
            pct, ch = c["busy_pct"], c["channel"]
            if pct is None:
                continue
            if pct >= BUSY_RED and ch not in self.channel_hot:
                self.channel_hot.add(ch)
                self._add("busy", f"busy:{ch}", f"Wi-Fi channel {ch} is {pct:.0f}% busy (interference) - who's on it?",
                          now, ("channel", ch))
            elif pct < BUSY_CALM:
                self.channel_hot.discard(ch)

    def _once(self, level, key, msg, now, action=None):
        if key not in self.seen:
            self.seen.add(key)
            self._add(level, key, msg, now, action)

    def _add(self, level, key, msg, now, action=None):
        self.log.append(Alert(level, msg, key, now, action))
        self.unread += 1
        self.beep(level)

    # -- display -----------------------------------------------------------
    def banner(self, now: float | None = None):
        now = time.time() if now is None else now
        if self.log and now - self.log[-1].t < BANNER_S and self.log[-1].t > self.dismissed_at:
            return self.log[-1]
        return None

    def dismiss(self):
        self.dismissed_at = time.time()

    def read_all(self):
        self.unread = 0

    # -- sound -------------------------------------------------------------
    def beep(self, level):
        if not self.sound:
            return
        try:
            tones = self._get_tones()
            if tones:
                tones.get(level, tones["busy"]).play()
        except Exception:
            pass

    def _get_tones(self):
        if self._tones is None:
            self._tones = {}
            try:
                import numpy as np
                import pygame
                if not pygame.mixer.get_init():
                    pygame.mixer.init(44100, -16, 1, 512)
                rate = pygame.mixer.get_init()[0]
                chans = pygame.mixer.get_init()[2]

                def tone(parts):
                    out = []
                    for f, ms in parts:
                        n = int(rate * ms / 1000)
                        t = np.arange(n) / rate
                        w = np.sin(2 * np.pi * f * t) * (0.35 if f else 0)
                        fade = min(n // 10, 200)
                        if fade:
                            w[:fade] *= np.linspace(0, 1, fade)
                            w[-fade:] *= np.linspace(1, 0, fade)
                        out.append(w)
                    a = (np.concatenate(out) * 32767).astype(np.int16)
                    if chans > 1:
                        a = np.repeat(a[:, None], chans, axis=1)
                    return pygame.sndarray.make_sound(np.ascontiguousarray(a))
                self._tones = {"drone": tone([(1320, 120), (0, 70), (1320, 120), (0, 70), (1760, 180)]),
                               "video": tone([(990, 120), (0, 60), (1320, 200)]),
                               "tracker": tone([(880, 160), (0, 80), (660, 220)]),
                               "busy": tone([(520, 220)])}
            except Exception:
                self._tones = {}
        return self._tones
