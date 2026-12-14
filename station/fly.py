"""Fly tab: the cockpit HUD, the selected aircraft's own video feed beside it
(feeds.yaml entries share the aircraft's key in models.yaml), the controller
in use, and the aircraft's position."""

from __future__ import annotations

import pygame

from cockpit import hud
from receiver import view

from .ui import FG, DIM, GRID, GREEN, RED, AMBER, BLUE, CYAN, text, panel

HUD_W, HUD_H = 760, 456   # the HUD was laid out for a 760x420 window; a bit more keeps its status line clear


def draw_fly(surf, eng, model, telem, status, flash, feed, src, sticks, models, order, idx):
    W, H = surf.get_size()
    hw = min(HUD_W, W - 8)
    hud.draw(surf.subsurface((0, 0, hw, min(HUD_H, H))), eng, model, telem, status, flash, flip=False,
             footer=False)

    # --- aircraft video, picture in picture ---
    vx = hw + 8
    vw = W - vx - 8
    if vw > 160:
        vh = min(int(vw * 9 / 16) + 52, H // 2)
        r = pygame.Rect(vx, 8, vw, vh)
        if feed is not None:
            view.draw_single(surf.subsurface(r), feed, src, 0, 1, True, "")
        else:
            pygame.draw.rect(surf, (8, 9, 11), r)
            text(surf, f"no video feed named '{model.key}'", (r.centerx, r.centery - 8), DIM, 13, center=True)
            text(surf, "add one in receiver/config/feeds.yaml", (r.centerx, r.centery + 10), DIM, 12, center=True)
        pygame.draw.rect(surf, GRID, r, 1)

        # --- position ---
        inner = panel(surf, (vx, r.bottom + 8, vw, H - r.bottom - 16), "Position / telemetry")
        y = inner.y
        if telem.get("lat") is not None:
            text(surf, f"{telem['lat']:.6f}, {telem['lon']:.6f}", (inner.x, y), GREEN, 15, True)
            y += 20
        else:
            text(surf, "no GPS position from this aircraft", (inner.x, y), DIM, 13)
            y += 18
        for key, label, unit in (("alt", "altitude", "m"), ("speed", "speed", "m/s"), ("heading", "heading", "deg"),
                                 ("sats", "satellites", ""), ("battery_pct", "battery", "%"),
                                 ("voltage", "battery", "V"), ("mode", "flight mode", ""), ("text", "message", "")):
            if key in telem and y < inner.bottom - 14:
                text(surf, f"{label:<12} {telem[key]} {unit}", (inner.x, y), FG, 13, maxw=inner.w)
                y += 17

    # --- below the HUD: controller + fleet ---
    y0 = HUD_H + 8
    if H - y0 < 60:
        return
    half = hw // 2 - 4
    inner = panel(surf, (8, y0, half, H - y0 - 8), "Controller")
    y = inner.y
    if sticks.joy is not None:
        text(surf, sticks.name, (inner.x, y), GREEN, 14, True, maxw=inner.w)
        y += 18
        text(surf, f"profile: {sticks.profile_name}  (config/sticks.yaml)", (inner.x, y), DIM, 12)
        y += 18
        for i, v in enumerate(sticks.raw_axes()[:8]):
            if y > inner.bottom - 12:
                break
            text(surf, f"axis {i}", (inner.x, y), DIM, 12)
            bx, bw = inner.x + 56, inner.w - 110
            pygame.draw.rect(surf, GRID, (bx, y + 3, bw, 8), border_radius=3)
            pygame.draw.line(surf, DIM, (bx + bw // 2, y + 1), (bx + bw // 2, y + 12))
            px = bx + int((v + 1) / 2 * bw)
            pygame.draw.circle(surf, BLUE, (px, y + 7), 5)
            text(surf, f"{v:+.2f}", (inner.right, y), FG, 12, right=True)
            y += 15
    else:
        text(surf, "keyboard (plug in a gamepad or an", (inner.x, y), FG, 13)
        text(surf, "RC transmitter in USB joystick mode)", (inner.x, y + 17), FG, 13)
        y += 42
        for ln in ("W/S throttle  A/D yaw", "arrows pitch/roll", "Space arm  Backspace DISARM",
                   "X throttle cut  1/2/3 flight mode", "F1/F2 ELRS band  Tab next aircraft"):
            if y > inner.bottom - 12:
                break
            text(surf, ln, (inner.x, y), DIM, 12)
            y += 15

    inner = panel(surf, (8 + half + 8, y0, hw - half - 16, H - y0 - 8), "Aircraft (Tab to switch)")
    y = inner.y
    for i, k in enumerate(order):
        if y > inner.bottom - 12:
            break
        m = models[k]
        sel = i == idx
        text(surf, ("> " if sel else "  ") + m.name, (inner.x, y), CYAN if sel else FG, 13, sel, maxw=inner.w)
        y += 16
