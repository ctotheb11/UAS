"""The app's side of the RTL-SDR: starts the radio engine (rfsurvey/radio.py, a separate process that
owns the dongle), keeps what it reports, and passes on what you click.

The engine listens by itself whenever the dongle is plugged in and switched on. The UI only reads the
attributes here; everything is updated on background threads."""

from __future__ import annotations
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from rfsurvey import signals
from rfsurvey import scan as scanner
from rfsurvey.pysweep import find_library
from rfsurvey.radio import REC_DIR, unpack

from .ism import IsmDecoder

ENGINE = Path(signals.__file__).with_name("radio.py")
N = int(round((signals.HI - signals.LO) / signals.BIN))
DOING = {"sweep": "sweeping 24-1766 MHz", "ism433": "listening for 433 MHz sensors",
         "ism915": "listening for 915 MHz sensors", "names": "reading FM station names",
         "adsb": "listening for aircraft"}
KEEP_S = 150.0                   # a signal stays listed this long after it was last above the noise
AIRCRAFT_S = 90.0
STOP_S = 5                       # the scanner stays this long on each thing it finds
WATERFALL_ROWS = 160


class RadioService:
    def __init__(self, autostart: bool = True):
        self.on = autostart
        self.hold = False                      # the full survey has the dongle
        self.plugged = False
        self.problem = ""                      # why it isn't working, in words
        self.note, self.note_t = "", 0.0
        self.doing = ""
        self.sweeps = 0
        self.last_t = 0.0                      # monotonic time of the last data
        self.lock = threading.RLock()
        self.ism = IsmDecoder()
        self.rds: dict[float, dict] = {}
        self._ac: dict[str, dict] = {}
        self.adsb_messages = 0
        self.job: dict | None = None           # {"cmd": "listen"/"play", ...} while the viewer is open
        self.live: dict = {}
        self.scanning: dict = {}               # {"mhz", "mode", "stop": {...} or None} while the scanner runs
        self.wf = deque(maxlen=WATERFALL_ROWS)
        self.contents: list[dict] = []
        self.last_recording = ""
        self.volume = 0.7
        self.muted = False
        self.stereo = True
        self.proc = None
        self._offline = False
        self._lib = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.clear()
        if autostart is not None:
            threading.Thread(target=self._keep_running, name="radio", daemon=True).start()

    def clear(self):
        with self.lock:
            self.avg = np.full(N, np.nan)
            self.peak = np.full(N, np.nan)
            self.exact = np.full(N, np.nan)
            self.above = np.zeros(N)
            self.sigs: list[dict] = []
            self._rows = 0

    # -- state for the lights --------------------------------------------------
    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and not self._offline

    @property
    def receiving(self) -> bool:
        return self.running and time.monotonic() - self.last_t < 6

    def status(self) -> str:
        if self.hold:
            return "paused: the full survey is using it"
        if not self.plugged and not self.running:
            return "not plugged in"
        if not self.on:
            return "turned off"
        if self.problem:
            return self.problem
        if self.job and self.job["cmd"] == "scan":
            at = self.scanning.get("mhz")
            return f"scanning {self.job['name']}" + (f": {at:.3f} MHz" if at else "")
        if self.job:
            return ("playing a recording" if self.job["cmd"] == "play" else
                    f"live on {self.live.get('center' if self.live.get('away') else 'freq', self.job.get('freq', 0)) / 1e6:.3f} MHz")
        return DOING.get(self.doing, "starting...") if self.receiving else "starting..."

    # -- process ----------------------------------------------------------------
    def _count(self) -> int:
        if self._lib is None:
            path = find_library()
            if path is None:
                self.problem = "the RTL-SDR library isn't installed (rf_survey/tools/rtl_433)"
                return 0
            with os.add_dll_directory(str(path.parent)):
                self._lib = ctypes.CDLL(str(path))
        return self._lib.rtlsdr_get_device_count()

    def _keep_running(self):
        while not self._stop.is_set():
            alive = self.proc is not None and self.proc.poll() is None
            if not alive or self._offline:
                try:
                    self.plugged = self._count() > 0
                except OSError as e:
                    self.problem = f"Windows won't load the RTL-SDR library ({e})"
            else:
                self.plugged = True
            want = self.on and self.plugged and not self.hold
            if want and (not alive or self._offline):
                self._end()
                self._start(offline=False)
            elif not want and alive and not self._offline:
                self._end()
            self._wake.wait(2.0)
            self._wake.clear()

    def _start(self, offline: bool):
        self._offline = offline
        cmd = [sys.executable, "-u", str(ENGINE)] + (["--offline"] if offline else [])
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, encoding="utf-8", bufsize=1,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            self.problem = f"couldn't start the radio engine ({e})"
            return
        self.proc = proc
        threading.Thread(target=self._read, args=(proc,), name="radio-read", daemon=True).start()
        self.send(cmd="volume", value=0 if self.muted else self.volume)
        self.send(cmd="stereo", on=self.stereo)
        if self.job:
            self.send(**self.job)

    def _end(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.stdin.close()                    # the engine lets go of the dongle and exits
            p.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait(2)

    def send(self, **c):
        p = self.proc
        if p is not None and p.poll() is None:
            try:
                p.stdin.write(json.dumps(c) + "\n")
                p.stdin.flush()
            except (OSError, ValueError):
                pass

    def _read(self, proc):
        for line in proc.stdout:
            try:
                self.feed(json.loads(line))
            except (json.JSONDecodeError, KeyError, ValueError):
                continue

    # -- what the engine says -------------------------------------------------------
    def feed(self, e: dict, now: float | None = None) -> None:
        now = time.time() if now is None else now
        k = e["e"]
        if k == "row":
            self.last_t, self.problem = time.monotonic(), ""
            i = int(round((e["lo"] - signals.LO) / signals.BIN))
            d = np.asarray(e["db"], float)[:max(0, N - i)]
            j = i + len(d)
            with self.lock:
                old = self.avg[i:j]
                self.avg[i:j] = np.where(np.isnan(old), d, 0.6 * old + 0.4 * d)
                self.peak[i:j] = np.fmax(self.peak[i:j] - 1.0, d)
                self.exact[i:j] = (e["lo"] + np.asarray(e["x"][:len(d)])) / 1e6
                self._rows += 1
            if self._rows % 25 == 0:
                self.analyze(now)
        elif k == "live":
            self.last_t, self.problem = time.monotonic(), ""
            if e.get("ended"):
                self.live = dict(self.live, ended=True, pos=e["pos"])
                return
            db = unpack(e.pop("db"))
            c, half = e["center"] / 1e6, e["rate"] / 2e6
            z = e.get("zoom")
            full = (c - half, c + half, db)
            fine = (z["lo"], z["hi"], unpack(z["db"])) if z else None
            self.live = dict(e, spec=db, ended=False, full=full, fine=fine)     # in one go: it's drawn from another thread
            self.wf.append((full, fine))
            if e.get("stop") and self.scan_on:
                self.scanning = dict(mhz=e["stop"]["mhz"], mode=e["mode"], stop=e["stop"])
                if e["stop"]["first"] and e["mode"] in ("wfm", "nfm", "am"):
                    self._heard(e["stop"]["mhz"], e["snr"], now)
        elif k == "scan":
            self.last_t, self.problem = time.monotonic(), ""
            if self.scan_on:
                self.scanning = dict(mhz=e["mhz"], mode=e["mode"], stop=None)
        elif k == "doing":
            self.doing = e["what"]
            self.last_t, self.problem = time.monotonic(), ""
        elif k == "swept":
            self.sweeps += 1
            self.analyze(now)
        elif k == "rds":
            self.last_t = time.monotonic()
            self.rds[round(e["mhz"], 1)] = dict(e["info"], t=now)
        elif k == "ism":
            self.ism.feed_line(e["line"], now)
        elif k == "adsb":
            a = e["a"]
            with self.lock:
                self.adsb_messages += 1
                self._ac.setdefault(a["icao"], {}).update(a, last_seen=now)
        elif k == "contents":
            self.contents = e["found"]
            self.live["seconds"] = e["seconds"]
            if self.job:
                self.job["seconds"] = e["seconds"]
        elif k == "recorded":
            self.last_recording = e["path"]
            self.say(f"saved {e['seconds']:.0f} s to {os.path.basename(e['path'])}", now)
        elif k == "note":
            self.say(e["text"], now)
        elif k == "fatal":
            t = e["text"]
            self.problem = ("in use by another program, or it needs the WinUSB driver (Zadig)"
                            if "usb_open" in t else "" if "No supported" in t else t)

    def _heard(self, mhz: float, snr: float, now: float) -> None:
        """The scanner stopped here: list it."""
        with self.lock:
            s = next((s for s in self.sigs if abs(s["freq_mhz"] - mhz) < 0.006), None)
            if s is None:
                s = dict(signals.spot(mhz), key=f"sig:{mhz:.3f}", first=now,
                         width_mhz=0.2 if signals.audio_mode(mhz) == "wfm" else 0.0125)
                self.sigs = sorted(self.sigs + [s], key=lambda s: s["freq_mhz"])
            s.update(seen=now, above_floor_db=snr)

    def say(self, text, now=None):
        self.note, self.note_t = text, time.time() if now is None else now

    def analyze(self, now: float) -> None:
        """Turn the sweep so far into named signals (about once a second)."""
        with self.lock:
            avg, peak, exact = self.avg.copy(), self.peak.copy(), self.exact.copy()
        have = ~np.isnan(avg)
        if not have.any():
            return
        fill = np.nanmedian(avg)
        above = np.where(have, peak, fill) - signals.local_floor(np.where(have, avg, fill))
        found = signals.find_signals(avg, peak, exact)
        keep = [dict(s) for s in self.sigs if now - s["seen"] < KEEP_S]
        for f in found:
            near = [s for s in keep if s["kind"] == f["kind"] and
                    abs(s["freq_mhz"] - f["freq_mhz"]) <= (0.05 if f["kind"] == "fm" else max(0.06, f["width_mhz"] / 2))]
            if near:
                key = near[0]["key"]
                for extra in near[1:]:
                    keep.remove(extra)
                near[0].update(f, key=key, seen=now)
            else:
                keep.append(dict(f, seen=now, first=now))
        with self.lock:
            self.above, self.sigs = above, sorted(keep, key=lambda s: s["freq_mhz"])

    # -- lists ------------------------------------------------------------------------
    def aircraft(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        with self.lock:
            for k in [k for k, a in self._ac.items() if now - a["last_seen"] > AIRCRAFT_S]:
                del self._ac[k]
            return sorted((dict(a, age_s=round(now - a["last_seen"], 1)) for a in self._ac.values()),
                          key=lambda a: a["age_s"])

    def signals(self, now: float | None = None) -> list[dict]:
        """Everything on the RTL-SDR's bands: sweep signals with their names, sensors, aircraft."""
        now = time.time() if now is None else now
        out = []
        with self.lock:
            sigs = [dict(s) for s in self.sigs]
        for s in sigs:
            if s["kind"] == "fm":
                r = self.rds.get(round(s["freq_mhz"], 1), {})
                parts = [r.get("call", ""), r.get("name", "")]
                s["name"] = parts[1] if not parts[0] or parts[0] in parts[1] else " ".join(p for p in parts if p)
                s["genre"], s["text"] = r.get("genre", ""), r.get("text", "")
            elif s["kind"] == "tv" and s.get("channel"):
                s["name"] = f"RF channel {s['channel']}"
            elif s["kind"] == "weather":
                s["name"] = "National Weather Service"
            out.append(s)
        for d in self.ism.devices(now):
            f = d.get("freq_mhz") or 433.92
            out.append(dict(key=f"ism:{d['model']}:{d['id']}", freq_mhz=f, width_mhz=0.05, kind="sensor", decoded=d,
                            above_floor_db=d.get("snr"), what="Decoded sensor / remote", access="open", mode="ism",
                            name=f"{d['model']}  id {d['id']}", seen=d["last_seen"]))
        for a in self.aircraft(now):
            bits = [a.get("callsign") or a["icao"], f"{a['alt_ft']:,.0f} ft" if a.get("alt_ft") is not None else "",
                    f"{a['speed_kt']:.0f} kt" if a.get("speed_kt") else ""]
            out.append(dict(key=f"air:{a['icao']}", freq_mhz=1090.0, width_mhz=0.05, kind="adsb", decoded=a,
                            above_floor_db=None, what="Aircraft", access="open", mode="adsb",
                            name="  ".join(b for b in bits if b), seen=a["last_seen"]))
        return sorted(out, key=lambda s: s["freq_mhz"])

    # -- controls ------------------------------------------------------------------------
    def set_on(self, on: bool):
        self.on = on
        self.problem = ""
        if not on and not (self.job and self.job["cmd"] == "play"):
            self.job = None
        self._wake.set()

    def set_hold(self, hold: bool):
        self.hold = hold
        if hold:
            self.job = None
            self._end()
        self._wake.set()

    def _open(self, job):
        self.job = job
        self.live, self.contents, self.scanning = {}, [], {}
        self.wf.clear()
        self.send(**job)

    # -- scanner
    @property
    def scan_on(self) -> bool:
        return bool(self.job) and self.job["cmd"] == "scan"

    def scan(self, name: str, kinds=None) -> bool:
        """Run through a category, stopping on what can be heard or read. False if nothing in it can be."""
        kinds = sorted(kinds) if kinds else None
        if not scanner.plan(kinds):
            if self.scan_on:
                self.back()
            return False
        self._open(dict(cmd="scan", name=name, kinds=kinds, stay=STOP_S))
        return True

    def hold_scan(self, on: bool) -> None:
        """Stay on the frequency it stopped at, or carry on."""
        stop = self.scanning.get("stop")
        if stop:
            stop["held"] = on
            self.send(cmd="hold", on=on, mhz=stop["mhz"], mode=stop["mode"])

    def skip(self) -> None:
        self.send(cmd="skip")

    def listen(self, sig: dict) -> None:
        f = sig["freq_mhz"] * 1e6
        if sig["mode"] == "ism":
            f = 433.92e6 if f < 600e6 else 914.9e6
        elif sig["mode"] is None and sig.get("width_mhz", 0) > 2:     # wider than one capture: show its lower
            f -= (sig["width_mhz"] / 2 - (0.31 if sig["kind"] == "tv" else 0)) * 1e6    # edge (TV: the pilot)
        self._open(dict(cmd="listen", freq=f, mode=sig["mode"]))

    def play(self, path: str) -> None:
        job = dict(cmd="play", path=path)
        if self.proc is None or self.proc.poll() is not None:
            self.job = job                     # no dongle running: a recordings-only engine will do
            self.live, self.contents = {}, []
            self.wf.clear()
            self._start(offline=True)
        else:
            self._open(job)

    def back(self) -> None:
        """Leave the viewer: carry on listening to everything."""
        self.job = None
        self.live, self.scanning = {}, {}
        if self._offline:
            self._end()
            self._offline = False
        else:
            self.send(cmd="auto")

    def set_volume(self, v: float) -> None:
        self.volume, self.muted = max(0.0, min(1.0, v)), False
        self.send(cmd="volume", value=self.volume)

    def set_stereo(self, on: bool) -> None:
        self.stereo = on
        self.send(cmd="stereo", on=on)

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        self.send(cmd="volume", value=0 if self.muted else self.volume)

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        self._end()


PARTS = (".cu8", ".wav", ".json")            # one recording; the .json last, as that's what lists it


def clean_name(name: str) -> str:
    """What was typed, as something Windows accepts as a file name."""
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"/\\|?*').strip(" .")[:80].strip(" .")
    if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"{d}{i}" for d in ("COM", "LPT") for i in range(10))}:
        name = "_" + name
    return name


