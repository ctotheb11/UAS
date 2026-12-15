"""The frequency charts: one look for every sensor. Each band has a colour and a plain name
(FM radio, TV, cell phones...) that can be switched on and off."""

from __future__ import annotations
import math

import numpy as np
import pygame

from rfsurvey import signals
from .ui import BLUE, DIM, FG, GRID, text, font

PLOT_BG = (14, 16, 19)
SENSOR_COL = {"rtl": (90, 170, 245), "wifi": (70, 205, 130), "ble": (180, 130, 240), "cc": (235, 180, 60)}
KINDS = {          # kind: (colour, name of the group)
    "fm": ((255, 170, 70), "FM radio"), "tv": ((235, 95, 120), "Television"),
    "cell": ((150, 120, 235), "Cell phones"), "air": ((80, 200, 230), "Aircraft radio"),
    "adsb": ((80, 200, 230), "Aircraft positions"), "weather": ((90, 215, 150), "Weather radio"),
    "ham": ((190, 200, 90), "Amateur radio"), "twoway": ((225, 205, 100), "Two-way radio"),
    "marine": ((95, 160, 235), "Marine radio"), "safety": ((240, 120, 80), "Public safety"),
    "mil": ((140, 155, 125), "Military / gov"), "sensor": ((240, 130, 220), "Sensors"),
    "paging": ((170, 150, 135), "Pagers"), "gps": ((120, 190, 175), "GPS"), "sat": ((130, 170, 210), "Satellite"),
    "video": ((255, 120, 60), "Analog video"), "data": ((140, 150, 165), "Data links"),
    "other": ((125, 130, 140), "Other / unknown"),
}
LABELS = [         # what's written above the chart
    (27.41, 50, "twoway", "Low band"),
    (54, 88, "tv", "TV 2-6"), (88, 108, "fm", "FM radio"), (118, 137, "air", "Aircraft voice"),
    (144, 148, "ham", "Ham"), (150.8, 162.39, "twoway", "Two-way"), (162.39, 162.56, "weather", "Weather"),
    (174, 216, "tv", "TV 7-13"), (225, 400, "mil", "Military air"), (433.05, 434.79, "sensor", "433 sensors"),
    (450, 470, "twoway", "Two-way"), (470, 608, "tv", "TV 14-36"), (617, 758, "cell", "Cell phones"),
    (768, 817, "safety", "Public safety"), (862, 894, "cell", "Cell"), (902, 928, "sensor", "915 sensors"),
    (928, 960, "paging", "Pagers"), (1085, 1095, "adsb", "Aircraft (ADS-B)"), (1240, 1300, "video", "1.2G video"),
    (1559, 1610, "gps", "GPS"), (1710, 1766, "cell", "Cell"),
]
CHANNEL_MHZ = {ch: 2407 + 5 * ch for ch in range(1, 14)}
_freqs = (signals.LO + (np.arange(int(round((signals.HI - signals.LO) / signals.BIN))) + 0.5) * signals.BIN) / 1e6


def kind_col(kind):
    return KINDS.get(kind, KINDS["other"])[0]


def dim(col, k=0.3):
    return tuple(int(c * k) for c in col)


class Axis:
    """MHz <-> pixels across a rect; log scale for wide spans so the low bands stay readable."""

    def __init__(self, x, w, lo, hi, log=False):
        self.x, self.w, self.lo, self.hi, self.log = x, w, lo, hi, log

    def px(self, f):
        t = math.log(f / self.lo) / math.log(self.hi / self.lo) if self.log else (f - self.lo) / (self.hi - self.lo)
        return self.x + t * self.w

    def mhz(self, x):
        t = (x - self.x) / self.w
        return self.lo * (self.hi / self.lo) ** t if self.log else self.lo + t * (self.hi - self.lo)

    def ticks(self):
        if self.log and self.hi / self.lo > 8:
            return [f for f in (30, 50, 100, 200, 300, 500, 700, 1000, 1500, 2000, 3000, 5000) if self.lo < f < self.hi]
        span = self.hi - self.lo
        step = 10 ** math.floor(math.log10(span / 4))
        step *= next(m for m in (1, 2, 5, 10) if span / (step * m) <= 9)
        f = math.ceil(self.lo / step) * step
        out = []
        while f < self.hi:
            out.append(round(f, 6))
            f += step
        return out


def fmt_mhz(f, span=0.0):
    if f >= 1000 and span > 300:
        return f"{f / 1000:g} GHz"
    return f"{f:.0f}" if f == int(f) else f"{f:.3f}".rstrip("0")


