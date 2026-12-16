"""What the ground station remembers between runs: the tab, video layout, map
range, window size, text size, alert sound, and the devices you've marked as
yours. Kept in station/config/ui_state.yaml (not in git: it holds network names)."""

from __future__ import annotations
import os
import time

import yaml

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "ui_state.yaml")
DEFAULTS = {
    "tab": None, "grid": False, "video_index": 0, "overlay": True, "range_m": None,
    "window": [1280, 800], "scale": 1.0, "sound": True, "labels": True, "stereo": True,
    "mine": [],          # keys of devices marked as yours: "wifi:<ssid>", "ble:<mac>", "mac:<mac>"
    "at_3ft": {},        # device key -> its strength in dBm, measured from 3 ft away
}
SCALES = [1.0, 1.25, 1.5]


class UiState:
    def __init__(self, path: str = PATH):
        self.path = path
        self.data = dict(DEFAULTS)
        try:
            with open(path, encoding="utf-8") as f:
                self.data.update(yaml.safe_load(f) or {})
        except FileNotFoundError:
            pass
        except Exception:
            pass                                  # a damaged file just means defaults
        self.data["mine"] = list(self.data.get("mine") or [])
        self.data["at_3ft"] = dict(self.data.get("at_3ft") or {})
        self._dirty_at = 0.0

    def __getitem__(self, k):
        return self.data.get(k, DEFAULTS.get(k))

    def __setitem__(self, k, v):
        if self.data.get(k) != v:
            self.data[k] = v
            self._dirty_at = self._dirty_at or time.time()

    # -- devices marked as yours ------------------------------------------
    def is_mine(self, key: str) -> bool:
        return key in self.data["mine"]

    def toggle_mine(self, key: str) -> bool:
        mine = self.data["mine"]
        if key in mine:
            mine.remove(key)
        else:
            mine.append(key)
        self._dirty_at = self._dirty_at or time.time()
        return key in mine

    def mine_set(self) -> set[str]:
        return set(self.data["mine"])

    def set_3ft(self, key: str, rssi: float | None) -> None:
        """Remember (or forget, None) how strong this device is from 3 ft."""
        if rssi is None:
            self.data["at_3ft"].pop(key, None)
        else:
            self.data["at_3ft"][key] = float(rssi)
        self._dirty_at = self._dirty_at or time.time()

    # -- saving --------------------------------------------------------------
    def maybe_save(self, delay: float = 5.0) -> None:
        if self._dirty_at and time.time() - self._dirty_at >= delay:
            self.save()

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                yaml.safe_dump(self.data, f, allow_unicode=True, sort_keys=True)
            os.replace(tmp, self.path)
            self._dirty_at = 0.0
        except OSError:
            pass
