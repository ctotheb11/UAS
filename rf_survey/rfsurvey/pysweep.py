"""A small stand-in for rtl_power, in Python, on the librtlsdr that ships with rtl_433.

Why: Windows Smart App Control blocks the unsigned rtl_power.exe. The library in
tools/rtl_433 is accepted, so the sweep runs here instead. Receive only.

    python pysweep.py -f 24M:1766M:250k [-g 20] [-1] [-]

Prints the same CSV as rtl_power: date, time, Hz low, Hz high, Hz step, samples, dB, dB, ...
"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time
from pathlib import Path

import numpy as np

TOOLS = Path(__file__).resolve().parents[1] / "tools"
RATE = 2_400_000            # samples/s; the outer edges roll off, so only the middle 2 MHz is kept
KEEP = 2_000_000
READ = 16384                # bytes measured per step (8192 samples, 3.4 ms)
DUMP = 4096                 # bytes thrown away after each retune


def find_library() -> Path | None:
    return next(iter(sorted(TOOLS.rglob("librtlsdr.dll"))), None) if TOOLS.is_dir() else None


def hz(text: str) -> float:
    mult = {"k": 1e3, "m": 1e6, "g": 1e9}.get(text[-1:].lower())
    return float(text[:-1]) * mult if mult else float(text)


def bin_levels(raw: np.ndarray, bin_hz: float) -> np.ndarray:
    """dB level of each bin_hz-wide slice of the middle KEEP Hz, lowest first. raw: interleaved u8 I,Q."""
    iq = raw.astype(np.float32) - 127.5
    iq = (iq[0::2] + 1j * iq[1::2]) / 127.5
    iq -= iq.mean()                                   # remove the receiver's own DC spike
    per = 10                                          # FFT cells per output bin
    size = int(round(RATE / bin_hz * per))
    rows = iq[:len(iq) // size * size].reshape(-1, size)
    spec = np.fft.fftshift(np.fft.fft(rows * np.hanning(size), axis=1), axes=1)
    power = (np.abs(spec) ** 2).mean(axis=0) / size ** 2
    n = int(KEEP // bin_hz)
    first = (size - n * per) // 2
    return 10 * np.log10(power[first:first + n * per].reshape(n, per).sum(axis=1) + 1e-12)


class Dongle:
    def __init__(self, gain_db: float):
        path = find_library()
        if path is None:
            raise RuntimeError("librtlsdr.dll not found in tools/")
        with os.add_dll_directory(str(path.parent)):
            self.lib = lib = ctypes.CDLL(str(path))
        self.dev = ctypes.c_void_p()
        lib.rtlsdr_open.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32]
        lib.rtlsdr_read_sync.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        for name in ("set_sample_rate", "set_center_freq"):
            getattr(lib, f"rtlsdr_{name}").argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        for name in ("set_tuner_gain_mode", "set_tuner_gain"):
            getattr(lib, f"rtlsdr_{name}").argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.rtlsdr_get_tuner_gains.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        for name in ("reset_buffer", "close"):
            getattr(lib, f"rtlsdr_{name}").argtypes = [ctypes.c_void_p]
        if lib.rtlsdr_get_device_count() == 0:
            raise RuntimeError("No supported devices found.")
        rc = lib.rtlsdr_open(ctypes.byref(self.dev), 0)
        if rc < 0:
            raise RuntimeError(f"usb_open error {rc}")
        lib.rtlsdr_set_sample_rate(self.dev, RATE)
        lib.rtlsdr_set_tuner_gain_mode(self.dev, 1)
        count = lib.rtlsdr_get_tuner_gains(self.dev, None)
        if count > 0:
            gains = (ctypes.c_int * count)()
            lib.rtlsdr_get_tuner_gains(self.dev, gains)
            lib.rtlsdr_set_tuner_gain(self.dev, min(gains, key=lambda g: abs(g - gain_db * 10)))
        lib.rtlsdr_reset_buffer(self.dev)
        self.buf = (ctypes.c_ubyte * READ)()

    def read(self, count: int) -> np.ndarray:
        got = ctypes.c_int()
        rc = self.lib.rtlsdr_read_sync(self.dev, self.buf, count, ctypes.byref(got))
        if rc < 0 or got.value < count:
            raise RuntimeError(f"the RTL-SDR stopped sending data (error {rc}): unplugged?")
        return np.frombuffer(self.buf, dtype=np.uint8, count=count).copy()

    def measure(self, center_hz: float, bin_hz: float) -> np.ndarray | None:
        """None when the tuner can't reach this frequency."""
        if self.lib.rtlsdr_set_center_freq(self.dev, int(center_hz)) < 0:
            return None
        time.sleep(0.005)
        self.read(DUMP)
        return bin_levels(self.read(READ), bin_hz)

    def close(self) -> None:
        self.lib.rtlsdr_close(self.dev)


def sweep(dongle, lo: float, hi: float, bin_hz: float, out) -> int:
    steps = 0
    n = int(KEEP // bin_hz)
    low = lo
    while low < hi:
        levels = dongle.measure(low + KEEP / 2, bin_hz)
        if levels is not None:
            stamp = time.strftime("%Y-%m-%d, %H:%M:%S")
            row = ", ".join(f"{v:.2f}" for v in levels)
            out.write(f"{stamp}, {low:.0f}, {low + n * bin_hz:.0f}, {bin_hz:.2f}, {READ // 2}, {row}\n")
            steps += 1
            if steps % 10 == 0:
                out.flush()
        low += n * bin_hz
    out.flush()
    return steps


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-f", required=True, help="low:high:bin, e.g. 24M:1766M:250k")
    ap.add_argument("-g", type=float, default=20.0)
    ap.add_argument("-1", dest="once", action="store_true")
    ap.add_argument("-i", "-c", dest="_ignored", action="append", help="accepted for rtl_power compatibility")
    ap.add_argument("out", nargs="?", default="-")
    a = ap.parse_args(argv)
    lo, hi, bin_hz = (hz(v) for v in a.f.split(":"))
    dongle = None
    try:
        dongle = Dongle(a.g)
        while True:
            if not sweep(dongle, lo, hi, bin_hz, sys.stdout):
                raise RuntimeError("the tuner refused every frequency")
            if a.once:
                return 0
    except (RuntimeError, OSError) as exc:
        print(exc, file=sys.stderr, flush=True)
        return 1
    finally:
        if dongle is not None:
            dongle.close()


if __name__ == "__main__":
    sys.exit(main())