def frame(surf, rect, axis, db_max, marks=True, unit=True):
    """Background, dB lines and frequency ticks."""
    r = pygame.Rect(rect)
    pygame.draw.rect(surf, PLOT_BG, r)
    for k in range(0, int(db_max) + 1, 10):
        y = r.bottom - int(k / db_max * r.h)
        pygame.draw.line(surf, (32, 36, 42), (r.x, y), (r.right - 1, y))
        if unit and k and y > r.y + 4:
            text(surf, f"+{k}", (r.x + 3, y + 1), (90, 96, 104), 10)
    if marks:
        for f in axis.ticks():
            x = int(axis.px(f))
            pygame.draw.line(surf, (32, 36, 42), (x, r.y), (x, r.bottom))
            text(surf, fmt_mhz(f, axis.hi - axis.lo), (x, r.bottom + 3), DIM, 11, center=True)


def bands(surf, rect, axis, top):
    """Coloured columns and names for the bands; names go in up to three rows above the plot."""
    r = pygame.Rect(rect)
    tint = pygame.Surface((r.w, r.h), pygame.SRCALPHA)
    rows = [r.x - 100] * 3
    f12 = font(11, True)
    for lo, hi, kind, name in LABELS:
        a, b = max(lo, axis.lo), min(hi, axis.hi)
        if a >= b:
            continue
        x0, x1 = axis.px(a), axis.px(b)
        col = kind_col(kind)
        tint.fill((*col, 26), (x0 - r.x, 0, max(1, x1 - x0), r.h))
        w = f12.size(name)[0]
        x = min(max(r.x, (x0 + x1) / 2 - w / 2), r.right - w)
        row = next((i for i, end in enumerate(rows) if x > end + 8), None)
        if row is None:
            continue
        rows[row] = x + w
        y = top + row * 13
        text(surf, name, (int(x), y), col, 11, True)
        pygame.draw.line(surf, dim(col, 0.6), (int((x0 + x1) / 2), y + 13), (int((x0 + x1) / 2), r.y))
    surf.blit(tint, r)


def trace(surf, rect, axis, above, db_max, coloured):
    """The RTL-SDR sweep: the strongest level in each pixel column, dB above the noise."""
    r = pygame.Rect(rect)
    i0, i1 = np.searchsorted(_freqs, [axis.lo, axis.hi])
    if i1 - i0 < 2:
        return
    f, v = _freqs[i0:i1], above[i0:i1]
    if axis.log:
        cols = np.log(f / axis.lo) / math.log(axis.hi / axis.lo) * r.w
    else:
        cols = (f - axis.lo) / (axis.hi - axis.lo) * r.w
    cols = cols.astype(int)
    uniq, starts = np.unique(cols, return_index=True)
    top = np.maximum.reduceat(v, starts)
    if len(uniq) < r.w * 0.7:                    # fewer bins than pixels: join the dots
        xs = np.arange(r.w)
        top = np.interp(xs, uniq, top)
        uniq = xs
    ys = r.bottom - 1 - (np.clip(top, 0, db_max) / db_max * (r.h - 1)).astype(int)
    base = SENSOR_COL["rtl"]
    pts = [(r.x + int(x), int(y)) for x, y in zip(uniq, ys)]
    col = base
    for x, y in pts:
        if coloured:
            col = kind_col(signals.service_at(axis.mhz(x)).kind)
        if y < r.bottom - 2:
            pygame.draw.line(surf, dim(col, 0.55), (x, y), (x, r.bottom - 1))
    if len(pts) > 1:
        pygame.draw.lines(surf, base if not coloured else (205, 212, 220), False, pts)


def hump(surf, rect, axis, centre, width, level, db_max, col, fill=True):
    """A Wi-Fi channel or Bluetooth lane as a rounded hump."""
    r = pygame.Rect(rect)
    if level <= 0:
        return
    h = min(level, db_max) / db_max * (r.h - 4)
    pts = []
    for k in range(25):
        t = k / 24 * 2 - 1
        pts.append((axis.px(centre + t * width / 2), r.bottom - 1 - h * (1 - abs(t) ** 6)))
    if fill:
        pygame.draw.polygon(surf, dim(col, 0.3), pts + [(pts[-1][0], r.bottom - 1), (pts[0][0], r.bottom - 1)])
    pygame.draw.aalines(surf, col, False, pts)


def cursor(surf, rect, axis, mouse, lines):
    """A hair line and a small box saying what's under the mouse."""
    r = pygame.Rect(rect)
    if not r.collidepoint(mouse):
        return
    pygame.draw.line(surf, (110, 116, 124), (mouse[0], r.y), (mouse[0], r.bottom))
    f = font(12)
    w = max(f.size(s)[0] for s in lines) + 16
    box = pygame.Rect(mouse[0] + 12, mouse[1] + 10, w, 16 * len(lines) + 8)
    if box.right > r.right:
        box.right = mouse[0] - 12
    if box.bottom > r.bottom:
        box.bottom = r.bottom
    pygame.draw.rect(surf, (36, 41, 48), box, border_radius=5)
    pygame.draw.rect(surf, BLUE, box, 1, border_radius=5)
    for i, s in enumerate(lines):
        text(surf, s, (box.x + 8, box.y + 4 + 16 * i), FG if i == 0 else DIM, 12)


