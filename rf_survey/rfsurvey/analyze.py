"""Turn raw survey data into checks with a green / amber / red level.

Each check carries a plain-English sentence ("plain"), a suggestion ("tip")
when it isn't green, and a scale for drawing a meter ("meter").

The thresholds are STARTING POINTS, not Dronetag specifications. Tune them
once you have surveyed a rooftop where the Scout works well (your baseline)
and one where it does not.
"""
from __future__ import annotations

# --- Tunable thresholds -----------------------------------------------------
WIFI_STRONG_DBM = -67          # an AP at or above this is "strong"
WIFI_STRONG_COUNT = (4, 11)    # (amber at, red at) number of strong 2.4 GHz APs
WIFI_LOUDEST_DBM = (-50, -40)  # (amber at, red at) loudest single 2.4 GHz AP
BLE_STRONG_DBM = -70
# Windows scans Bluetooth at a low duty cycle, so it hears only a fraction of all
# advertisements (about 22/s from ~100 devices in the first test). Compare sites
# with the same PC; the absolute number is not the true channel load.
BLE_RATE = (50, 120)           # (amber at, red at) advertisements per second heard
BLE_STRONG_COUNT = (5, 15)     # (amber at, red at) strong Bluetooth devices
# RTL-SDR levels are uncalibrated, so they are measured as dB above the noise floor.
SDR_PEAK_DB = (25, 40)         # (amber at, red at) strongest transmitter above the floor
# CC2500 scanner, real dBm across 2400-2483 MHz.
B24_FLOOR_DBM = (-88, -80)     # (amber at, red at) background noise level (median)
B24_BUSY_PCT = (10, 30)        # (amber at, red at) share of band time in use
B24_LANE_BUSY_PCT = (15, 35)   # (amber at, red at) busiest drone lane
# ESP32 listening to Wi-Fi traffic: share of time a channel carries packets (estimated airtime).
ESP_WIFI_BUSY_PCT = (30, 60)   # (amber at, red at) busiest Wi-Fi channel
ESP_LANE_WIFI_PCT = (20, 40)   # (amber at, red at) Wi-Fi traffic on the channels covering a drone lane
# ESP32 listening to Bluetooth continuously hears many more advertisements than Windows.
ESP_BLE_RATE = (150, 400)      # (amber at, red at) advertisements per second heard
# -----------------------------------------------------------------------------

# Bluetooth advertising channels ("drone Remote ID lanes").
BLE_ADV_CHANNELS = {37: 2402, 38: 2426, 39: 2480}

ORDER = {"green": 0, "amber": 1, "red": 2}
SORT = {"red": 0, "amber": 1, "green": 2, "info": 3}


def _level(value: float, amber_at: float, red_at: float) -> str:
    if value >= red_at:
        return "red"
    if value >= amber_at:
        return "amber"
    return "green"


def _meter(lo, hi, amber, red, lo_label, hi_label) -> dict:
    return {"lo": lo, "hi": hi, "amber": amber, "red": red, "lo_label": lo_label, "hi_label": hi_label}


def _check(cid, label, value, display, level, why, plain, tip=None, meter=None) -> dict:
    return {"id": cid, "label": label, "value": value, "display": display, "level": level, "why": why,
            "plain": plain, "tip": tip if level in ("amber", "red") else None, "meter": meter}


def _s(n: int) -> str:
    return "" if n == 1 else "s"


def covers(bss: dict, freq_mhz: float) -> bool:
    half = bss.get("width_mhz", 20) / 2
    centre = bss.get("center_mhz", bss["freq_mhz"])
    return centre - half <= freq_mhz <= centre + half


