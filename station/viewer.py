"""One signal, live or from a recording: its spectrum, a waterfall, the sound or decoded data, what it is,
and whether it's encrypted. Opened from RF IDENTIFY; the sweep carries on when you go back."""

from __future__ import annotations
import os
import time

import numpy as np
import pygame

from rfsurvey import signals
from rfsurvey.dsp import Demod
from rfsurvey.radio import REC_DIR, USABLE

from . import spectrum as sp
from .ism import describe
from .ui import FG, DIM, GRID, GREEN, RED, AMBER, BLUE, CYAN, PANEL, text, panel, fmt_age, font, dot

ACCESS = {"open": ("NOT ENCRYPTED", GREEN), "undecoded": ("NOT ENCRYPTED, BUT NOT VIEWABLE HERE", AMBER),
          "mixed": ("SOME OPEN, SOME ENCRYPTED", AMBER), "encrypted": ("ENCRYPTED", RED),
          "private": ("PRIVATE BY LAW", RED)}


def wrap(msg, width, size):
    f, out, cur = font(size), [], ""
    for w in msg.split():
        t = (cur + " " + w).strip()
        if f.size(t)[0] > width and cur:
            out.append(cur)
            cur = w
        else:
            cur = t
    return out + [cur] if cur else out


def _lut():
    stops = [(0, (8, 10, 18)), (70, (20, 40, 95)), (130, (30, 130, 150)), (190, (240, 205, 80)), (255, (255, 250, 235))]
    xs = [s[0] for s in stops]
    return np.stack([np.interp(np.arange(256), xs, [s[1][k] for s in stops]) for k in range(3)], 1).astype(np.uint8)


LUT = _lut()
MIN_SPAN = 0.01                  # MHz: the closest zoom
BAND = (24.0, 1766.0)            # what the dongle can tune
DRAG_PX = 5                      # less than this is a click


def button(surf, hits, offset, x, y, label, do, active=False, col=None, w=None):
    """A button that remembers its own action; returns the x after it."""
    w = w or font(13, True).size(label)[0] + 22
    r = pygame.Rect(x, y, w, 28)
    pygame.draw.rect(surf, col or (BLUE if active else GRID), r, border_radius=6)
    pygame.draw.rect(surf, col or BLUE, r, 1, border_radius=6)
    text(surf, label, (r.centerx, r.y + 6), FG, 13, True, center=True)
    hits.append((r.move(offset), lambda _pos: do()))
    return r.right + 8


