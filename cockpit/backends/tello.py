"""DJI/Ryze Tello (and Tello EDU) over its own Wi-Fi, using the official Tello SDK.

Join the PC to the Tello's Wi-Fi (TELLO-xxxxxx), then pick the Tello profile.
  * arming = take off, disarming = land (the Tello flies itself between commands)
  * sticks become `rc` velocity commands 20x a second; throttle is spring-centered:
    up = climb, released = hold height, down = descend
  * battery and height come back on the state port (8890)
  * video: the profile sends `streamon`; the 'tello' video feed shows it (UDP 11111)

Profile options: ip (192.168.10.1), port (8889), video (true).
"""

from __future__ import annotations
import socket
import threading
import time

from .base import ControlBackend


def _pct(us: int) -> int:
    return max(-100, min(100, int(round((us - 1500) / 5))))


class TelloBackend(ControlBackend):
    name = "tello"

    def connect(self) -> None:
        self.addr = (str(self.opts.get("ip", "192.168.10.1")), int(self.opts.get("port", 8889)))
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", 0))
        self.sock.settimeout(0.5)
        self.state = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.state.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.state.bind(("", 8890))
        self.state.settimeout(0.5)
        self._telem: dict = {}
        self._last_reply = ""
        self._last_state = 0.0
        self._was_armed = False
        self._last_rc = 0.0
        self._stop = threading.Event()
        threading.Thread(target=self._rx_replies, daemon=True).start()
        threading.Thread(target=self._rx_state, daemon=True).start()
        self._cmd("command")
        if self.opts.get("video", True):
            self._cmd("streamon")
        self._status = f"tello {self.addr[0]}: connecting (join its Wi-Fi)"

    def _cmd(self, text: str) -> None:
        try:
            self.sock.sendto(text.encode(), self.addr)
        except OSError as e:
            self._status = f"tello: {e}"

    def _rx_replies(self):
        while not self._stop.is_set():
            try:
                data, _ = self.sock.recvfrom(1024)
                self._last_reply = data.decode("ascii", "replace").strip()
            except (socket.timeout, OSError):
                continue

    def _rx_state(self):
        while not self._stop.is_set():
            try:
                data, _ = self.state.recvfrom(1024)
            except (socket.timeout, OSError):
                continue
            kv = dict(p.split(":", 1) for p in data.decode("ascii", "replace").strip().split(";") if ":" in p)
            self._last_state = time.time()
            t = {}
            try:
                t["battery_pct"] = int(kv.get("bat", -1))
                t["alt"] = int(kv.get("h", 0)) / 100
                t["heading"] = int(kv.get("yaw", 0)) % 360
                t["roll"] = int(kv.get("roll", 0))
                t["pitch"] = int(kv.get("pitch", 0))
                vx, vy = int(kv.get("vgx", 0)), int(kv.get("vgy", 0))
                t["speed"] = round((vx * vx + vy * vy) ** 0.5 / 10, 1)
                t["text"] = f"temp {kv.get('temph', '?')}C  flight {kv.get('time', '?')}s"
            except ValueError:
                pass
            self._telem = t

    def send(self, channels_us, armed: bool) -> bool:
        now = time.time()
        if armed != self._was_armed:
            self._was_armed = armed
            self._cmd("takeoff" if armed else "land")
        if now - self._last_rc >= 0.05:
            self._last_rc = now
            # rc <left/right> <forward/back> <up/down> <yaw>, each -100..100
            self._cmd(f"rc {_pct(channels_us[0])} {_pct(channels_us[1])} {_pct(channels_us[2])} {_pct(channels_us[3])}")
        live = now - self._last_state < 2
        self._status = (f"tello {self.addr[0]}: {'connected' if live else 'NO STATE (join TELLO Wi-Fi?)'}"
                        + (f"  last reply: {self._last_reply}" if self._last_reply else ""))
        return True

    def read_telemetry(self) -> dict:
        return dict(self._telem)

    def close(self) -> None:
        if self._was_armed:
            self._cmd("land")
        self._stop.set()
        for s in (getattr(self, "sock", None), getattr(self, "state", None)):
            try:
                s and s.close()
            except OSError:
                pass
        self._status = "closed"
