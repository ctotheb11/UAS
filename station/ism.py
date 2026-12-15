"""433 / 915 MHz devices named by rtl_433: weather stations, tire sensors, door and motion sensors,
doorbells, remotes, meters... The radio engine (rfsurvey/radio.py) feeds rtl_433 from its own capture
and passes on the JSON line it prints for each message; this keeps the list of devices."""

from __future__ import annotations
import json
import threading
import time

STALE_S = 600.0
SKIP = {"time", "model", "id", "channel", "mic", "mod", "freq", "freq1", "freq2", "rssi", "snr", "noise",
        "protocol", "subtype"}


class IsmDecoder:
    def __init__(self):
        self.lock = threading.Lock()
        self._dev: dict[str, dict] = {}
        self.messages = 0

    def feed_line(self, line: str, now: float | None = None) -> bool:
        line = line.strip()
        if not line.startswith("{"):
            return False
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return False
        model = msg.get("model")
        if not model:
            return False
        now = time.time() if now is None else now
        ident = msg.get("id", msg.get("channel", ""))
        key = f"{model}:{ident}"
        readings = {k: v for k, v in msg.items() if k not in SKIP and not isinstance(v, (dict, list))}
        with self.lock:
            self.messages += 1
            d = self._dev.setdefault(key, {"model": model, "id": ident, "count": 0, "first_seen": now})
            d["count"] += 1
            d["last_seen"] = now
            d["readings"] = readings
            if "freq" in msg:
                d["freq_mhz"] = msg["freq"]
            for k in ("rssi", "snr"):
                if k in msg:
                    d[k] = msg[k]
        return True

    def devices(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        with self.lock:
            for k in [k for k, d in self._dev.items() if now - d["last_seen"] > STALE_S]:
                del self._dev[k]
            rows = [dict(d, age_s=round(now - d["last_seen"])) for d in self._dev.values()]
        return sorted(rows, key=lambda d: d["age_s"])


def describe(readings: dict) -> str:
    """Short human text for a sensor's readings, e.g. 'temperature C 21.4  humidity 55'."""
    out = []
    for k, v in readings.items():
        if isinstance(v, float):
            v = round(v, 1)
        out.append(f"{k.replace('_', ' ')} {v}")
    return "  ".join(out)
