"""RTL-SDR sweep (24 MHz - 1.766 GHz) using rtl_power from the RTL-SDR Blog drivers.

Finds strong transmitters near the Scout: two-way radio, paging, 900 MHz links,
cellular. They are far from 2.4 GHz but can still overload ("desense") the
Scout's receiver when they are close.

Levels from an RTL-SDR are relative (dB, uncalibrated), so we report how far
each signal sits above the noise floor, and compare sites with the same setup.

Where rtl_power is looked for, in order:
  1. the RFSURVEY_RTL_POWER environment variable (a path; a .py file runs with Python)
  2. tools/ inside this project (unzip the RTL-SDR Blog Windows release there)
  3. the system PATH
  4. otherwise pysweep.py, our own sweep on the librtlsdr in tools/rtl_433 (Smart App
     Control blocks the unsigned rtl_power.exe, but accepts that library)
"""
from __future__ import annotations

import importlib.util
import math
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

PROJECT_DIR = Path(__file__).resolve().parents[1]

# Rough US allocations, to put a likely name on a signal. (low MHz, high MHz, label)
BANDS = [
    (25, 50, "Low-band VHF two-way radio"),
    (50, 54, "6 m amateur radio"),
    (54, 88, "VHF TV / low VHF"),
    (88, 108, "FM broadcast radio"),
    (108, 137, "Aircraft radio"),
    (137, 144, "Weather satellites / government"),
    (144, 148, "2 m amateur radio"),
    (148, 174, "VHF two-way radio (police, fire, business)"),
    (174, 216, "VHF TV broadcast"),
    (216, 225, "Telemetry / amateur"),
    (225, 400, "Military aircraft / government"),
    (400, 420, "Government / weather balloons"),
    (420, 450, "70 cm amateur radio"),
    (450, 470, "UHF two-way radio (business, public safety)"),
    (470, 608, "UHF TV broadcast / UHF radio"),
    (608, 617, "Medical telemetry / wireless mics"),
    (617, 652, "600 MHz cellular (tower transmit)"),
    (652, 663, "600 MHz guard band"),
    (663, 698, "600 MHz cellular (phone transmit)"),
    (698, 758, "700 MHz cellular / FirstNet"),
    (758, 806, "700 MHz public safety / cellular"),
    (806, 824, "800 MHz public safety / trunked radio"),
    (824, 849, "850 MHz cellular (phone transmit)"),
    (849, 869, "800 MHz public safety / trunked radio"),
    (869, 894, "850 MHz cellular (tower transmit)"),
    (894, 902, "900 MHz paging / broadband"),
    (902, 928, "900 MHz ISM (links, LoRa, smart meters)"),
    (928, 932, "900 MHz paging / fixed links"),
    (932, 960, "900 MHz trunked radio / fixed links"),
    (960, 1215, "Aircraft navigation (ADS-B 1090 MHz, DME)"),
    (1215, 1300, "Radar / GPS L2"),
    (1300, 1390, "Air traffic radar"),
    (1390, 1525, "Telemetry / L-band"),
    (1525, 1559, "Satellite phones / Inmarsat"),
    (1559, 1610, "GPS / GNSS"),
    (1610, 1695, "Satellite / weather"),
    (1695, 1780, "AWS cellular (phone transmit)"),
]


def band_for(mhz: float) -> str:
    for lo, hi, label in BANDS:
        if lo <= mhz < hi:
            return label
    return "Unknown"


class SdrNotFound(RuntimeError):
    """The RTL-SDR or its rtl_power program isn't available (skip, don't fail)."""


class SdrError(RuntimeError):
    pass


def find_rtl_power() -> Optional[list[str]]:
    """Command prefix to run rtl_power, or None if it can't be found."""
    env = os.environ.get("RFSURVEY_RTL_POWER")
    if env:
        return [sys.executable, env] if env.lower().endswith(".py") else [env]
    tools = PROJECT_DIR / "tools"
    if tools.is_dir():
        found = sorted(tools.rglob("rtl_power.exe"), key=lambda p: ("x64" not in str(p).lower(), str(p)))
        if found:
            return [str(found[0])]
    path = shutil.which("rtl_power")
    if path:
        return [path]
    if tools.is_dir() and any(tools.rglob("librtlsdr.dll")) and importlib.util.find_spec("numpy"):
        return [sys.executable, str(Path(__file__).with_name("pysweep.py"))]
    return None


