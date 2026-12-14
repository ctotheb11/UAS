"""Render a survey as one self-contained HTML page (no internet needed).

The section functions (verdict_html, findings_html, wifi_html, ...) are also
used by the live dashboard, so both pages look and read the same.
"""
from __future__ import annotations

from html import escape as e
from typing import Optional

from .analyze import BLE_ADV_CHANNELS, WIFI_STRONG_DBM, compare

LEVEL_TEXT = {"green": "Quiet", "amber": "Busy", "red": "Very busy", "info": "Info", "unknown": "No data"}
VERDICT = {
    "green": "Nothing we measured should limit the Scout's range here.",
    "amber": "Some radio activity here could shorten the Scout's range.",
    "red": "Radio activity here is likely to shorten the Scout's range.",
    "unknown": "The survey could not collect any data. See the errors below.",
}
# (at or above dBm, name, css class, meaning)
STRENGTH = [
    (-50, "Very loud", "red", "within a few meters"),
    (-67, "Strong", "amber", "nearby"),
    (-80, "Moderate", "info", "some distance away"),
    (-999, "Faint", "faint", "far away"),
]

CSS = """
:root{--bg:#f7f7f5;--card:#fff;--text:#1d1d1b;--muted:#6b6b66;--line:#e2e1dc;
--green:#2f8f4e;--amber:#c27c0e;--red:#c8372d;--info:#3a6ea5;--faint:#b9b8b1;--ap:#3a6ea5;--ble:#8a4fbf;--grid:#ecebe6;
--green-bg:#e8f4ec;--amber-bg:#fbf1e0;--red-bg:#fbe9e7;--info-bg:#e9f0f8}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--text:#ecebe6;--muted:#9c9b95;
--line:#33332f;--green:#4cb36d;--amber:#e09a2c;--red:#e5594e;--info:#6b9bd1;--faint:#5a5955;--ap:#6b9bd1;--ble:#b07fe0;--grid:#2a2a27;
--green-bg:#1c2b21;--amber-bg:#2f2615;--red-bg:#311c1a;--info-bg:#1b2533}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:980px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:36px 0 6px}h3{font-size:15px;margin:0}
a{color:var(--info)}.muted{color:var(--muted)}.small{font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-top:10px}
.badge{display:inline-block;padding:3px 10px;border-radius:999px;font-weight:600;font-size:13px;color:#fff;vertical-align:middle}
.green{background:var(--green)}.amber{background:var(--amber)}.red{background:var(--red)}
.info{background:var(--info)}.unknown{background:var(--muted)}.faint{background:var(--faint)}
.dot{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:8px;flex:none;margin-top:5px}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.03em}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.scroll{overflow-x:auto}.note{border-left:3px solid var(--info);padding:8px 12px;background:var(--card);margin:16px 0;border-radius:0 8px 8px 0}
.err{border-left-color:var(--red)}svg text{fill:var(--muted);font-size:12px}
.worse{color:var(--red)}.better{color:var(--green)}
.verdict{border-radius:12px;padding:18px 20px;margin-top:16px;border:1px solid var(--line)}
.verdict.green{background:var(--green-bg)}.verdict.amber{background:var(--amber-bg)}.verdict.red{background:var(--red-bg)}
.verdict.unknown{background:var(--card)}
.verdict .big{font-size:24px;font-weight:700}.verdict.green .big{color:var(--green)}
.verdict.amber .big{color:var(--amber)}.verdict.red .big{color:var(--red)}.verdict p{margin:4px 0 0}
.finding{display:flex;gap:4px;padding:14px 0;border-bottom:1px solid var(--line)}.finding:last-child{border-bottom:0}
.finding .body{flex:1;min-width:0}.finding .plain{font-weight:600}
.tip{margin-top:8px;padding:8px 12px;border-radius:8px;background:var(--info-bg);font-size:14px}
.meter{position:relative;margin:10px 0 2px;max-width:520px}
.zones{display:flex;height:10px;border-radius:5px;overflow:hidden}
.zones span{display:block;height:100%;opacity:.35}
.needle{position:absolute;top:-4px;width:4px;height:18px;margin-left:-2px;border-radius:2px;background:var(--text)}
.scale{display:flex;justify-content:space-between;max-width:520px;font-size:12px;color:var(--muted)}
.lanes{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
.lane{font-size:13px;padding:3px 10px;border-radius:999px;border:1px solid var(--line)}
.lane.hit{background:var(--amber-bg);border-color:var(--amber)}.lane.ok{background:var(--green-bg)}
.bars .row{display:grid;grid-template-columns:minmax(120px,1.2fr) 2fr minmax(118px,auto);gap:10px;align-items:center;padding:5px 0}
.bars .name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.track{height:14px;border-radius:7px;background:var(--grid);overflow:hidden}.fill{height:100%;border-radius:7px}
.bars .val{font-variant-numeric:tabular-nums;font-size:14px;white-space:nowrap}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--muted);margin-top:8px}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}
details{margin-top:12px}summary{cursor:pointer;font-weight:600;color:var(--info)}
dl.glossary dt{font-weight:600;margin-top:12px}dl.glossary dd{margin:2px 0 0}
@media (max-width:560px){.bars .row{grid-template-columns:1fr auto}.bars .track{grid-column:1/-1;order:3}}
"""


# --- helpers -------------------------------------------------------------

def strength(dbm: float) -> tuple[str, str, str]:
    for limit, name, cls, where in STRENGTH:
        if dbm >= limit:
            return name, cls, where
    return STRENGTH[-1][1:]


