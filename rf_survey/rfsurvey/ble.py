"""Bluetooth LE survey using the PC's built-in adapter (via bleak / WinRT).

Listens passively (sends nothing) and counts every advertisement heard.
The advertisement rate is a good proxy for how busy the three Bluetooth
advertising channels (37/38/39) are; those are the same channels Bluetooth
Remote ID uses, so a crowded rooftop here directly hurts the Scout.
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Callable, Optional

# ASTM F3411 Bluetooth Remote ID is sent as service data with UUID 0xFFFA.
REMOTE_ID_UUID = "0000fffa-0000-1000-8000-00805f9b34fb"

MANUFACTURERS = {
    0x0006: "Microsoft",
    0x004C: "Apple",
    0x0059: "Nordic Semiconductor",
    0x0075: "Samsung",
    0x0087: "Garmin",
    0x00E0: "Google",
}


class BleError(RuntimeError):
    pass


class BleCollector:
    """Collects advertisements. ``snapshot()`` is safe to call from another thread."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.devices: dict[str, dict] = {}
        self.total = 0
        self.start: Optional[float] = None
        self.end: Optional[float] = None

    def on_advertisement(self, device, adv) -> None:
        with self.lock:
            self.total += 1
            rec = self.devices.get(device.address)
            if rec is None:
                rec = self.devices[device.address] = {
                    "address": device.address,
                    "name": "",
                    "adv_count": 0,
                    "rssi_max": None,
                    "rssi_sum": 0,
                    "rssi_n": 0,
                    "remote_id": False,
                    "manufacturer_ids": set(),
                }
            rec["adv_count"] += 1
            name = adv.local_name or getattr(device, "name", None)
            if name:
                rec["name"] = name
            rssi = adv.rssi
            if rssi is not None and rssi > -127:
                rec["rssi_max"] = rssi if rec["rssi_max"] is None else max(rec["rssi_max"], rssi)
                rec["rssi_sum"] += rssi
                rec["rssi_n"] += 1
            if REMOTE_ID_UUID in (adv.service_data or {}):
                rec["remote_id"] = True
            rec["manufacturer_ids"].update((adv.manufacturer_data or {}).keys())

    async def run(
        self,
        duration_s: Optional[float],
        stop: Optional[threading.Event] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> None:
        """Listen until ``duration_s`` passes (None = no limit) or ``stop`` is set."""
        say = progress or (lambda _msg: None)
        stop = stop or threading.Event()
        try:
            from bleak import BleakScanner
        except ImportError as exc:
            raise BleError("The 'bleak' package is not installed. Run: pip install -r requirements.txt") from exc
        try:
            scanner = BleakScanner(detection_callback=self.on_advertisement, scanning_mode="passive")
            await scanner.start()
        except Exception as exc:  # bleak raises various errors when Bluetooth is off or missing
            raise BleError(f"Could not start Bluetooth scanning: {exc}. Is Bluetooth turned on?") from exc

        self.start = time.monotonic()
        deadline = None if duration_s is None else self.start + duration_s
        next_report = self.start + 10
        try:
            while not stop.is_set() and (deadline is None or time.monotonic() < deadline):
                await asyncio.sleep(0.5)
                if time.monotonic() >= next_report:
                    next_report += 10
                    say(f"Bluetooth: {len(self.devices)} devices, {self.total} advertisements so far")
        finally:
            await scanner.stop()
            self.end = time.monotonic()

    def snapshot(self) -> dict:
        now = self.end or time.monotonic()
        elapsed = 0.0 if self.start is None else now - self.start
        with self.lock:
            raw = [dict(r, manufacturer_ids=set(r["manufacturer_ids"])) for r in self.devices.values()]
            total = self.total
        out = []
        for rec in raw:
            n = rec.pop("rssi_n")
            total_rssi = rec.pop("rssi_sum")
            rec["rssi_avg"] = round(total_rssi / n, 1) if n else None
            ids = sorted(rec.pop("manufacturer_ids"))
            rec["manufacturer_ids"] = ids
            rec["maker"] = ", ".join(MANUFACTURERS.get(i, f"0x{i:04X}") for i in ids)
            rec["adv_per_s"] = round(rec["adv_count"] / elapsed, 2) if elapsed else 0.0
            out.append(rec)
        out.sort(key=lambda r: -r["adv_count"])
        return {
            "elapsed_s": round(elapsed, 1),
            "adv_total": total,
            "adv_per_s": round(total / elapsed, 1) if elapsed else 0.0,
            "devices": out,
        }


async def survey_ble(duration_s: float, progress: Optional[Callable[[str], None]] = None) -> dict:
    collector = BleCollector()
    await collector.run(duration_s, progress=progress)
    return collector.snapshot()