def _wifi_checks(bss: list[dict], checks: list[dict], stats: dict) -> None:
    b24 = [b for b in bss if b["band"] == "2.4"]
    b5 = [b for b in bss if b["band"] == "5"]
    strong = [b for b in b24 if b["rssi_max"] >= WIFI_STRONG_DBM]
    loudest_ap = max(b24, key=lambda b: b["rssi_max"], default=None)
    loudest = loudest_ap["rssi_max"] if loudest_ap else None
    loudest_name = (loudest_ap["ssid"] or "(hidden network)") if loudest_ap else None
    rid_wifi = [b for b in bss if b.get("remote_id")]
    stats.update({
        "wifi_aps_24": len(b24),
        "wifi_aps_5": len(b5),
        "wifi_strong_24": len(strong),
        "wifi_loudest_24": loudest,
        "wifi_loudest_name": loudest_name,
        "remote_id_wifi": len(rid_wifi),
    })

    n = len(strong)
    level = _level(n, *WIFI_STRONG_COUNT)
    plain = {
        "green": "No strong Wi-Fi networks nearby." if n == 0 else f"Only {n} strong Wi-Fi network{_s(n)} nearby.",
        "amber": f"{n} strong Wi-Fi networks nearby. They share the airwaves the Scout listens on.",
        "red": f"{n} strong Wi-Fi networks nearby. The airwaves the Scout listens on are crowded.",
    }[level]
    checks.append(_check(
        "wifi_strong_24", f"Strong 2.4 GHz Wi-Fi networks (>= {WIFI_STRONG_DBM} dBm)", n, str(n), level,
        "Each strong network uses airtime and raises noise in the Scout's band.", plain,
        "Mount the Scout away from Wi-Fi routers and access points. Even a few meters, or a wall "
        "between them, helps.",
        _meter(0, max(15, n + 1), WIFI_STRONG_COUNT[0], WIFI_STRONG_COUNT[1], "few", "many"),
    ))

    if loudest is not None:
        level = _level(loudest, *WIFI_LOUDEST_DBM)
        plain = {
            "green": f"No Wi-Fi transmitter is very close (loudest is {loudest} dBm).",
            "amber": f"A Wi-Fi transmitter is close: \"{loudest_name}\" at {loudest} dBm.",
            "red": f"A Wi-Fi transmitter is very close: \"{loudest_name}\" at {loudest} dBm. "
                   "That is loud enough to overload the Scout.",
        }[level]
        checks.append(_check(
            "wifi_loudest_24", "Loudest 2.4 GHz Wi-Fi transmitter", loudest, f"{loudest} dBm", level,
            "A transmitter this strong is probably within a few meters, e.g. a rooftop 2.4 GHz link. "
            "It can overload the Scout's receiver.", plain,
            f"Find what is broadcasting \"{loudest_name}\" (a router, access point, rooftop link or phone "
            "hotspot) and keep the Scout at least 5-10 m from it.",
            _meter(-100, -30, WIFI_LOUDEST_DBM[0], WIFI_LOUDEST_DBM[1], "faint", "very loud"),
        ))

    blocked = [ch for ch, f in BLE_ADV_CHANNELS.items() if any(covers(b, f) for b in strong)]
    k = len(blocked)
    stats["ble_channels_blocked"] = k
    stats["ble_lanes_blocked"] = blocked
    level = {0: "green", 1: "amber", 2: "amber"}.get(k, "red")
    plain = ("Strong Wi-Fi stays clear of all 3 drone Remote ID lanes." if k == 0 else
             f"Strong Wi-Fi sits on top of {k} of the 3 drone Remote ID lanes "
             f"(lane{_s(k)} {', '.join(map(str, blocked))}).")
    checks.append(_check(
        "ble_channels_blocked", "Drone Remote ID lanes covered by strong Wi-Fi",
        k, f"{k} of 3", level,
        "Bluetooth Remote ID is sent on three fixed frequencies: lanes 37 (2402 MHz), 38 (2426 MHz) and "
        "39 (2480 MHz). Strong Wi-Fi on top of them makes those packets harder to hear.", plain,
        "Wi-Fi on channel 1 covers lane 37, channels 2-5 cover lane 38, and channel 13 covers lane 39. "
        "Networks on channels 6 and 11 avoid the lanes. If you can influence the building's Wi-Fi, "
        "ask for channels 6 and 11.",
    ))

    r = len(rid_wifi)
    checks.append(_check(
        "remote_id_wifi", "Wi-Fi Remote ID broadcasts heard", r, str(r), "info",
        "Drones broadcasting Wi-Fi Beacon Remote ID during the survey. Useful as a sanity check "
        "when you fly a test drone.",
        f"Heard {r} drone{_s(r)} broadcasting Wi-Fi Remote ID." if r else
        "No drones heard broadcasting Wi-Fi Remote ID (expected unless one was flying nearby).",
    ))


