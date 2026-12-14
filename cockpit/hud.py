"""On-screen HUD: throttle bar, stick box, channel values, arm state, link
telemetry and the active model/band. pygame draws it; the window also captures
the keyboard, so you fly looking at this window."""

from __future__ import annotations
import pygame

BG = (18, 20, 24)
FG = (220, 224, 230)
DIM = (120, 128, 138)
GRID = (44, 48, 54)
GREEN = (60, 200, 120)
RED = (230, 80, 80)
AMBER = (235, 180, 60)
BLUE = (90, 170, 240)


FONT = "consolas,dejavusansmono,menlo,couriernew"
_fonts = {}


def font(size, bold=False):
    k = (size, bold)
    if k not in _fonts:
        _fonts[k] = pygame.font.SysFont(FONT, size, bold=bold)
    return _fonts[k]


def draw(screen, eng, model, telem, status, flash, flip=True, footer=True):
    """Draw the HUD onto `screen` (the window, or a subsurface of it)."""
    screen.fill(BG)
    W, H = screen.get_size()
    big = font(26, True)
    mid = font(18)
    small = font(14)

    ch = eng.channels_us()

    # --- header: model + armed state ---
    screen.blit(big.render(model.name, True, FG), (16, 12))
    armed = eng.armed
    label = "ARMED" if armed else "DISARMED"
    col = RED if armed else DIM
    tag = big.render(label, True, col)
    screen.blit(tag, (W - tag.get_width() - 16, 12))

    # --- throttle bar ---
    bx, by, bw, bh = 24, 70, 40, 260
    pygame.draw.rect(screen, GRID, (bx, by, bw, bh), border_radius=6)
    thr = (ch[eng.model.channel_map.get("throttle", 3) - 1] - 1000) / 1000.0
    fh = int(bh * max(0.0, min(1.0, thr)))
    pygame.draw.rect(screen, GREEN if armed else DIM,
                     (bx, by + bh - fh, bw, fh), border_radius=6)
    screen.blit(small.render("THR", True, DIM), (bx + 4, by + bh + 6))
    screen.blit(small.render(f"{int(thr*100):>3}%", True, FG), (bx, by - 20))

    # --- stick box (roll/pitch) + yaw bar ---
    sx, sy, ss = 110, 70, 260
    pygame.draw.rect(screen, GRID, (sx, sy, ss, ss), border_radius=6)
    pygame.draw.line(screen, GRID, (sx + ss // 2, sy), (sx + ss // 2, sy + ss))
    pygame.draw.line(screen, GRID, (sx, sy + ss // 2), (sx + ss, sy + ss // 2))
    roll = (ch[eng.model.channel_map.get("roll", 1) - 1] - 1500) / 500.0
    pitch = (ch[eng.model.channel_map.get("pitch", 2) - 1] - 1500) / 500.0
    px = sx + ss // 2 + int(roll * ss / 2)
    py = sy + ss // 2 - int(pitch * ss / 2)
    pygame.draw.circle(screen, BLUE, (px, py), 9)
    screen.blit(small.render("ROLL / PITCH", True, DIM), (sx, sy + ss + 6))

    yx, yy, yw = sx, sy + ss + 28, ss
    pygame.draw.rect(screen, GRID, (yx, yy, yw, 16), border_radius=4)
    yaw = (ch[eng.model.channel_map.get("yaw", 4) - 1] - 1500) / 500.0
    pygame.draw.circle(screen, BLUE, (yx + yw // 2 + int(yaw * yw / 2), yy + 8), 8)
    screen.blit(small.render("YAW", True, DIM), (yx, yy + 20))

    # --- channel readout ---
    cx, cy = 400, 70
    screen.blit(mid.render("CHANNELS (us)", True, DIM), (cx, cy - 26))
    names = {v: k for k, v in eng.model.channel_map.items()}
    for i in range(16):
        nm = names.get(i + 1, "")
        row = small.render(f"CH{i+1:>2} {ch[i]:>4}  {nm}", True,
                           FG if nm else DIM)
        screen.blit(row, (cx, cy + i * 17))

    # --- telemetry + mode ---
    tx, ty = 600, 70
    screen.blit(mid.render("LINK", True, DIM), (tx, ty - 26))
    lines = [f"mode   {eng.mode}" + (f"  {telem['mode']}" if telem.get("mode") else "")]
    for key, label, unit in (("lq", "lq", ""), ("rssi", "rssi", " dBm"), ("voltage", "batt", " V"),
                             ("battery_pct", "batt", " %"), ("alt", "alt", " m"), ("speed", "speed", " m/s"),
                             ("heading", "hdg", " deg"), ("sats", "sats", "")):
        if key in telem:
            lines.append(f"{label:<6} {telem[key]}{unit}")
    if len(lines) == 1:
        lines += ["lq     --", "rssi   -- dBm", "batt   -- V"]
    if "vehicle_armed" in telem:
        lines.append("vehicle " + ("ARMED" if telem["vehicle_armed"] else "disarmed"))
    for i, ln in enumerate(lines):
        screen.blit(small.render(ln[:20], True, FG), (tx, ty + i * 17))

    # --- footer: backend status + flash message + keys ---
    screen.blit(small.render(f"backend: {status}", True, AMBER), (16, H - 54))
    if flash:
        screen.blit(small.render(flash, True, GREEN), (16, H - 36))
    if footer:
        screen.blit(small.render(
            "WASD throttle/yaw  arrows pitch/roll  Space arm  Backspace disarm  "
            "X cut  1/2/3 mode  F1/F2 band  Tab aircraft  Esc quit",
            True, DIM), (16, H - 18))

    if flip:
        pygame.display.flip()
