"""Work out *what* is transmitting: Wi-Fi networks and the devices using the
airtime, Bluetooth devices, and strong signals found by the RTL-SDR sweep.

Everything here comes from what devices openly broadcast about themselves
(network names, manufacturer codes, service types) or from where a signal sits
in the band plan. Nothing is decrypted.

  * Wi-Fi vendor names come from the IEEE's public list of MAC address
    prefixes (OUI). Download it once with download_oui() (the ground station
    has a button); without it, vendors show as "unknown".
  * Phones and many gadgets use randomized ("private") MAC addresses, which
    have no vendor; they are labelled as such.
"""
from __future__ import annotations

import csv
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
OUI_PATH = DATA_DIR / "oui.csv"
OUI_URL = "https://standards-oui.ieee.org/oui/oui.csv"

_oui: Optional[dict[str, str]] = None
_oui_lock = threading.Lock()


# ------------------------------------------------------------------ vendors
def _load_oui() -> dict[str, str]:
    global _oui
    with _oui_lock:
        if _oui is None:
            table: dict[str, str] = {}
            if OUI_PATH.exists():
                with open(OUI_PATH, newline="", encoding="utf-8", errors="replace") as f:
                    for row in csv.reader(f):
                        if len(row) >= 3 and len(row[1]) == 6:
                            table[row[1].upper()] = row[2].strip()
            _oui = table
        return _oui


def have_vendor_list() -> bool:
    return bool(_load_oui())