class Viewer:
    def __init__(self):
        self.sig: dict = {}
        self.rec: dict | None = None
        self.drag = None                    # left button: (x where it went down, axis, levels)
        self.pan = None                     # right button: (x where it went down, view then)
        self.view = None                    # (lo, hi) MHz on the chart; None = everything received
        self.bar = sp.ScrollBar()
        self._fresh()

    def open(self, radio, sig):
        self._fresh()
        self.sig, self.rec = dict(sig), None
        radio.listen(sig)

    def open_recording(self, radio, rec):
        self._fresh()
        self.rec = rec
        self.sig = self._describe(radio, rec["freq_mhz"])
        radio.play(rec["path"])

    @staticmethod
    def _describe(radio, mhz):
        near = [s for s in radio.signals() if abs(s["freq_mhz"] - mhz) < 0.006 and not s.get("decoded")]
        if near:
            return near[0]
        return dict(signals.spot(mhz), freq_mhz=mhz)

    def tune(self, radio, mhz, mode=None):
        s = self._describe(radio, mhz)
        if s["kind"] == "fm":                                       # snap to the station (odd tenths)
            mhz = round(round((mhz - 0.1) * 5) / 5 + 0.1, 1)
            s = self._describe(radio, mhz)
        self.sig = s
        radio.send(cmd="tune", freq=mhz * 1e6, mode=mode)
        if self.view and not self.view[0] < mhz < self.view[1] and radio.live.get("center"):      # picked from a list
            half = (self.view[1] - self.view[0]) / 2
            self._place(mhz - half, mhz + half, self._capture(radio.live))

    def select(self, radio, lo, hi, mode=None):
        """Listen to exactly the band dragged out on the chart."""
        mhz, width = (lo + hi) / 2, (hi - lo) * 1e6
        self.sig = self._describe(radio, mhz)
        if width > Demod.MAX_WIDTH:
            radio.say(f"The widest band for sound is {Demod.MAX_WIDTH / 1e3:.0f} kHz: using the middle of your selection.")
        width = min(Demod.MAX_WIDTH, max(Demod.MIN_WIDTH, width))
        usual = signals.audio_mode(mhz)
        radio.send(cmd="tune", freq=mhz * 1e6, width=width,
                   mode=mode or ("am" if usual == "am" else "wfm" if usual == "wfm" and width >= 100e3 else "nfm"))

    def release(self, radio, x):
        """The mouse button came up on the chart: a click tunes, a drag selects."""
        if self.drag is None:
            return
        (x0, ax, part), self.drag = self.drag, None
        x = max(ax.x, min(ax.x + ax.w, x))
        if abs(x - x0) < DRAG_PX:
            self.tune(radio, self._snap(ax, part, x0))
        else:
            self.select(radio, ax.mhz(min(x0, x)), ax.mhz(max(x0, x)))

    # -- drawing --------------------------------------------------------------
    def draw(self, surf, svc, offset, hits, scale, back):
        radio = svc.radio
        W, H = surf.get_size()
        live, sig = radio.live, self.sig
        job = radio.job or {}
        play = job.get("cmd") == "play"
        wide = sig["mode"] is None and sig.get("width_mhz", 0) > 2         # only its lower edge fits the chart
        mhz = sig["freq_mhz"] if wide else live.get("freq", sig["freq_mhz"] * 1e6) / 1e6
        tuned = live.get("freq", mhz * 1e6) / 1e6
        if live.get("away") and live.get("center"):                        # describe what's on the chart instead
            mhz = sum(self.view) / 2 if self.view else live["center"] / 1e6
            sig, wide = dict(signals.spot(mhz), freq_mhz=mhz), False
        col = sp.kind_col(sig["kind"])

        x = button(surf, hits, offset, 10, 8, "< Back to the list", back)
        rds = radio.rds.get(round(mhz, 1), {}) if sig["kind"] == "fm" and not live.get("away") else {}
        name = " ".join(p for p in (rds.get("call", ""), rds.get("name", "")) if p) or sig.get("name") or sig["what"]
        x += 8 + text(surf, f"{mhz:.4f}".rstrip("0").rstrip(".") + " MHz", (x + 8, 9), FG, 20, True) + 14
        text(surf, name, (x, 12), col, 16, True, maxw=W - x - 210)
        fresh = live and time.monotonic() - radio.last_t < 2
        tag, tcol = (("RECORDING PLAYBACK", AMBER) if play else ("LIVE", GREEN) if fresh else ("TUNING...", AMBER))
        dot(surf, (W - 20, 21), tcol)
        text(surf, tag, (W - 32, 13), tcol, 13, True, right=True)

        rw = min(360, W * 36 // 100)
        lw = W - rw - 24
        data_h = 150 if sig["mode"] in ("ism", "adsb") else 0
        bar_h = 46 if play else 0
        inner = panel(surf, (8, 44, lw, H - 52 - data_h - bar_h), "Recorded spectrum" if play else "Live spectrum",
                      ("its lower edge: right-drag to see the rest" if wide else
                       "drag: set the band   right-drag: move   scroll: zoom"))
        self._spectrum(surf, radio, live, inner, offset, hits, scale, tuned, col)
        y = H - data_h - bar_h
        if play:
            self._timeline(surf, radio, live, job, pygame.Rect(8, y - 2, lw, bar_h - 4), offset, hits)
            y += bar_h
        if data_h:
            self._decoded(surf, radio, pygame.Rect(8, y - 2, lw, data_h - 6))
        self._side(surf, radio, live, pygame.Rect(lw + 16, 44, rw, H - 52), offset, hits, mhz, rds, play, sig, tuned)

    def _spectrum(self, surf, radio, live, inner, offset, hits, scale, mhz, col):
        plot = pygame.Rect(inner.x, inner.y, inner.w, inner.h * 45 // 100)
        strip = pygame.Rect(plot.x, plot.bottom + 20, plot.w, sp.ScrollBar.H)
        fall = pygame.Rect(inner.x, strip.bottom + 6, inner.w, inner.bottom - strip.bottom - 6)
        if live.get("spec") is None:
            pygame.draw.rect(surf, sp.PLOT_BG, plot)
            msg = radio.note if time.time() - radio.note_t < 10 else \
                "Tuning..." if radio.on or (radio.job or {}).get("cmd") == "play" else \
                "The RTL-SDR is switched off: turn it on in RF SPECTRUM to see this live."
            text(surf, msg, plot.center, DIM, 14, center=True, maxw=plot.w)
            return
        self._follow(radio, live, offset, scale)
        lo, hi = self.view or self._capture(live)
        ax = self.axis = sp.Axis(plot.x, plot.w, lo, hi)
        n = len(live["spec"])
        floor = float(np.percentile(live["spec"][n // 25:n - n // 25], 20))
        freqs = lo + (np.arange(plot.w) + 0.5) / plot.w * (hi - lo)
        part = self._row(live["full"], live["fine"], freqs, floor)
        sp.frame(surf, plot, ax, 50)
        yy = plot.bottom - 1 - np.clip(part - floor, 0, 50) / 50 * (plot.h - 1)
        pts = [(plot.x + i, int(v)) for i, v in enumerate(yy)]
        pygame.draw.polygon(surf, sp.dim(col, 0.3), pts + [(plot.right - 1, plot.bottom - 1), (plot.x, plot.bottom - 1)])
        pygame.draw.lines(surf, col, False, pts)
        rows = None
        for _ in range(3):
            try:
                rows = list(radio.wf)
                break
            except RuntimeError:                           # a new row arrived while copying
                continue
        if rows and fall.h > 20:
            img = np.stack([self._row(*r, freqs, floor - 3) for r in rows[::-1]])
            idx = np.clip((img - floor + 3) / 40 * 255, 0, 255).astype(np.uint8)
            s = pygame.surfarray.make_surface(LUT[idx].swapaxes(0, 1))
            surf.blit(pygame.transform.scale(s, (fall.w, max(1, fall.h * len(rows) // radio.wf.maxlen))), fall)
            text(surf, "now", (fall.right - 4, fall.y + 2), FG, 11, right=True)
            text(surf, f"{radio.wf.maxlen // 10} s ago", (fall.right - 4, fall.bottom - 14), DIM, 11, right=True)
        surf.set_clip(pygame.Rect(plot.x, plot.y, plot.w, max(plot.h, fall.bottom - plot.y)))
        width = live.get("width", 0) / 1e6 if live.get("mode") in ("wfm", "nfm", "am") else 0
        x0, x1 = ax.px(mhz - width / 2), ax.px(mhz + width / 2)
        for r in (plot, fall):                             # where it's tuned
            if r.h > 0:
                mark = pygame.Surface((max(3, int(x1 - x0)), r.h), pygame.SRCALPHA)
                mark.fill((255, 255, 255, 38))
                surf.blit(mark, (int(x0), r.y))
        surf.set_clip(None)
        m = sp.mouse_in(offset, scale)
        area = self.area = pygame.Rect(plot.x, plot.y, plot.w, fall.bottom - plot.y)
        if self.pan is not None:
            sp.cursor(surf, area, ax, (max(area.x, min(area.right - 1, m[0])), max(area.y, min(area.bottom - 1, m[1]))),
                      [f"{lo:.3f} - {hi:.3f} MHz", self._stuck(radio, live) or "keep dragging to go further"])
        elif self.drag is not None and abs(m[0] - self.drag[0]) >= DRAG_PX:
            xa, xb = sorted((self.drag[0], max(area.x, min(area.right, m[0]))))
            fa, fb = self.drag[1].mhz(xa), self.drag[1].mhz(xb)
            box = pygame.Surface((max(1, xb - xa), area.h), pygame.SRCALPHA)
            box.fill((*CYAN, 60))
            surf.blit(box, (xa, area.y))
            for e in (xa, xb):
                pygame.draw.line(surf, CYAN, (e, area.y), (e, area.bottom))
            sp.cursor(surf, area, ax, (max(area.x, min(area.right - 1, m[0])), max(area.y, min(area.bottom - 1, m[1]))),
                      [f"{(fb - fa) * 1e3:.1f} kHz wide", f"{fa:.4f} - {fb:.4f} MHz, release to listen"])
        elif area.collidepoint(m) and self.bar.held is None and not strip.inflate(0, 6).collidepoint(m):
            f = ax.mhz(m[0])
            sp.cursor(surf, area, ax, m, [f"{f:.4f} MHz", signals.service_at(f).label])
        if live.get("rate") == 2_400_000:
            hits.append((area.move(offset), lambda pos: setattr(self, "drag", (pos[0] - offset[0], ax, part))))
        self.wheels = [(area.move(offset), lambda n, pos: self._zoom(live, n, pos[0] - offset[0]))]
        stuck = self._stuck(radio, live)
        self.bar.draw(surf, strip, lo, hi, self._capture(live) if stuck else BAND, m, offset, hits, self.wheels,
                      lambda f: self._go(radio, live, f), lambda n: self._go(radio, live, (lo + hi) / 2 + n * (hi - lo) / 2),
                      stuck, log=not stuck)
        if self.view is not None:
            w = font(13, True).size("Reset view")[0] + 22
            button(surf, hits, offset, plot.right - w - 6, plot.y + 6, "Reset view", self._reset)

    # -- moving along the band and zooming --------------------------------------
    @staticmethod
    def _capture(live):
        """What the radio is receiving right now, MHz."""
        c, half = live["center"] / 1e6, live["rate"] / 1e6 * USABLE
        return c - half, c + half

    @staticmethod
    def _row(full, fine, freqs, blank):
        """One moment's levels at the given frequencies: the fine version when it reaches across them."""
        step = freqs[1] - freqs[0]
        lo, hi, db = fine if fine and fine[0] <= freqs[0] + step and fine[1] >= freqs[-1] - step else full
        cells = lo + (np.arange(len(db)) + 0.5) / len(db) * (hi - lo)
        edge = 0 if fine and db is fine[2] else (0.5 - USABLE) * (hi - lo)
        out = np.interp(freqs, cells, db)
        out[(freqs < lo + edge - step) | (freqs > hi - edge + step)] = blank
        return out

    def _stuck(self, radio, live) -> str:
        """Why the chart can't leave the frequencies it has, or ''."""
        if (radio.job or {}).get("cmd") == "play":
            return "a recording only holds these frequencies"
        if live.get("rec") is not None:
            return "stop the recording to go further"
        if live.get("rate") != 2_400_000:
            return "the decoder stays on this band"
        return ""

    def _place(self, lo, hi, limits):
        """Set the view, slid back inside the limits if it pokes out."""
        shift = max(0.0, limits[0] - lo) or min(0.0, limits[1] - hi)
        self.view = (lo + shift, hi + shift)

    def _go(self, radio, live, mhz):
        """Centre the chart on a frequency (the scroll bar)."""
        cap = self._capture(live)
        lo, hi = self.view or cap
        stuck = self._stuck(radio, live)
        if not (stuck and self.view is None):         # then everything there is already shows
            self._place(mhz - (hi - lo) / 2, mhz + (hi - lo) / 2, cap if stuck else BAND)

    def _zoom(self, live, steps, x):
        if self.drag is not None or self.pan is not None or self.axis is None:
            return
        cap = self._capture(live)
        lo, hi = self.view or cap
        span = min(cap[1] - cap[0], max(MIN_SPAN, (hi - lo) * 0.8 ** steps))
        f = self.axis.mhz(x)
        lo = f - (f - lo) / (hi - lo) * span
        inside = self.view is None or (self.view[0] >= cap[0] - 1e-3 and self.view[1] <= cap[1] + 1e-3)
        self._place(lo, lo + span, cap if inside else BAND)
        if inside and span >= (cap[1] - cap[0]) * 0.999 and not live.get("away"):
            self.view = None

    def grab(self, pos):
        """Right button down on the chart."""
        if self.area.collidepoint(pos) and self.axis is not None and self.drag is None:
            self.pan = (pos[0], self.axis.lo, self.axis.hi)

    def drop(self):
        self.pan, self._sent_t = None, 0.0

    def _reset(self):
        self.view = None

    def _follow(self, radio, live, offset, scale):
        """Move the view with the mouse, and tell the radio where to listen (a few times a second)."""
        if self.pan is not None and self.axis is not None:
            x0, lo, hi = self.pan
            shift = (x0 - sp.mouse_in(offset, scale)[0]) / self.axis.w * (hi - lo)
            self._place(lo + shift, hi + shift, self._capture(live) if self._stuck(radio, live) else BAND)
        self.bar.follow(sp.mouse_in(offset, scale), lambda f: self._go(radio, live, f))
        if self.view != self._sent and time.monotonic() - self._sent_t > 0.2:
            v = self.view
            radio.send(cmd="view", lo=v[0] * 1e6 if v else None, hi=v[1] * 1e6 if v else None)
            self._sent, self._sent_t = v, time.monotonic()

    def _fresh(self):
        self.drag = self.pan = self.view = self._sent = self.axis = None
        self.bar.held = None
        self._sent_t, self.wheels, self.area = 0.0, [], pygame.Rect(0, 0, 0, 0)

    @staticmethod
    def _snap(ax, part, x):
        """The middle of the strongest thing within a few pixels of the click."""
        i = (x - ax.x) / ax.w * len(part)
        a, b = max(0, int(i - 8)), min(len(part), int(i + 9))
        k = a + int(np.argmax(part[a:b]))
        if part[k] < np.percentile(part, 20) + 6:
            k = i
        mhz = ax.lo + (k + 0.5) / len(part) * (ax.hi - ax.lo)
        return mhz if 88 <= mhz < 108 or ax.hi - ax.lo < 0.1 else signals._raster(mhz)

    def _timeline(self, surf, radio, live, job, r, offset, hits):
        total, pos = job.get("seconds") or self.rec["seconds"], live.get("pos") or 0
        ended, paused = live.get("ended"), job.get("paused")

        def play_pause():
            if ended:
                job["paused"] = False
                radio.send(cmd="seek", seconds=0)
            else:
                job["paused"] = not paused
            radio.send(cmd="pause", on=job["paused"])
        x = button(surf, hits, offset, r.x, r.y + 6, "Play again" if ended else "Play" if paused else "Pause", play_pause,
                   w=96)
        line = pygame.Rect(x + 8, r.y + 16, r.right - x - 120, 8)
        pygame.draw.rect(surf, GRID, line, border_radius=4)
        done = int(line.w * min(1, pos / max(total, 0.1)))
        pygame.draw.rect(surf, BLUE, (line.x, line.y, done, line.h), border_radius=4)
        pygame.draw.circle(surf, FG, (line.x + done, line.centery), 7)
        text(surf, f"{pos:.0f} / {total:.0f} s", (r.right, r.y + 12), FG, 13, right=True)

        def seek(p):
            k = max(0.0, min(1.0, (p[0] - offset[0] - line.x) / line.w))
            radio.send(cmd="seek", seconds=k * total)
        hits.append((line.inflate(10, 24).move(offset), seek))

    def _decoded(self, surf, radio, r):
        if self.sig["mode"] == "adsb":
            rows = radio.aircraft()
            inner = panel(surf, r, f"Aircraft ({len(rows)})", f"{radio.adsb_messages} messages this session")
            lines = [(a.get("callsign") or a["icao"], "  ".join(
                [f"address {a['icao']}"] + ([f"{a['alt_ft']:,.0f} ft"] if a.get("alt_ft") is not None else []) +
                ([f"{a['speed_kt']:.0f} kt"] if a.get("speed_kt") else []) +
                ([f"{a['lat']:.3f}, {a['lon']:.3f}"] if a.get("lat") is not None else [])), a["age_s"]) for a in rows]
            empty = "Listening. Aircraft in view report about twice a second: an antenna near a window or outside helps."
        else:
            rows = radio.ism.devices()
            inner = panel(surf, r, f"Decoded sensors and remotes ({len(rows)})",
                          f"{radio.ism.messages} messages this session")
            lines = [(f"{d['model']}  id {d['id']}", (f"{d['freq_mhz']:.3f} MHz  " if d.get("freq_mhz") else "") +
                      f"x{d['count']}  " + describe(d["readings"]), d["age_s"]) for d in rows]
            empty = ("Listening: the moving chart above is this band, live. Sensors report every 30-60 s, and remotes "
                     "only when pressed; each one is named here.")
        if not lines:
            for i, ln in enumerate(wrap(empty, inner.w, 13)):
                text(surf, ln, (inner.x, inner.y + 17 * i), DIM, 13)
        y = inner.y
        for name, detail, age in lines:
            if y + 17 > inner.bottom:
                break
            w = max(170, text(surf, name, (inner.x, y), CYAN, 13, True, maxw=220))
            text(surf, detail, (inner.x + w + 12, y), FG, 13, maxw=inner.w - w - 90)
            text(surf, fmt_age(age) + " ago", (inner.right, y), DIM, 12, right=True)
            y += 18

    def _side(self, surf, radio, live, r, offset, hits, mhz, rds, play, sig, tuned):
        pygame.draw.rect(surf, PANEL, r, border_radius=8)
        pygame.draw.rect(surf, GRID, r, 1, border_radius=8)
        x, y, w = r.x + 14, r.y + 12, r.w - 28
        rows = [("What", sig["what"])]
        if rds.get("genre"):
            rows.append(("Format", rds["genre"]))
        if sig.get("width_mhz"):
            wd = sig["width_mhz"]
            rows.append(("Width", f"{wd:.1f} MHz" if wd >= 1 else f"{wd * 1000:.0f} kHz"))
        if live.get("snr") is not None and live.get("mode"):
            rows.append(("Strength", f"{live['snr']:.0f} dB above the noise"))
        elif sig.get("above_floor_db"):
            rows.append(("Strength", f"{sig['above_floor_db']:.0f} dB above the noise"))
        for a, b in rows:
            text(surf, a, (x, y), DIM, 13)
            text(surf, b, (x + 76, y), FG, 13, maxw=w - 76)
            y += 19
        if rds.get("text"):
            text(surf, "Now", (x, y), DIM, 13)
            for ln in wrap(rds["text"], w - 76, 13)[:3]:
                text(surf, ln, (x + 76, y), CYAN, 13)
                y += 17
            y += 2
        word, acol = ACCESS[sig["access"]]
        y += 6
        lines = wrap(sig.get("why") or signals.service_at(mhz).why, w - 20, 12)
        box = pygame.Rect(x - 4, y, w + 8, 32 + 15 * len(lines))
        pygame.draw.rect(surf, (30, 35, 41), box, border_radius=6)
        pygame.draw.rect(surf, acol, (box.x, box.y + 6, 3, box.h - 12))
        text(surf, word, (x + 8, y + 7), acol, 13, True, maxw=w - 14)
        for i, ln in enumerate(lines):
            text(surf, ln, (x + 8, y + 26 + 15 * i), FG, 12)
        y = box.bottom + 12

        if live.get("away"):
            for ln in wrap(f"You've moved away from {tuned:.3f} MHz, so its sound is paused. Click a signal on the chart "
                           "to listen to it, or Reset view to go back.", w, 12):
                text(surf, ln, (x, y), AMBER, 12)
                y += 15
            y += 8
            mhz, rds = live["center"] / 1e6, {}           # recording saves what's on the chart now
        elif live.get("rate", 2_400_000) == 2_400_000:
            if signals.audio_mode(mhz) or live.get("mode") in ("wfm", "nfm", "am"):
                y = self._sound(surf, radio, live, r, offset, hits, mhz, x, y, w)
            elif signals.may_listen(mhz):
                for ln in wrap("To hear the raw sound of a signal here, drag across it on the chart.", w, 12):
                    text(surf, ln, (x, y), DIM, 12)
                    y += 15
                y += 8
        if play:
            y = self._contents(surf, radio, r, offset, hits, mhz, x, y, w)
        else:
            y = self._record(surf, radio, live, r, offset, hits, mhz, rds, x, y, w)
        if radio.note and time.time() - radio.note_t < 12 and y + 34 < r.bottom:
            for ln in wrap(radio.note, w, 12)[:3]:
                text(surf, ln, (x, y + 6), CYAN, 12)
                y += 15

    def _sound(self, surf, radio, live, r, offset, hits, mhz, x, y, w):
        if live.get("sound") == "none":
            for ln in wrap("No sound output on this PC: plug in headphones or speakers and it starts by itself. "
                           "Recording still saves a sound file.", w, 12):
                text(surf, ln, (x, y), AMBER, 12)
                y += 15
            y += 5
        else:
            bx = button(surf, hits, offset, x, y, "Unmute" if radio.muted else "Mute", radio.toggle_mute,
                        active=radio.muted, w=78)
            bar = pygame.Rect(bx + 34, y + 10, w - (bx - x) - 44, 8)
            text(surf, "vol", (bx + 4, y + 6), DIM, 12)
            pygame.draw.rect(surf, GRID, bar, border_radius=4)
            k = 0 if radio.muted else radio.volume
            pygame.draw.rect(surf, GREEN, (bar.x, bar.y, int(bar.w * k), bar.h), border_radius=4)
            pygame.draw.circle(surf, FG, (bar.x + int(bar.w * k), bar.centery), 7)
            hits.append((bar.inflate(14, 22).move(offset),
                         lambda p: radio.set_volume((p[0] - offset[0] - bar.x) / bar.w)))
            y += 36
        quiet = live.get("mode") in ("nfm", "am") and not live.get("open")
        text(surf, "Quiet: nobody is transmitting right now" if quiet else "Receiving sound" if live else "",
             (x, y), DIM if quiet else GREEN, 12, maxw=w - 80)
        lv = min(1.0, live.get("loud", 0) * 2.5)
        pygame.draw.rect(surf, GRID, (r.right - 84, y + 4, 70, 6), border_radius=3)
        pygame.draw.rect(surf, GREEN, (r.right - 84, y + 4, int(70 * lv), 6), border_radius=3)
        y += 20
        bx = x
        custom = live.get("custom")
        for m, lab in (("wfm", "Wide FM"), ("nfm", "Narrow FM"), ("am", "AM")):
            bx = button(surf, hits, offset, bx, y, lab, lambda m=m: radio.send(cmd="tune", freq=mhz * 1e6, mode=m),
                        active=live.get("mode") == m and not custom)
        y += 34
        wd = live.get("width", 0) / 1e3
        if custom:
            half = live["width"] / 2e6
            bx = x + 8 + text(surf, f"Your band: {wd:.1f} kHz", (x, y + 6), CYAN, 13, True)
            am = live.get("mode") == "am"
            for lab, m in (("FM", "wfm" if wd >= 100 and signals.audio_mode(mhz) == "wfm" else "nfm"), ("AM", "am")):
                bx = button(surf, hits, offset, bx, y, lab, lambda m=m: self.select(radio, mhz - half, mhz + half, m),
                            active=am == (m == "am"))
            y += 34
        elif wd:
            text(surf, f"{wd:g} kHz wide. Drag across the chart to set your own.", (x, y), DIM, 11, maxw=w)
            y += 18
        if live.get("mode") == "wfm":                  # only broadcast FM is sent in stereo
            bx = button(surf, hits, offset, x, y, "Stereo", lambda: radio.set_stereo(True), active=radio.stereo)
            bx = button(surf, hits, offset, bx, y, "Mono", lambda: radio.set_stereo(False), active=not radio.stereo)
            text(surf, "" if not radio.stereo else "in stereo" if live.get("stereo") else "weak or mono station",
                 (bx + 4, y + 7), GREEN if live.get("stereo") else DIM, 12, maxw=r.right - bx - 12)
            y += 34
        return y + 6

    def _record(self, surf, radio, live, r, offset, hits, mhz, rds, x, y, w):
        rec, rate = live.get("rec"), live.get("rate", 2.4e6)
        if rec is not None:
            button(surf, hits, offset, x, y, "Stop recording", lambda: radio.send(cmd="stop_record"), col=(170, 40, 48))
            if time.time() % 1 < 0.6:
                dot(surf, (x + 150, y + 14), RED, 6)
            size = rec * rate * 2 / 1e6
            text(surf, f"{int(rec) // 60}:{int(rec) % 60:02d}   " + (f"{size:.0f} MB" if size < 1000 else
                                                                    f"{size / 1000:.1f} GB"), (x + 164, y + 6), FG, 14, True)
            y += 34
            msg = "Recording until you press Stop. Going back to the list also stops and saves it."
        elif not signals.may_record(mhz):
            text(surf, "Recording is off for this band: it's private.", (x, y), DIM, 12, maxw=w)
            return y + 18
        else:
            lab = signals.service_at(mhz).label if live.get("away") else \
                rds.get("name") or self.sig.get("name") or self.sig["what"]
            button(surf, hits, offset, x, y, "Start recording", lambda: radio.send(cmd="record", label=lab),
                   col=(120, 42, 48))
            y += 34
            msg = ("Saves everything in this chart until you stop it, so you can tune to any signal in it later. "
                   f"About {rate * 120 / 1e6:.0f} MB a minute.")
        for ln in wrap(msg, w, 11):
            text(surf, ln, (x, y), DIM, 11)
            y += 14
        return y

    def _contents(self, surf, radio, r, offset, hits, mhz, x, y, w):
        text(surf, "Signals in this recording", (x, y), DIM, 14, True)
        y += 22
        for c in radio.contents:
            if y + 22 > r.bottom - 40:
                break
            row = pygame.Rect(x - 4, y, w + 8, 21)
            sel = abs(c["freq_mhz"] - mhz) < 0.004
            pygame.draw.rect(surf, (30, 60, 80) if sel else (32, 36, 42), row, border_radius=5)
            text(surf, f"{c['freq_mhz']:.3f}", (x + 2, y + 3), sp.kind_col(c["kind"]), 13, True)
            nm = radio.rds.get(round(c["freq_mhz"], 1), {}).get("name") if c["kind"] == "fm" else ""
            text(surf, nm or c["what"], (x + 72, y + 3), FG, 13, maxw=w - 130)
            text(surf, f"+{c['snr']:.0f} dB", (row.right - 6, y + 4), DIM, 12, right=True)
            hits.append((row.move(offset), lambda _p, f=c["freq_mhz"]: self.tune(radio, f)))
            y += 24
        button(surf, hits, offset, x, r.bottom - 38, "Show files", open_folder)
        return y


def open_folder():
    REC_DIR.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(REC_DIR)