def _pct(v: float, lo: float, hi: float) -> float:
    return max(0.0, min(100.0, (v - lo) / (hi - lo) * 100)) if hi > lo else 0.0


def meter_html(value: float, m: dict) -> str:
    lo, hi = m["lo"], m["hi"]
    a, r = _pct(m["amber"], lo, hi), _pct(m["red"], lo, hi)
    return (f"<div class='meter'><div class='zones'><span class='green' style='width:{a:.1f}%'></span>"
            f"<span class='amber' style='width:{r - a:.1f}%'></span><span class='red' style='width:{100 - r:.1f}%'></span>"
            f"</div><div class='needle' style='left:{_pct(value, lo, hi):.1f}%'></div></div>"
            f"<div class='scale'><span>{e(m['lo_label'])}</span><span>{e(m['hi_label'])}</span></div>")


def _fmt(v) -> str:
    return "&ndash;" if v is None else e(str(v))


# --- sections ------------------------------------------------------------

SOURCES = [
    ("wifi", "Wi-Fi (PC)"),
    ("ble", "Bluetooth (PC)"),
    ("sdr", "RTL-SDR 24 MHz-1.77 GHz"),
    ("band24", "2.4 GHz scanner (ESP32)"),
]


def _working(survey: dict, key: str) -> bool:
    d = survey.get(key)
    return bool(d) and not d.get("error") and not d.get("absent") and not d.get("pending")


def verdict_html(analysis: dict, survey: Optional[dict] = None) -> str:
    level = analysis["overall"]
    caveat = ""
    if survey is not None:
        missing = []
        if not _working(survey, "sdr"):
            missing.append("other transmitters such as two-way radio, paging and cellular (needs the RTL-SDR)")
        if not (_working(survey, "band24") and survey["band24"].get("sweeps")):
            missing.append("non-Wi-Fi noise in the Scout's band such as video links (needs the CC2500 on the ESP32)")
        if missing:
            caveat = "<p class='small muted'>Not measured: " + "; ".join(missing) + ".</p>"
    return (f"<div class='verdict {level}'><div class='big'>{LEVEL_TEXT.get(level, level)}</div>"
            f"<p>{VERDICT.get(level, '')}</p>{caveat}</div>")


def equipment_html(survey: dict) -> str:
    chips = []
    for key, name in SOURCES:
        d = survey.get(key)
        if d is None:
            state, cls = "off", "lane"
        elif d.get("pending"):
            state, cls = "connecting...", "lane"
        elif d.get("absent"):
            state, cls = "not plugged in", "lane"
        elif d.get("error"):
            state, cls = "problem", "lane hit"
        else:
            state, cls = "working", "lane ok"
            if key == "band24":
                state += f" ({esp32_setup_text(d)})"
        title = (d.get("absent") or d.get("error") or d.get("pending") or "") if d else "Turned off for this survey"
        chips.append(f"<span class='{cls}' title='{e(title)}'>{e(name)}: {state}</span>")
    return "<div class='lanes'>" + "".join(chips) + "</div>"


def connection_html(survey: dict) -> str:
    wifi = survey.get("wifi") or {}
    conn = wifi.get("connection")
    was = wifi.get("was_connected")
    if conn:
        return ("<div class='note err'><strong>This PC is connected to Wi-Fi network "
                f"&quot;{e(conn.get('ssid') or conn.get('profile') or '?')}&quot;.</strong> Its own traffic "
                "makes the area look busier. For a clean reading, disconnect (keep Wi-Fi turned on, don't use "
                "airplane mode) and turn off any phone hotspot nearby.</div>")
    if was:
        return ("<div class='note'>The PC was connected to Wi-Fi network "
                f"&quot;{e(was.get('ssid') or '?')}&quot; for part of this survey, which makes the area look a "
                "little busier than it is.</div>")
    return ""


def errors_html(survey: dict) -> str:
    out = []
    for src, name in (("wifi", "Wi-Fi"), ("ble", "Bluetooth"), ("sdr", "RTL-SDR"), ("band24", "2.4 GHz scanner")):
        err = (survey.get(src) or {}).get("error")
        if err:
            out.append(f"<div class='note err'><strong>{name} survey failed:</strong> {e(err)}</div>")
    return "".join(out)


def findings_html(analysis: dict) -> str:
    rows = []
    for c in analysis.get("findings", analysis["checks"]):
        extra = ""
        if c.get("meter"):
            extra += meter_html(c["value"], c["meter"])
        if c["id"] == "ble_channels_blocked":
            hit = set(analysis["stats"].get("ble_lanes_blocked", []))
            extra += "<div class='lanes'>" + "".join(
                f"<span class='lane {'hit' if ch in hit else 'ok'}'>Lane {ch} ({f} MHz): "
                f"{'covered' if ch in hit else 'clear'}</span>" for ch, f in BLE_ADV_CHANNELS.items()) + "</div>"
        if c.get("tip"):
            extra += f"<div class='tip'><strong>What to try:</strong> {e(c['tip'])}</div>"
        rows.append(f"<div class='finding'><span class='dot {c['level']}' title='{LEVEL_TEXT.get(c['level'], '')}'></span>"
                    f"<div class='body'><div class='plain'>{e(c['plain'])}</div>"
                    f"<div class='small muted'>{e(c['label'])}: {e(c['display'])}</div>{extra}</div></div>")
    if not rows:
        return "<div class='card muted'>No results yet.</div>"
    return "<div class='card'>" + "".join(rows) + "</div>"


