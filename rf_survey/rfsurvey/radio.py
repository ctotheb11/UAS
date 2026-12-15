"""The radio engine: one process that owns the RTL-SDR and does one thing at a time.

  auto     sweeps 24-1766 MHz over and over, and in between takes short turns: 433 and 915 MHz
           sensors (rtl_433), FM station names (RDS) and aircraft (ADS-B)
  listen   stays on one frequency: live spectrum, sound, RDS, sensors or aircraft; can record
  scan     steps through the bands it's given and stops a few seconds on whatever can be heard or read
  play     the same from a recording, so anything inside it can be tuned to afterwards

Receive only. Commands come in on stdin and events go out on stdout, one JSON object per line.
It quits when stdin closes, so the dongle is always released with the program that started it.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np                                              # noqa: E402

from rfsurvey import dsp, scan, signals                               # noqa: E402
from rfsurvey.pysweep import Dongle, DUMP, KEEP, READ, TOOLS, bin_levels   # noqa: E402

RATE = 2_400_000
BLOCK = RATE // 10                 # samples handled at once: 0.1 s
OFFSET = 250_000                   # tune beside the signal, away from the receiver's own centre spike
ISM_RATE = 1_000_000
ADSB_RATE = 2_000_000
CELLS = 1024
USABLE = 0.46                      # of the sample rate, each side of the centre; beyond that it rolls off
REC_DIR = Path.home() / "RF Recordings"     # outside OneDrive: a minute is ~290 MB
SPARE = 5e9                        # recording stops by itself when the disk gets this full
_out_lock = threading.Lock()


def emit(kind: str, **kw) -> None:
    with _out_lock:
        sys.stdout.write(json.dumps(dict(e=kind, **kw), separators=(",", ":")) + "\n")
        sys.stdout.flush()


def pack(db: np.ndarray) -> str:
    """dB -> one byte per cell (0.5 dB steps from -130)."""
    return base64.b64encode(np.clip((db + 130) * 2, 0, 255).astype(np.uint8).tobytes()).decode()


def unpack(text: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(text), np.uint8).astype(np.float32) / 2 - 130


def zoomed(iq, db, center: float, rate: float, view) -> dict | None:
    """Finer detail for the part of the capture being looked at, on the same dB scale as `db`."""
    if view is None:
        return None
    lo, hi = max(view[0], center - rate / 2), min(view[1], center + rate / 2)
    if hi - lo < 1e3 or hi - lo > rate * 0.45:
        return None
    n = CELLS
    while n * (hi - lo) / rate < 900 and n < 32768:
        n *= 2

    def cut(x):
        a = int((lo - center + rate / 2) / rate * len(x))
        b = min(len(x), int(np.ceil((hi - center + rate / 2) / rate * len(x))))
        return a, max(a + 1, b)
    fine = dsp.psd(iq, n)
    a, b = cut(fine)
    i, j = cut(db)
    part = fine[a:b] + 10 * np.log10(np.mean(10 ** (db[i:j] / 10)) / np.mean(10 ** (fine[a:b] / 10)))
    edge = lambda k: (center - rate / 2 + k * rate / n) / 1e6
    return dict(lo=edge(a), hi=edge(b), db=pack(part))


def find_rtl_433() -> str | None:
    env = os.environ.get("RTL_433")
    if env:
        return env
    if TOOLS.is_dir():       # the self-contained build first: the other needs the Microsoft C++ runtime
        found = sorted(TOOLS.rglob("rtl_433*.exe"), key=lambda p: ("static" not in p.name, p.name))
        if found:
            return str(found[0])
    return shutil.which("rtl_433")


class RadioDongle(Dongle):
    def __init__(self, gain_db: float):
        super().__init__(gain_db)
        lib = self.lib
        self.CB = ctypes.CFUNCTYPE(None, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_void_p)
        lib.rtlsdr_read_async.argtypes = [ctypes.c_void_p, self.CB, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
        lib.rtlsdr_cancel_async.argtypes = [ctypes.c_void_p]
        self.gain_db = gain_db

    def gain(self, db: float) -> None:
        n = self.lib.rtlsdr_get_tuner_gains(self.dev, None)
        if n > 0:
            g = (ctypes.c_int * n)()
            self.lib.rtlsdr_get_tuner_gains(self.dev, g)
            self.lib.rtlsdr_set_tuner_gain(self.dev, min(g, key=lambda v: abs(v - db * 10)))

    def rate(self, rate: int) -> None:
        self.lib.rtlsdr_set_sample_rate(self.dev, rate)
        self.lib.rtlsdr_reset_buffer(self.dev)


class Live:
    """Continuous capture around one frequency, in blocks."""
    live = True

    def __init__(self, dongle: RadioDongle, center: float, rate: int = RATE):
        self.d, self.center, self.rate, self.block = dongle, center, rate, rate // 10
        dongle.rate(rate)
        if dongle.lib.rtlsdr_set_center_freq(dongle.dev, int(center)) < 0:
            raise RuntimeError("the tuner can't reach this frequency")
        self.q: queue.Queue = queue.Queue(maxsize=40)
        self.part = b""
        self.lost = 0
        self.skip = 0

        def got(buf, count, _ctx):
            if self.skip:                            # still from before a retune
                self.skip -= 1
                return
            try:
                self.q.put_nowait(ctypes.string_at(buf, count))
            except queue.Full:
                self.lost += 1
        self._cb = dongle.CB(got)                    # must outlive the capture
        self.t = threading.Thread(target=lambda: dongle.lib.rtlsdr_read_async(dongle.dev, self._cb, None, 12, 131072),
                                  daemon=True)
        self.t.start()

    def retune(self, center: float) -> None:
        self.d.lib.rtlsdr_set_center_freq(self.d.dev, int(center))
        self.center = center
        self.skip = 2
        self.fresh()

    def fresh(self) -> None:
        """Forget what's waiting: carry on from now."""
        self.part = b""
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def read(self) -> np.ndarray:
        need = 2 * self.block
        parts, have = [self.part], len(self.part)
        while have < need:
            try:
                b = self.q.get(timeout=3)
            except queue.Empty:
                raise RuntimeError("the RTL-SDR stopped sending data: unplugged?") from None
            parts.append(b)
            have += len(b)
        data = b"".join(parts)
        self.part = data[need:]
        return np.frombuffer(data, np.uint8, count=need)

    def close(self) -> None:
        end = time.monotonic() + 3
        while self.t.is_alive() and time.monotonic() < end:
            self.d.lib.rtlsdr_cancel_async(self.d.dev)
            self.t.join(0.05)
        self.d.rate(RATE)


