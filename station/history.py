"""The last 10 minutes of what the scanners saw, sampled every 2 s, for the
sparklines (did moving the antenna help?) and for alerts (how long has that
device been here?)."""

from __future__ import annotations
import time
from collections import deque

SAMPLE_S = 2.0
KEEP_S = 600.0
N = int(KEEP_S / SAMPLE_S)


class History:
    def __init__(self):
        self.t: deque[float] = deque(maxlen=N)
        self.channels: dict[int, deque] = {}       # Wi-Fi channel -> busy % per sample (None = no data)
        self.devices: dict[str, deque] = {}        # device key -> (t, rssi) samples
        self.first_seen: dict[str, float] = {}     # device key -> when we first heard it (this run)
        self.last_seen: dict[str, float] = {}
        self._next = 0.0

    def due(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        if now >= self._next:
            self._next = now + SAMPLE_S
            return True
        return False

    def sample(self, snap: dict | None, devices: dict[str, int], now: float | None = None) -> None:
        """snap: RfService.snapshot(); devices: {key: rssi} for everything heard right now."""
        now = time.time() if now is None else now
        self.t.append(now)
        wifi = (snap or {}).get("wifi")
        busy = {c["channel"]: c["busy_pct"] for c in wifi["channels"]} if wifi else {}
        for ch in range(1, 14):
            self.channels.setdefault(ch, deque(maxlen=N)).append(busy.get(ch))
        for key, rssi in devices.items():
            self.first_seen.setdefault(key, now)
            # a device away for more than 5 minutes starts over (so "here for 10 min" means continuously)
            if now - self.last_seen.get(key, now) > 300:
                self.first_seen[key] = now
                self.devices.pop(key, None)
            self.last_seen[key] = now
            self.devices.setdefault(key, deque(maxlen=N)).append((now, rssi))
        for key in [k for k, t in self.last_seen.items() if now - t > KEEP_S]:
            self.last_seen.pop(key, None)
            self.first_seen.pop(key, None)
            self.devices.pop(key, None)

    def channel_series(self, ch: int) -> list:
        return list(self.channels.get(ch, ()))

    def device_series(self, key: str) -> list[tuple[float, int]]:
        return list(self.devices.get(key, ()))

    def present_for(self, key: str, now: float | None = None) -> float:
        now = time.time() if now is None else now
        if key not in self.first_seen or now - self.last_seen.get(key, 0) > 30:
            return 0.0
        return now - self.first_seen[key]