def _ble_checks(ble: dict, checks: list[dict], stats: dict) -> None:
    devices = ble.get("devices", [])
    rate = ble.get("adv_per_s", 0.0)
    strong_ble = [d for d in devices if d.get("rssi_max") is not None and d["rssi_max"] >= BLE_STRONG_DBM]
    rid_ble = [d for d in devices if d.get("remote_id")]
    stats.update({
        "ble_devices": len(devices),
        "ble_adv_per_s": rate,
        "ble_strong": len(strong_ble),
        "remote_id_ble": len(rid_ble),
    })

    level = _level(rate, *BLE_RATE)
    plain = {
        "green": f"Bluetooth chatter is low ({rate:g} messages/s heard).",
        "amber": f"Bluetooth chatter is moderate ({rate:g} messages/s heard). Drone Bluetooth signals "
                 "compete with it.",
        "red": f"Bluetooth chatter is high ({rate:g} messages/s heard). Drone Bluetooth signals will often "
               "collide with it.",
    }[level]
    checks.append(_check(
        "ble_rate", "Bluetooth advertisements per second", rate, f"{rate:g}/s", level,
        "Every advertisement occupies the same three lanes Bluetooth Remote ID uses. "
        "A high rate means more collisions with drone broadcasts.", plain,
        "Look for Bluetooth gateways, beacons, smart sensors or trackers near the Scout. The device "
        "list shows the busiest ones.",
        _meter(0, max(BLE_RATE[1] * 1.5, rate * 1.1), BLE_RATE[0], BLE_RATE[1], "quiet", "busy"),
    ))

    n = len(strong_ble)
    level = _level(n, *BLE_STRONG_COUNT)
    plain = {
        "green": "No loud Bluetooth devices nearby." if n == 0 else f"Only {n} loud Bluetooth device{_s(n)} nearby.",
        "amber": f"{n} loud Bluetooth devices nearby. They can drown out distant drones.",
        "red": f"{n} loud Bluetooth devices nearby. They will drown out distant drones.",
    }[level]
    checks.append(_check(
        "ble_strong", f"Strong Bluetooth devices (>= {BLE_STRONG_DBM} dBm)", n, str(n), level,
        "Nearby, loud Bluetooth devices (gateways, sensors, phones) drown out distant drones.", plain,
        "Loud Bluetooth devices are usually within a few meters: equipment cabinets, smart meters, "
        "or people with phones and watches.",
        _meter(0, max(20, n + 1), BLE_STRONG_COUNT[0], BLE_STRONG_COUNT[1], "few", "many"),
    ))

    r = len(rid_ble)
    checks.append(_check(
        "remote_id_ble", "Bluetooth Remote ID broadcasts heard", r, str(r), "info",
        "Drones broadcasting Bluetooth Remote ID during the survey (legacy advertising only; "
        "Windows does not report Bluetooth 5 Long Range).",
        f"Heard {r} drone{_s(r)} broadcasting Bluetooth Remote ID." if r else
        "No drones heard broadcasting Bluetooth Remote ID (expected unless one was flying nearby).",
    ))


def _sdr_checks(sdr: dict, checks: list[dict], stats: dict) -> None:
    peaks = sdr.get("peaks") or []
    stats["sdr_peaks"] = len(peaks)
    if sdr.get("floor_db") is None:
        return
    top = peaks[0] if peaks else None
    margin = top["above_floor_db"] if top else 0.0
    stats["sdr_strongest_db"] = margin
    strong = [p for p in peaks if p["above_floor_db"] >= SDR_PEAK_DB[0]]
    stats["sdr_strong"] = len(strong)
    level = _level(margin, *SDR_PEAK_DB)
    where = f"{top['freq_mhz']:g} MHz (likely {top['band']})" if top else ""
    plain = {
        "green": "No strong transmitters found between 24 MHz and 1.77 GHz." if not top else
                 f"No strong transmitters nearby. The loudest, at {where}, is {margin:g} dB above the noise.",
        "amber": f"A strong transmitter is nearby: {where}, {margin:g} dB above the noise.",
        "red": f"A very strong transmitter is nearby: {where}, {margin:g} dB above the noise. Signals this "
               "strong can overload the Scout even though they're on another frequency.",
    }[level]
    if len(strong) > 1:
        plain += f" {len(strong)} strong signals in total."
    checks.append(_check(
        "sdr_strongest", "Strongest transmitter 24 MHz-1.77 GHz (dB above noise)", margin,
        f"{margin:g} dB" + (f" at {top['freq_mhz']:g} MHz" if top else ""), level,
        "Strong transmitters close to the Scout can deafen its receiver ('desense') even on other "
        "frequencies. Rooftop yagis and whips are often two-way radio or paging; panels are cellular.", plain,
        "Find the antenna it's coming from (the likely use tells you what kind) and mount the Scout as far "
        "from it as you can, out of the direction it points. Distance helps a lot: doubling it cuts the "
        "signal to a quarter.",
        _meter(0, max(60, margin + 5), SDR_PEAK_DB[0], SDR_PEAK_DB[1], "weak", "very strong"),
    ))


