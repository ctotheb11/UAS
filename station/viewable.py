"""Can I view this signal? For each identified signal: whether there's something
to watch or read, how, and the one click that takes you there.

Actions (what a VIEW button does):
  ("video", feed_key)    open the VIDEO module on that feed
  ("detect", None)       open the DETECT map
  ("ism", None)          start the 433/915 sensor decoder (readings show in RF IDENTIFY)

Only things you're entitled to watch get a VIEW button: broadcasts meant for
anyone (analog FPV video, Remote ID, ADS-B, sensor beacons) and your own
aircraft. Someone else's drone Wi-Fi carries its pilot's private video link;
joining it without permission isn't allowed, so it's identified but not viewed.
"""

from __future__ import annotations
import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class View:
    can: bool                  # is there something you can watch/read?
    how: str                   # one or two plain sentences
    action: Optional[tuple] = None
    label: str = "VIEW"        # button text
    alert: bool = False        # worth an alert when it appears

    @property
    def badge(self) -> str:
        return {"video": "VIEW VIDEO", "detect": "ON MAP", "ism": "DECODE"}.get(self.action[0], "VIEW") \
            if self.action else ""


ANALOG_FEED = "analog58"        # the USB analog receiver / capture feed in receiver/config/feeds.yaml
OWN_WIFI_FEEDS = [(r"^TELLO-", "tello"), (r"(WIFI[_-]?UFO|FPV[_-]?WIFI|^Drone|UFO|^Sky\s?Rider)", "skyrider")]


def for_peak(freq_mhz: float, width_mhz: float = 0.0) -> View:
    f, w = freq_mhz, width_mhz
    if 1240 <= f < 1300 and w >= 4:
        return View(True, f"Analog FPV video transmitter on about {f:.0f} MHz. Analog video isn't encrypted: "
                          f"tune a 1.2 GHz analog receiver to {f:.0f} MHz, plug its USB capture into this PC, "
                          "then VIEW.", ("video", ANALOG_FEED), "VIEW VIDEO", alert=True)
    if 1087 <= f < 1093:
        return View(True, "Aircraft transponders (ADS-B). Run dump1090 on the RTL-SDR and the aircraft appear on "
                          "the DETECT map.", ("detect", None), "OPEN MAP")
    if 433.0 <= f < 435.0 or (902 <= f < 928 and w < 2):
        return View(True, "Probably simple sensors or remotes broadcasting in the open (weather stations, tire "
                          "sensors, doorbells...). DECODE stops the sweep and names them with their readings.",
                    ("ism", None), "DECODE")
    if 902 <= f < 928:
        return View(False, "A frequency-hopping control link (ELRS / Crossfire / LoRa). It carries stick commands "
                           "and telemetry, not video, and hops too fast to follow. Not viewable.")
    if 88 <= f < 108:
        return View(False, "FM radio: audio. This app doesn't play audio.")
    if (174 <= f < 216) or (470 <= f < 608):
        return View(False, "Digital TV broadcast: needs a TV tuner app, not this one.")
    if 614 <= f < 894 or 1710 <= f < 1780:
        return View(False, "Cellular: encrypted. Not viewable.")
    if 1559 <= f < 1610 or 1164 <= f < 1240:
        return View(False, "Satellite navigation (GPS etc.): timing signals, nothing to watch. A strong signal "
                           "here would be jamming.")
    return View(False, "Nothing this app can show for this signal.")


def for_network(g: dict) -> View:
    """A Wi-Fi network row (rfsurvey.identify.network_groups)."""
    if g["kind"] != "drone":
        if g["kind"] == "camera":
            return View(False, "A camera's network. Its video is private to its owner.")
        return View(False, "A Wi-Fi network: its traffic is encrypted (or private). Nothing to view.")
    feed = next((k for pat, k in OWN_WIFI_FEEDS if re.search(pat, g["ssid"] or "", re.I)), None)
    if g.get("mine"):
        if feed:
            return View(True, f"Your drone. Connect this PC to the \"{g['ssid']}\" Wi-Fi (Windows Wi-Fi menu), "
                              "then VIEW shows its camera.", ("video", feed), "VIEW VIDEO")
        return View(True, f"Your drone. Connect this PC to \"{g['ssid']}\" and set up its feed in "
                          "receiver/config/feeds.yaml to watch it here.")
    return View(False, "A drone's own Wi-Fi: it carries the video to its pilot. Joining someone else's drone "
                       "network isn't allowed, so it's only identified. If it's yours, mark it as yours.",
                alert=True)


def for_ble(d: dict) -> View:
    if d["kind"] == "drone":
        return View(True, "A drone broadcasting Remote ID: its ID, position, height and pilot location are "
                          "public by law. OPEN MAP shows where it is.", ("detect", None), "OPEN MAP", alert=True)
    if d["kind"] == "tracker":
        return View(False, "A tracker beacon: it only says \"I'm here\" (encrypted). Watch its signal over time "
                           "to see if it's staying with you.")
    return View(False, "A Bluetooth device advertising itself. Its connections are encrypted: nothing to view.")


def for_talker(t: dict) -> View:
    return View(False, "A Wi-Fi transmitter using airtime on this channel. Its data is encrypted: this shows how "
                       "much of the channel it uses, not what it sends.")