def rename_recording(rec: dict, name: str) -> str:
    """Renames the recording's files and its title. Returns "" or what went wrong."""
    name = clean_name(name)
    old = Path(rec["path"])
    if not name:
        return "type a name first"
    files = [(old.with_suffix(e), old.with_name(name + e)) for e in PARTS if old.with_suffix(e).exists()]
    if name != old.stem:
        if name.lower() != old.stem.lower() and any(old.with_name(name + e).exists() for e in PARTS):
            return "another recording already has that name"
        done = []
        try:
            for a, b in files:
                a.rename(b)
                done.append((a, b))
        except OSError as exc:
            for a, b in reversed(done):            # all of it or none of it
                b.rename(a)
            return f"couldn't rename it ({exc.strerror})"
    path = old.with_name(name + ".json")
    meta = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(dict(meta, label=name), indent=1), encoding="utf-8")
    return ""


def delete_recording(rec: dict) -> str:
    """Moves the recording's files to the Recycle Bin. Returns "" or what went wrong."""
    files = [p for e in PARTS if (p := Path(rec["path"]).with_suffix(e)).exists()]
    for p in files:
        if not _recycle(str(p)):
            return f"couldn't delete {p.name}: is it open in another program?"
    return ""


def _recycle(path: str) -> bool:
    from ctypes import wintypes as w

    class Op(ctypes.Structure):
        _fields_ = [("hwnd", w.HWND), ("func", w.UINT), ("src", w.LPCWSTR), ("dst", w.LPCWSTR), ("flags", ctypes.c_ushort),
                    ("aborted", w.BOOL), ("maps", ctypes.c_void_p), ("title", w.LPCWSTR)]
    src = ctypes.create_unicode_buffer(path + "\0")                  # a list of one, ended by two zeros
    # delete; to the Recycle Bin, without windows popping up
    op = Op(None, 3, ctypes.cast(src, w.LPCWSTR), None, 0x40 | 0x10 | 0x4 | 0x400, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.aborted and not os.path.exists(path)


def recordings() -> list[dict]:
    """Saved captures, newest first."""
    out = []
    if REC_DIR.is_dir():
        for j in REC_DIR.glob("*.json"):
            raw = j.with_suffix(".cu8")
            try:
                meta = json.loads(j.read_text(encoding="utf-8"))
                out.append(dict(meta, path=str(raw), size=raw.stat().st_size, wav=j.with_suffix(".wav").exists()))
            except (OSError, json.JSONDecodeError):
                continue
    return sorted(out, key=lambda r: r.get("started", ""), reverse=True)
