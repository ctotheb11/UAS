"""Identify tab: what is actually transmitting around you.

  Wi-Fi networks        one row per network name (with how many access points),
                        channel, security, and which ones are drones
  Using the airtime     the devices keeping each Wi-Fi channel busy (interference)
  Bluetooth devices     phones, trackers, headphones, PCs... from what they advertise
  433 / 915 MHz devices sensors, remotes, meters decoded by rtl_433 on the RTL-SDR

Click any row for its details and its signal over the last 10 minutes, and to
mark it as yours: your own devices are greyed out, listed last, and never alert.
Everything comes from what devices broadcast openly; nothing is decrypted.
"""

from __future__ import annotations
import time
from collections import Counter

import pygame

from rfsurvey.identify import identify_peak, network_groups
from .ism import describe
from .ui import (BG, FG, DIM, GRID, GREEN, RED, AMBER, BLUE, CYAN, PURPLE, PANEL, text, panel, Button, sparkline,
                 fmt_age)

KIND_COL = {"drone": CYAN, "tracker": AMBER, "hotspot": PURPLE, "camera": PURPLE}
MINE_COL = (88, 94, 102)
ROW = 16


def _sig_col(rssi):
    return GREEN if rssi >= -60 else AMBER if rssi >= -80 else DIM


def current_lists(svc, mine: set[str]):
    """The tab's rows, with keys that match the history and the 'mine' list."""
    book = svc.book
    nets = network_groups(book.networks())
    for g in nets:
        g["mine"] = g["key"] in mine
    talk = book.airtime_users()
    for t in talk:
        t["key"] = f"mac:{t['mac']}"
        t["mine"] = t["key"] in mine or (f"wifi:{t['network']}" in mine if t["network"] else False)
    ble = book.bluetooth()
    for d in ble:
        d["key"] = f"ble:{d['mac']}"
        d["mine"] = d["key"] in mine
    mine_last = lambda rows: sorted(rows, key=lambda r: r["mine"])       # stable: keeps each list's order
    return mine_last(nets), mine_last(talk), mine_last(ble)


def heard_now(nets, talk, ble) -> dict[str, int]:
    """{history key: rssi} for everything in the lists."""
    out = {g["key"]: g["rssi"] for g in nets}
    out.update({t["key"]: t["rssi"] for t in talk})
    out.update({d["key"]: d["rssi"] for d in ble})
    return out