def _scanner_checks(b24: dict, checks: list[dict], stats: dict) -> None:
    if b24.get("floor_dbm") is None:
        return
    floor, busy, loudest = b24["floor_dbm"], b24.get("band_busy_pct") or 0.0, b24.get("loudest_dbm")
    stats.update({"b24_floor_dbm": floor, "b24_busy_pct": busy, "b24_loudest_dbm": loudest})

    level = _level(floor, *B24_FLOOR_DBM)
    plain = {
        "green": f"The background noise in the Scout's band is low ({floor:g} dBm).",
        "amber": f"The background noise in the Scout's band is raised ({floor:g} dBm). Weak, distant drone "
                 "signals get lost in it.",
        "red": f"The background noise in the Scout's band is high ({floor:g} dBm). Distant drones will be "
               "drowned out.",
    }[level]
    checks.append(_check(
        "b24_floor", "Background noise 2400-2483 MHz (median)", floor, f"{floor:g} dBm", level,
        "Raised noise across the whole band usually means a strong nearby source that isn't Wi-Fi: a video "
        "link, a wireless camera, a 2.4 GHz backhaul radio, or a faulty device.", plain,
        "Walk the roof with the live view open and watch the noise level: it rises as you get closer to "
        "the source. Mount the Scout where it's lowest.",
        _meter(-100, -60, B24_FLOOR_DBM[0], B24_FLOOR_DBM[1], "quiet", "noisy"),
    ))

    level = _level(busy, *B24_BUSY_PCT)
    plain = {
        "green": f"The Scout's band is in use only {busy:g}% of the time.",
        "amber": f"The Scout's band is in use {busy:g}% of the time. Drone signals often have to compete.",
        "red": f"The Scout's band is in use {busy:g}% of the time. Drone signals will often collide with "
               "other traffic.",
    }[level]
    checks.append(_check(
        "b24_busy", "Time the 2400-2483 MHz band is in use", busy, f"{busy:g}%", level,
        f"Share of 1 MHz slices at or above {b24.get('busy_dbm', -75)} dBm, averaged over every sweep.", plain,
        "The chart shows which part of the band is busy. A wide busy block that isn't one of the Wi-Fi "
        "channels points to a video link or similar device.",
        _meter(0, 60, B24_BUSY_PCT[0], B24_BUSY_PCT[1], "free", "busy"),
    ))

    lanes = b24.get("lanes") or {}
    lane_busy = {ch: v["busy_pct"] for ch, v in lanes.items() if v.get("busy_pct") is not None}
    if lane_busy:
        worst = max(lane_busy, key=lane_busy.get)
        pct = lane_busy[worst]
        stats["b24_worst_lane_pct"] = pct
        level = _level(pct, *B24_LANE_BUSY_PCT)
        plain = {
            "green": f"The drone Remote ID lanes are mostly clear (busiest: lane {worst}, {pct:g}% of the time).",
            "amber": f"Drone lane {worst} is busy {pct:g}% of the time. Some drone broadcasts there will be missed.",
            "red": f"Drone lane {worst} is busy {pct:g}% of the time. Many drone broadcasts there will be missed.",
        }[level]
        checks.append(_check(
            "b24_lanes", "Busiest drone Remote ID lane (time in use)", pct, f"lane {worst}: {pct:g}%", level,
            "How often something else is transmitting on the exact frequencies drones use for Bluetooth "
            "Remote ID (2402, 2426 and 2480 MHz).", plain,
            "Lane 37 is crowded by Wi-Fi channel 1, lane 38 by channels 2-5, lane 39 by channel 13. "
            "Something constant on a lane (not Wi-Fi) is worth tracking down.",
            _meter(0, 60, B24_LANE_BUSY_PCT[0], B24_LANE_BUSY_PCT[1], "clear", "busy"),
        ))