def download_oui(timeout: float = 60.0) -> int:
    """Fetch the IEEE MAC-prefix list (~3 MB) into rf_survey/data/oui.csv. Returns entries loaded."""
    global _oui
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = OUI_PATH.with_suffix(".tmp")
    req = urllib.request.Request(OUI_URL, headers={"User-Agent": "rf-survey"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
            f.write(r.read())
    except urllib.error.URLError as e:
        # Python's certificate store can differ from Windows' (antivirus HTTPS scanning, company
        # proxies). Windows' own curl checks certificates against the Windows store instead.
        curl = shutil.which("curl")
        if not curl or "CERTIFICATE" not in str(e).upper():
            raise
        subprocess.run([curl, "-fsSL", "--max-time", str(int(timeout)), "-o", str(tmp), OUI_URL],
                       check=True, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    tmp.replace(OUI_PATH)
    with _oui_lock:
        _oui = None
    return len(_load_oui())


def is_random_mac(mac: str) -> bool:
    """Locally administered (randomized/private) address: bit 1 of the first byte."""
    try:
        return bool(int(mac[:2], 16) & 0x02)
    except ValueError:
        return False


def vendor(mac: str) -> str:
    if is_random_mac(mac):
        return "private address"
    v = _load_oui().get(mac.replace(":", "").replace("-", "").upper()[:6])
    return _short_vendor(v) if v else ""


def _short_vendor(name: str) -> str:
    name = re.sub(r",?\s+(Inc|Co|Corp|Corporation|Ltd|LLC|Limited|GmbH|S\.A\.|Technology|Technologies|"
                  r"Electronics|Communications|International)\b\.?", "", name, flags=re.I)
    return name.strip(" ,.")[:28]


# ------------------------------------------------------------------ Wi-Fi
SSID_RULES = [  # (regex, kind, label); first match wins
    (r"^(DJI|Mavic|Phantom|Spark|Mini\s?\d|RM\d+)", "drone", "DJI drone / remote"),
    (r"^TELLO-", "drone", "Tello drone"),
    (r"^(Anafi|Bebop|Disco|Parrot)", "drone", "Parrot drone"),
    (r"^Skydio", "drone", "Skydio drone"),
    (r"^(Autel|EVO)", "drone", "Autel drone"),
    (r"^(Yuneec|Typhoon|Breeze)", "drone", "Yuneec drone"),
    (r"(WIFI[_-]?UFO|FPV[_-]?WIFI|^Drone|^DRONE|UFO|^HolyStone|^HS\d{3}|^Potensic|^SJRC|^Hubsan|^Eachine|"
     r"^Ruko|^Snaptain|^SYMA|^JJRC|^Sky\s?Rider|^DRW)", "drone", "toy/consumer drone"),
    (r"^(OpenIPC|wfb)", "drone", "OpenIPC/wfb video link"),
    (r"^(ExpressLRS|ELRS)", "drone", "ELRS module Wi-Fi (setup mode)"),
    (r"(iPhone|iPad)", "hotspot", "Apple phone hotspot"),
    (r"(Galaxy|AndroidAP|Pixel|moto|OnePlus|Redmi|Xiaomi|HUAWEI|Hotspot)", "hotspot", "phone hotspot"),
    (r"^DIRECT-", "direct", "Wi-Fi Direct (printer/TV/phone)"),
    (r"^(GoPro|GP\d)", "camera", "GoPro camera"),
    (r"^(Ring|Arlo|Wyze|Nest|Blink)", "camera", "smart camera"),
    (r"(xfinity|Spectrum|ATT|Verizon|CenturyLink|Optimum|NETGEAR|Linksys|TP-Link|ASUS)", "network", "network"),
]


def classify_ssid(ssid: str, mac: str = "") -> tuple[str, str]:
    if not ssid:
        return "network", "hidden network"
    for pat, kind, label in SSID_RULES:
        if re.search(pat, ssid, re.I):
            return kind, label
    v = vendor(mac) if mac else ""
    for maker, label in (("DJI", "DJI drone / remote"), ("Parrot", "Parrot drone"), ("Autel", "Autel drone"),
                         ("Skydio", "Skydio drone"), ("Yuneec", "Yuneec drone")):
        if maker.lower() in v.lower():
            return "drone", label
    return "network", "network"


# ------------------------------------------------------------------ Bluetooth
COMPANIES = {  # Bluetooth SIG company identifiers (well-known ones)
    0x004C: "Apple", 0x0006: "Microsoft", 0x0075: "Samsung", 0x00E0: "Google", 0x0087: "Garmin",
    0x009E: "Bose", 0x012D: "Sony", 0x0059: "Nordic Semiconductor", 0x02E5: "Espressif",
    0x038F: "Xiaomi", 0x027D: "Huawei", 0x000F: "Broadcom", 0x000A: "Qualcomm",
}
APPLE_TYPES = {
    0x02: ("beacon", "iBeacon"), 0x05: ("phone", "Apple AirDrop"), 0x07: ("audio", "AirPods / Beats"),
    0x09: ("media", "Apple TV / AirPlay"), 0x0C: ("phone", "Apple device (Handoff)"),
    0x0F: ("phone", "Apple device"), 0x10: ("phone", "iPhone / iPad / Mac / Watch"),
    0x12: ("tracker", "Apple Find My beacon (AirTag, or Apple device away from owner)"), 0x19: ("tracker", "Find My accessory"),
}
SERVICES = {
    0xFFFA: ("drone", "drone Remote ID"), 0xFD6F: ("phone", "phone (exposure notification)"),
    0xFE2C: ("audio", "Google Fast Pair device"), 0xFEED: ("tracker", "Tile tracker"),
    0xFEEC: ("tracker", "Tile tracker"), 0xFD5A: ("tracker", "Samsung SmartTag"),
    0xFE9F: ("phone", "Google device"), 0x1812: ("peripheral", "keyboard/mouse (HID)"),
    0x180D: ("wearable", "heart-rate sensor"), 0x1816: ("wearable", "cycling sensor"),
    0x1826: ("wearable", "fitness machine"), 0xFE95: ("iot", "Xiaomi sensor/device"),
    0xFCF1: ("device", "Google device"),
}


def classify_ble(company: Optional[int], mtype: Optional[int], svcs: list[int], name: str,
                 remote_id: bool = False) -> tuple[str, str]:
    if remote_id or 0xFFFA in svcs:
        return "drone", "drone Remote ID"
    for u in svcs:
        if u in SERVICES and u != 0xFE9F:
            return SERVICES[u]
    if company == 0x004C and mtype in APPLE_TYPES:
        return APPLE_TYPES[mtype]
    if company == 0x0006:
        return "computer", "Windows PC / Microsoft device"
    n = name.lower()
    for words, kind, label in ((("buds", "airpods", "beats", "jbl", "bose", "sony wh", "sony wf", "headphone",
                                 "earbud", "speaker"), "audio", "headphones / speaker"),
                               (("watch", "fitbit", "band", "garmin", "whoop", "oura"), "wearable", "wearable"),
                               (("tv", "roku", "fire tv", "chromecast"), "media", "TV / streamer"),
                               (("tile",), "tracker", "Tile tracker"),
                               (("dji", "mavic", "tello", "skydio", "anafi"), "drone", "drone / remote")):
        if any(w in n for w in words):
            return kind, label
    if 0xFE9F in svcs:
        return SERVICES[0xFE9F]
    if company in COMPANIES:
        return "device", f"{COMPANIES[company]} device"
    if name:
        return "device", "named device"
    return "device", "unknown"


# ------------------------------------------------------------------ RTL-SDR band plan
# (lo MHz, hi MHz, what usually transmits there). US-centric, with common drone links.
BAND_PLAN = [
    (26.96, 27.41, "CB radio / 27 MHz RC toys"),
    (28.0, 29.7, "10 m amateur"),
    (30.0, 50.0, "low-band VHF land mobile"),
    (50.0, 54.0, "6 m amateur"),
    (72.0, 73.0, "72 MHz RC aircraft (FM, older radios)"),
    (75.4, 76.0, "75 MHz RC surface vehicles"),
    (88.0, 108.0, "FM broadcast radio"),
    (108.0, 118.0, "aviation navigation (VOR/ILS)"),
    (118.0, 137.0, "aviation voice (AM, tower/ATC)"),
    (137.0, 138.0, "weather satellites (NOAA/Meteor)"),
    (144.0, 148.0, "2 m amateur (APRS 144.39)"),
    (150.8, 156.0, "VHF business / public safety"),
    (156.0, 162.0, "marine VHF (AIS 161.975/162.025)"),
    (162.4, 162.55, "NOAA weather radio"),
    (162.55, 174.0, "VHF government / land mobile"),
    (174.0, 216.0, "VHF TV broadcast (6 MHz channels)"),
    (216.0, 225.0, "1.25 m amateur / telemetry"),
    (225.0, 400.0, "military aviation (UHF)"),
    (400.0, 420.0, "government / radiosondes"),
    (420.0, 433.05, "70 cm amateur"),
    (433.05, 434.79, "433 MHz ISM: sensors, remotes, LoRa, 433 telemetry"),
    (434.79, 450.0, "70 cm amateur / UHF links"),
    (450.0, 470.0, "UHF business, FRS/GMRS (462/467)"),
    (470.0, 608.0, "UHF TV broadcast (6 MHz channels)"),
    (608.0, 614.0, "radio astronomy / wireless mics"),
    (614.0, 698.0, "cellular 600 MHz (LTE/5G band 71)"),
    (698.0, 806.0, "cellular 700 MHz (LTE bands 12/13/14/17, FirstNet)"),
    (806.0, 824.0, "public safety 800 MHz trunking"),
    (824.0, 849.0, "cellular 850 uplink (phones)"),
    (849.0, 851.0, "air-to-ground"),
    (851.0, 869.0, "public safety 800 MHz trunking"),
    (869.0, 894.0, "cellular 850 downlink (towers)"),
    (894.0, 902.0, "paging / narrowband"),
    (902.0, 928.0, "915 MHz ISM: ELRS 900 / Crossfire / LoRa / Meshtastic / RFD900 / smart meters"),
    (928.0, 960.0, "paging, studio links, fixed links"),
    (960.0, 1030.0, "aviation DME"),
    (1029.0, 1031.0, "aircraft transponder interrogation (1030)"),
    (1031.0, 1087.0, "aviation DME"),
    (1087.0, 1093.0, "ADS-B / Mode S (1090)"),
    (1093.0, 1164.0, "aviation DME / TACAN"),
    (1164.0, 1240.0, "GNSS L5/L2 (GPS, Galileo)"),
    (1240.0, 1300.0, "23 cm amateur: 1.2-1.3 GHz FPV video, GNSS"),
    (1300.0, 1390.0, "long-range radar"),
    (1390.0, 1525.0, "fixed links / telemetry / L-band"),
    (1525.0, 1559.0, "satellite downlink (Inmarsat)"),
    (1559.0, 1610.0, "GNSS L1 (GPS 1575.42, GLONASS, Galileo)"),
    (1610.0, 1626.5, "Iridium / Globalstar satellite phones"),
    (1626.5, 1695.0, "satellite uplink / meteorological aids"),
    (1695.0, 1710.0, "weather satellites (GOES)"),
    (1710.0, 1780.0, "cellular AWS uplink (LTE band 4/66)"),
]


def identify_peak(freq_mhz: float, width_mhz: float = 0.0) -> str:
    """Best guess at what a peak is, from its frequency and width."""
    base = next((label for lo, hi, label in BAND_PLAN if lo <= freq_mhz < hi), "unallocated / unknown")
    w = width_mhz
    if 902 <= freq_mhz < 928 and w >= 2:
        return "frequency-hopping link (ELRS 900 / Crossfire / LoRa FHSS)"
    if 1240 <= freq_mhz < 1300 and w >= 4:
        return "analog FPV video transmitter (1.2-1.3 GHz)"
    if (174 <= freq_mhz < 216 or 470 <= freq_mhz < 608) and w >= 4:
        return "TV broadcast station"
    if 614 <= freq_mhz < 894 and w >= 4:
        return "cellular tower (LTE/5G carrier)"
    if 88 <= freq_mhz < 108:
        return "FM radio station"
    return base


# ------------------------------------------------------------------ store
STALE_S = 90.0


class DeviceBook:
    """Everything identified so far, kept across the live view's 20 s windows."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.aps: dict[str, dict] = {}
        self.talkers: dict[str, dict] = {}
        self.ble: dict[str, dict] = {}

    # -- input from the ESP32 --------------------------------------------
    def feed_ap(self, bssid: str, ch: int, rssi: int, secured: bool, ssid_hex: str, now=None) -> None:
        now = time.time() if now is None else now
        try:
            ssid = bytes.fromhex(ssid_hex).decode("utf-8", "replace") if ssid_hex else ""
        except ValueError:
            ssid = ""
        ssid = "".join(c if c.isprintable() else "?" for c in ssid)
        with self.lock:
            a = self.aps.setdefault(bssid, {"bssid": bssid})
            a.update(ssid=ssid, channel=ch, secured=secured, last_seen=now)
            a["rssi"] = rssi if now - a.get("rssi_t", 0) > 10 else max(rssi, a.get("rssi", -127))
            a["rssi_t"] = now

    def feed_talker(self, mac: str, ch: int, frames: int, air_us: int, dwell_ms: int, rssi: int, now=None) -> None:
        now = time.time() if now is None else now
        pct = min(100.0, 100.0 * air_us / (dwell_ms * 1000)) if dwell_ms else 0.0
        with self.lock:
            t = self.talkers.setdefault(mac, {"mac": mac, "busy_pct": pct})
            t["busy_pct"] = 0.6 * t["busy_pct"] + 0.4 * pct if t.get("channel") == ch else pct
            t.update(channel=ch, frames=frames, rssi=rssi, last_seen=now)

    def feed_ble(self, mac: str, rssi: int, company: Optional[int], mtype: Optional[int], svcs: list[int],
                 name: str, now=None) -> None:
        now = time.time() if now is None else now
        if not -127 <= rssi <= 0:          # a corrupted serial line, not a real reading
            return
        with self.lock:
            d = self.ble.setdefault(mac, {"mac": mac})
            d.update(rssi=rssi, last_seen=now)
            if company is not None:
                d["company"], d["mtype"] = company, mtype
            if svcs:
                d["svcs"] = sorted(set(d.get("svcs", [])) | set(svcs))
            if name:
                d["name"] = name

    # -- output ------------------------------------------------------------
    def _fresh(self, table, now, stale):
        for k in [k for k, v in table.items() if now - v["last_seen"] > stale]:
            del table[k]
        return [dict(v) for v in table.values()]

    def networks(self, now=None) -> list[dict]:
        now = time.time() if now is None else now
        with self.lock:
            rows = self._fresh(self.aps, now, STALE_S)
        for a in rows:
            a["kind"], a["what"] = classify_ssid(a["ssid"], a["bssid"])
            a["vendor"] = vendor(a["bssid"])
        return sorted(rows, key=lambda a: (a["kind"] != "drone", -a["rssi"]))

    def airtime_users(self, now=None) -> list[dict]:
        now = time.time() if now is None else now
        with self.lock:
            rows = self._fresh(self.talkers, now, 30)
            ssid_by_bssid = {b: a["ssid"] for b, a in self.aps.items()}
        for t in rows:
            t["vendor"] = vendor(t["mac"])
            t["network"] = ssid_by_bssid.get(t["mac"], "")
        return sorted(rows, key=lambda t: -t["busy_pct"])

    def bluetooth(self, now=None) -> list[dict]:
        now = time.time() if now is None else now
        with self.lock:
            rows = self._fresh(self.ble, now, STALE_S)
        for d in rows:
            d["kind"], d["what"] = classify_ble(d.get("company"), d.get("mtype"), d.get("svcs", []),
                                                d.get("name", ""))
            d["maker"] = COMPANIES.get(d.get("company"), "") or vendor(d["mac"])
        order = {"drone": 0, "tracker": 1}
        return sorted(rows, key=lambda d: (order.get(d["kind"], 2), -d["rssi"]))


def network_groups(networks: list[dict]) -> list[dict]:
    """One row per network name: a building's Wi-Fi often has many access points (BSSIDs) with the
    same name. Hidden networks stay one row each (nothing says they belong together)."""
    groups: dict[str, dict] = {}
    for a in networks:
        key = f"wifi:{a['ssid']}" if a["ssid"] else f"mac:{a['bssid']}"
        g = groups.get(key)
        if g is None:
            g = groups[key] = dict(a, key=key, aps=0, bssids=[], channels=set(), vendors={}, all_secured=True)
        g["aps"] += 1
        g["bssids"].append(a["bssid"])
        g["channels"].add(a["channel"])
        if a["vendor"]:
            g["vendors"][a["vendor"]] = g["vendors"].get(a["vendor"], 0) + 1
        g["all_secured"] &= a["secured"]
        if a["rssi"] > g["rssi"]:
            g.update(rssi=a["rssi"], channel=a["channel"], bssid=a["bssid"])
        if a["kind"] == "drone":
            g["kind"], g["what"] = a["kind"], a["what"]
    out = []
    for g in groups.values():
        g["channels"] = sorted(g["channels"])
        g["vendor"] = max(g["vendors"], key=g["vendors"].get) if g["vendors"] else ""
        g["secured"] = g.pop("all_secured")
        del g["vendors"]
        out.append(g)
    return sorted(out, key=lambda g: (g["kind"] != "drone", -g["rssi"]))
