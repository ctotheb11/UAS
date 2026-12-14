"""Decode 433 / 915 MHz devices with rtl_433 on the RTL-SDR.

rtl_433 understands 200+ simple radio devices that broadcast in the open:
weather stations, temperature/humidity sensors, tire-pressure sensors, door and
motion sensors, doorbells, remotes, utility meters... It hops between the
configured frequencies and prints one JSON line per message, which this reads.

rtl_433 is a separate program (free, open source). Get the Windows build from
https://github.com/merbanan/rtl_433/releases and unzip it into rf_survey/tools/
(or put rtl_433.exe on PATH, or set RTL_433 to its path). The RTL-SDR can only
be used by one program at a time: starting this stops the wide sweep.
"""

from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "rf_survey" / "tools"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
DEFAULT_FREQS = ["433.92M", "915M"]
HOP_S = 30
STALE_S = 600.0
SKIP = {"time", "model", "id", "channel", "mic", "mod", "freq", "freq1", "freq2", "rssi", "snr", "noise",
        "protocol", "subtype"}


def find_rtl_433() -> str | None:
    env = os.environ.get("RTL_433")
    if env:
        return env
    if TOOLS.is_dir():
        # the self-contained build first: the standard one needs the Microsoft C++ runtime installed
        found = sorted(TOOLS.rglob("rtl_433*.exe"), key=lambda p: ("static" not in p.name, p.name))
        if found:
            return str(found[0])
    return shutil.which("rtl_433")


class IsmDecoder:
    def __init__(self, freqs=None):
        self.freqs = freqs or DEFAULT_FREQS
        self.status = "433/915 decoder: off"
        self.proc = None
        self.lock = threading.Lock()
        self._dev: dict[str, dict] = {}
        self.messages = 0
        self._last_err = ""

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        if self.running:
            return
        exe = find_rtl_433()
        if not exe:
            self.status = ("433/915 decoder: rtl_433 isn't installed. Unzip the Windows build from "
                           "github.com/merbanan/rtl_433/releases into rf_survey/tools/")
            return
        self._last_err = ""
        cmd = [exe, "-F", "json", "-F", "log", "-M", "level", "-M", "protocol"]
        for f in self.freqs:
            cmd += ["-f", f]
        if len(self.freqs) > 1:
            cmd += ["-H", str(HOP_S)]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                         bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            self.status = f"433/915 decoder: could not start rtl_433 ({e}). Windows may be blocking it."
            self.proc = None
            return
        self.status = f"433/915 decoder: listening on {', '.join(self.freqs)} (hops every {HOP_S} s)"
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._read_err, args=(self.proc,), daemon=True).start()

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(3)
            except Exception:
                pass
        self.proc = None
        self.status = "433/915 decoder: off"

    def _read(self, proc):
        for line in proc.stdout:
            if not self.feed_line(line):
                self._note(line)
        proc.wait()
        if self.proc is proc:
            time.sleep(0.3)   # let the error reader catch rtl_433's last words
            why = self._last_err or "is the RTL-SDR plugged in, and not in use by the RF tab's sweep?"
            self.status = f"433/915 decoder: rtl_433 stopped. {why}"

    def _read_err(self, proc):
        for line in proc.stderr:
            self._note(line)

    def _note(self, line):
        """rtl_433's log lines: keep the reason it stopped, show what it's tuned to."""
        line = ANSI.sub("", line).strip()
        low = line.lower()
        if "no supported devices" in low:
            self._last_err = "No RTL-SDR found: plug it in (it shows as 'Bulk-In' or 'RTL2838' in Device Manager)."
        elif "usb_open error" in low or "failed to open" in low or "access" in low and "denied" in low:
            self._last_err = ("The RTL-SDR can't be opened: it needs the WinUSB driver (install it once with "
                              "Zadig), or another program is using it.")
        elif "tuned to" in low and self.running:
            self.status = f"433/915 decoder: {line[:100]}"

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
            if "rssi" in msg:
                d["rssi"] = msg["rssi"]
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