class IdentifyView:
    def __init__(self):
        self.sel = None                   # (kind, key) of the row whose details are open
        self.rows = []                    # (window rect, (kind, key)) for clicks
        self.mine_btn = Button("Mark as mine", "mine")
        self.close_btn = Button("Close", "close")

    # -- input -------------------------------------------------------------
    def click(self, pos, state) -> str | None:
        """Returns a message to flash, '' if the click was handled quietly, None if not ours."""
        if self.sel:
            if self.mine_btn.clicked(pos):
                now_mine = state.toggle_mine(self.sel[1])
                return "marked as yours: greyed out, listed last, no alerts" if now_mine else "no longer marked as yours"
            if self.close_btn.clicked(pos) or not getattr(self, "box_hit", pygame.Rect(0, 0, 0, 0)).collidepoint(pos):
                self.sel = None
                return ""
            return ""
        for r, sel in self.rows:
            if r.collidepoint(pos):
                self.sel = sel
                return ""
        return None

    def escape(self) -> bool:
        if self.sel:
            self.sel = None
            return True
        return False

    # -- drawing -------------------------------------------------------------
    def draw(self, surf, svc, buttons, offset, state, history):
        self.rows = []
        ox, oy = offset
        W, H = surf.get_size()
        mine = state.mine_set()
        nets, talk, ble = current_lists(svc, mine)

        x = 12
        vend_btn = buttons["vendors"]
        vend_btn.label = "Download vendor names" if "loaded" not in svc.vendor_status else "Vendor names loaded"
        x = vend_btn.draw(surf, (x, 6), offset) + 8
        ism_btn = buttons["ism_stop" if svc.ism.running else "ism_start"]
        x = ism_btn.draw(surf, (x, 6), offset, active=svc.ism.running) + 12
        note = svc.ism.status if not svc.ism.status.endswith(": off") else \
            (svc.vendor_status if "download" in svc.vendor_status or "fail" in svc.vendor_status else
             "Click any row for details and to mark it as yours. Nothing here is decrypted.")
        text(surf, note, (x, 12), DIM, 12, maxw=W - x - 12)

        top = 42
        colw = (W - 24) // 2
        hl = (H - top - 16) * 55 // 100

        def hit(rect, kind, key):
            self.rows.append((pygame.Rect(rect).move(ox, oy), (kind, key)))

        # ---- Wi-Fi networks ----
        drones = sum(1 for g in nets if g["kind"] == "drone")
        inner = panel(surf, (8, top, colw, hl), "Wi-Fi networks",
                      f"{len(nets)} names, {sum(g['aps'] for g in nets)} access points"
                      + (f", {drones} drone" if drones else ""))
        y = inner.y
        cw = inner.w * 50 // 100
        for col_x, lab in ((0, "ch"), (44, "signal"), (100, "name"), (cw, "APs"), (cw + 34, "what it is")):
            text(surf, lab, (inner.x + col_x, y), DIM, 12)
        y += ROW
        if not nets:
            _empty(surf, inner, y, svc, "Wi-Fi networks")
        for g in nets:
            if y + ROW > inner.bottom:
                break
            col = MINE_COL if g["mine"] else KIND_COL.get(g["kind"], FG)
            chs = ",".join(str(c) for c in g["channels"])
            text(surf, chs, (inner.x, y), DIM, 13, maxw=42)
            text(surf, f"{g['rssi']} dBm", (inner.x + 44, y), MINE_COL if g["mine"] else _sig_col(g["rssi"]), 13)
            name = (g["ssid"] or "(hidden)") + ("" if g["secured"] else "  OPEN")
            text(surf, name, (inner.x + 100, y), col, 13, maxw=cw - 104)
            text(surf, f"x{g['aps']}" if g["aps"] > 1 else "", (inner.x + cw, y), DIM, 13)
            what = "mine" if g["mine"] else g["what"] + (f"  ({g['vendor']})" if g["vendor"] and
                                                          g["vendor"] != "private address" else "")
            text(surf, what, (inner.x + cw + 34, y), col if g["kind"] != "network" or g["mine"] else DIM, 13,
                 maxw=inner.w - cw - 34)
            hit((inner.x, y, inner.w, ROW), "wifi", g["key"])
            y += ROW

        # ---- airtime users ----
        inner = panel(surf, (8, top + hl + 8, colw, H - top - hl - 16), "Who is using the Wi-Fi airtime",
                      "% of each channel")
        y = inner.y
        if not talk:
            _empty(surf, inner, y, svc, "busy transmitters")
        barw = 80
        for t in talk:
            if y + ROW > inner.bottom:
                break
            pct = t["busy_pct"]
            col = MINE_COL if t["mine"] else RED if pct >= 20 else AMBER if pct >= 5 else GREEN
            pygame.draw.rect(surf, GRID, (inner.x, y + 3, barw, 9))
            pygame.draw.rect(surf, col, (inner.x, y + 3, max(1, int(barw * min(pct, 50) / 50)), 9))
            text(surf, f"{pct:4.1f}%", (inner.x + barw + 6, y), col, 13)
            who = f"network \"{t['network']}\"" if t["network"] else (t["vendor"] or "unknown maker")
            text(surf, f"ch{t['channel']:<2} {who}" + ("  (mine)" if t["mine"] else ""),
                 (inner.x + barw + 56, y), MINE_COL if t["mine"] else FG, 13, maxw=inner.w - barw - 56 - 150)
            text(surf, t["mac"], (inner.right, y), DIM, 12, right=True)
            hit((inner.x, y, inner.w, ROW), "talker", t["key"])
            y += ROW

        # ---- Bluetooth ----
        rx = 16 + colw
        inner = panel(surf, (rx, top, colw, hl), "Bluetooth devices", f"{len(ble)} heard")
        y = inner.y
        if not ble:
            _empty(surf, inner, y, svc, "Bluetooth devices")
        counts = Counter(d["what"] for d in ble if not d["mine"])
        for what, n in counts.most_common(5):
            if y + ROW > inner.bottom:
                break
            kind = next(d["kind"] for d in ble if d["what"] == what)
            text(surf, f"{n:>3}", (inner.x, y), KIND_COL.get(kind, FG), 13, True)
            text(surf, what, (inner.x + 34, y), KIND_COL.get(kind, FG), 13, maxw=inner.w - 34)
            y += ROW
        y += 4
        if ble and y + ROW <= inner.bottom:
            text(surf, "strongest (closest) first - click one for details:", (inner.x, y), DIM, 12)
            y += ROW
        for d in sorted(ble, key=lambda d: (d["mine"], -d["rssi"])):
            if y + ROW > inner.bottom:
                break
            col = MINE_COL if d["mine"] else KIND_COL.get(d["kind"], FG)
            text(surf, f"{d['rssi']}", (inner.x, y), MINE_COL if d["mine"] else _sig_col(d["rssi"]), 13)
            label = d["what"] + (f' "{d["name"]}"' if d.get("name") else "") + ("  (mine)" if d["mine"] else "")
            here = history.present_for(d["key"])
            text(surf, label, (inner.x + 40, y), col, 13, maxw=inner.w - 40 - 190)
            text(surf, fmt_age(here) if here >= 60 else "", (inner.right - 130, y), DIM, 12, right=True)
            text(surf, d["maker"] or "-", (inner.right, y), DIM, 12, right=True, maxw=124)
            hit((inner.x, y, inner.w, ROW), "ble", d["key"])
            y += ROW

        # ---- 433 / 915 sensors + strongest RTL-SDR signals ----
        inner = panel(surf, (rx, top + hl + 8, colw, H - top - hl - 16), "433 / 915 MHz devices (rtl_433)",
                      f"{svc.ism.messages} messages" if svc.ism.running else "RTL-SDR")
        _draw_ism(surf, inner, svc)

        self.box_hit = pygame.Rect(0, 0, 0, 0)
        if self.sel:
            self._details(surf, offset, state, history, nets, talk, ble)

    def _details(self, surf, offset, state, history, nets, talk, ble):
        kind, key = self.sel
        src = {"wifi": nets, "talker": talk, "ble": ble}[kind]
        item = next((r for r in src if r["key"] == key), None)
        W, H = surf.get_size()
        bw, bh = min(640, W - 80), min(440, H - 60)
        box = pygame.Rect((W - bw) // 2, (H - bh) // 2, bw, bh)
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        surf.blit(shade, (0, 0))
        pygame.draw.rect(surf, PANEL, box, border_radius=10)
        pygame.draw.rect(surf, BLUE, box, 1, border_radius=10)
        self.box_hit = box.move(offset)
        x, y = box.x + 18, box.y + 14
        series = history.device_series(key)
        now = time.time()
        if kind == "wifi":
            title = (item["ssid"] or "(hidden network)") if item else key[5:]
        elif kind == "talker":
            title = (f"network \"{item['network']}\"" if item and item["network"] else
                     (item["vendor"] if item and item["vendor"] else "Wi-Fi transmitter")) if item else key[4:]
        else:
            title = (item["what"] + (f' "{item["name"]}"' if item.get("name") else "")) if item else key[4:]
        col = KIND_COL.get(item["kind"], FG) if item and "kind" in item else FG
        text(surf, title, (x, y), col, 20, True, maxw=bw - 36)
        y += 30
        lines = []
        if item is None:
            lines.append(("status", "not heard in the last minute or two"))
        elif kind == "wifi":
            lines += [("what it is", item["what"]),
                      ("maker", item["vendor"] or "unknown"),
                      ("security", "secured (WPA)" if item["secured"] else "OPEN - no password"),
                      ("channels", ", ".join(str(c) for c in item["channels"])),
                      ("access points", f"{item['aps']}: " + "  ".join(item["bssids"][:4]) +
                       (" ..." if item["aps"] > 4 else ""))]
        elif kind == "talker":
            lines += [("address", item["mac"]), ("maker", item["vendor"] or "unknown"),
                      ("channel", f"{item['channel']}, {item['busy_pct']:.1f}% of its airtime"),
                      ("frames", f"{item['frames']} in its last 200 ms visit")]
        else:
            lines += [("type", item["what"]), ("maker", item["maker"] or "unknown"), ("address", item["mac"]),
                      ("services", ", ".join(f"{u:04X}" for u in item.get("svcs", [])) or "-")]
        vals = [r for _, r in series]
        if vals:
            lines.append(("signal", f"now {vals[-1]} dBm, range {min(vals)} to {max(vals)} dBm"))
        here = history.present_for(key, now)
        if here:
            lines.append(("heard for", fmt_age(here) + " (this session, continuously)"))
        for lab, val in lines:
            text(surf, lab, (x, y), DIM, 13)
            text(surf, val, (x + 120, y), FG, 13, maxw=bw - 150)
            y += 18
        # signal over the last 10 minutes
        chart = pygame.Rect(x, y + 8, bw - 36, box.bottom - y - 64)
        pygame.draw.rect(surf, BG, chart, border_radius=6)
        text(surf, "signal, last 10 min (higher = closer / stronger)", (chart.x + 8, chart.y + 4), DIM, 11)
        if len(series) >= 2:
            t0 = now - 600
            pts = [None] * 300
            for t, r in series:
                i = int((t - t0) / 2)
                if 0 <= i < 300:
                    pts[i] = r
            sparkline(surf, chart.inflate(-16, -24).move(0, 6), pts, -100, -30, col if col != FG else BLUE)
            text(surf, "-30", (chart.right - 6, chart.y + 4), DIM, 10, right=True)
            text(surf, "-100 dBm", (chart.right - 6, chart.bottom - 14), DIM, 10, right=True)
        else:
            text(surf, "collecting... (a point every 2 s)", (chart.centerx, chart.centery), DIM, 12, center=True)
        by = box.bottom - 42
        self.mine_btn.label = "Not mine" if state.is_mine(key) else "Mark as mine"
        bx = self.mine_btn.draw(surf, (x, by), offset, active=state.is_mine(key)) + 10
        self.close_btn.draw(surf, (bx, by), offset)
        text(surf, "Esc or click outside to close", (box.right - 18, by + 7), DIM, 12, right=True)


def _empty(surf, inner, y, svc, what):
    if not svc.scanner_live:
        msg = ["No ESP32 scanner: plug it in (USB).", f"It lists the {what} here."]
    elif (svc.snapshot().get("fw") or "0") < "2.3":
        msg = [f"The ESP32 needs firmware 2.3 to list {what}.",
               "Upload rf_survey/firmware/esp32_scanner with the Arduino IDE."]
    else:
        msg = ["Listening... the first list arrives within ~5 s."]
    for ln in msg:
        text(surf, ln, (inner.x, y), AMBER if "No ESP32" in ln or "needs" in ln else DIM, 13, maxw=inner.w)
        y += ROW


def _draw_ism(surf, inner, svc):
    y = inner.y
    devs = svc.ism.devices()
    if devs:
        for d in devs:
            if y + 30 > inner.bottom:
                break
            freq = f"{d['freq_mhz']:.2f} MHz  " if d.get("freq_mhz") else ""
            text(surf, f"{d['model']}  id {d['id']}", (inner.x, y), CYAN, 13, maxw=inner.w - 150)
            text(surf, f"{freq}{fmt_age(d['age_s'])} ago  x{d['count']}", (inner.right, y), DIM, 12, right=True)
            text(surf, describe(d["readings"]), (inner.x + 12, y + 15), FG, 12, maxw=inner.w - 12)
            y += 32
        return
    if svc.ism.running:
        text(surf, "Listening... sensors usually report every 30-60 s.", (inner.x, y), DIM, 13)
        return
    if "stopped" in svc.ism.status:
        for ln in _wrap_lines(svc.ism.status.split(": ", 1)[-1], inner.w, 13):
            text(surf, ln, (inner.x, y), AMBER, 13)
            y += ROW
        y += 8
    sdr = svc.sdr.snapshot() if svc.sdr is not None else None
    if sdr and sdr.get("peaks"):
        text(surf, "Strongest signals in the RTL-SDR sweep, and what they probably are:", (inner.x, y), DIM, 12)
        y += ROW
        for p in sdr["peaks"]:
            if y + ROW > inner.bottom:
                break
            col = RED if p["above_floor_db"] >= 30 else AMBER
            text(surf, f"{p['freq_mhz']:8.2f} MHz +{p['above_floor_db']:.0f} dB", (inner.x, y), col, 13)
            text(surf, identify_peak(p["freq_mhz"], p.get("width_mhz", 0)), (inner.x + 176, y), FG, 13,
                 maxw=inner.w - 176)
            y += ROW
        return
    for line in ("Press \"Decode 433/915 sensors\" to name weather stations, tire sensors,",
                 "door/motion sensors, remotes and meters (needs the RTL-SDR plugged in).",
                 "",
                 "Or start the RTL-SDR sweep on the RF tab: its strongest signals are",
                 "listed here with what they probably are."):
        if y + ROW > inner.bottom:
            break
        text(surf, line, (inner.x, y), DIM, 13, maxw=inner.w)
        y += ROW


def _wrap_lines(msg, width, size):
    from .ui import font
    f, out, cur = font(size), [], ""
    for w in msg.split():
        t = (cur + " " + w).strip()
        if f.size(t)[0] > width and cur:
            out.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        out.append(cur)
    return out