def local_floor(avg: list, floor: float, bin_hz: float, half_hz: float = 25e6) -> list[float]:
    """Noise level around each bin: the 20th percentile within +/-25 MHz, never below the overall floor.

    Electronics nearby can raise the noise over tens of MHz. Against one overall floor that whole
    stretch would look like a single huge signal and hide the real ones inside it."""
    half, step = max(1, int(half_hz // bin_hz)), 20
    out: list[float] = []
    for i in range(0, len(avg), step):
        near = sorted(v for v in avg[max(0, i - half):i + half + 1:4] if v is not None)
        out += [max(floor, near[len(near) // 5]) if near else floor] * step
    return out[:len(avg)]


class SdrCollector:
    def __init__(self, f_lo_hz: float = 24e6, f_hi_hz: float = 1766e6, bin_hz: float = 250e3, gain_db: float = 20.0):
        self.f_lo, self.f_hi, self.bin_hz, self.gain_db = f_lo_hz, f_hi_hz, bin_hz, gain_db
        self.n = int((f_hi_hz - f_lo_hz) // bin_hz)
        self.lock = threading.Lock()
        self.sum = [0.0] * self.n
        self.cnt = [0] * self.n
        self.max = [-math.inf] * self.n
        self.sweeps = 0
        self.lines = 0
        self.tool = ""
        self.start: Optional[float] = None
        self.last_data_t: Optional[float] = None   # monotonic time of the newest rtl_power line

    # --- input -----------------------------------------------------------
    def feed_line(self, line: str) -> None:
        """Parse one rtl_power CSV line: date, time, Hz low, Hz high, Hz step, samples, dB, dB, ..."""
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 7:
            return
        try:
            hz_low, hz_step = float(parts[2]), float(parts[4])
            values = [float(v) for v in parts[6:]]
        except ValueError:
            return
        with self.lock:
            self.lines += 1
            self.last_data_t = time.monotonic()
            if hz_low <= self.f_lo + self.bin_hz:
                self.sweeps += 1  # each sweep starts again at the bottom of the range
            for i, db in enumerate(values):
                if math.isnan(db) or math.isinf(db):
                    continue
                idx = int((hz_low + (i + 0.5) * hz_step - self.f_lo) // self.bin_hz)
                if 0 <= idx < self.n:
                    self.sum[idx] += db
                    self.cnt[idx] += 1
                    if db > self.max[idx]:
                        self.max[idx] = db

    def command(self) -> list[str]:
        prefix = find_rtl_power()
        if not prefix:
            raise SdrNotFound(
                "rtl_power isn't installed. Unzip the RTL-SDR Blog Windows release into the "
                "rf-survey\\tools folder (see README)."
            )
        self.tool = Path(prefix[-1]).name
        rng = f"{int(self.f_lo)}:{int(self.f_hi)}:{int(self.bin_hz)}"
        return prefix + ["-f", rng, "-i", "1", "-g", f"{self.gain_db:g}", "-c", "20%", "-"]

    def run(
        self,
        duration_s: Optional[float],
        stop: Optional[threading.Event] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> None:
        say = progress or (lambda _msg: None)
        stop = stop or threading.Event()
        cmd = self.command()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    bufsize=1, creationflags=flags)
        except OSError as exc:
            raise SdrError(f"Could not start rtl_power: {exc}") from exc

        err_lines: list[str] = []

        def read_out() -> None:
            for line in proc.stdout:
                self.feed_line(line)

        def read_err() -> None:
            for line in proc.stderr:
                err_lines.append(line.strip())
                del err_lines[:-40]

        threads = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
        for t in threads:
            t.start()
        self.start = time.monotonic()
        deadline = None if duration_s is None else self.start + duration_s
        next_report = self.start + 10
        try:
            while not stop.is_set() and (deadline is None or time.monotonic() < deadline):
                if proc.poll() is not None:
                    break
                stop.wait(0.25)
                if time.monotonic() >= next_report:
                    next_report += 10
                    say(f"RTL-SDR: {self.sweeps} sweeps so far")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            for t in threads:
                t.join(2)
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except OSError:
                    pass

        if self.lines:
            return  # we have data; an early exit afterwards (e.g. unplugged) keeps what we got
        text = " ".join(err_lines).lower()
        if "no supported devices" in text:
            raise SdrNotFound("RTL-SDR not found: it's not plugged in, or it still needs the WinUSB driver "
                              "(run Zadig, see README).")
        if "usb_open error" in text or "usb_claim_interface" in text:
            raise SdrError("The RTL-SDR was found but Windows wouldn't let us open it. If another program is using it, close that. Otherwise "
                           "run Zadig and install the WinUSB driver for it (see README).")
        if stop.is_set() or (deadline is not None and time.monotonic() >= deadline):
            return  # stopped before the first sweep finished
        tail = " | ".join(err_lines[-3:]) or f"exit code {proc.returncode}"
        raise SdrError(f"rtl_power stopped without producing data: {tail}")

    # --- output ----------------------------------------------------------
    def snapshot(self, points: int = 600, peak_margin_db: float = 15.0, max_peaks: int = 15) -> dict:
        with self.lock:
            avg = [self.sum[i] / self.cnt[i] if self.cnt[i] else None for i in range(self.n)]
            mx = [self.max[i] if self.cnt[i] else None for i in range(self.n)]
            sweeps = self.sweeps
        seen = [a for a in avg if a is not None]
        elapsed = 0.0 if self.start is None else time.monotonic() - self.start
        base = {
            "tool": self.tool,
            "gain_db": self.gain_db,
            "sweeps": sweeps,
            "elapsed_s": round(elapsed, 1),
            "range_mhz": [self.f_lo / 1e6, self.f_hi / 1e6],
        }
        if not seen:
            return {**base, "floor_db": None, "peaks": [], "spectrum": None}
        floor = statistics.median(seen)

        # Peaks: contiguous runs of bins whose max-hold is well above the noise around them.
        local = local_floor(avg, floor, self.bin_hz)
        peaks, run = [], []
        merge_gap = max(1, int(1e6 // self.bin_hz))  # bins within 1 MHz belong to one signal
        last_hit = -10**9
        for i, v in enumerate(mx):
            if v is not None and v >= local[i] + peak_margin_db:
                if run and i - last_hit > merge_gap:
                    peaks.append(run)
                    run = []
                run.append(i)
                last_hit = i
        if run:
            peaks.append(run)
        out = []
        for group in peaks:
            i = max(group, key=lambda k: mx[k])
            f = (self.f_lo + (i + 0.5) * self.bin_hz) / 1e6
            out.append({
                "freq_mhz": round(f, 3),
                "width_mhz": round(len(group) * self.bin_hz / 1e6, 2),
                "max_db": round(mx[i], 1),
                "avg_db": round(avg[i], 1),
                "above_floor_db": round(mx[i] - local[i], 1),
                "band": band_for(f),
            })
        out.sort(key=lambda p: -p["above_floor_db"])

        # Downsampled spectrum for the chart (max of each group, so peaks survive).
        step = max(1, self.n // points)
        s_max, s_avg = [], []
        for k in range(0, self.n, step):
            chunk_m = [v for v in mx[k:k + step] if v is not None]
            chunk_a = [v for v in avg[k:k + step] if v is not None]
            s_max.append(round(max(chunk_m), 1) if chunk_m else None)
            s_avg.append(round(sum(chunk_a) / len(chunk_a), 1) if chunk_a else None)
        return {
            **base,
            "floor_db": round(floor, 1),
            "peaks": out[:max_peaks],
            "spectrum": {"start_mhz": self.f_lo / 1e6, "step_mhz": step * self.bin_hz / 1e6,
                         "max": s_max, "avg": s_avg},
        }