class Recording:
    """A saved capture, read like a live one."""
    live = False

    def __init__(self, path: str):
        self.path = Path(path)
        self.meta = json.loads(self.path.with_suffix(".json").read_text(encoding="utf-8"))
        self.center, self.rate = float(self.meta["center"]), int(self.meta["rate"])
        self.block = self.rate // 10
        self.data = np.memmap(self.path, np.uint8, "r")
        self.blocks = len(self.data) // (2 * self.block)
        self.pos, self.paused = 0, False

    def read(self) -> np.ndarray | None:
        if self.pos >= self.blocks:
            return None
        i = self.pos * 2 * self.block
        self.pos += 1
        return np.asarray(self.data[i:i + 2 * self.block])

    def contents(self) -> list[dict]:
        """Every signal in the recording: what rises above the noise at any moment of it."""
        n = 2400                                     # 1 kHz cells
        rows = [dsp.psd(dsp.to_iq(np.asarray(self.data[k * 2 * self.block:(k + 1) * 2 * self.block])), n, 20)
                for k in range(0, self.blocks, max(1, self.blocks // 300))]     # long ones: 300 looks at it
        if not rows:
            return []
        top = np.percentile(np.stack(rows), 95, axis=0)
        smooth = np.convolve(top, np.ones(5) / 5, "same")
        edge = n // 14
        floor = np.percentile(smooth[edge:-edge], 25)
        hot = np.nonzero(smooth[edge:-edge] > floor + 8)[0] + edge
        runs, out = [], []
        for i in hot:
            if runs and i - runs[-1][1] <= 12:
                runs[-1][1] = i
            else:
                runs.append([i, i])
        for i, j in runs:
            mhz = (self.center + ((i + j + 1) / 2 - n / 2) * self.rate / n) / 1e6
            if 88 <= mhz < 108:
                mhz = round((mhz - 0.1) * 5) / 5 + 0.1      # the station's channel, not its wobble
            elif j - i < 30:
                mhz = signals._raster(mhz)
            s = signals.service_at(mhz)
            if s.kind == "fm" and j - i < 40:
                continue                             # a fringe of a neighbour, not a station
            out.append(dict(freq_mhz=round(mhz, 4), width_khz=round((j - i + 1) * self.rate / n / 1e3),
                            snr=round(float(smooth[i:j + 1].max() - floor), 1), what=s.label, kind=s.kind,
                            mode=signals.audio_mode(mhz)))
        best: dict = {}
        for r in out:                                # one row per channel
            if r["freq_mhz"] not in best or r["snr"] > best[r["freq_mhz"]]["snr"]:
                best[r["freq_mhz"]] = r
        return sorted(best.values(), key=lambda r: -r["snr"])[:20]

    def close(self) -> None:
        self.data = None


class Speaker:
    """Plays 48 kHz stereo through Windows' default output; keeps looking for one if there is none."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue(maxsize=30)
        self.ready, self.volume, self.error = False, 0.7, ""
        self.gaps = 0                                # times the sound had to (re)start
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def push(self, x: np.ndarray) -> None:
        if not self.ready:
            return
        try:
            self.q.put_nowait((np.clip(x * self.volume, -1, 1) * 32000).astype(np.int16).tobytes())
        except queue.Full:
            pass

    def waiting(self) -> int:
        return self.q.qsize()

    def clear(self) -> None:
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    @staticmethod
    def output_exists() -> bool:
        """Opening sound with no output device freezes the whole process for seconds, so ask first."""
        if os.name != "nt" or os.environ.get("SDL_AUDIODRIVER"):
            return True
        return ctypes.windll.winmm.waveOutGetNumDevs() > 0

    def _run(self):
        while not self.output_exists():
            time.sleep(2)
        import pygame
        while not self._stop:
            if not self.ready:
                if not self.output_exists():
                    time.sleep(2)
                    continue
                try:
                    # no changes allowed, or a different device would play it at the wrong speed
                    pygame.mixer.init(dsp.AUDIO_RATE, -16, 2, 1024, allowedchanges=0)
                    ch = pygame.mixer.Channel(0)
                    self.ready, self.error = True, ""
                except pygame.error as exc:
                    self.error = str(exc)
                    time.sleep(3)
                    continue
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            snd = pygame.mixer.Sound(buffer=data)
            if not ch.get_busy():                    # starting, or ran dry: build a small cushion first
                self.gaps += 1
                end = time.monotonic() + 0.5
                while self.q.qsize() < 2 and time.monotonic() < end:
                    time.sleep(0.005)
                ch.play(snd)
            else:
                while ch.get_queue() is not None and not self._stop:
                    time.sleep(0.005)
                ch.queue(snd)


class Sensors:
    """rtl_433 reading our capture through a pipe, so the dongle (and the live chart) stay ours."""

    def __init__(self, mhz: float, rate: int):
        self.mhz, self.proc, exe = mhz, None, find_rtl_433()
        self.heard = 0                               # messages decoded
        if not exe:
            emit("note", text="rtl_433 isn't installed, so 433/915 MHz sensors can't be named")
            return
        try:
            self.proc = subprocess.Popen(
                [exe, "-r", "cu8:-", "-s", str(rate), "-f", f"{mhz}M", "-F", "json", "-M", "level", "-M", "protocol"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            emit("note", text=f"could not start rtl_433: {exc}")
            return
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            line = line.decode("utf-8", "replace").strip()
            if line.startswith("{"):
                self.heard += 1
                emit("ism", line=line)

    def feed(self, raw: np.ndarray) -> None:
        if self.proc is not None:
            try:
                self.proc.stdin.write(raw.tobytes())
            except OSError:
                self.proc = None

    def close(self) -> None:
        if self.proc is not None:
            try:
                self.proc.stdin.close()
                self.proc.wait(2)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()


class Recorder:
    """Writes the capture, the sound (WAV) and a small description next to each other, until it's stopped."""

    def __init__(self, src, freq_hz: float, mode, label: str, width=None):
        self.done = 0                                # blocks of 0.1 s
        REC_DIR.mkdir(parents=True, exist_ok=True)
        if self.full():
            raise RuntimeError("not enough free disk space to record")
        self.path = REC_DIR / f"{time.strftime('%Y-%m-%d_%H%M%S')}_{freq_hz / 1e6:.3f}MHz.cu8"
        self.meta = dict(center=src.center, rate=src.rate, freq_mhz=freq_hz / 1e6, mode=mode, label=label, width=width,
                         started=time.strftime("%Y-%m-%d %H:%M:%S"), seconds=0)
        self.f = open(self.path, "wb")
        self.wav = None
        if mode in ("wfm", "nfm", "am"):
            self.wav = wave.open(str(self.path.with_suffix(".wav")), "wb")
            self.wav.setnchannels(2)
            self.wav.setsampwidth(2)
            self.wav.setframerate(dsp.AUDIO_RATE)

    @staticmethod
    def full() -> bool:
        return shutil.disk_usage(REC_DIR).free < SPARE

    def add(self, raw, audio) -> bool:
        """False when the disk is nearly full."""
        self.f.write(raw.tobytes())
        if self.wav is not None and audio is not None:
            self.wav.writeframes((np.clip(audio, -1, 1) * 32000).astype(np.int16).tobytes())
        self.done += 1
        return self.done % 50 != 0 or not self.full()

    def close(self) -> None:
        self.f.close()
        if self.wav is not None:
            self.wav.close()
        done = self.done
        if done < 5:                                 # under half a second: not worth keeping
            for ext in (".cu8", ".wav"):
                self.path.with_suffix(ext).unlink(missing_ok=True)
            return
        self.meta["seconds"] = done / 10
        self.path.with_suffix(".json").write_text(json.dumps(self.meta, indent=1), encoding="utf-8")
        emit("recorded", path=str(self.path), seconds=done / 10)


class Engine:
    def __init__(self, gain_db: float = 20.0, need_dongle: bool = True):
        self.gain_db = gain_db
        self.cmds: queue.Queue = queue.Queue()
        self.want = {"cmd": "auto"}
        self.new = False                 # a different job was asked for
        self.quit = False
        self.d = RadioDongle(gain_db) if need_dongle else None
        self.speaker = Speaker()
        self.stereo = True
        self.adsb = dsp.AdsbDecoder()
        self.levels: dict[int, float] = {}          # FM channel (100 kHz units) -> dB, from the last sweep
        self.named: dict[int, float] = {}           # FM channel -> when its name was last looked for
        self.turn = 0

    # -- commands ----------------------------------------------------------
    def reader(self):
        for line in sys.stdin:
            try:
                self.cmds.put(json.loads(line))
            except json.JSONDecodeError:
                pass
        self.cmds.put({"cmd": "quit"})

    def changed(self, job=None) -> bool:
        """Handle waiting commands; True when the current job must end."""
        while not self.new and not self.quit:
            try:
                c = self.cmds.get_nowait()
            except queue.Empty:
                break
            if c["cmd"] == "quit":
                self.quit = True
            elif c["cmd"] == "volume":
                self.speaker.volume = float(c["value"])
            elif c["cmd"] == "stereo":
                self.stereo = bool(c["on"])
            elif c["cmd"] in ("auto", "listen", "play", "scan"):
                self.want, self.new = c, True
            elif job is not None:
                job(c)
        return self.new or self.quit

    def run(self) -> None:
        threading.Thread(target=self.reader, daemon=True).start()
        while not self.quit:
            self.new = False
            try:
                if self.want["cmd"] == "auto":
                    self.auto()
                elif self.want["cmd"] == "scan":
                    self.scan(self.want)
                else:
                    self.listen(self.want)
            except ValueError as exc:                # this job can't be done; the radio is fine
                emit("note", text=str(exc))
                self.want, self.new = {"cmd": "auto"}, False
        if self.d is not None:
            self.d.close()

    # -- auto --------------------------------------------------------------
    def auto(self) -> None:
        self.d.gain(self.gain_db)
        self.d.rate(RATE)
        first = True
        while not self.changed():
            lo, n, pieces = signals.LO, 0, 1 if first else 4
            steps = int((signals.HI - signals.LO) // KEEP)
            emit("doing", what="sweep")
            for k in range(steps):
                if self.changed():
                    return
                self.step(lo + k * KEEP)
                n += 1
                if pieces > 1 and n % (steps // pieces) == 0:
                    self.extra()
                    if self.changed():
                        return
                    emit("doing", what="sweep")
            emit("swept")
            if first:
                self.extra()
            first = False

    def step(self, low: float) -> None:
        d = self.d
        if d.lib.rtlsdr_set_center_freq(d.dev, int(low + KEEP / 2)) < 0:
            return
        time.sleep(0.005)
        d.read(DUMP)
        raw = d.read(READ)
        db = bin_levels(raw, signals.BIN)
        # the exact frequency of the strongest carrier inside each bin
        iq = dsp.to_iq(raw)
        spec = np.abs(np.fft.fftshift(np.fft.fft((iq - iq.mean()) * np.hanning(len(iq)))))
        cell = RATE / len(iq)
        per = signals.BIN / cell
        exact = []
        for k in range(len(db)):
            a = len(iq) / 2 - KEEP / 2 / cell + k * per
            part = spec[int(a):int(a + per)]
            exact.append(round((int(a) + int(part.argmax()) - len(iq) / 2) * cell + KEEP / 2))
        emit("row", lo=low, db=[round(float(v), 1) for v in db], x=exact)
        for k in range(0, len(db) - 1, 2):
            f = low + k * signals.BIN
            if 88e6 <= f < 108e6:
                self.levels[round((f + signals.BIN) / 1e5)] = float(db[k:k + 2].mean())

    def extra(self) -> None:
        job = ("names", "ism433", "names", "ism915", "names", "adsb")[self.turn % 6]
        self.turn += 1
        if job == "names":
            self.names()
            return
        mhz, rate, secs = {"ism433": (433.92, ISM_RATE, 12), "ism915": (914.9, ISM_RATE, 10),
                           "adsb": (1090.0, ADSB_RATE, 8)}[job]
        emit("doing", what=job)
        if job == "adsb":
            self.d.gain(49)
        src = Live(self.d, mhz * 1e6, rate)
        sensors = Sensors(mhz, rate) if job != "adsb" else None
        try:
            for _ in range(secs * 10):
                if self.changed():
                    break
                raw = src.read()
                if sensors:
                    sensors.feed(raw)
                else:
                    self.aircraft(raw)
        finally:
            src.close()
            if sensors:
                sensors.close()
            self.d.gain(self.gain_db)

    def names(self) -> None:
        """Read the RDS names of the FM stations in one 2 MHz piece of the band."""
        if not self.levels:
            return
        floor = float(np.percentile(list(self.levels.values()), 15))
        lv = self.levels
        st = [c for c, v in lv.items() if v > floor + 10 and v >= max(lv.get(c - 2, -99), lv.get(c + 2, -99))]
        if not st:
            return
        first = min(st, key=lambda c: (self.named.get(c, 0), -lv[c]))      # longest unchecked, then strongest
        group = [c for c in st if 0 <= c - first <= 18][:5] if self.named.get(first, 0) == 0 else [first]
        mid = (min(group) + max(group)) / 2 * 1e5
        center = mid + (OFFSET if len(group) == 1 else 50_000)
        emit("doing", what="names")
        src = Live(self.d, center)
        got = []
        try:
            for _ in range(50):
                if self.changed():
                    return
                got.append(src.read())
        finally:
            src.close()
        jobs = [(c, dsp.Demod(RATE, BLOCK, "wfm"), dsp.Rds(240_000, BLOCK // 10)) for c in group]
        for raw in got:
            iq = dsp.to_iq(raw)
            for c, dem, rds in jobs:
                dem(iq, c * 1e5 - center)
                info = rds.feed(dem.mpx)
                if info:
                    emit("rds", mhz=c / 10, info=info)
            if self.changed():
                return
        for c in group:
            self.named[c] = time.monotonic()

    def aircraft(self, raw) -> int:
        n = 0
        for msg in dsp.adsb_frames(dsp.to_iq(raw)):
            emit("adsb", a=self.adsb.decode(msg, time.monotonic()))
            n += 1
        return n

    # -- scanner ------------------------------------------------------------
    def scan(self, c: dict) -> None:
        """Run through the bands over and over. c: kinds (None = all), stay (seconds at each stop).
        Commands while scanning: skip; hold {on, mhz, mode} stays on a stop until it's let go."""
        plan = scan.plan(c.get("kinds"))
        if not plan:
            raise ValueError("there's nothing in that category this radio can play or read")
        self.d.gain(self.gain_db)
        ctl = dict(skip=False, held=False, at=None, go=None)
        dull: dict[float, tuple[int, float]] = {}        # MHz -> (times it wasn't worth hearing, look again at)

        def job(cmd):
            if cmd["cmd"] == "skip":
                ctl.update(skip=True, held=False)
            elif cmd["cmd"] == "hold":
                ctl["held"] = bool(cmd["on"])
                if not ctl["held"]:
                    ctl["skip"] = True
                elif cmd.get("mhz") and cmd["mhz"] != ctl["at"]:         # asked for just as it moved on: go back
                    ctl["go"] = float(cmd["mhz"])

        def go_back():
            while ctl["go"] and not (self.new or self.quit):
                f, ctl["go"] = ctl["go"], None
                if signals.audio_mode(f):
                    self._stop_at(src, f, signals.audio_mode(f), stay, ctl, job)
                else:
                    ctl["held"] = False              # a sensor or aircraft turn can't be gone back to
        src, stay = None, float(c.get("stay", 5))
        self.speaker.clear()
        try:
            while True:
                for lo, hi, mode in plan:
                    if mode in scan.DATA:
                        if src is not None:
                            src.close()
                            src = None
                        if self._read_data(lo, mode, dict(scan.DATA[mode])[lo], stay, ctl, job):
                            return
                        continue
                    for a, b in scan.windows(lo, hi):
                        center = (a + b) / 2 * 1e6
                        if src is None:
                            src = Live(self.d, center)
                        else:
                            src.retune(center)
                        emit("scan", mhz=round(center / 1e6, 3), mode=mode)
                        iq = dsp.to_iq(src.read())
                        now = time.monotonic()
                        there = [f for f in scan.active(iq, center, RATE, a, b, mode) if now >= dull.get(f, (0, 0))[1]]
                        more = [iq] + [dsp.to_iq(src.read()) for _ in range(6)] if there else []
                        for f in there:
                            if self.changed(job):
                                return
                            dem = dsp.Demod(RATE, BLOCK, mode)
                            x = np.concatenate([dem(q, f * 1e6 - center) for q in more])[dsp.AUDIO_RATE // 10:]
                            if scan.worth_hearing(scan.measure(x), mode):
                                dull.pop(f, None)
                                self._stop_at(src, f, mode, stay, ctl, job)
                            else:
                                n = dull.get(f, (0, 0))[0] + 1
                                dull[f] = (n, now + 60 * min(n, 5))
                            go_back()
                        if self.changed(job):
                            return
                        go_back()
                        ctl["skip"] = False
        finally:
            if src is not None:
                src.close()
            self.speaker.clear()

    def _stop_at(self, src, mhz: float, mode: str, stay: float, ctl: dict, job) -> None:
        """Play one frequency for a while, or for as long as it's held."""
        if abs(mhz * 1e6 - src.center) > RATE * USABLE:
            src.retune(mhz * 1e6 + OFFSET)
        else:
            src.fresh()
        off = mhz * 1e6 - src.center
        dem = dsp.Demod(RATE, BLOCK, mode)
        rds = dsp.Rds(240_000, BLOCK // 10) if mode == "wfm" else None
        ctl.update(at=mhz, skip=False)
        self.speaker.clear()
        end, hold, first = time.monotonic() + stay, 8, True
        while not self.changed(job) and not ctl["skip"] and not ctl["go"]:
            if not ctl["held"] and time.monotonic() >= end:
                break
            iq = dsp.to_iq(src.read())
            db = dsp.psd(iq - iq.mean(), CELLS)
            snr = dsp.channel_snr(db, RATE, off, dem.width)
            dem.stereo = self.stereo
            audio = dem(iq, off)
            if audio.ndim == 1:
                audio = np.stack([audio, audio], 1)
            if mode != "wfm":                            # quiet between calls instead of hiss
                hold = 8 if snr >= 9 else max(0, hold - 1)
                if not hold:
                    audio = np.zeros_like(audio)
            self.speaker.push(audio)
            info = rds.feed(dem.mpx) if rds else None
            if info:
                emit("rds", mhz=round(mhz, 1), info=info)
            self._scan_live(src, mhz, mode, db, end, ctl, first, snr=round(snr, 1), open=mode == "wfm" or hold > 0,
                            loud=round(float(np.sqrt(np.mean(audio ** 2))), 3), width=dem.width, stereo=dem.blend > 0.3)
            first = False
        ctl["at"] = None
        self.speaker.clear()

    def _scan_live(self, src, mhz, mode, db, end, ctl, first, **kw) -> None:
        emit("live", **(dict(center=src.center, rate=src.rate, freq=mhz * 1e6, mode=mode, db=pack(db), away=False, zoom=None,
                             custom=False, rec=None, pos=None, lost=src.lost, snr=None, open=True, loud=0, width=0,
                             stereo=False, sound="ok" if self.speaker.ready else "none",
                             stop=dict(mhz=mhz, mode=mode, first=first, held=ctl["held"],
                                       left=round(max(0.0, end - time.monotonic()), 1))) | kw))

    def _read_data(self, mhz: float, mode: str, wait: float, stay: float, ctl: dict, job) -> bool:
        """Wait a little for a sensor or an aircraft, and stay if one is heard. True when the scan must end."""
        rate = ISM_RATE if mode == "ism" else ADSB_RATE
        emit("scan", mhz=mhz, mode=mode)
        if mode == "adsb":
            self.d.gain(49)
        src = Live(self.d, mhz * 1e6, rate)
        sensors = Sensors(mhz, rate) if mode == "ism" else None
        heard, first, end = 0, True, time.monotonic() + wait
        ctl.update(at=mhz, skip=False)
        try:
            while not self.changed(job) and not ctl["skip"] and not ctl["go"]:
                if not ctl["held"] and time.monotonic() >= end:
                    break
                raw = src.read()
                n = heard
                if sensors:
                    sensors.feed(raw)
                    n = sensors.heard
                else:
                    n += self.aircraft(raw)
                if n and not heard:
                    end = time.monotonic() + stay
                heard = n
                if heard or ctl["held"]:
                    iq = dsp.to_iq(raw)
                    self._scan_live(src, mhz, mode, dsp.psd(iq - iq.mean(), CELLS), end, ctl, first)
                    first = False
        finally:
            src.close()
            if sensors:
                sensors.close()
            if mode == "adsb":
                self.d.gain(self.gain_db)
            ctl.update(at=None, skip=False)
        return self.new or self.quit

    # -- one frequency, live or from a recording ----------------------------
    def listen(self, c: dict) -> None:
        play = c["cmd"] == "play"
        if play:
            try:
                src = Recording(c["path"])
            except (OSError, KeyError, ValueError) as exc:
                raise ValueError(f"can't open that recording: {exc}") from exc
            freq = float(c.get("freq") or src.meta["freq_mhz"] * 1e6)
            mode = c.get("mode") or src.meta.get("mode")
            emit("contents", path=str(src.path), found=src.contents(), seconds=src.blocks / 10)
        else:
            freq, mode = float(c["freq"]), c.get("mode")
            rate = {"ism": ISM_RATE, "adsb": ADSB_RATE}.get(mode, RATE)
            self.d.gain(49 if mode == "adsb" else self.gain_db)
            src = Live(self.d, freq + (OFFSET if mode in ("wfm", "nfm", "am") else 0), rate)
        st = dict(freq=freq, mode=mode, dem=None, rds=None, rec=None, mute=False, paused=False, open=False, hold=0,
                  view=None)
        sensors = Sensors(freq / 1e6, src.rate) if mode == "ism" else None
        self.speaker.clear()

        def tune(f, m=None, width=None):
            """width (Hz): the band the user dragged out, or None for the mode's usual one."""
            usual = signals.audio_mode(f / 1e6)
            st["freq"] = f
            m = m if m in ("wfm", "nfm", "am") else None
            if not signals.may_listen(f / 1e6, (width or 0) / 1e6):
                m, usual = None, None
                if width:
                    emit("note", text="Part of that band is private (cell phones or pagers), so it has no sound.")
            st["mode"] = (m or usual) if src.rate == RATE else mode
            st["dem"] = dsp.Demod(src.rate, src.block, st["mode"], width=width) if st["mode"] in ("wfm", "nfm", "am") \
                else None
            st["rds"] = dsp.Rds(240_000, src.block // 10) if st["mode"] == "wfm" else None
            self.speaker.clear()
        tune(freq, mode, src.meta.get("width") if play else None)

        def job(cmd):
            k = cmd["cmd"]
            if k == "tune":
                f = float(cmd["freq"])
                if src.rate != RATE:
                    return
                if abs(f - src.center) > RATE * USABLE:
                    if play:
                        return
                    if st["rec"]:
                        emit("note", text="Stop the recording first to tune further away.")
                        return
                    src.retune(f + OFFSET)
                tune(f, cmd.get("mode"), cmd.get("width"))
            elif k == "view":                       # what the chart shows: follow it along the band
                lo, hi = cmd.get("lo"), cmd.get("hi")
                st["view"] = (lo, hi) if lo else None
                if play or st["rec"] or src.rate != RATE:
                    return
                reach = RATE * USABLE
                if lo is None:
                    if abs(st["freq"] - src.center) > reach:
                        src.retune(st["freq"] + OFFSET)
                elif lo < src.center - reach - 2e3 or hi > src.center + reach + 2e3:
                    src.retune((lo + hi) / 2)
            elif k == "mute":
                st["mute"] = bool(cmd["on"])
                self.speaker.clear()
            elif k == "pause":
                st["paused"] = bool(cmd["on"])
            elif k == "seek" and play:
                src.pos = int(max(0, min(src.blocks - 1, float(cmd["seconds"]) * 10)))
                st["paused"] = False
            elif k == "record" and not play and st["rec"] is None:
                away = abs(st["freq"] - src.center) > src.rate * USABLE
                f, dem = (src.center, None) if away else (st["freq"], st["dem"])
                if not signals.may_record(f / 1e6):
                    emit("note", text="Recording is off for this band: it's private by law and encrypted.")
                    return
                try:
                    st["rec"] = Recorder(src, f, None if away else st["mode"], cmd.get("label", ""),
                                         dem.width if dem is not None and dem.custom else None)
                except (OSError, RuntimeError) as exc:
                    emit("note", text=f"can't record: {exc}")
            elif k == "stop_record" and st["rec"]:
                st["rec"].close()
                st["rec"] = None
        clock = time.monotonic()
        try:
            while not self.changed(job):
                if st["paused"]:
                    time.sleep(0.05)
                    clock = time.monotonic()
                    continue
                if play:                            # real time: follow the sound card, else the clock
                    while (self.speaker.waiting() > 2 if self.speaker.ready and st["dem"] else
                           time.monotonic() < clock) and not self.changed(job):
                        time.sleep(0.01)
                    clock = max(clock + 0.1, time.monotonic() - 0.3)
                raw = src.read()
                if raw is None:
                    st["paused"] = True
                    emit("live", pos=src.blocks / 10, ended=True)
                    continue
                iq = dsp.to_iq(raw)
                off = st["freq"] - src.center
                flat = iq - iq.mean()               # without the receiver's own centre spike
                db = dsp.psd(flat, CELLS)
                away = abs(off) > src.rate * USABLE     # moved off the signal: its sound waits until it's back
                dem = None if away else st["dem"]
                width = dem.width if dem is not None else 50e3
                snr = dsp.channel_snr(db, src.rate, off, width)
                audio = None
                if dem is not None:
                    dem.stereo = self.stereo
                    audio = dem(iq, off)
                    if audio.ndim == 1:
                        audio = np.stack([audio, audio], 1)
                    if st["mode"] != "wfm" and not st["dem"].custom:         # two-way channels are silent between calls: mute the hiss
                        st["hold"] = 8 if snr >= 9 else max(0, st["hold"] - 1)
                        if not st["hold"]:
                            audio = np.zeros_like(audio)
                    st["open"] = st["mode"] == "wfm" or st["dem"].custom or st["hold"] > 0
                    if not st["mute"]:
                        self.speaker.push(audio)
                    if st["rds"] is not None:
                        info = st["rds"].feed(st["dem"].mpx)
                        if info:
                            emit("rds", mhz=round(st["freq"] / 1e6, 1), info=info)
                if sensors:
                    sensors.feed(raw)
                if mode == "adsb":
                    self.aircraft(raw)
                if st["rec"] is not None and not st["rec"].add(raw, audio):
                    st["rec"].close()
                    st["rec"] = None
                    emit("note", text="Recording stopped and saved: the disk is nearly full.")
                emit("live", center=src.center, rate=src.rate, freq=st["freq"], mode=None if away else st["mode"], snr=round(snr, 1),
                     away=away, zoom=zoomed(flat, db, src.center, src.rate, st["view"]),
                     open=st["open"], db=pack(db), loud=round(float(np.sqrt(np.mean(audio ** 2))), 3) if audio is not None else 0,
                     width=width, custom=dem is not None and dem.custom,
                     stereo=dem is not None and dem.blend > 0.3,
                     sound="ok" if self.speaker.ready else "none", lost=getattr(src, "lost", 0),
                     rec=st["rec"].done / 10 if st["rec"] else None, pos=src.pos / 10 if play else None)
        finally:
            if st["rec"] is not None:
                st["rec"].close()
            if sensors:
                sensors.close()
            src.close()
            self.speaker.clear()


def main() -> int:
    offline = "--offline" in sys.argv           # recordings only: works without the dongle
    try:
        eng = Engine(need_dongle=not offline)
        if offline:
            eng.auto = lambda: [time.sleep(0.05) for _ in iter(eng.changed, True)]
        emit("ready")
        eng.run()
        return 0
    except (RuntimeError, OSError) as exc:
        emit("fatal", text=str(exc))
        return 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
