"""Signal processing for the radio engine (numpy only): pick one signal out of a
wide capture, turn FM / AM into sound, and read the open data that comes along
(RDS station names, ADS-B aircraft)."""
from __future__ import annotations

import math

import numpy as np

AUDIO_RATE = 48_000


def to_iq(raw: np.ndarray) -> np.ndarray:
    """Interleaved u8 I,Q -> complex64 in about -1..1."""
    f = (raw.astype(np.float32) - 127.5) * (1 / 127.5)
    return f.view(np.complex64) if f.flags.c_contiguous else np.ascontiguousarray(f).view(np.complex64)


def psd(iq: np.ndarray, n: int = 1024, segments: int = 24) -> np.ndarray:
    """dB per cell, n cells across the whole sample rate, lowest frequency first."""
    count = min(segments, len(iq) // n)
    if count < 1:
        return np.full(n, -120.0, np.float32)
    starts = np.linspace(0, len(iq) - n, count).astype(int)
    win = np.hanning(n).astype(np.float32)
    rows = np.stack([iq[s:s + n] for s in starts]) * win
    p = (np.abs(np.fft.fft(rows, axis=1)) ** 2).mean(axis=0) / (win ** 2).sum() / n
    return np.fft.fftshift(10 * np.log10(p + 1e-13)).astype(np.float32)


def _edge(f: np.ndarray, cut: float, trans: float) -> np.ndarray:
    """1 below cut, 0 above cut+trans, smooth between."""
    t = np.clip((np.abs(f) - cut) / trans, 0, 1)
    return 0.5 * (1 + np.cos(np.pi * t))


class Channel:
    """Shift a signal to 0 Hz, filter it and lower the sample rate, in one FFT step per block.

    Blocks overlap by half and only the middle of each result is kept, so there are no clicks at the
    joins. Works for complex input (a capture) and real input (demodulated audio)."""

    def __init__(self, rate: float, out_rate: float, block: int, cut: float, trans: float, shape=None):
        self.rate, self.n = rate, 2 * block
        m = self.n * out_rate / rate
        assert abs(m - round(m)) < 1e-9 and round(m) % 4 == 0, "block size doesn't divide evenly"
        self.m = int(round(m))
        f = np.fft.fftfreq(self.m, 1 / out_rate)
        h = _edge(f, cut, trans).astype(np.complex64)
        if shape is not None:
            h = (h * shape(f)).astype(np.complex64)
        self.h = h
        self.pos = np.fft.fftfreq(self.m, 1 / self.m).astype(int)
        self.prev = None

    def __call__(self, x: np.ndarray, offset: float = 0.0) -> np.ndarray:
        if self.prev is None:
            self.prev = np.zeros_like(x)
        spec = np.fft.fft(np.concatenate((self.prev, x)))
        self.prev = x
        k = 2 * int(round(offset * self.n / self.rate / 2))      # even, so the phase carries on across blocks
        y = np.fft.ifft(spec[(self.pos + k) % self.n] * self.h) * (self.m / self.n)
        return y[self.m // 4:3 * self.m // 4]


def _deemphasis(tau: float):
    return lambda f: 1 / (1 + 2j * np.pi * f * tau)


def _highpass(cut: float):
    return lambda f: np.clip((np.abs(f) - cut * 0.6) / (cut * 0.4), 0, 1)


class Demod:
    """One signal out of a capture, as 48 kHz sound. mode: wfm (broadcast FM), nfm (two-way radio,
    weather radio), am (aircraft). Returns mono, or (samples, 2) when `stereo` is True and the mode is wfm."""
    WIDTH = {"wfm": 200e3, "nfm": 12.5e3, "am": 9e3}
    MIN_WIDTH, MAX_WIDTH = 2e3, 230e3

    def __init__(self, rate: float, block: int, mode: str, stereo: bool = False, width: float | None = None):
        """width: Hz to listen to, instead of the mode's usual one."""
        self.mode = mode
        self.custom = width is not None
        self.width = min(self.MAX_WIDTH, max(self.MIN_WIDTH, width)) if self.custom else self.WIDTH[mode]
        self.stereo, self.blend = stereo, 0.0        # blend: 0 = mono, 1 = full stereo
        self.mpx_rate = 240_000 if mode == "wfm" or self.width > 40e3 else AUDIO_RATE
        cut, trans = {"wfm": (95e3, 22e3), "nfm": (6.5e3, 2.5e3), "am": (4.5e3, 1.5e3)}[mode]
        if self.custom:
            cut = self.width / 2
            trans = min(max(300.0, 0.15 * self.width), self.mpx_rate / 2 - cut)
        voice = min(15e3, max(1200.0, 0.27 * self.width if mode == "nfm" else 0.4 * self.width)) if self.custom else 3400
        self.dev = 75e3 if mode == "wfm" else 0.4 * self.width          # how far the signal swings, for loudness
        self.chan = Channel(rate, self.mpx_rate, block, cut, trans)
        b = int(block * self.mpx_rate / rate)
        if mode == "wfm":
            self.audio = Channel(self.mpx_rate, AUDIO_RATE, b, 15e3, 2e3, _deemphasis(75e-6))
            self.diff = Channel(self.mpx_rate, AUDIO_RATE, b, 15e3, 2e3, _deemphasis(75e-6))
            self.pilot = Channel(self.mpx_rate, AUDIO_RATE, b, 200, 200)
        elif mode == "nfm":
            self.audio = Channel(self.mpx_rate, AUDIO_RATE, b, voice, 600, _highpass(300 if voice < 6000 else 60))
        else:
            self.audio = Channel(self.mpx_rate, AUDIO_RATE, b, voice, 800, _highpass(200 if voice < 6000 else 60))
        self.last = np.complex64(0)
        self.gain = 1.0
        self.mpx = None

    def __call__(self, iq: np.ndarray, offset: float) -> np.ndarray:
        y = self.chan(iq, offset)
        if self.mode == "am":
            env = np.abs(y)
            out = self.audio(env).real
            want = 0.25 / max(float(np.sqrt(np.mean(out ** 2))), 1e-5)
            self.gain += (min(want, 400.0) - self.gain) * (0.5 if want < self.gain else 0.08)
            return np.tanh(out * self.gain).astype(np.float32)
        joined = np.concatenate(([self.last], y))
        self.last = y[-1]
        fm = np.angle(joined[1:] * np.conj(joined[:-1])) * (self.mpx_rate / (2 * np.pi * self.dev))
        self.mpx = fm
        out = self.audio(fm).real
        if self.custom and self.mode == "nfm":         # unknown swing: even the loudness out, within reason
            want = min(8.0, 0.12 / max(float(np.sqrt(np.mean(out ** 2))), 1e-5))
            self.gain += (want - self.gain) * (0.5 if want < self.gain else 0.08)
            out = out * self.gain
        if self.mode == "wfm" and (self.stereo or self.blend):
            d = self._difference(fm)
            out = np.stack([out + d, out - d], 1)
        return np.clip(out * (0.8 if self.mode == "wfm" else 1.6), -1, 1).astype(np.float32)


    def _difference(self, fm: np.ndarray) -> np.ndarray:
        """(left - right) / 2. Stereo FM sends it on a hidden 38 kHz carrier, with a steady 19 kHz pilot tone at
        half that frequency to unlock it. Weak stations fade to mono, where they hiss far less."""
        p = self.pilot(fm, 19e3)
        s = self.diff(fm, 38e3)
        level = np.abs(p)
        steady = float(level.mean() / (level.std() + 1e-9))
        want = min(1.0, max(0.0, (steady - 4) / 6)) if self.stereo and 2 * level.mean() > 0.03 else 0.0
        turn = p * p / np.maximum(level * level, 1e-12)
        ramp = np.linspace(self.blend, want, len(s), dtype=np.float32)
        self.blend = want
        return 2 * (s * np.conj(turn)).imag * ramp


def channel_snr(db: np.ndarray, rate: float, offset: float, width: float) -> float:
    """dB between the signal's slice of a psd() and the quiet parts around it."""
    n = len(db)
    c = n / 2 + offset / rate * n
    half = max(1.0, width / rate * n / 2)
    lo, hi = int(max(0, c - half)), int(min(n, math.ceil(c + half)))
    if hi <= lo:
        return 0.0
    inner = db[n // 12:-n // 12]
    return float(10 * np.log10(np.mean(10 ** (db[lo:hi] / 10))) - np.percentile(inner, 20))


# ---------------------------------------------------------------- RDS
_RDS_G = 0x5B9
_RDS_OFFSET = {"A": 0x0FC, "B": 0x198, "C": 0x168, "c": 0x350, "D": 0x1B4}


def _rds_crc_table() -> np.ndarray:
    r = np.arange(65536, dtype=np.int64) << 10
    for bit in range(25, 9, -1):
        r = np.where(r >> bit & 1, r ^ (_RDS_G << (bit - 10)), r)
    return r


_crc_table = None
PTY_US = ["", "News", "Information", "Sports", "Talk", "Rock", "Classic rock", "Adult hits", "Soft rock", "Top 40",
          "Country", "Oldies", "Soft", "Nostalgia", "Jazz", "Classical", "R&B", "Soft R&B", "Foreign language",
          "Religious music", "Religious talk", "Personality", "Public", "College", "Spanish talk", "Spanish music",
          "Hip hop", "", "", "Weather", "Emergency test", "Emergency"]


def call_letters(pi: int) -> str:
    """US stations encode their call letters in the RDS program ID."""
    if 0x1000 <= pi <= 0x994F:
        n, first = (pi - 0x1000, "K") if pi < 0x54A8 else (pi - 0x54A8, "W")
        return first + chr(65 + n // 676) + chr(65 + n % 676 // 26) + chr(65 + n % 26)
    return ""


def rds_bits(y: np.ndarray) -> np.ndarray:
    """Bits from the RDS subcarrier at 19 kHz sampling (16 samples per bit), already centred on 0 Hz."""
    # follow the slowly turning carrier phase, 0.1 s at a time
    seg = 1900
    out, prev = [], 0.0
    for s in range(0, len(y) - seg + 1, seg):
        part = y[s:s + seg]
        ph = 0.5 * np.angle(np.sum(part ** 2))
        ph += np.pi * round((prev - ph) / np.pi)
        prev = ph
        out.append((part * np.exp(-1j * ph)).real)
    if not out:
        return np.zeros(0, np.int64)
    x = np.concatenate(out)
    mf = np.convolve(x, np.concatenate((np.ones(8), -np.ones(8))), "valid")
    usable = len(mf) // 16 * 16
    grid = mf[:usable].reshape(-1, 16)
    best = int(np.argmax(np.abs(grid).mean(axis=0)))
    sym = (grid[:, best] > 0).astype(np.int64)
    return sym[1:] ^ sym[:-1]                      # differential: 0/180 degree ambiguity cancels


def rds_groups(bits: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Complete, checksum-clean groups (four 16-bit words)."""
    global _crc_table
    if _crc_table is None:
        _crc_table = _rds_crc_table()
    n = len(bits) - 104
    if n < 1:
        return []
    word = np.convolve(bits, 1 << np.arange(16), "valid")
    chk = np.convolve(bits, 1 << np.arange(10), "valid")[16:]
    word = word[:len(chk)]
    syn = _crc_table[word] ^ chk                   # equals the block's offset word when intact
    i = np.arange(n)
    ok = ((syn[i] == _RDS_OFFSET["A"]) & (syn[i + 26] == _RDS_OFFSET["B"])
          & ((syn[i + 52] == _RDS_OFFSET["C"]) | (syn[i + 52] == _RDS_OFFSET["c"]))
          & (syn[i + 78] == _RDS_OFFSET["D"]))
    return [tuple(int(word[p + 26 * k]) for k in range(4)) for p in np.nonzero(ok)[0]]


class Rds:
    """Station name, call letters and song text from broadcast FM. Feed it Demod.mpx blocks."""

    def __init__(self, mpx_rate: float, block: int):
        self.chan = Channel(mpx_rate, 19_000, block, 2000, 400)
        self.buf = np.zeros(0, np.complex64)
        self.fresh = 0
        self.seen: dict[int, int] = {}
        self.ps, self.rt, self.rt_flag = [" "] * 8, [""] * 64, None
        self.ps_got = set()
        self.info: dict = {}

    def feed(self, mpx: np.ndarray) -> dict | None:
        """The station info so far, when something new was read."""
        y = self.chan(mpx, 57_000).astype(np.complex64)
        self.buf = np.concatenate((self.buf, y))[-19_000 * 3:]
        self.fresh += len(y)
        if self.fresh < 19_000 or len(self.buf) < 19_000:
            return None
        self.fresh = 0
        before = dict(self.info)
        for g in rds_groups(rds_bits(self.buf)):
            self.group(g)
        return dict(self.info) if self.info != before else None

    def group(self, g):
        a, b, c, d = g
        self.seen[a] = self.seen.get(a, 0) + 1
        if self.seen[a] < 2:
            return
        self.info["pi"] = a
        if call_letters(a):
            self.info["call"] = call_letters(a)
        if PTY_US[b >> 5 & 31]:
            self.info["genre"] = PTY_US[b >> 5 & 31]
        char = lambda v: chr(v) if 32 <= v < 127 else " "
        kind = b >> 12
        if kind == 0:
            s = b & 3
            self.ps[2 * s], self.ps[2 * s + 1] = char(d >> 8), char(d & 255)
            self.ps_got.add(s)
            if len(self.ps_got) == 4 and "".join(self.ps).strip():
                self.info["name"] = "".join(self.ps).strip()
        elif kind == 2 and not b >> 11 & 1:
            if self.rt_flag != (b >> 4 & 1):
                self.rt, self.rt_flag = [""] * 64, b >> 4 & 1
            s = b & 15
            for i, v in enumerate((c >> 8, c & 255, d >> 8, d & 255)):
                self.rt[4 * s + i] = "\r" if v == 13 else char(v)
            end = self.rt.index("\r") if "\r" in self.rt else 64
            if all(self.rt[:end]) and "".join(self.rt[:end]).strip():       # only once every piece is in
                self.info["text"] = "".join(self.rt[:end]).strip()


# ---------------------------------------------------------------- ADS-B (1090 MHz, 2.0 Msamples/s)
def _crc24_table():
    t = []
    for b in range(256):
        c = b << 16
        for _ in range(8):
            c = (c << 1) ^ 0xFFF409 if c & 0x800000 else c << 1
        t.append(c & 0xFFFFFF)
    return t


_CRC24 = _crc24_table()


def crc24(msg: bytes) -> int:
    c = 0
    for b in msg:
        c = ((c << 8) & 0xFFFFFF) ^ _CRC24[(c >> 16) ^ b]
    return c


def adsb_frames(iq: np.ndarray) -> list[bytes]:
    """Checksum-clean 112-bit ADS-B messages in a 2.0 Msample/s capture."""
    m = np.abs(iq)
    n = len(m) - 16 - 224
    if n < 1:
        return []
    s = lambda k: m[k:k + n]
    hi = (s(0) + s(2) + s(7) + s(9)) / 4
    lo = np.maximum.reduce([s(4), s(5), s(11), s(12), s(13), s(14)])
    cand = np.nonzero((np.minimum.reduce([s(0), s(2), s(7), s(9)]) > lo * 1.2) & (s(0) > s(1)) & (s(2) > s(1))
                      & (s(9) > s(8)) & (hi > 2.2 * np.median(m)))[0]
    out, skip = [], -1
    for p in cand[:4000]:
        if p < skip:
            continue
        b = m[p + 16:p + 240].reshape(112, 2)
        msg = np.packbits(b[:, 0] > b[:, 1]).tobytes()
        if msg[0] >> 3 in (17, 18) and crc24(msg) == 0:
            out.append(msg)
            skip = p + 240
    return out


_ID_CHARS = "?ABCDEFGHIJKLMNOPQRSTUVWXYZ????? ???????????????0123456789??????"


def _nl(lat: float) -> int:
    if abs(lat) >= 87:
        return 1 if abs(lat) > 87 else 2
    a = 1 - math.cos(math.pi / 30)
    return int(2 * math.pi / math.acos(1 - a / math.cos(math.radians(lat)) ** 2))


class AdsbDecoder:
    """Messages -> aircraft fields. A position needs an even and an odd message within 10 s."""

    def __init__(self):
        self.cpr: dict[str, dict] = {}

    def decode(self, msg: bytes, now: float) -> dict:
        icao = msg[1:4].hex().upper()
        me = int.from_bytes(msg[4:11], "big")
        tc = me >> 51
        out: dict = {"icao": icao}
        if 1 <= tc <= 4:
            name = "".join(_ID_CHARS[me >> (42 - 6 * i) & 63] for i in range(8)).replace("?", "").strip()
            if name:
                out["callsign"] = name
        elif 9 <= tc <= 18:
            alt = me >> 36 & 0xFFF
            if alt & 0x10:
                out["alt_ft"] = float(((alt & 0xFE0) >> 1 | alt & 0xF) * 25 - 1000)
            odd = me >> 34 & 1
            pair = self.cpr.setdefault(icao, {})
            pair[odd] = (now, (me >> 17 & 0x1FFFF) / 131072, (me & 0x1FFFF) / 131072)
            if len(pair) == 2 and abs(pair[0][0] - pair[1][0]) < 10:
                pos = self._position(pair, odd)
                if pos:
                    out["lat"], out["lon"] = pos
        elif tc == 19 and me >> 48 & 7 in (1, 2):
            ew, ns = (me >> 32 & 0x3FF) - 1, (me >> 21 & 0x3FF) - 1
            if ew >= 0 and ns >= 0:
                vx = -ew if me >> 42 & 1 else ew
                vy = -ns if me >> 31 & 1 else ns
                out["speed_kt"] = round(math.hypot(vx, vy), 1)
                out["track"] = round(math.degrees(math.atan2(vx, vy)) % 360, 1)
        return out

    @staticmethod
    def _position(pair, odd):
        (_, la0, lo0), (_, la1, lo1) = pair[0], pair[1]
        j = math.floor(59 * la0 - 60 * la1 + 0.5)
        lat0, lat1 = 6.0 * (j % 60 + la0), 360 / 59 * (j % 59 + la1)
        lat0, lat1 = (v - 360 if v >= 270 else v for v in (lat0, lat1))
        nl = _nl(lat0)
        if nl != _nl(lat1):
            return None
        lat, lo = (lat1, lo1) if odd else (lat0, lo0)
        ni = max(nl - odd, 1)
        mm = math.floor(lo0 * (nl - 1) - lo1 * nl + 0.5)
        lon = 360 / ni * (mm % ni + lo)
        return round(lat, 5), round(lon - 360 if lon >= 180 else lon, 5)
