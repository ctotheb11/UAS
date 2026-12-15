"""Wi-Fi and Bluetooth devices, and video transmitters: is there something to watch, and the one click
that takes you there. (Everything on the RTL-SDR's bands is described in rfsurvey/signals.py and opens
in the live viewer.)

Actions (what a VIEW button does):
  ("video", feed_key)    open the VIDEO module on that feed
  ("detect", None)       open the DETECT map

Someone else's drone Wi-Fi carries its pilot's private video link; joining it without permission isn't
allowed, so it's identified but not viewed.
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
        return {"video": "VIEW VIDEO", "detect": "ON MAP"}.get(self.action[0], "VIEW") if self.action else ""


ANALOG_FEED = "analog58"        # the USB analog receiver / capture feed in receiver/config/feeds.yaml
OWN_WIFI_FEEDS = [(r"^TELLO-", "tello"), (r"(WIFI[_-]?UFO|FPV[_-]?WIFI|^Drone|UFO|^Sky\s?Rider)", "skyrider")]


def for_peak(freq_mhz: float, width_mhz: float = 0.0) -> View:
    f, w = freq_mhz, width_mhz
    if 1240 <= f < 1300 and w >= 4:
        return View(True, f"Analog FPV video transmitter on about {f:.0f} MHz. Analog video isn't encrypted: "
                          f"tune a 1.2 GHz analog receiver to {f:.0f} MHz, plug its USB capture into this PC, "
                          "then VIEW.", ("video", ANALOG_FEED), "VIEW VIDEO", alert=True)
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