def pick(sigs, axis, x, reach=5):
    """What a click at pixel x opens: the signal right under it, else exactly that frequency."""
    f = axis.mhz(x)
    best = min((s for s in sigs if s["width_mhz"] < 2), key=lambda s: abs(axis.px(s["freq_mhz"]) - x), default=None)
    if best is not None and abs(axis.px(best["freq_mhz"]) - x) <= reach:
        return best
    wide = next((s for s in sigs if s["width_mhz"] >= 2 and abs(s["freq_mhz"] - f) <= s["width_mhz"] / 2), None)
    if wide:                                          # wider than the live view: the part that was clicked
        return dict(wide, freq_mhz=round(f, 4), width_mhz=0.0)
    return signals.spot(f)


class ScrollBar:
    """The strip under a chart's numbers: where the chart is within everything that can be tuned. Drag the handle,
    click a place to go there, or use the wheel for small steps. `go(mhz)` centres the chart there."""
    H = 12

    def __init__(self):
        self.held = None                              # (pointer minus handle, pointer last seen)
        self.ax = None

    def follow(self, mouse, go):
        """Before drawing the chart: move it if the handle is being dragged."""
        if self.held is None or self.ax is None:
            return
        grab, last = self.held
        if mouse[0] != last:
            self.held = (grab, mouse[0])
            go(self._at(mouse[0] - grab))

    def _at(self, x):
        return self.ax.mhz(max(self.ax.x, min(self.ax.x + self.ax.w, x)))

    def draw(self, surf, rect, lo, hi, limits, mouse, offset, hits, wheels, go, step, note="", log=True):
        r = pygame.Rect(rect)
        ax = self.ax = Axis(r.x, r.w, *limits, log=log)
        a, b = ax.px(max(lo, limits[0])), ax.px(min(hi, limits[1]))
        mid = ax.px(math.sqrt(lo * hi) if log else (lo + hi) / 2)
        if b - a < 26:
            a = max(r.x, min(r.right - 26, mid - 13))
            b = a + 26
        pygame.draw.rect(surf, (30, 34, 40), r, border_radius=5)
        for f0, f1, kind, _name in LABELS:            # the bands' colours, to find your way
            if f1 > limits[0] and f0 < limits[1]:
                x0, x1 = ax.px(max(f0, limits[0])), ax.px(min(f1, limits[1]))
                pygame.draw.rect(surf, dim(kind_col(kind), 0.5), (int(x0), r.y + 4, max(1, int(x1 - x0)), r.h - 8))
        zone = r.inflate(12, 6)                        # easy to grab, ends included
        over = zone.collidepoint(mouse)
        handle = pygame.Rect(int(a), r.y, int(b - a), r.h)
        glass = pygame.Surface(handle.size, pygame.SRCALPHA)
        pygame.draw.rect(glass, (*BLUE, 150 if over or self.held else 95), glass.get_rect(), border_radius=5)
        surf.blit(glass, handle)
        pygame.draw.rect(surf, FG if self.held else BLUE, handle, 1, border_radius=5)
        if over or self.held:
            x = max(r.x, min(r.right - 1, mouse[0]))
            f = self._at(x - (self.held[0] if self.held else 0))
            cursor(surf, pygame.Rect(r.x, r.y - 74, r.w, 74), ax, (x, r.y - 72),
                   [f"{f:.1f} MHz  {signals.service_at(f).label}", note or "drag or click to go there   wheel: small steps"])

        def press(pos):
            x = pos[0] - offset[0]
            on = handle.collidepoint(x, r.centery) and handle.w < r.w * 0.95
            self.held = (x - mid if on else 0, x)
            if not on:
                go(self._at(x))
        hits.append((zone.move(offset), press))
        wheels.insert(0, (zone.move(offset), lambda n, _pos: step(-n)))


def wifi_levels(svc):
    """{channel: strongest signal in dB above -95 dBm} from the networks heard."""
    out: dict[int, float] = {}
    for a in svc.book.networks():
        out[a["channel"]] = max(out.get(a["channel"], 0), a["rssi"] + 95)
    return out


def mouse_in(offset, scale):
    m = pygame.mouse.get_pos()
    return int(m[0] / scale) - offset[0], int(m[1] / scale) - offset[1]


def bar_label(surf, x, y, col, s):
    pygame.draw.rect(surf, col, (x, y + 3, 10, 10), border_radius=2)
    return x + 15 + text(surf, s, (x + 15, y), DIM, 12) + 14


__all__ = ["ScrollBar", "Axis", "GRID", "KINDS", "LABELS", "SENSOR_COL", "CHANNEL_MHZ", "bands", "bar_label", "cursor", "dim",
           "fmt_mhz", "frame", "hump", "kind_col", "mouse_in", "pick", "trace", "wifi_levels"]
