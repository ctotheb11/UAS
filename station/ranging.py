"""How far away a Wi-Fi or Bluetooth device probably is, from how strong it is.

A rough guess by nature: a wall, a body or a pocket weakens a signal as much as a lot of distance does, and devices
transmit at different powers. So it's always a range, and it narrows when the device has been measured at 3 ft.

dBm falls by 10 * n for every ten times the distance: n is 2 in the open and about 3 through rooms."""

from __future__ import annotations
import time

AT_3FT = {          # typical dBm on the ESP32 from 3 ft (1 m)
    "ble": -59, "wifi": -35, "talker": -42, "drone": -42}
SPREAD, SPREAD_MEASURED = 7, 2       # how much devices differ from that, dB
OPEN, ROOMS = 2.0, 3.2               # n, in the open and through walls
FT = 3.281


def steady(series, rssi, now=None, seconds=20) -> float:
    """The middle reading of the last moments: single ones jump by 10 dB."""
    now = time.time() if now is None else now
    vals = sorted(r for t, r in series if now - t <= seconds)
    return vals[len(vals) // 2] if vals else rssi


def feet(rssi: float, kind: str, at_3ft: float | None = None) -> tuple[float, float]:
    """(nearest, farthest) likely distance in feet. at_3ft: this very device's own strength there, if measured."""
    ref, spread = (AT_3FT[kind], SPREAD) if at_3ft is None else (at_3ft, SPREAD_MEASURED)
    ends = [10 ** ((ref + s - rssi) / (10 * n)) for s in (-spread, spread) for n in (OPEN, ROOMS)]
    return min(ends) * FT, max(ends) * FT


def _nice(v: float) -> int:
    step = 1 if v < 10 else 5 if v < 100 else 50 if v < 1000 else 500
    return max(1, int(round(v / step)) * step)


def words(span: tuple[float, float]) -> str:
    a, b = _nice(span[0]), _nice(span[1])
    if b <= 5:
        return f"under {b + 1} ft"
    if b > 2000:
        return f"{a}+ ft"
    return f"{a}-{b} ft" if a < b else f"{a} ft"