def channel_chart_svg(b24: list[dict]) -> str:
    """Bar per Wi-Fi channel: how many networks use it, strong ones at the bottom."""
    counts = {ch: [0, 0] for ch in range(1, 14)}
    for b in b24:
        if 1 <= b["channel"] <= 13:
            counts[b["channel"]][0 if b["rssi_max"] >= WIFI_STRONG_DBM else 1] += 1
    top = max([4] + [s + w for s, w in counts.values()])
    step = 1 if top <= 6 else 2 if top <= 12 else 5
    top = -(-top // step) * step

    w, h = 940, 290
    pl, pr, pt, pb = 40, 16, 30, 46
    fmin, fmax = 2398.0, 2486.0

    def x(f: float) -> float:
        return pl + (f - fmin) / (fmax - fmin) * (w - pl - pr)

    def y(v: float) -> float:
        return pt + (1 - v / top) * (h - pt - pb)

    base = y(0)
    p = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Wi-Fi networks per channel">']
    for v in range(0, top + 1, step):
        p.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="var(--grid)"/>')
        p.append(f'<text x="{pl - 8}" y="{y(v) + 4:.1f}" text-anchor="end">{v}</text>')
    for ch, f in BLE_ADV_CHANNELS.items():
        p.append(f'<rect x="{x(f - 1):.1f}" y="{pt}" width="{x(f + 1) - x(f - 1):.1f}" height="{base - pt:.1f}" '
                 f'fill="var(--ble)" fill-opacity=".22"/>')
        p.append(f'<text x="{x(f):.1f}" y="{pt - 10}" text-anchor="middle" style="fill:var(--ble);font-weight:600">'
                 f'Drone lane {ch}</text>')
    bw = x(2414.5) - x(2409.5)
    for ch, (strong, weak) in counts.items():
        f = 2407 + 5 * ch
        cx = x(f)
        ys = y(strong)
        if strong:
            p.append(f'<rect x="{cx - bw / 2:.1f}" y="{ys:.1f}" width="{bw:.1f}" height="{base - ys:.1f}" rx="3" '
                     f'fill="var(--amber)"><title>Channel {ch}: {strong} strong</title></rect>')
        if weak:
            yw = y(strong + weak)
            p.append(f'<rect x="{cx - bw / 2:.1f}" y="{yw:.1f}" width="{bw:.1f}" height="{ys - yw:.1f}" rx="3" '
                     f'fill="var(--ap)" fill-opacity=".45"><title>Channel {ch}: {weak} weaker</title></rect>')
        total = strong + weak
        if total:
            p.append(f'<text x="{cx:.1f}" y="{y(total) - 6:.1f}" text-anchor="middle" '
                     f'style="fill:var(--text);font-weight:600">{total}</text>')
        bold = ";font-weight:700;fill:var(--text)" if ch in (1, 6, 11) else ""
        p.append(f'<text x="{cx:.1f}" y="{base + 18:.1f}" text-anchor="middle" style="{bold.lstrip(";")}">{ch}</text>')
    p.append(f'<text x="{(pl + w - pr) / 2:.0f}" y="{h - 6}" text-anchor="middle">Wi-Fi channel</text>')
    p.append("</svg>")
    return "".join(p)


def strongest_html(b24: list[dict], limit: int = 10, own_bssid: Optional[str] = None) -> str:
    if not b24:
        return "<div class='muted'>No 2.4 GHz networks heard yet.</div>"
    rows = []
    for b in sorted(b24, key=lambda r: -r["rssi_max"])[:limit]:
        name, cls, where = strength(b["rssi_max"])
        own = " <strong class='small'>(this PC is connected to it)</strong>" if own_bssid and b["bssid"] == own_bssid else ""
        rows.append(f"<div class='row'><div class='name' title='{e(b['bssid'])}'>{e(b['ssid'] or '(hidden network)')}"
                    f" <span class='muted small'>ch {b['channel']}</span>{own}</div>"
                    f"<div class='track'><div class='fill {cls}' style='width:{_pct(b['rssi_max'], -100, -30):.0f}%'>"
                    f"</div></div><div class='val'>{b['rssi_max']} dBm <span class='muted'>{name}</span></div></div>")
    legend = "".join(f"<span><i class='{cls}'></i>{name}: {where}</span>" for _, name, cls, where in STRENGTH)
    return f"<div class='bars'>{''.join(rows)}</div><div class='legend'>{legend}</div>"


def spectrum_svg(b24: list[dict]) -> str:
    """Detailed view: every network drawn as the 20/40 MHz slice it really occupies."""
    w, h = 940, 300
    pl, pr, pt, pb = 48, 12, 16, 40
    fmin, fmax, dmin, dmax = 2398.0, 2488.0, -100.0, -20.0

    def x(f: float) -> float:
        return pl + (f - fmin) / (fmax - fmin) * (w - pl - pr)

    def y(d: float) -> float:
        d = min(max(d, dmin), dmax)
        return pt + (dmax - d) / (dmax - dmin) * (h - pt - pb)

    p = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="2.4 GHz Wi-Fi spectrum">']
    for d in range(-100, -19, 10):
        p.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y(d):.1f}" y2="{y(d):.1f}" stroke="var(--grid)"/>')
        p.append(f'<text x="{pl - 6}" y="{y(d) + 4:.1f}" text-anchor="end">{d}</text>')
    p.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y(WIFI_STRONG_DBM):.1f}" y2="{y(WIFI_STRONG_DBM):.1f}" '
             f'stroke="var(--amber)" stroke-dasharray="4 4"/>')
    p.append(f'<text x="{w - pr}" y="{y(WIFI_STRONG_DBM) - 4:.1f}" text-anchor="end">strong ({WIFI_STRONG_DBM} dBm)</text>')
    for ch in range(1, 14):
        p.append(f'<text x="{x(2407 + 5 * ch):.1f}" y="{h - pb + 16}" text-anchor="middle">{ch}</text>')
    p.append(f'<text x="{(pl + w - pr) / 2:.0f}" y="{h - 6}" text-anchor="middle">Wi-Fi channel</text>')
    p.append(f'<text x="12" y="{(pt + h - pb) / 2:.0f}" transform="rotate(-90 12 {(pt + h - pb) / 2:.0f})" '
             f'text-anchor="middle">dBm</text>')
    floor = y(dmin)
    for b in sorted(b24, key=lambda r: r["rssi_max"]):
        c, half = b.get("center_mhz", b["freq_mhz"]), b.get("width_mhz", 20) / 2
        top = y(b["rssi_max"])
        pts = (f"{x(c - half):.1f},{floor:.1f} {x(c - half + 2):.1f},{top:.1f} "
               f"{x(c + half - 2):.1f},{top:.1f} {x(c + half):.1f},{floor:.1f}")
        title = f'{b["ssid"] or "(hidden)"} {b["bssid"]} ch{b["channel"]} {b["rssi_max"]} dBm'
        p.append(f'<polygon points="{pts}" fill="var(--ap)" fill-opacity=".14" stroke="var(--ap)" '
                 f'stroke-opacity=".7"><title>{e(title)}</title></polygon>')
    placed: list[tuple[float, float]] = []
    for b in sorted(b24, key=lambda r: -r["rssi_max"]):
        if len(placed) >= 6:
            break
        lx, ly = x(b.get("center_mhz", b["freq_mhz"])), y(b["rssi_max"]) - 4
        if any(abs(lx - px) < 110 and abs(ly - py) < 14 for px, py in placed):
            continue
        placed.append((lx, ly))
        p.append(f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" '
                 f'style="fill:var(--text)">{e((b["ssid"] or "(hidden)")[:18])}</text>')
    for ch, f in BLE_ADV_CHANNELS.items():
        p.append(f'<line x1="{x(f):.1f}" x2="{x(f):.1f}" y1="{pt}" y2="{floor:.1f}" stroke="var(--ble)" '
                 f'stroke-width="2" stroke-dasharray="6 3"/>')
        p.append(f'<text x="{x(f) + 4:.1f}" y="{pt + 10}" style="fill:var(--ble)">Lane {ch}</text>')
    p.append("</svg>")
    return "".join(p)