def _esp_checks(b24: dict, checks: list[dict], stats: dict) -> None:
    wifi = b24.get("wifi")
    if wifi:
        ch, pct = wifi["busiest_channel"], wifi["busiest_pct"]
        stats["esp_wifi_busiest_pct"] = pct
        level = _level(pct, *ESP_WIFI_BUSY_PCT)
        plain = {
            "green": f"Wi-Fi traffic is light (busiest is channel {ch}, carrying packets {pct:g}% of the time).",
            "amber": f"Wi-Fi channel {ch} carries packets {pct:g}% of the time. That part of the band is busy.",
            "red": f"Wi-Fi channel {ch} carries packets {pct:g}% of the time. That part of the band is crowded.",
        }[level]
        checks.append(_check(
            "esp_wifi_busy", "Busiest Wi-Fi channel (time carrying packets, ESP32)", pct, f"ch {ch}: {pct:g}%", level,
            "Counted by the ESP32 from every Wi-Fi packet it heard, not just network announcements. Shows how "
            "much traffic is really on the air, not only how many networks exist.", plain,
            "The Wi-Fi traffic chart shows which channels are busy. Mount the Scout away from the access points "
            "or links using them.",
            _meter(0, 100, ESP_WIFI_BUSY_PCT[0], ESP_WIFI_BUSY_PCT[1], "light", "crowded"),
        ))
        lanes = wifi.get("lanes") or {}
        if lanes:
            worst = max(lanes, key=lambda k: lanes[k]["busy_pct"])
            pct, wch = lanes[worst]["busy_pct"], lanes[worst]["channel"]
            stats["esp_lane_wifi_pct"] = pct
            level = _level(pct, *ESP_LANE_WIFI_PCT)
            plain = {
                "green": f"Wi-Fi traffic leaves the drone lanes mostly clear (worst: lane {worst}, {pct:g}% of the time).",
                "amber": f"Wi-Fi traffic covers drone lane {worst} {pct:g}% of the time (channel {wch}). Some drone "
                         "broadcasts there will be missed.",
                "red": f"Wi-Fi traffic covers drone lane {worst} {pct:g}% of the time (channel {wch}). Many drone "
                       "broadcasts there will be missed.",
            }[level]
            checks.append(_check(
                "esp_lane_wifi", "Wi-Fi traffic on a drone Remote ID lane (ESP32)", pct,
                f"lane {worst}: {pct:g}%", level,
                "How much of the time Wi-Fi packets are on the air on top of a drone lane: channel 1 covers lane "
                "37, channels 2-5 cover lane 38, channel 13 covers lane 39.", plain,
                "If you can influence the building's Wi-Fi, ask for channels 6 and 11, which avoid the lanes. "
                "Otherwise mount the Scout away from the access point on that channel.",
                _meter(0, 80, ESP_LANE_WIFI_PCT[0], ESP_LANE_WIFI_PCT[1], "clear", "busy"),
            ))

    ble = b24.get("ble")
    if ble:
        rate = ble["adv_per_s"]
        stats["esp_ble_adv_per_s"] = rate
        stats["esp_ble_devices"] = ble["devices"]
        level = _level(rate, *ESP_BLE_RATE)
        plain = {
            "green": f"Bluetooth chatter is low ({rate:g} messages/s from {ble['devices']} devices, heard by the ESP32).",
            "amber": f"Bluetooth chatter is moderate ({rate:g} messages/s from {ble['devices']} devices). Drone "
                     "Bluetooth signals compete with it.",
            "red": f"Bluetooth chatter is high ({rate:g} messages/s from {ble['devices']} devices). Drone Bluetooth "
                   "signals will often collide with it.",
        }[level]
        checks.append(_check(
            "esp_ble_rate", "Bluetooth advertisements per second (ESP32)", rate, f"{rate:g}/s", level,
            "The ESP32 listens to Bluetooth continuously, so this is much closer to the real load on the drone "
            "lanes than the PC's figure.", plain,
            "The ESP32's Bluetooth list shows the busiest devices. Gateways, beacons and sensors are the usual "
            "culprits.",
            _meter(0, max(ESP_BLE_RATE[1] * 1.5, rate * 1.1), ESP_BLE_RATE[0], ESP_BLE_RATE[1], "quiet", "busy"),
        ))

    rid_w = len((wifi or {}).get("remote_id") or [])
    rid_b = (ble or {}).get("remote_id", 0)
    if wifi or ble:
        n = rid_w + rid_b
        checks.append(_check(
            "esp_remote_id", "Drone Remote ID heard by the ESP32", n, f"{rid_w} Wi-Fi, {rid_b} Bluetooth", "info",
            "Drones broadcasting Remote ID during the survey. Useful as a sanity check when you fly a test drone.",
            f"The ESP32 heard {n} drone Remote ID transmitter{_s(n)} ({rid_w} Wi-Fi, {rid_b} Bluetooth)." if n else
            "The ESP32 heard no drone Remote ID (expected unless one was flying nearby).",
        ))


