"""Shared drawing for the ground station: colours (same as the cockpit HUD and
the video receiver, so everything reads as one system), text, panels, buttons."""

from __future__ import annotations
import math

import pygame

from cockpit.hud import BG, FG, DIM, GRID, GREEN, RED, AMBER, BLUE, font

PANEL = (26, 29, 34)
CYAN = (80, 210, 220)
PURPLE = (180, 130, 240)

__all__ = ["BG", "FG", "DIM", "GRID", "GREEN", "RED", "AMBER", "BLUE", "PANEL", "CYAN", "PURPLE",
           "font", "text", "panel", "Button", "bar_color", "distance_bearing", "offset_m", "sparkline", "dot",
           "fmt_age"]


def text(surf, s, pos, col=FG, size=14, bold=False, right=False, center=False, maxw=None):
    f = font(size, bold)
    s = str(s)
    if maxw:
        while s and f.size(s)[0] > maxw:
            s = s[:-1]
    img = f.render(s, True, col)
    x, y = pos
    if right:
        x -= img.get_width()
    elif center:
        x -= img.get_width() // 2
    surf.blit(img, (x, y))
    return img.get_width()


def panel(surf, rect, title=None, note=None):
    """A rounded panel with an optional title; returns the inner content rect."""
    r = pygame.Rect(rect)
    pygame.draw.rect(surf, PANEL, r, border_radius=8)
    pygame.draw.rect(surf, GRID, r, 1, border_radius=8)
    top = r.y + 8
    if title:
        text(surf, title, (r.x + 12, r.y + 8), DIM, 15, True)
        if note:
            text(surf, note, (r.right - 12, r.y + 10), DIM, 12, right=True)
        top = r.y + 32
    return pygame.Rect(r.x + 12, top, r.w - 24, r.bottom - top - 8)


class Button:
    def __init__(self, label, action, enabled=True):
        self.label, self.action, self.enabled = label, action, enabled
        self.rect = pygame.Rect(0, 0, 0, 0)

    def draw(self, surf, pos, offset=(0, 0), active=False):
        f = font(14, True)
        w = f.size(self.label)[0] + 24
        self.rect = pygame.Rect(pos[0], pos[1], w, 28)
        col = BLUE if active else (GRID if self.enabled else PANEL)
        pygame.draw.rect(surf, col, self.rect, border_radius=6)
        pygame.draw.rect(surf, BLUE if self.enabled else GRID, self.rect, 1, border_radius=6)
        text(surf, self.label, (self.rect.x + 12, self.rect.y + 6), FG if self.enabled else DIM, 14, True)
        # remember where it is on the window, for clicks
        self.hit = self.rect.move(offset)
        return self.rect.right

    def clicked(self, pos) -> bool:
        return self.enabled and getattr(self, "hit", None) is not None and self.hit.collidepoint(pos)


def bar_color(pct, warn, bad):
    if pct is None:
        return GRID
    return RED if pct >= bad else AMBER if pct >= warn else GREEN


def distance_bearing(lat0, lon0, lat1, lon1):
    """Metres and degrees (true) from point 0 to point 1. Good to a few metres at drone ranges."""
    dy = (lat1 - lat0) * 111_320.0
    dx = (lon1 - lon0) * 111_320.0 * math.cos(math.radians((lat0 + lat1) / 2))
    return math.hypot(dx, dy), (math.degrees(math.atan2(dx, dy)) + 360) % 360


def offset_m(lat0, lon0, lat1, lon1):
    """(east, north) metres from point 0 to point 1."""
    dy = (lat1 - lat0) * 111_320.0
    dx = (lon1 - lon0) * 111_320.0 * math.cos(math.radians((lat0 + lat1) / 2))
    return dx, dy


def sparkline(surf, rect, values, lo=None, hi=None, col=BLUE, fill=True, baseline=None):
    """A small line chart of `values` (None = gap) across `rect`, oldest on the left."""
    r = pygame.Rect(rect)
    vals = [v for v in values if v is not None]
    if len(vals) < 2 or r.w < 4:
        return
    lo = min(vals) if lo is None else lo
    hi = max(vals) if hi is None else hi
    if hi - lo < 1e-9:
        hi = lo + 1
    n = len(values)
    pts, runs = [], []
    for i, v in enumerate(values):
        if v is None:
            if len(pts) > 1:
                runs.append(pts)
            pts = []
            continue
        x = r.x + int(i * (r.w - 1) / max(1, n - 1))
        y = r.bottom - 1 - int((min(max(v, lo), hi) - lo) / (hi - lo) * (r.h - 1))
        pts.append((x, y))
    if len(pts) > 1:
        runs.append(pts)
    if baseline is not None:
        by = r.bottom - 1 - int((baseline - lo) / (hi - lo) * (r.h - 1))
        pygame.draw.line(surf, GRID, (r.x, by), (r.right, by))
    for p in runs:
        if fill:
            dim = tuple(c // 3 for c in col)
            pygame.draw.polygon(surf, dim, p + [(p[-1][0], r.bottom - 1), (p[0][0], r.bottom - 1)])
        pygame.draw.lines(surf, col, False, p, 2 if r.h > 30 else 1)


def dot(surf, pos, col, r=5):
    pygame.draw.circle(surf, col, pos, r)


def fmt_age(s):
    s = int(s)
    return f"{s} s" if s < 90 else f"{s // 60} min" if s < 5400 else f"{s / 3600:.1f} h"
