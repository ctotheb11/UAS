"""Manned aircraft from ADS-B, read from a local dump1090 (or readsb / any
program with "SBS-1 BaseStation" output on TCP port 30003).

The RTL-SDR you already use for the RF survey receives ADS-B at 1090 MHz with
dump1090 running (only one program can use the RTL-SDR at a time). This client
just reads its text output, so it needs no extra libraries, and keeps retrying
quietly while dump1090 isn't running.
"""

from __future__ import annotations
import socket
import threading
import time

STALE_S = 60.0


class AdsbClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 30003):
        self.host, self.port = host, port
        self.status = "not connected"
        self.lock = threading.Lock()
        self._ac: dict[str, dict] = {}
        self.messages = 0
        self._stop = threading.Event()
        threading.Thread(target=self._run, name="adsb", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                with socket.create_connection((self.host, self.port), timeout=2) as s:
                    s.settimeout(1.0)
                    self.status = f"dump1090 {self.host}:{self.port} connected"
                    buf = b""
                    while not self._stop.is_set():
                        try:
                            data = s.recv(4096)
                        except socket.timeout:
                            continue
                        if not data:
                            break
                        buf += data
                        *lines, buf = buf.split(b"\n")
                        for ln in lines:
                            self.feed_line(ln.decode("ascii", "replace"))
                self.status = "dump1090 disconnected, retrying"
            except OSError:
                self.status = f"no ADS-B (start dump1090 with --net; looking at {self.host}:{self.port})"
            self._stop.wait(5.0)

    def feed_line(self, line: str, now: float | None = None) -> bool:
        """Parse one SBS-1 line: MSG,<type>,,,<hex>,,date,time,date,time,callsign,alt,speed,track,lat,lon,vrate,..."""
        p = line.strip().split(",")
        if len(p) < 16 or p[0] != "MSG":
            return False
        icao = p[4].strip().upper()
        if not icao:
            return False
        now = time.time() if now is None else now

        def num(v):
            try:
                return float(v) if v.strip() else None
            except ValueError:
                return None
        with self.lock:
            self.messages += 1
            a = self._ac.setdefault(icao, {"icao": icao})
            a["last_seen"] = now
            if p[10].strip():
                a["callsign"] = p[10].strip()
            for key, idx in (("alt_ft", 11), ("speed_kt", 12), ("track", 13), ("lat", 14), ("lon", 15)):
                v = num(p[idx])
                if v is not None:
                    a[key] = v
        return True

    def aircraft(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        with self.lock:
            for k in [k for k, a in self._ac.items() if now - a["last_seen"] > STALE_S]:
                del self._ac[k]
            out = [dict(a, age_s=round(now - a["last_seen"], 1)) for a in self._ac.values()]
        return sorted(out, key=lambda a: a["age_s"])