def analyze(survey: dict) -> dict:
    checks: list[dict] = []
    stats: dict = {}

    wifi = survey.get("wifi") or {}
    if wifi and not wifi.get("error"):
        _wifi_checks(wifi.get("bss", []), checks, stats)
        conn = wifi.get("was_connected") or wifi.get("connection")
        stats["wifi_connected_ssid"] = conn.get("ssid") if conn else None

    b24 = survey.get("band24") or {}
    esp_ble = bool(b24.get("ble")) and not b24.get("error") and not b24.get("absent")

    ble = survey.get("ble") or {}
    if ble and not ble.get("error"):
        _ble_checks(ble, checks, stats)
        if esp_ble:
            # The ESP32 hears far more of the traffic; grade on its figure, keep the PC's for reference.
            for c in checks:
                if c["id"] == "ble_rate":
                    c.update(level="info", tip=None, meter=None,
                             plain=f"The PC heard {c['value']:g} Bluetooth messages/s. It only hears part of "
                                   "the traffic, so the ESP32's figure is the one that counts.")

    sdr = survey.get("sdr") or {}
    if sdr and not sdr.get("error") and not sdr.get("absent"):
        _sdr_checks(sdr, checks, stats)

    if b24 and not b24.get("error") and not b24.get("absent"):
        _scanner_checks(b24, checks, stats)
        _esp_checks(b24, checks, stats)

    graded = [c["level"] for c in checks if c["level"] in ORDER]
    overall = max(graded, key=ORDER.__getitem__) if graded else "unknown"
    findings = sorted(checks, key=lambda c: SORT.get(c["level"], 9))
    return {"checks": checks, "findings": findings, "overall": overall, "stats": stats}


STAT_LABELS = {
    "wifi_aps_24": "2.4 GHz Wi-Fi networks",
    "wifi_strong_24": "Strong 2.4 GHz Wi-Fi networks",
    "wifi_loudest_24": "Loudest 2.4 GHz Wi-Fi (dBm)",
    "ble_channels_blocked": "Drone lanes covered by Wi-Fi",
    "wifi_aps_5": "5 GHz Wi-Fi networks",
    "ble_devices": "Bluetooth devices",
    "ble_adv_per_s": "Bluetooth messages/s",
    "ble_strong": "Loud Bluetooth devices",
    "sdr_strongest_db": "Strongest transmitter (dB above noise)",
    "sdr_strong": "Strong transmitters 24 MHz-1.77 GHz",
    "b24_floor_dbm": "2.4 GHz background noise (dBm)",
    "b24_busy_pct": "2.4 GHz band in use (%)",
    "b24_worst_lane_pct": "Busiest drone lane in use (%)",
    "esp_wifi_busiest_pct": "Busiest Wi-Fi channel, time carrying packets (%)",
    "esp_lane_wifi_pct": "Wi-Fi traffic on worst drone lane (%)",
    "esp_ble_adv_per_s": "Bluetooth messages/s (ESP32)",
    "esp_ble_devices": "Bluetooth devices (ESP32)",
}


def compare(stats: dict, baseline_stats: dict) -> list[dict]:
    rows = []
    for key, label in STAT_LABELS.items():
        now, base = stats.get(key), baseline_stats.get(key)
        if now is None or base is None:
            continue
        rows.append({"label": label, "now": now, "baseline": base, "delta": round(now - base, 1)})
    return rows