def _bss_table(rows: list[dict]) -> str:
    if not rows:
        return "<div class='muted'>None heard.</div>"
    t = ["<div class='scroll'><table><tr><th>Network</th><th>BSSID</th><th class='num'>Channel</th>"
         "<th class='num'>Width</th><th class='num'>Max dBm</th><th class='num'>Avg dBm</th><th>Remote ID</th></tr>"]
    for b in rows:
        t.append(f"<tr><td>{e(b['ssid'] or '(hidden)')}</td><td>{e(b['bssid'])}</td><td class='num'>{b['channel']}</td>"
                 f"<td class='num'>{b.get('width_mhz', 20)} MHz</td><td class='num'>{b['rssi_max']}</td>"
                 f"<td class='num'>{b['rssi_avg']}</td><td>{'Yes' if b.get('remote_id') else ''}</td></tr>")
    t.append("</table></div>")
    return "".join(t)


def wifi_html(wifi: dict) -> str:
    bss = wifi.get("bss") or []
    b24 = [b for b in bss if b["band"] == "2.4"]
    b5 = [b for b in bss if b["band"] == "5"]
    own = (wifi.get("connection") or wifi.get("was_connected") or {}).get("bssid")
    return (
        f"<h2>How crowded is each Wi-Fi channel?</h2>"
        f"<div class='muted'>{len(b24)} Wi-Fi networks heard on 2.4 GHz, the band the Scout listens on. Taller bars mean "
        "a busier channel. Most networks sit on channels <strong>1, 6 and 11</strong>. Purple strips are the three "
        "frequencies drones use for Bluetooth Remote ID.</div>"
        f"<div class='card'>{channel_chart_svg(b24)}"
        "<div class='legend'><span><i class='amber'></i>Strong network (-67 dBm or louder)</span>"
        "<span><i style='background:var(--ap);opacity:.45'></i>Weaker network</span>"
        "<span><i style='background:var(--ble);opacity:.4'></i>Drone Remote ID lane</span></div></div>"
        "<h2>Loudest Wi-Fi networks</h2>"
        "<div class='muted'>Signal strength in dBm: closer to zero means louder and closer. A very loud network is "
        "usually a transmitter within a few meters.</div>"
        f"<div class='card'>{strongest_html(b24, own_bssid=own)}</div>"
        "<details><summary>Detailed view: exact frequencies and every network</summary>"
        "<p class='muted small'>Each shape is one network, drawn as wide as the slice of radio it really occupies "
        "(about 20 MHz, so it spills over neighboring channel numbers) and as tall as its strongest signal. "
        "Shapes that overlap share airtime.</p>"
        f"<div class='card'>{spectrum_svg(b24)}</div>"
        f"<h3 style='margin-top:16px'>All 2.4 GHz networks ({len(b24)})</h3>{_bss_table(b24)}"
        f"<h3 style='margin-top:16px'>5 GHz networks ({len(b5)})</h3>"
        "<p class='muted small'>Shown for completeness. 5 GHz does not overlap the Scout's band.</p>"
        f"{_bss_table(b5)}"
        f"<p class='muted small'>Adapter: {e(wifi.get('adapter', ''))} &middot; {wifi.get('scans', 0)} scans</p>"
        "</details>"
    )


