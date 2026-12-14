"""Fly tab: big stick gauges and arm state on the left, the selected aircraft's
own video on the right (feeds.yaml entries share the aircraft's key in
models.yaml), with an attitude indicator, compass and telemetry under it.

The attitude indicator uses the aircraft's own roll/pitch when it sends them
(MAVLink ATTITUDE, Tello state); otherwise it shows what the sticks command,
and says so."""

from __future__ import annotations
import math

import pygame

from receiver import view

from .ui import BG, FG, DIM, GRID, GREEN, RED, AMBER, BLUE, CYAN, PANEL, text, panel, font

SKY, GROUND = (40, 90, 150), (110, 80, 50)


def _norm(ch, cmap, name, default, centre=1500):
    return (ch[cmap.get(name, default) - 1] - centre) / 500.0


def draw_fly(surf, eng, model, telem, status, flash, feed, src, sticks, models, order, idx, hits=None, offset=(0, 0)):
    """hits (optional list) collects (window rect, ("model", index)) for the clickable aircraft list."""
    hits = [] if hits is None else hits
    W, H = surf.get_size()
    L = max(470, min(620, W * 42 // 100))
    ch = eng.channels_us()
    cmap = model.channel_map
    armed = eng.armed

    # ---- header ----
    text(surf, model.name, (14, 8), FG, 22, True, maxw=L - 170)
    text(surf, "ARMED" if armed else "DISARMED", (L - 8, 6), RED if armed else DIM, 24, True, right=True)
    low = status.lower().replace("no hardware", "")
    st_col = AMBER if any(w in low for w in ("lost", "fail", "refused", "error", "no ", "not ")) else DIM
    mode = f"mode {eng.mode}" + (f" ({telem['mode']})" if telem.get("mode") else "")
    text(surf, f"{status}   |   {mode}", (14, 36), st_col, 13, maxw=L - 200)
    if "vehicle_armed" in telem:
        va = telem["vehicle_armed"]
        text(surf, "vehicle reports " + ("ARMED" if va else "disarmed"), (L - 8, 36), RED if va else DIM, 13,
             right=True)

    # ---- gauges ----
    gy = 62
    gh = max(170, min(260, H - gy - 250, L - 290))
    thr = max(0.0, min(1.0, (ch[cmap.get("throttle", 3) - 1] - 1000) / 1000.0))
    tx, tw = 16, 54
    pygame.draw.rect(surf, GRID, (tx, gy + 20, tw, gh), border_radius=8)
    fh = int(gh * thr)
    pygame.draw.rect(surf, GREEN if armed else DIM, (tx, gy + 20 + gh - fh, tw, fh), border_radius=8)
    if model.throttle_style == "centered":
        pygame.draw.line(surf, FG, (tx - 4, gy + 20 + gh // 2), (tx + tw + 4, gy + 20 + gh // 2), 2)
    text(surf, f"{int(thr * 100)}%", (tx + tw // 2, gy), FG, 16, True, center=True)
    text(surf, "THROTTLE", (tx + tw // 2, gy + 24 + gh), DIM, 11, center=True)

    sx, ss = tx + tw + 22, gh
    box = pygame.Rect(sx, gy + 20, ss, ss)
    pygame.draw.rect(surf, GRID, box, border_radius=8)
    pygame.draw.line(surf, (60, 66, 74), (box.centerx, box.y), (box.centerx, box.bottom))
    pygame.draw.line(surf, (60, 66, 74), (box.x, box.centery), (box.right, box.centery))
    roll, pitch = _norm(ch, cmap, "roll", 1), _norm(ch, cmap, "pitch", 2)
    yaw = _norm(ch, cmap, "yaw", 4)
    p = (box.centerx + int(roll * ss / 2), box.centery - int(pitch * ss / 2))
    pygame.draw.line(surf, (50, 90, 130), box.center, p, 2)
    pygame.draw.circle(surf, BLUE, p, 12)
    text(surf, "ROLL / PITCH", (box.centerx, gy), DIM, 12, center=True)
    yy = box.bottom + 10
    pygame.draw.rect(surf, GRID, (sx, yy, ss, 18), border_radius=6)
    pygame.draw.line(surf, (60, 66, 74), (sx + ss // 2, yy), (sx + ss // 2, yy + 18))
    pygame.draw.circle(surf, BLUE, (sx + ss // 2 + int(yaw * ss / 2), yy + 9), 9)
    text(surf, "YAW", (sx, yy + 22), DIM, 11)

    # ---- link + channels in use ----
    cx = sx + ss + 22
    cw = L - cx - 8
    y = gy
    if cw > 100:
        text(surf, "LINK", (cx, y), DIM, 13, True)
        y += 20
        link = [("lq", "lq", "%"), ("rssi", "rssi", " dBm"), ("voltage", "batt", " V"), ("battery_pct", "batt", " %")]
        shown = 0
        for key, lab, unit in link:
            if key in telem:
                text(surf, f"{lab:<5}{telem[key]}{unit}", (cx, y), FG, 15)
                y += 20
                shown += 1
        if not shown:
            text(surf, "no link data", (cx, y), DIM, 13)
            y += 20
        y += 10
        text(surf, "CHANNELS", (cx, y), DIM, 13, True)
        y += 20
        for name, n in sorted(cmap.items(), key=lambda kv: kv[1]):
            if y > gy + gh + 30:
                break
            text(surf, f"{n:>2} {name:<9}{ch[n - 1]:>5}", (cx, y), FG, 13, maxw=cw)
            y += 17
    # ---- bottom left: controller + fleet ----
    y0 = yy + 40
    if H - y0 > 70:
        half = (L - 8) // 2
        inner = panel(surf, (8, y0, half - 4, H - y0 - 8), "Controller")
        _controller(surf, inner, sticks)
        inner = panel(surf, (8 + half + 4, y0, L - half - 12, H - y0 - 8), "Aircraft (click to fly)")
        y = inner.y
        for i, k in enumerate(order):
            if y + 22 > inner.bottom:
                break
            m = models[k]
            sel = i == idx
            row = pygame.Rect(inner.x - 4, y - 2, inner.w + 8, 21)
            pygame.draw.rect(surf, (30, 60, 80) if sel else (32, 36, 42), row, border_radius=5)
            text(surf, m.name, (inner.x + 2, y + 1), CYAN if sel else FG, 13, sel, maxw=inner.w - 4)
            hits.append((row.move(offset), ("model", i)))
            y += 24

    # ---- right: video ----
    vx = L + 8
    vw = W - vx - 8
    if vw < 200:
        return
    vh = min(int(vw * 9 / 16) + 40, H * 56 // 100)
    r = pygame.Rect(vx, 8, vw, vh)
    if feed is not None:
        view.draw_single(surf.subsurface(r), feed, src, 0, 1, True, "")
    else:
        pygame.draw.rect(surf, (8, 9, 11), r)
        text(surf, f"no video feed for '{model.key}'", (r.centerx, r.centery - 10), DIM, 14, center=True)
        text(surf, f"add a feed named '{model.key}' in receiver/config/feeds.yaml", (r.centerx, r.centery + 10),
             DIM, 12, center=True)
    pygame.draw.rect(surf, GRID, r, 1)

    # ---- instruments ----
    iy = r.bottom + 8
    ih = H - iy - 8
    if ih < 120:
        return
    d = min(ih - 40, (vw - 24) // 3)
    a_rect = pygame.Rect(vx, iy, d + 24, ih)
    inner = panel(surf, a_rect, "Attitude")
    att_roll, att_pitch = telem.get("roll"), telem.get("pitch")
    from_sticks = att_roll is None or att_pitch is None
    if from_sticks:
        att_roll, att_pitch = roll * 30, pitch * 25
    _attitude(surf, (inner.centerx, inner.y + d // 2 + 2), d // 2 - 4, att_roll, att_pitch)
    text(surf, "from sticks (no attitude data)" if from_sticks else f"roll {att_roll:+.0f}  pitch {att_pitch:+.0f}",
         (inner.centerx, inner.bottom - 12), AMBER if from_sticks else DIM, 11, center=True)

    c_rect = pygame.Rect(a_rect.right + 8, iy, d + 24, ih)
    inner = panel(surf, c_rect, "Heading")
    _compass(surf, (inner.centerx, inner.y + d // 2 + 2), d // 2 - 4, telem.get("heading"))
    hd = telem.get("heading")
    text(surf, f"{hd:.0f} deg" if hd is not None else "no heading data", (inner.centerx, inner.bottom - 12),
         FG if hd is not None else DIM, 11, center=True)

    t_rect = pygame.Rect(c_rect.right + 8, iy, W - c_rect.right - 16, ih)
    inner = panel(surf, t_rect, "Telemetry")
    y = inner.y
    if telem.get("lat") is not None:
        text(surf, f"{telem['lat']:.6f}", (inner.x, y), GREEN, 15, True)
        text(surf, f"{telem['lon']:.6f}", (inner.x, y + 18), GREEN, 15, True)
        y += 42
    else:
        text(surf, "no GPS position", (inner.x, y), DIM, 13)
        y += 22
    for key, label, unit in (("alt", "alt", "m"), ("speed", "speed", "m/s"), ("sats", "sats", ""),
                             ("battery_pct", "battery", "%"), ("voltage", "battery", "V"), ("text", "", "")):
        if key in telem and y + 16 <= inner.bottom:
            val = f"{telem[key]} {unit}".strip()
            text(surf, f"{label:<8}{val}" if label else val, (inner.x, y), FG, 13, maxw=inner.w)
            y += 18


def _controller(surf, inner, sticks):
    y = inner.y
    if sticks.joy is not None:
        text(surf, sticks.name, (inner.x, y), GREEN, 13, True, maxw=inner.w)
        y += 18
        text(surf, f"profile: {sticks.profile_name}", (inner.x, y), DIM, 12, maxw=inner.w)
        y += 18
        for i, v in enumerate(sticks.raw_axes()[:8]):
            if y + 14 > inner.bottom:
                break
            text(surf, f"ax{i}", (inner.x, y), DIM, 12)
            bx, bw = inner.x + 34, inner.w - 34
            pygame.draw.rect(surf, GRID, (bx, y + 3, bw, 8), border_radius=3)
            pygame.draw.circle(surf, BLUE, (bx + int((v + 1) / 2 * bw), y + 7), 5)
            y += 15
    else:
        text(surf, "keyboard", (inner.x, y), FG, 13, True)
        y += 18
        for ln in ("plug in a gamepad or an RC", "transmitter (USB joystick)", "",
                   "W/S throttle  A/D yaw", "arrows pitch/roll", "Space arm", "Backspace DISARM",
                   "X cut  1/2/3 mode"):
            if y + 14 > inner.bottom:
                break
            text(surf, ln, (inner.x, y), DIM, 12)
            y += 15


def _attitude(surf, c, r, roll, pitch):
    """Artificial horizon: sky/ground disc rotated by roll, shifted by pitch."""
    if r < 20:
        return
    size = r * 2
    disc = pygame.Surface((size * 2, size * 2), pygame.SRCALPHA)
    shift = int(max(-60, min(60, pitch)) / 60 * r)
    disc.fill(SKY, (0, 0, size * 2, size + shift))
    disc.fill(GROUND, (0, size + shift, size * 2, size - shift))
    pygame.draw.line(disc, FG, (0, size + shift), (size * 2, size + shift), 2)
    for deg in (-20, -10, 10, 20):
        yy = size + shift - int(deg / 60 * r)
        w = r // 3 if deg % 20 else r // 2
        pygame.draw.line(disc, (230, 230, 230), (size - w // 2, yy), (size + w // 2, yy), 1)
    rot = pygame.transform.rotate(disc, roll)
    mask = pygame.Surface((size, size), pygame.SRCALPHA)
    pygame.draw.circle(mask, (255, 255, 255, 255), (r, r), r)
    rr = rot.get_rect(center=(r, r))
    view_s = pygame.Surface((size, size), pygame.SRCALPHA)
    view_s.blit(rot, rr)
    view_s.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    surf.blit(view_s, (c[0] - r, c[1] - r))
    pygame.draw.circle(surf, GRID, c, r, 2)
    # fixed aircraft symbol
    pygame.draw.line(surf, AMBER, (c[0] - r // 2, c[1]), (c[0] - r // 6, c[1]), 3)
    pygame.draw.line(surf, AMBER, (c[0] + r // 6, c[1]), (c[0] + r // 2, c[1]), 3)
    pygame.draw.circle(surf, AMBER, c, 3)


def _compass(surf, c, r, heading):
    if r < 20:
        return
    pygame.draw.circle(surf, BG, c, r)
    pygame.draw.circle(surf, GRID, c, r, 2)
    hd = heading or 0.0
    f = font(12, True)
    for deg in range(0, 360, 30):
        a = math.radians(deg - hd)
        x1, y1 = c[0] + math.sin(a) * (r - 2), c[1] - math.cos(a) * (r - 2)
        x2, y2 = c[0] + math.sin(a) * (r - (10 if deg % 90 == 0 else 6)), c[1] - math.cos(a) * (r - (10 if deg % 90 == 0 else 6))
        pygame.draw.line(surf, FG if deg % 90 == 0 else DIM, (x1, y1), (x2, y2), 2)
        if deg % 90 == 0:
            lab = "NESW"[deg // 90]
            img = f.render(lab, True, RED if lab == "N" else FG)
            lx, ly = c[0] + math.sin(a) * (r - 22), c[1] - math.cos(a) * (r - 22)
            surf.blit(img, (lx - img.get_width() / 2, ly - img.get_height() / 2))
    col = CYAN if heading is not None else GRID
    pygame.draw.polygon(surf, col, [(c[0], c[1] - r + 26), (c[0] - 7, c[1] + 6), (c[0] + 7, c[1] + 6)])
