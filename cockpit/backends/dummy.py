"""Dummy backend: no hardware. Prints channels occasionally and reports a
synthetic telemetry so you can run the cockpit, tune your keymap and read the
HUD with nothing plugged in."""

from __future__ import annotations
import time
from .base import ControlBackend


class DummyBackend(ControlBackend):
    name = "dummy"

    def connect(self) -> None:
        self._t = 0.0
        self._status = "ready (no hardware)"

    def send(self, channels_us, armed: bool) -> bool:
        now = time.time()
        if now - self._t >= 1.0:          # one line per second, don't spam
            self._t = now
            r, p, t, y = channels_us[0], channels_us[1], channels_us[2], channels_us[3]
            print(f"[dummy] {'ARM' if armed else 'dis'} "
                  f"R{r} P{p} T{t} Y{y}  aux5={channels_us[4]} aux6={channels_us[5]}")
        return True

    def read_telemetry(self) -> dict:
        return {"lq": 100, "rssi": -42, "voltage": 4.20, "text": "simulated"}