def ble_devices_html(ble: dict, limit: int = 30) -> str:
    devs = ble.get("devices") or []
    rows = ["<div class='scroll'><table><tr><th>Name</th><th>Address</th><th>Maker</th>"
            "<th class='num'>Messages/s</th><th class='num'>Loudest dBm</th><th>Remote ID</th></tr>"]
    for d in devs[:limit]:
        rows.append(f"<tr><td>{e(d['name'] or '-')}</td><td>{e(d['address'])}</td><td>{e(d['maker'] or '-')}</td>"
                    f"<td class='num'>{d['adv_per_s']:g}</td><td class='num'>{_fmt(d['rssi_max'])}</td>"
                    f"<td>{'Yes' if d['remote_id'] else ''}</td></tr>")
    rows.append("</table></div>")
    more = f"<p class='muted small'>{len(devs) - limit} quieter devices not shown.</p>" if len(devs) > limit else ""
    return (f"<details><summary>Busiest Bluetooth devices ({len(devs)} heard)</summary>"
            "<p class='muted small'>Most have no name: phones, watches and sensors hide it for privacy. "
            "&quot;Maker&quot; comes from the device's own broadcast.</p>"
            f"{''.join(rows)}{more}</details>")


SDR_STRENGTH = [(40, "Very strong", "red"), (25, "Strong", "amber"), (15, "Moderate", "info"), (-999, "Weak", "faint")]


def _line_svg(xs_lo: float, xs_step: float, series: list[tuple[list, str, float]], y_lo: float, y_hi: float,
              x_ticks: list[float], x_label: str, y_label: str, markers=(), width: int = 940, height: int = 260) -> str:
    """Simple line chart. series: (values, css colour, stroke width); markers: (x, label)."""
    pl, pr, pt, pb = 48, 12, 22, 40
    n = max((len(v) for v, _, _ in series), default=0)
    x_hi = xs_lo + xs_step * max(n - 1, 1)

    def x(v: float) -> float:
        return pl + (v - xs_lo) / (x_hi - xs_lo) * (width - pl - pr)

    def y(v: float) -> float:
        v = min(max(v, y_lo), y_hi)
        return pt + (y_hi - v) / (y_hi - y_lo) * (height - pt - pb)

    p = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="{e(y_label)} by {e(x_label)}">']
    span = y_hi - y_lo
    step = 10 if span <= 60 else 20
    v = y_lo - (y_lo % step)
    while v <= y_hi:
        if v >= y_lo:
            p.append(f'<line x1="{pl}" x2="{width - pr}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="var(--grid)"/>')
            p.append(f'<text x="{pl - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:g}</text>')
        v += step
    for t in x_ticks:
        p.append(f'<text x="{x(t):.1f}" y="{height - pb + 16}" text-anchor="middle">{t:g}</text>')
    p.append(f'<text x="{(pl + width - pr) / 2:.0f}" y="{height - 6}" text-anchor="middle">{e(x_label)}</text>')
    p.append(f'<text x="12" y="{(pt + height - pb) / 2:.0f}" transform="rotate(-90 12 {(pt + height - pb) / 2:.0f})" '
             f'text-anchor="middle">{e(y_label)}</text>')
    for mx_, label in markers:
        p.append(f'<line x1="{x(mx_):.1f}" x2="{x(mx_):.1f}" y1="{pt}" y2="{height - pb}" stroke="var(--ble)" '
                 f'stroke-width="2" stroke-dasharray="6 3"/>')
        p.append(f'<text x="{x(mx_):.1f}" y="{pt - 8}" text-anchor="middle" style="fill:var(--ble)">{e(label)}</text>')
    for values, colour, sw in series:
        segs, cur = [], []
        for i, val in enumerate(values):
            if val is None:
                if cur:
                    segs.append(cur)
                cur = []
            else:
                cur.append(f"{x(xs_lo + i * xs_step):.1f},{y(val):.1f}")
        if cur:
            segs.append(cur)
        for sgm in segs:
            p.append(f'<polyline fill="none" stroke="{colour}" stroke-width="{sw}" stroke-linejoin="round" '
                     f'points="{" ".join(sgm)}"/>')
    p.append("</svg>")
    return "".join(p)


