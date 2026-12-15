"""The scanner's judgement: where to look, what's transmitting there, and whether it's worth stopping for."""
from __future__ import annotations

import numpy as np

from . import dsp, signals

STEP = 2.0                         # MHz looked at in one go
SOUND = ("wfm", "nfm", "am")
DATA = {"ism": ((433.92, 6.0), (914.9, 6.0)), "adsb": ((1090.0, 4.0),)}     # (MHz, seconds to wait for a message)


def plan(kinds=None) -> list[tuple[float, float, str]]:
    """[(from MHz, to MHz, mode)] of everything in these kinds of band (None: all) that can be heard or read.
    Encrypted, private and picture-only bands never appear."""
    out: list[list] = []
    for s in signals.SERVICES:
        if (kinds is not None and s.kind not in kinds) or s.access in ("encrypted", "private"):
            continue
        if s.mode in SOUND:
            if out and out[-1][2] == s.mode and abs(out[-1][1] - s.lo) < 1e-6:
                out[-1][1] = s.hi
            else:
                out.append([s.lo, s.hi, s.mode])
        elif s.mode in DATA:
            out += [[f, f, s.mode] for f, _ in DATA[s.mode] if s.lo <= f <= s.hi]
    return [tuple(p) for p in out]


def windows(lo: float, hi: float):
    """Pieces of a band, each small enough for one capture."""
    n = max(1, int(np.ceil((hi - lo) / STEP - 1e-6)))
    w = (hi - lo) / n
    return [(lo + k * w, lo + (k + 1) * w) for k in range(n)]


def active(iq: np.ndarray, center: float, rate: float, lo: float, hi: float, mode: str, most: int = 8) -> list[float]:
    """MHz of the channels with a signal on them in this capture (center in Hz, lo / hi in MHz)."""
    n = 4096
    p = 10 ** (dsp.psd(iq - iq.mean(), n, segments=58) / 10)
    f = (center + (np.arange(n) + 0.5 - n / 2) * rate / n) / 1e6
    inner = np.abs(f - center / 1e6) < rate / 1e6 * 0.46
    floor = float(np.percentile(p[inner], 15 if mode == "wfm" else 30))

    def level(mhz, half):
        a, b = np.searchsorted(f, [mhz - half, mhz + half])
        return float(p[a:b].mean()) if b > a else 0.0
    found = []
    if mode == "wfm":
        for k in range(100):
            c = round(88.1 + 0.2 * k, 1)
            if lo <= c < hi:
                v = level(c, 0.07)
                if v > floor * 25 and v >= max(level(c - 0.2, 0.07), level(c + 0.2, 0.07)):
                    found.append((v, c))
    else:
        left = np.where(inner & (f >= lo) & (f < hi), p, 0.0)
        while len(found) < most:
            i = int(left.argmax())
            if left[i] < floor * 20:
                break
            near = np.abs(f - f[i]) < 0.008
            c = signals._raster(float((f[near] * p[near]).sum() / p[near].sum()) if mode == "nfm" else float(f[i]))
            v = level(c, 0.006)
            beside = max(level(f[i] - 0.025, 0.004), level(f[i] + 0.025, 0.004))
            if v > floor * 8 and v > beside * 4 and lo <= c < hi:        # a channel of its own, not a slice of something wide
                found.append((v, c))
            left[np.abs(f - f[i]) < 0.0125] = 0
    return sorted({c for _, c in sorted(found, reverse=True)[:most]})


def measure(x: np.ndarray) -> dict:
    """What a short piece of sound is like. noise: 0 = clear pitches (voice, music), 0.56 = hiss. tone: share in the
    strongest single pitch. swing: how much the loudness moves (talking does, data doesn't)."""
    x = x if x.ndim == 1 else x.mean(axis=1)
    n, hop = 2048, 1024
    if len(x) < n:
        return dict(rms=0.0, noise=1.0, tone=0.0, swing=0.0)
    win = np.hanning(n)
    P = np.stack([np.abs(np.fft.rfft(x[i:i + n] * win)) ** 2 for i in range(0, len(x) - n + 1, hop)])
    a, b = int(300 * n / dsp.AUDIO_RATE), int(3400 * n / dsp.AUDIO_RATE)
    P = P[:, a:b] + 1e-12
    e = P.sum(axis=1)
    w = e / e.sum()
    flat = np.exp(np.log(P).mean(axis=1)) / P.mean(axis=1)
    k = P.argmax(axis=1)
    top = np.array([row[max(0, i - 2):i + 3].sum() for row, i in zip(P, k)]) / e
    return dict(rms=float(np.sqrt(np.mean(x ** 2))), noise=float((w * flat).sum()), tone=float((w * top).sum()),
                swing=float(np.sqrt(e).std() / np.sqrt(e).mean()))


def worth_hearing(m: dict, mode: str) -> bool:
    """Voice or music, rather than hiss, a bare carrier, a steady tone or data."""
    if mode == "wfm":
        return m["rms"] > 0.004 and m["noise"] < 0.4
    return (mode == "am" or m["rms"] > 0.01) and m["noise"] < 0.25 and m["tone"] < 0.7 and m["swing"] > 0.15
