"""Detect tab: everything flying nearby on one radar-style map, centred on you.

  cyan    drones broadcasting Remote ID (ESP32 scanner, Wi-Fi + Bluetooth),
          with their pilot's position (small square) when they send it
  amber   manned aircraft from ADS-B (dump1090 + RTL-SDR)
  green   your own aircraft, from its telemetry (MAVLink / Tello)

No internet map: this works offline on a rooftop. Set your position in
station/config/station.yaml (home), or press "Home = my aircraft".
"""

from __future__ import annotations
import math

import pygame

from .ui import (FG, DIM, GRID, GREEN, RED, AMBER, CYAN, text, panel, distance_bearing, offset_m)

FT = 0.3048


def _nice_range(m):
    for r in (100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000):
        if m <= r:
            return r
    return 200000


def _fmt_d(m):
    return f"{m:.0f} m" if m < 1000 else f"{m / 1000:.1f} km"


def draw_detect(surf, drones, aircraft, own, home, adsb_status, buttons, offset, rid_note="", esp_ok=True):
    W, H = surf.get_size()
    x = 12
    x = buttons["home_own"].draw(surf, (x, 6), offset) + 8
    buttons["range"].draw(surf, (x, 6), offset)
    text(surf, adsb_status, (W - 12, 12), DIM, 12, right=True, maxw=W // 2)

    top = 44
    size = min(W * 58 // 100, H - top - 8)
    inner = panel(surf, (8, top, size, size), "Around you", "N up")
    cx, cy = inner.centerx, inner.centery + 6
    rad = min(inner.w, inner.h - 12) // 2 - 4

    # where everything is, in metres from home
    pts = []   # (east, north, kind, label, extra)
    if home:
        hl, ho = home
        for d in drones:
            if d.get("lat") is not None:
                e, n = offset_m(hl, ho, d["lat"], d["lon"])
                pts.append((e, n, "rid", d.get("uas_id") or d["mac"][-8:], d))
            if d.get("operator_lat") is not None:
                e, n = offset_m(hl, ho, d["operator_lat"], d["operator_lon"])
                pts.append((e, n, "pilot", "pilot", d))
        for a in aircraft:
            if a.get("lat") is not None:
                e, n = offset_m(hl, ho, a["lat"], a["lon"])
                pts.append((e, n, "adsb", a.get("callsign") or a["icao"], a))
        if own and own.get("lat") is not None:
            e, n = offset_m(hl, ho, own["lat"], own["lon"])
            pts.append((e, n, "own", own.get("name", "you"), own))

    far = max((math.hypot(e, n) for e, n, *_ in pts), default=0)
    rng = buttons["range"].value or _nice_range(far * 1.15 if far else 500)
    buttons["range"].label = f"Range {_fmt_d(rng)}" + (" (auto)" if not buttons["range"].value else "")
    for k in (1, 2, 3, 4):
        pygame.draw.circle(surf, GRID, (cx, cy), rad * k // 4, 1)
        text(surf, _fmt_d(rng * k / 4), (cx + 3, cy - rad * k // 4 + 1), DIM, 11)
    pygame.draw.line(surf, GRID, (cx - rad, cy), (cx + rad, cy))
    pygame.draw.line(surf, GRID, (cx, cy - rad), (cx, cy + rad))
    text(surf, "N", (cx, cy - rad - 14), FG, 12, True, center=True)
    pygame.draw.circle(surf, FG, (cx, cy), 4)

    if not home:
        text(surf, "Set your position (home) to place things on the map:", (inner.x, inner.bottom - 36), AMBER, 12)
        text(surf, "station/config/station.yaml, or 'Home = my aircraft'.", (inner.x, inner.bottom - 20), AMBER, 12)
    for e, n, kind, label, obj in pts:
        px = cx + int(e / rng * rad)
        py = cy - int(n / rng * rad)
        if (px - cx) ** 2 + (py - cy) ** 2 > (rad + 6) ** 2:
            continue
        if kind == "rid":
            col = RED if obj.get("status") == "EMERGENCY" else CYAN
            trail = obj.get("trail") or []
            if len(trail) > 1 and home:
                tp = []
                for la, lo in trail:
                    te, tn = offset_m(home[0], home[1], la, lo)
                    tp.append((cx + int(te / rng * rad), cy - int(tn / rng * rad)))
                pygame.draw.lines(surf, (40, 110, 120), False, tp)
            pygame.draw.circle(surf, col, (px, py), 6)
        elif kind == "pilot":
            pygame.draw.rect(surf, CYAN, (px - 3, py - 3, 7, 7), 1)
        elif kind == "adsb":
            hdg = obj.get("track")
            if hdg is not None:
                a = math.radians(hdg)
                tip = (px + 10 * math.sin(a), py - 10 * math.cos(a))
                l = (px + 6 * math.sin(a + 2.5), py - 6 * math.cos(a + 2.5))
                r = (px + 6 * math.sin(a - 2.5), py - 6 * math.cos(a - 2.5))
                pygame.draw.polygon(surf, AMBER, [tip, l, r])
            else:
                pygame.draw.circle(surf, AMBER, (px, py), 5)
        else:
            pygame.draw.circle(surf, GREEN, (px, py), 7, 2)
        if kind != "pilot":
            text(surf, label, (px + 8, py - 6), FG, 11)

    # --- lists ---
    lx = 8 + size + 8
    lw = W - lx - 8
    h_rid = (H - top) * 55 // 100
    inner = panel(surf, (lx, top, lw, h_rid - 6), f"Drones broadcasting Remote ID ({len(drones)})", rid_note)
    y = inner.y
    if not drones:
        if esp_ok:
            text(surf, "No drones broadcasting Remote ID nearby.", (inner.x, y), DIM, 13)
            text(surf, "Listening on Wi-Fi and Bluetooth; one appears here (and alerts) the", (inner.x, y + 17),
                 DIM, 12, maxw=inner.w)
            text(surf, "moment it's heard.", (inner.x, y + 32), DIM, 12)
        else:
            text(surf, "No ESP32 scanner: plug it in (USB) to hear drones'", (inner.x, y), AMBER, 13, maxw=inner.w)
            text(surf, "Remote ID (firmware 2.2 or later).", (inner.x, y + 17), AMBER, 13, maxw=inner.w)
    for d in drones:
        if y > inner.bottom - 40:
            break
        col = RED if d.get("status") == "EMERGENCY" else CYAN
        text(surf, f"{d.get('uas_id') or d['mac']}", (inner.x, y), col, 14, True, maxw=inner.w)
        y += 17
        bits = [d.get("ua_type", ""), d.get("status", ""), "/".join(d.get("links", [])),
                f"{d.get('rssi', '')} dBm", f"{d['age_s']:.0f}s ago"]
        text(surf, "  ".join(b for b in bits if b), (inner.x + 8, y), FG, 12, maxw=inner.w - 8)
        y += 15
        pos = []
        if d.get("lat") is not None:
            if home:
                dist, brg = distance_bearing(home[0], home[1], d["lat"], d["lon"])
                pos.append(f"{_fmt_d(dist)} @ {brg:.0f} deg")
            else:
                pos.append(f"{d['lat']:.5f},{d['lon']:.5f}")
        alt = d.get("height_m") if d.get("height_m") is not None else d.get("alt_geo_m")
        if alt is not None:
            pos.append(f"{alt:.0f} m {'AGL' if d.get('height_m') is not None else 'alt'}")
        if d.get("speed_ms") is not None:
            pos.append(f"{d['speed_ms']:.1f} m/s")
        if d.get("operator_lat") is not None and home:
            od, ob = distance_bearing(home[0], home[1], d["operator_lat"], d["operator_lon"])
            pos.append(f"pilot {_fmt_d(od)} @ {ob:.0f}")
        if d.get("operator_id"):
            pos.append(f"op {d['operator_id']}")
        text(surf, "  ".join(pos) or "no position yet", (inner.x + 8, y), DIM, 12, maxw=inner.w - 8)
        y += 20

    inner = panel(surf, (lx, top + h_rid, lw, H - top - h_rid - 8), f"Manned aircraft, ADS-B ({len(aircraft)})")
    y = inner.y
    if not aircraft:
        if "connected" in adsb_status and "dis" not in adsb_status:
            text(surf, "No aircraft in range right now.", (inner.x, y), DIM, 13)
        else:
            for i, ln in enumerate(("To see manned aircraft: plug in the RTL-SDR and run dump1090",
                                    "with --net (see docs/ground_station.md). The RTL-SDR does one",
                                    "job at a time: stop the RF sweep / 433 decoder first.")):
                text(surf, ln, (inner.x, y + i * 17), DIM, 12, maxw=inner.w)
    text(surf, "flight     alt ft   kt  dist", (inner.x, y), DIM, 12) if aircraft else None
    y += 16
    for a in aircraft:
        if y > inner.bottom - 14:
            break
        dist = ""
        if home and a.get("lat") is not None:
            dm, brg = distance_bearing(home[0], home[1], a["lat"], a["lon"])
            dist = f"{_fmt_d(dm)} @ {brg:.0f}"
        alt = f"{a['alt_ft']:.0f}" if a.get("alt_ft") is not None else "-"
        spd = f"{a['speed_kt']:.0f}" if a.get("speed_kt") is not None else "-"
        low = a.get("alt_ft") is not None and a["alt_ft"] < 1500
        text(surf, f"{(a.get('callsign') or a['icao']):<9} {alt:>6} {spd:>4}  {dist}", (inner.x, y),
             RED if low else AMBER, 12, maxw=inner.w)
        y += 15



RANGES = [None, 500, 1000, 2000, 5000, 20000, 100000]   # None = auto