def sdr_html(sdr: dict) -> str:
    peaks = sdr.get("peaks") or []
    head = ("<h2>Strong transmitters nearby (24 MHz - 1.77 GHz)</h2>"
            "<div class='muted'>Found with the RTL-SDR. These are outside the Scout's band, but a strong one close by "
            "can still overload it. Strength is shown as dB above the background noise: every 10 dB is ten times "
            "stronger. The likely use is a guess from the frequency (US allocations).</div>")
    if sdr.get("floor_db") is None:
        return head + "<div class='card muted'>Waiting for the first sweep (takes 10-30 seconds)...</div>"
    if not peaks:
        rows = "<div class='muted'>No signals stood out from the noise.</div>"
    else:
        out = []
        for pk in peaks[:12]:
            name, cls = next((n, c) for lim, n, c in SDR_STRENGTH if pk["above_floor_db"] >= lim)
            out.append(f"<div class='row'><div class='name' title='{e(pk['band'])}'>{pk['freq_mhz']:g} MHz "
                       f"<span class='muted small'>{e(pk['band'])}</span></div>"
                       f"<div class='track'><div class='fill {cls}' style='width:{_pct(pk['above_floor_db'], 0, 60):.0f}%'>"
                       f"</div></div><div class='val'>+{pk['above_floor_db']:g} dB <span class='muted'>{name}</span></div></div>")
        legend = "".join(f"<span><i class='{c}'></i>{n}{f': {lim}+ dB' if lim > 0 else ''}</span>"
                         for lim, n, c in SDR_STRENGTH)
        rows = f"<div class='bars'>{''.join(out)}</div><div class='legend'>{legend}</div>"
    spec = sdr.get("spectrum")
    chart = ""
    if spec:
        vals = [v for v in spec["max"] if v is not None]
        lo, hi = (min(vals), max(vals)) if vals else (-60, 0)
        chart = ("<details><summary>Detailed view: the whole range</summary>"
                 "<p class='muted small'>Loudest level heard at each frequency (purple) and the average (grey). "
                 "Spikes are transmitters.</p><div class='card'>"
                 + _line_svg(spec["start_mhz"], spec["step_mhz"],
                             [(spec["avg"], "var(--faint)", 1.5), (spec["max"], "var(--ble)", 1.5)],
                             (lo // 10) * 10, (hi // 10 + 1) * 10, [100, 200, 400, 600, 800, 1000, 1200, 1400, 1600],
                             "MHz", "dB (relative)")
                 + f"</div><p class='muted small'>{sdr.get('sweeps', 0)} sweeps &middot; gain {sdr.get('gain_db', 0):g} dB "
                   f"&middot; noise floor {sdr['floor_db']:g} dB</p></details>")
    return head + f"<div class='card'>{rows}</div>{chart}"


def band24_html(b24: dict) -> str:
    """Everything the ESP32 reports: CC2500 sweep (if wired), Wi-Fi traffic, Bluetooth."""
    out = [esp_wifi_html(b24.get("wifi")), esp_ble_html(b24.get("ble"))]
    if b24.get("sweeps"):
        out.insert(0, cc2500_html(b24))  # the most complete picture goes first
    else:
        out.append(cc2500_html(b24))
    return "".join(out)


def esp32_setup_text(b24: dict) -> str:
    """Short description of what the ESP32 is measuring, for the equipment chip."""
    if b24.get("sweeps") or b24.get("cc2500"):
        return "Wi-Fi + Bluetooth + CC2500"
    if b24.get("cc2500") is False:
        return "Wi-Fi + Bluetooth, no CC2500"
    return "Wi-Fi + Bluetooth"


def esp_wifi_html(wifi: Optional[dict]) -> str:
    head = ("<h2>Wi-Fi traffic per channel (ESP32)</h2>"
            "<div class='muted'>The ESP32 listens on each Wi-Fi channel in turn and counts every packet. Each bar is "
            "how much of the time that channel was carrying packets. Purple labels show which channels sit on top "
            "of a drone Remote ID lane.</div>")
    if not wifi:
        return head + "<div class='card muted'>Waiting for the first round of channels...</div>"
    from .analyze import ESP_WIFI_BUSY_PCT
    chans = wifi["channels"]
    w, h = 940, 240
    pl, pr, pt, pb = 40, 12, 16, 50
    slot = (w - pl - pr) / len(chans)

    def y(pct: float) -> float:
        return pt + (1 - min(pct, 100) / 100) * (h - pt - pb)

    lane_of = {1: 37, 2: 38, 3: 38, 4: 38, 5: 38, 13: 39}
    p = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Wi-Fi time carrying packets per channel">']
    for v in (0, 25, 50, 75, 100):
        p.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="var(--grid)"/>')
        p.append(f'<text x="{pl - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v}%</text>')
    for i, c in enumerate(chans):
        cx = pl + (i + 0.5) * slot
        pct = c["busy_pct"] or 0
        colour = ("var(--red)" if pct >= ESP_WIFI_BUSY_PCT[1] else "var(--amber)" if pct >= ESP_WIFI_BUSY_PCT[0]
                  else "var(--ap)")
        if pct:
            p.append(f'<rect x="{cx - slot * 0.35:.1f}" y="{y(pct):.1f}" width="{slot * 0.7:.1f}" '
                     f'height="{y(0) - y(pct):.1f}" fill="{colour}"><title>Channel {c["channel"]}: carrying packets '
                     f'{pct:g}% of the time, {c["frames_per_s"]:g} packets/s</title></rect>')
            p.append(f'<text x="{cx:.1f}" y="{y(pct) - 4:.1f}" text-anchor="middle" class="small">{pct:.0f}%</text>')
        p.append(f'<text x="{cx:.1f}" y="{h - pb + 16}" text-anchor="middle">ch {c["channel"]}</text>')
        if c["channel"] in lane_of:
            p.append(f'<text x="{cx:.1f}" y="{h - pb + 32}" text-anchor="middle" style="fill:var(--ble);'
                     f'font-weight:600" class="small">lane {lane_of[c["channel"]]}</text>')
    p.append("</svg>")
    rows = "".join(
        f"<tr><td>{c['channel']}</td><td class='num'>{_fmt(c['busy_pct'])}%</td><td class='num'>{_fmt(c['frames_per_s'])}</td>"
        f"<td class='num'>{_fmt(c['data_per_s'])}</td><td class='num'>{_fmt(c['transmitters'])}</td>"
        f"<td class='num'>{_fmt(c['rssi_max'])}</td></tr>" for c in chans)
    table = ("<details><summary>Numbers per channel</summary><div class='card scroll'><table><tr><th>Channel</th>"
             "<th class='num'>Time carrying packets</th><th class='num'>Packets/s</th><th class='num'>Data packets/s</th>"
             "<th class='num'>Devices sending</th><th class='num'>Loudest (dBm)</th></tr>" + rows + "</table></div>"
             "<p class='muted small'>Time carrying packets is estimated from each packet's size and speed. "
             "Devices sending is the most seen in one listening period.</p></details>")
    legend = ("<div class='legend'><span><i class='info'></i>Light</span>"
              f"<span><i class='amber'></i>Busy ({ESP_WIFI_BUSY_PCT[0]}%+)</span>"
              f"<span><i class='red'></i>Crowded ({ESP_WIFI_BUSY_PCT[1]}%+)</span></div>")
    return head + f"<div class='card'>{''.join(p)}{legend}</div>{table}"


def esp_ble_html(ble: Optional[dict]) -> str:
    head = ("<h2>Bluetooth heard by the ESP32</h2>"
            "<div class='muted'>The ESP32 listens to Bluetooth continuously, so it hears far more than the PC.</div>")
    if not ble:
        return head + "<div class='card muted'>Waiting for the first listening window...</div>"
    rows = "".join(
        f"<tr><td>{e(d['address'])}{' <strong>(drone Remote ID)</strong>' if d['remote_id'] else ''}</td>"
        f"<td class='num'>{d['per_s']:g}</td><td class='num'>{d['rssi_max']}</td></tr>" for d in ble["top"])
    return (head + f"<div class='card'><p><strong>{ble['devices']}</strong> devices, <strong>{ble['adv_per_s']:g}</strong> "
            f"messages per second, <strong>{ble['strong']}</strong> loud (-70 dBm or stronger).</p>"
            "<details><summary>Busiest devices</summary><div class='scroll'><table><tr><th>Device address</th>"
            "<th class='num'>Messages/s</th><th class='num'>Loudest (dBm)</th></tr>" + rows + "</table></div></details></div>")


def cc2500_html(b24: dict) -> str:
    head = ("<h2>How busy is each part of the Scout's band? (CC2500)</h2>"
            "<div class='muted'>Measured by the CC2500, which hears everything in 2400-2483 MHz, not only Wi-Fi and "
            "Bluetooth. Each bar is 1 MHz: its height is how often something was transmitting there. Purple strips "
            "are the drone Remote ID lanes.</div>")
    busy = b24.get("busy_pct")
    if not busy or b24.get("floor_dbm") is None:
        if b24.get("cc2500") is False:
            return ("<div class='note'>No CC2500 module is connected to the ESP32, so non-Wi-Fi noise in the "
                    "Scout's band (video links, cameras) isn't measured.</div>")
        if b24.get("cc2500") is None:
            return "<p class='muted small'>Checking whether a CC2500 module is connected to the ESP32...</p>"
        return head + "<div class='card muted'>Waiting for the first sweep...</div>"
    w, h = 940, 250
    pl, pr, pt, pb = 40, 12, 26, 40
    start = b24.get("start_mhz", 2400)

    def x(mhz: float) -> float:
        return pl + (mhz - (start - 1)) / (len(busy) + 1) * (w - pl - pr)

    def y(pct: float) -> float:
        return pt + (1 - min(pct, 100) / 100) * (h - pt - pb)

    from .analyze import B24_BUSY_PCT  # local import keeps the module header short
    p = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Time in use per MHz">']
    for v in (0, 25, 50, 75, 100):
        p.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="var(--grid)"/>')
        p.append(f'<text x="{pl - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v}%</text>')
    for ch, f in BLE_ADV_CHANNELS.items():
        p.append(f'<rect x="{x(f - 0.5):.1f}" y="{pt}" width="{x(f + 0.5) - x(f - 0.5):.1f}" height="{y(0) - pt:.1f}" '
                 f'fill="var(--ble)" fill-opacity=".22"/>')
        p.append(f'<text x="{x(f):.1f}" y="{pt - 8}" text-anchor="middle" style="fill:var(--ble);font-weight:600">'
                 f'Lane {ch}</text>')
    bw = (x(1) - x(0)) * 0.8
    for i, pct in enumerate(busy):
        if not pct:
            continue
        f = start + i
        colour = "var(--red)" if pct >= B24_BUSY_PCT[1] else "var(--amber)" if pct >= B24_BUSY_PCT[0] else "var(--ap)"
        p.append(f'<rect x="{x(f) - bw / 2:.1f}" y="{y(pct):.1f}" width="{bw:.1f}" height="{y(0) - y(pct):.1f}" '
                 f'fill="{colour}"><title>{f} MHz: in use {pct:g}% of the time</title></rect>')
    for ch in (1, 6, 11):
        f = 2407 + 5 * ch
        p.append(f'<text x="{x(f):.1f}" y="{h - pb + 16}" text-anchor="middle">{f}</text>')
        p.append(f'<text x="{x(f):.1f}" y="{h - pb + 30}" text-anchor="middle" class="small">Wi-Fi ch {ch}</text>')
    p.append("</svg>")
    chart = "".join(p)
    detail = ("<details><summary>Detailed view: signal level per MHz</summary>"
              "<p class='muted small'>Loudest level heard (purple) and average (grey), in dBm.</p><div class='card'>"
              + _line_svg(start, 1, [(b24["avg_dbm"], "var(--faint)", 2), (b24["max_dbm"], "var(--ble)", 2)],
                          -110, -20, [2400, 2412, 2437, 2462, 2483], "MHz", "dBm",
                          markers=[(f, f"Lane {ch}") for ch, f in BLE_ADV_CHANNELS.items()])
              + f"</div><p class='muted small'>{b24.get('sweeps', 0)} sweeps &middot; {e(b24.get('port', ''))} "
                f"&middot; noise floor {b24['floor_dbm']:g} dBm</p></details>")
    legend = ("<div class='legend'><span><i class='info'></i>Light use</span>"
              f"<span><i class='amber'></i>Busy ({B24_BUSY_PCT[0]}%+)</span>"
              f"<span><i class='red'></i>Very busy ({B24_BUSY_PCT[1]}%+)</span></div>")
    return head + f"<div class='card'>{chart}{legend}</div>{detail}"


def glossary_html() -> str:
    return """<details><summary>How to read this report</summary><dl class="glossary">
<dt>What the Scout listens to</dt><dd>Drones broadcast their Remote ID over Bluetooth and Wi-Fi in the 2.4 GHz band
(2400-2483 MHz). Anything else transmitting in that band makes those weak drone signals harder to hear, which
shortens the Scout's range.</dd>
<dt>dBm (signal strength)</dt><dd>How loud a signal is where the PC sits. The numbers are negative and closer to zero
means louder: -40 is very loud (a few meters away), -67 is strong, -80 is moderate, -90 is faint.</dd>
<dt>Wi-Fi channels 1-13</dt><dd>Channel numbers are labels for where a network sits in the 2.4 GHz band, 5 MHz apart.
But each Wi-Fi network is about 20 MHz wide, so it spills over 2 channels on each side. Only channels 1, 6 and 11
don't overlap each other, which is why most networks use them.</dd>
<dt>Why networks overlap</dt><dd>Networks on the same or neighboring channels share the same slice of the airwaves and take
turns transmitting. More overlap means the slice is busy more of the time.</dd>
<dt>Drone Remote ID lanes 37, 38, 39</dt><dd>Bluetooth Remote ID is always sent on three fixed frequencies: 2402, 2426 and
2480 MHz. Wi-Fi on channel 1 covers lane 37, channels 2-5 cover lane 38 and channel 13 covers lane 39.
Channels 6 and 11 stay clear of the lanes.</dd>
<dt>Quiet / Busy / Very busy</dt><dd>Starting limits, not Dronetag specifications. The best test is to compare a site
with one where the Scout works well: survey both from the same spot with the same PC, and use the baseline option.</dd>
<dt>dB above noise (RTL-SDR)</dt><dd>The RTL-SDR isn't calibrated, so its readings show how far a signal stands
out from the background. +10 dB is ten times stronger, +20 dB a hundred times, +40 dB ten thousand times.</dd>
<dt>Time in use (2.4 GHz scanner)</dt><dd>How often a 1 MHz slice had something transmitting in it. 0% means it was
always free; 50% means something was on air half the time.</dd>
<dt>Where to survey</dt><dd>Survey where the Scout is (or will be) mounted, not at a desk. Indoors, your own router and
phone hotspot will dominate the results.</dd>
</dl></details>"""


def baseline_html(analysis: dict, baseline: dict, baseline_analysis: dict) -> str:
    rows = compare(analysis["stats"], baseline_analysis["stats"])
    out = [f"<h2>Compared with a good site: {e(baseline.get('site', ''))}</h2>"
           f"<div class='muted'>Baseline surveyed {e(baseline.get('started', ''))}. Red numbers are busier than the "
           "baseline, green are quieter.</div><div class='card scroll'><table><tr><th>Measure</th>"
           "<th class='num'>This site</th><th class='num'>Good site</th><th class='num'>Difference</th></tr>"]
    for r in rows:
        cls = "worse" if r["delta"] > 0 else "better" if r["delta"] < 0 else ""
        out.append(f"<tr><td>{e(r['label'])}</td><td class='num'>{_fmt(r['now'])}</td>"
                   f"<td class='num'>{_fmt(r['baseline'])}</td><td class='num {cls}'>{r['delta']:+g}</td></tr>")
    out.append("</table></div>")
    return "".join(out)


# --- whole page ----------------------------------------------------------

def render(survey: dict, analysis: dict, baseline: Optional[dict] = None, baseline_analysis: Optional[dict] = None) -> str:
    site = survey.get("site", "Unnamed site")
    out = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>RF Survey - {e(site)}</title><style>{CSS}</style></head><body><main>",
        f"<h1>{e(site)}</h1>",
        f"<div class='muted'>{e(survey.get('started', ''))} &middot; {survey.get('duration_s', 0):g} s survey"
        f"{(' &middot; ' + e(survey['note'])) if survey.get('note') else ''}</div>",
        verdict_html(analysis, survey),
        equipment_html(survey),
        connection_html(survey),
        errors_html(survey),
        "<h2>What we found</h2>",
        "<div class='muted'>Most important first. The marker on each scale shows where this site sits.</div>",
        findings_html(analysis),
    ]
    if baseline and baseline_analysis:
        out.append(baseline_html(analysis, baseline, baseline_analysis))
    if _working(survey, "band24"):
        out.append(band24_html(survey["band24"]))
    if _working(survey, "sdr"):
        out.append(sdr_html(survey["sdr"]))
    wifi = survey.get("wifi") or {}
    if wifi.get("bss") is not None:
        out.append(wifi_html(wifi))
    ble = survey.get("ble") or {}
    if ble.get("devices") is not None:
        out.append(f"<h2>Bluetooth</h2><div class='muted'>{len(ble['devices'])} devices heard, "
                   f"{ble.get('adv_per_s', 0):g} messages per second.</div>")
        out.append(ble_devices_html(ble))
    out.append("<h2>Help</h2>")
    out.append(glossary_html())
    out.append("</main></body></html>")
    return "".join(out)
