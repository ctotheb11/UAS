"""Drawing: letterboxed video, link overlay, NO SIGNAL card, grid of feeds.
Colours and fonts match the cockpit HUD so the two windows read as one system."""

from __future__ import annotations
import time

import pygame

BG = (18, 20, 24)
FG = (220, 224, 230)
DIM = (120, 128, 138)
GRID = (44, 48, 54)
GREEN = (60, 200, 120)
RED = (230, 80, 80)
AMBER = (235, 180, 60)
BLUE = (90, 170, 240)

STALE_S = 0.5   # no new frame for this long -> the picture is frozen; say so

_fonts = {}
_surf_cache = {}   # id(source) -> (seq, native surface)


def _font(size, bold=False):
    k = (size, bold)
    if k not in _fonts:
        _fonts[k] = pygame.font.SysFont("consolas,dejavusansmono,menlo,couriernew", size, bold=bold)
    return _fonts[k]


class Flash:
    def __init__(self):
        self._msg, self._until = "", 0.0

    def show(self, msg, secs=2.5):
        self._msg, self._until = msg, time.time() + secs

    def text(self):
        return self._msg if time.time() < self._until else ""


def frame_surface(fr):
    return pygame.image.frombuffer(fr.rgb, (fr.w, fr.h), "RGB")


def _native(src, fr):
    hit = _surf_cache.get(id(src))
    if hit and hit[0] == fr.seq:
        return hit[1]
    s = frame_surface(fr)
    _surf_cache[id(src)] = (fr.seq, s)
    return s


def _fit(w, h, box):
    bx, by, bw, bh = box
    scale = min(bw / w, bh / h)
    dw, dh = max(1, int(w * scale)), max(1, int(h * scale))
    return pygame.Rect(bx + (bw - dw) // 2, by + (bh - dh) // 2, dw, dh)


def _text(screen, s, pos, col=FG, size=14, bold=False, shadow=True):
    f = _font(size, bold)
    if shadow:
        screen.blit(f.render(s, True, (0, 0, 0)), (pos[0] + 1, pos[1] + 1))
    img = f.render(s, True, col)
    screen.blit(img, pos)
    return img.get_width()


def _video(screen, src, box, big=True):
    """Draw the newest frame of `src` into `box`. Returns the frame's age (s)
    or None if there has never been a picture."""
    fr = src.latest() if src else None
    rect = pygame.Rect(box)
    if fr is None:
        pygame.draw.rect(screen, (8, 9, 11), rect)
        return None
    surf = _native(src, fr)
    r = _fit(fr.w, fr.h, box)
    screen.fill((0, 0, 0), rect)
    screen.blit(pygame.transform.scale(surf, r.size), r.topleft)
    return time.monotonic() - fr.t


def _state(src, age):
    """(label, colour) for the link badge."""
    if src is None:
        return "NO VIDEO", RED
    if age is not None and age < STALE_S:
        return "LIVE", GREEN
    if age is not None:
        return f"FROZEN {age:4.1f}s", AMBER
    return src.status.upper(), AMBER if src.status != "no signal" else RED


def _center_card(screen, box, title, lines, col):
    x, y, w, h = box
    cy = y + h // 2 - 10 * (len(lines) + 1)
    f = _font(26 if w > 500 else 16, True)
    img = f.render(title, True, col)
    screen.blit(img, (x + (w - img.get_width()) // 2, cy))
    cy += img.get_height() + 6
    for ln in lines:
        img = _font(14 if w > 500 else 11).render(ln, True, DIM)
        screen.blit(img, (x + (w - img.get_width()) // 2, cy))
        cy += img.get_height() + 2


def what_to_check(feed) -> str:
    """One plain step to try when a feed shows no picture."""
    o, k = feed.opts, feed.source
    if k == "uvc":
        return f"Plug in the USB video receiver (video device {o.get('device', 0)}) and power the video transmitter."
    if k in ("udp", "rtp"):
        return (f"Waiting for video on port {o.get('port', '?')}: is the drone on, connected, "
                "and sending video to this PC?")
    if k in ("rtsp", "http", "url"):
        return f"Can't reach {o.get('url', 'the camera')}: is it on, and on the same network as this PC?"
    if k == "file":
        return f"Can't open the file {o.get('path', '')}."
    return "Starting the test pattern..."


def draw_single(screen, feed, src, idx, total, overlay, flash):
    W, H = screen.get_size()
    screen.fill(BG)
    age = _video(screen, src, (0, 0, W, H))
    label, col = _state(src, age)

    if age is None:
        lines = []
        if src is None:
            lines.append("starting...")
        else:
            lines.append(what_to_check(feed))
            lines.append(f"{feed.source}: {src.status}" + (f", retrying ({src.reconnects})" if src.reconnects else ""))
            if src.error:
                lines.append(src.error[:90])
        if feed.notes:
            lines.append(feed.notes)
        _center_card(screen, (0, 0, W, H), "NO SIGNAL", lines, RED)

    if overlay:
        bar = pygame.Surface((W, 52), pygame.SRCALPHA)
        bar.fill((0, 0, 0, 140))
        screen.blit(bar, (0, 0))
        _text(screen, f"{idx + 1}/{total}  {feed.name}", (10, 6), FG, 16, True)
        lw = _font(16, True).size(label)[0]
        _text(screen, label, (W - lw - 10, 6), col, 16, True)
        if src and src.recording:
            pygame.draw.circle(screen, RED, (W - lw - 30, 15), 7)
        if src:
            stats = f"{src.info}  {src.fps:4.1f} fps  {src.kbps:6.0f} kb/s"
            if getattr(src, "bad_packets", 0):
                stats += f"  {src.bad_packets} bad pkts"
            _text(screen, stats.strip(), (10, 32), FG, 13)

        foot = pygame.Surface((W, 22), pygame.SRCALPHA)
        foot.fill((0, 0, 0, 140))
        screen.blit(foot, (0, H - 22))
        _text(screen, "Tab feed  1-9 jump  G grid  R record  P snapshot  "
                      "F fullscreen  H overlay  Esc quit", (10, H - 18), DIM, 12)
    if flash:
        _text(screen, flash, (10, H - 44), GREEN, 14)


def draw_grid(screen, items, sel, overlay, flash):
    W, H = screen.get_size()
    screen.fill(BG)
    n = len(items)
    cols = 1
    while cols * cols < n:
        cols += 1
    rows = (n + cols - 1) // cols
    gap = 4
    tw = (W - gap * (cols + 1)) // cols
    th = (H - gap * (rows + 1)) // rows
    for i, (feed, src) in enumerate(items):
        r, c = divmod(i, cols)
        box = (gap + c * (tw + gap), gap + r * (th + gap), tw, th)
        age = _video(screen, src, box)
        label, col = _state(src, age)
        if age is None:
            _center_card(screen, box, "NO SIGNAL",
                         [src.error[:40]] if src and src.error else [], RED)
        pygame.draw.rect(screen, BLUE if i == sel else GRID, box, 2)
        if overlay:
            _text(screen, f"{i + 1} {feed.name}"[: max(8, tw // 8)],
                  (box[0] + 6, box[1] + 4), FG, 12, True)
            _text(screen, label, (box[0] + 6, box[1] + 20), col, 12, True)
            if src and src.recording:
                pygame.draw.circle(screen, RED, (box[0] + tw - 12, box[1] + 12), 6)
    if flash:
        _text(screen, flash, (10, H - 22), GREEN, 14)
