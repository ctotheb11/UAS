"""Identify tab: what is actually transmitting around you.

  Wi-Fi networks        names, channel, security, and which ones are drones
  Using the airtime     the devices keeping each Wi-Fi channel busy (interference)
  Bluetooth devices     phones, trackers, headphones, PCs... from what they advertise
  433 / 915 MHz devices sensors, remotes, meters decoded by rtl_433 on the RTL-SDR

Everything comes from what devices broadcast openly; nothing is decrypted.
"""

from __future__ import annotations
from collections import Counter

import pygame

from rfsurvey.identify import identify_peak
from .ism import describe
from .ui import FG, DIM, GRID, GREEN, RED, AMBER, CYAN, PURPLE, text, panel

KIND_COL = {"drone": CYAN, "tracker": AMBER, "hotspot": PURPLE, "camera": PURPLE}


def _row_fits(y, inner, h=15):
    return y + h <= inner.bottom


def draw_identify(surf, svc, buttons, offset):
    W, H = surf.get_size()
    x = 12
    vend_btn = buttons["vendors"]
    vend_btn.label = "Download vendor names" if "loaded" not in svc.vendor_status else "Vendor names loaded"
    x = vend_btn.draw(surf, (x, 6), offset) + 8
    ism_btn = buttons["ism_stop" if svc.ism.running else "ism_start"]
    x = ism_btn.draw(surf, (x, 6), offset, active=svc.ism.running) + 12
    note = svc.ism.status if not svc.ism.status.endswith(": off") \
        else (svc.vendor_status or "Everything here is what devices broadcast openly. Nothing is decrypted.")
    text(surf, note, (x, 12), DIM, 12, maxw=W - x - 12)

    top = 42
    colw = (W - 24) // 2
    hl = (H - top - 16) * 55 // 100
    book = svc.book

    # ---- Wi-Fi networks ----
    nets = book.networks()
    drones = sum(1 for a in nets if a["kind"] == "drone")
    inner = panel(surf, (8, top, colw, hl), "Wi-Fi networks",
                  f"{len(nets)} heard" + (f", {drones} drone" if drones else ""))
    y = inner.y
    for col_x, lab in ((0, "ch"), (30, "signal"), (86, "name"), (inner.w * 52 // 100, "what it is")):
        text(surf, lab, (inner.x + col_x, y), DIM, 12)
    y += 16
    if not nets:
        text(surf, "Waiting for the ESP32 scanner (firmware 2.3 or newer)...", (inner.x, y), DIM, 13)
    for a in nets:
        if not _row_fits(y, inner):
            break
        col = KIND_COL.get(a["kind"], FG)
        text(surf, f"{a['channel']:>2}", (inner.x, y), DIM, 13)
        text(surf, f"{a['rssi']} dBm", (inner.x + 30, y), _sig_col(a["rssi"]), 13)
        name = a["ssid"] or "(hidden)"
        lock = "" if a["secured"] else "  OPEN"
        text(surf, name + lock, (inner.x + 86, y), col, 13, maxw=inner.w * 52 // 100 - 92)
        what = a["what"] + (f"  ({a['vendor']})" if a["vendor"] and a["vendor"] != "private address" else "")
        text(surf, what, (inner.x + inner.w * 52 // 100, y), col if a["kind"] != "network" else DIM, 13,
             maxw=inner.w * 48 // 100)
        y += 16

    # ---- airtime users ----
    talk = book.airtime_users()
    inner = panel(surf, (8, top + hl + 8, colw, H - top - hl - 16), "Who is using the Wi-Fi airtime",
                  "% of each channel")
    y = inner.y
    if not talk:
        text(surf, "No busy transmitters yet.", (inner.x, y), DIM, 13)
    barw = 90
    for t in talk:
        if not _row_fits(y, inner):
            break
        pct = t["busy_pct"]
        col = RED if pct >= 20 else AMBER if pct >= 5 else GREEN
        pygame.draw.rect(surf, GRID, (inner.x, y + 3, barw, 9))
        pygame.draw.rect(surf, col, (inner.x, y + 3, max(1, int(barw * min(pct, 50) / 50)), 9))
        text(surf, f"{pct:4.1f}%", (inner.x + barw + 6, y), col, 13)
        who = t["network"] and f"network \"{t['network']}\"" or (t["vendor"] or "unknown maker")
        text(surf, f"ch{t['channel']:<2} {who}", (inner.x + barw + 56, y), FG, 13,
             maxw=inner.w - barw - 56 - 150)
        text(surf, t["mac"], (inner.right, y), DIM, 12, right=True)
        y += 16

    # ---- Bluetooth ----
    rx = 16 + colw
    ble = book.bluetooth()
    inner = panel(surf, (rx, top, colw, hl), "Bluetooth devices", f"{len(ble)} heard")
    y = inner.y
    counts = Counter(d["what"] for d in ble)
    if not ble:
        text(surf, "Waiting for the ESP32 scanner (firmware 2.3 or newer)...", (inner.x, y), DIM, 13)
    # summary by type, then the strongest individual devices
    sx = inner.x
    for what, n in counts.most_common(6):
        if not _row_fits(y, inner):
            break
        kind = next(d["kind"] for d in ble if d["what"] == what)
        text(surf, f"{n:>3}", (sx, y), KIND_COL.get(kind, FG), 13, True)
        text(surf, what, (sx + 34, y), KIND_COL.get(kind, FG), 13, maxw=inner.w - 34)
        y += 16
    y += 6
    if ble and _row_fits(y, inner):
        text(surf, "strongest (closest) first:", (inner.x, y), DIM, 12)
        y += 16
    for d in sorted(ble, key=lambda d: -d["rssi"]):
        if not _row_fits(y, inner):
            break
        col = KIND_COL.get(d["kind"], FG)
        text(surf, f"{d['rssi']}", (inner.x, y), _sig_col(d["rssi"]), 13)
        label = d["what"] + (f' "{d["name"]}"' if d.get("name") else "")
        text(surf, label, (inner.x + 40, y), col, 13, maxw=inner.w - 40 - 130)
        text(surf, d["maker"] or "-", (inner.right, y), DIM, 12, right=True, maxw=124)
        y += 16

    # ---- 433 / 915 sensors + strongest RTL-SDR signals ----
    inner = panel(surf, (rx, top + hl + 8, colw, H - top - hl - 16), "433 / 915 MHz devices (rtl_433)",
                  f"{svc.ism.messages} messages" if svc.ism.running else "RTL-SDR")
    y = inner.y
    devs = svc.ism.devices()
    if devs:
        for d in devs:
            if not _row_fits(y, inner, 30):
                break
            freq = f"{d['freq_mhz']:.2f} MHz  " if d.get("freq_mhz") else ""
            text(surf, f"{d['model']}  id {d['id']}", (inner.x, y), CYAN, 13, maxw=inner.w - 120)
            text(surf, f"{freq}{d['age_s']} s ago  x{d['count']}", (inner.right, y), DIM, 12, right=True)
            text(surf, describe(d["readings"]), (inner.x + 12, y + 15), FG, 12, maxw=inner.w - 12)
            y += 32
    elif svc.ism.running:
        text(surf, "Listening... sensors usually report every 30-60 s.", (inner.x, y), DIM, 13)
    else:
        sdr = svc.sdr.snapshot() if svc.sdr is not None else None
        if sdr and sdr.get("peaks"):
            text(surf, "Strongest signals in the RTL-SDR sweep, and what they probably are:", (inner.x, y), DIM, 12)
            y += 16
            for p in sdr["peaks"]:
                if not _row_fits(y, inner):
                    break
                col = RED if p["above_floor_db"] >= 30 else AMBER
                text(surf, f"{p['freq_mhz']:8.2f} MHz +{p['above_floor_db']:.0f} dB", (inner.x, y), col, 13)
                text(surf, identify_peak(p["freq_mhz"], p.get("width_mhz", 0)), (inner.x + 176, y), FG, 13,
                     maxw=inner.w - 176)
                y += 16
        else:
            for line in ("Press \"Decode 433/915 sensors\" to name weather stations, tire sensors,",
                         "door/motion sensors, remotes and meters (needs rtl_433 + the RTL-SDR).",
                         "",
                         "Or start the RTL-SDR sweep on the RF tab: its strongest signals are",
                         "listed here with what they probably are."):
                text(surf, line, (inner.x, y), DIM, 13, maxw=inner.w)
                y += 16


def _sig_col(rssi):
    return GREEN if rssi >= -60 else AMBER if rssi >= -80 else DIM
