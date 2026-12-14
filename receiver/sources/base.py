"""Video source interface.

A source turns one drone's video link into decoded RGB frames. Each source runs
its own background thread and only ever keeps the *newest* frame: for live FPV
a late frame is worthless, so we drop rather than queue (queueing = latency).

The viewer is written against this interface only, so the same window, HUD,
recording and snapshot keys work for any platform: analog 5.8 GHz via a USB
receiver, a Wi-Fi toy drone, an RTSP camera, OpenIPC/wfb-ng digital, etc.

Like the cockpit's control backends, a source must never take the viewer down:
a dead link shows NO SIGNAL and the thread keeps retrying with back-off.
"""

from __future__ import annotations
import threading
import time


class Frame:
    """One decoded picture: packed RGB24 bytes, width, height, arrival time."""
    __slots__ = ("rgb", "w", "h", "t", "seq")

    def __init__(self, rgb: bytes, w: int, h: int, seq: int):
        self.rgb = rgb
        self.w = w
        self.h = h
        self.t = time.monotonic()
        self.seq = seq


class VideoSource:
    name = "base"
    can_record = False

    def __init__(self, **opts):
        self.opts = opts
        self._lock = threading.Lock()
        self._frame: Frame | None = None
        self._seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status = "idle"         # human-readable link state for the HUD
        self.info = ""               # codec / resolution line for the HUD
        self.error = ""              # last error, shown while reconnecting
        self.reconnects = 0
        # rolling stats
        self._fps_n = 0
        self._fps_t0 = time.monotonic()
        self.fps = 0.0
        self._bytes = 0
        self.kbps = 0.0
        # recording (only sources with can_record=True honour these)
        self.record_path: str | None = None
        self.recording = False

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_forever,
                                        name=f"src-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.stop_recording()
        if self._thread:
            self._thread.join(timeout=3.0)
        self._thread = None
        self.status = "stopped"

    def _run_forever(self) -> None:
        backoff = 0.5
        while not self._stop.is_set():
            try:
                self.status = "connecting"
                self.run()              # returns/raises when the link drops
                backoff = 0.5
            except Exception as e:      # never let a link error escape
                self.error = f"{type(e).__name__}: {e}"[:160]
            if self._stop.is_set():
                break
            self.reconnects += 1
            self.status = "no signal"
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 4.0)

    def run(self) -> None:
        """Open the link and publish frames until it drops or stop is set."""
        raise NotImplementedError

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    # -- frame handoff ---------------------------------------------------
    def publish(self, rgb: bytes, w: int, h: int, nbytes: int = 0) -> None:
        self._seq += 1
        f = Frame(rgb, w, h, self._seq)
        with self._lock:
            self._frame = f
        self.status = "live"
        self.error = ""
        self._fps_n += 1
        self._bytes += nbytes
        now = time.monotonic()
        dt = now - self._fps_t0
        if dt >= 1.0:
            self.fps = self._fps_n / dt
            self.kbps = self._bytes * 8 / 1000 / dt
            self._fps_n = 0
            self._bytes = 0
            self._fps_t0 = now

    def latest(self) -> Frame | None:
        with self._lock:
            return self._frame

    # -- recording (optional) --------------------------------------------
    def start_recording(self, path: str) -> bool:
        """Ask the source to save the incoming stream to `path`. Returns False
        if this source cannot record."""
        if not self.can_record:
            return False
        self.record_path = path
        self.recording = True
        return True

    def stop_recording(self) -> None:
        self.recording = False
