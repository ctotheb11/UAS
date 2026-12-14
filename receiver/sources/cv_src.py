"""OpenCV-backed sources: the same link types as ffmpeg_src, for Windows.

On Windows with Smart App Control on, PyAV's bundled FFmpeg DLLs are blocked;
OpenCV's (widely used, so trusted) FFmpeg build loads fine. This source takes
the same feed options as FFmpegSource, so feeds.yaml doesn't change.

  kind: uvc    a USB video device: `device: 0` (camera number) on Windows, or
               /dev/videoN on Linux. Analog 5.8 GHz USB receivers and HDMI->USB
               capture dongles are cameras to Windows.
  kind: rtsp / udp / rtp / http / url / file   as in ffmpeg_src.

FFmpeg options (low delay, RTP protocols) are global: see receiver/video_env.py.
Differences from FFmpegSource: recording re-encodes to Motion-JPEG (.avi)
instead of copying the stream, and raw UDP streams rely on FFmpeg's format
detection (RTP via the generated SDP is the more reliable choice).
"""

from __future__ import annotations
import os
import sys
import tempfile

import cv2

try:   # no-camera warnings would flood the console every reconnect
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
except AttributeError:
    pass

from .base import VideoSource



def _sdp(port: int, codec: str, payload: int) -> str:
    enc = {"h264": "H264", "hevc": "H265", "h265": "H265", "mjpeg": "JPEG"}.get(codec.lower())
    if not enc:
        raise ValueError(f"rtp codec '{codec}' not supported (h264/h265/mjpeg)")
    head = "v=0\no=- 0 0 IN IP4 127.0.0.1\ns=UAS\nc=IN IP4 0.0.0.0\nt=0 0\n"
    if enc == "JPEG":
        return head + f"m=video {port} RTP/AVP 26\n"
    return head + f"m=video {port} RTP/AVP {payload}\na=rtpmap:{payload} {enc}/90000\n"


def list_cameras(max_index: int = 6) -> list[tuple[int, str]]:
    """(index, 'WxH') for every camera-like device that opens (USB video receivers included)."""
    found = []
    api = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    for i in range(max_index):
        cap = cv2.VideoCapture(i, api)
        if cap.isOpened():
            ok, fr = cap.read()
            if ok and fr is not None:
                found.append((i, f"{fr.shape[1]}x{fr.shape[0]}"))
        cap.release()
    return found


class CvSource(VideoSource):
    name = "opencv"
    can_record = True

    def __init__(self, kind: str = "url", **opts):
        super().__init__(**opts)
        self.kind = kind
        self.bad_packets = 0
        self._sdp_path: str | None = None
        self._writer = None

    # -- open ------------------------------------------------------------
    def _open(self):
        o, k = self.opts, self.kind
        if k == "uvc":
            dev = o.get("device", 0)
            if isinstance(dev, str) and dev.isdigit():
                dev = int(dev)
            elif isinstance(dev, str) and dev.startswith("/dev/video") and sys.platform == "win32":
                dev = int(dev[10:] or 0)   # Linux-style name in a shared feeds.yaml
            if isinstance(dev, int):
                api = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
                cap = cv2.VideoCapture(dev, api)
            else:
                cap = cv2.VideoCapture(dev)
            if o.get("input_format", "").lower() == "mjpeg":
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            if o.get("size"):
                w, h = (int(v) for v in str(o["size"]).lower().split("x"))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            if o.get("fps"):
                cap.set(cv2.CAP_PROP_FPS, float(o["fps"]))
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return cap
        if k == "rtsp":
            url = o["url"]
        elif k == "udp":
            url = f"udp://{o.get('bind', '0.0.0.0')}:{int(o.get('port', 5000))}?overrun_nonfatal=1&fifo_size=1000000"
        elif k == "rtp":
            sdp = _sdp(int(o.get("port", 5600)), str(o.get("codec", "h265")), int(o.get("payload", 96)))
            fd, self._sdp_path = tempfile.mkstemp(suffix=".sdp", prefix="uas_")
            with os.fdopen(fd, "w") as f:
                f.write(sdp)
            url = self._sdp_path
        elif k == "http" or k == "url":
            url = o["url"]
        elif k == "file":
            url = o["path"]
        else:
            raise ValueError(f"unknown video kind '{k}'")
        timeout_ms = int(float(o.get("timeout", 3.0)) * 1000)
        return cv2.VideoCapture(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms * 2,
                                                      cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms])

    # -- recording -------------------------------------------------------
    def start_recording(self, path: str) -> bool:
        root, _ext = os.path.splitext(path)
        return super().start_recording(root + ".avi")

    def _record(self, bgr):
        if self.recording and self._writer is None:
            os.makedirs(os.path.dirname(self.record_path) or ".", exist_ok=True)
            fps = self.fps if self.fps > 1 else 30.0
            self._writer = cv2.VideoWriter(self.record_path, cv2.VideoWriter_fourcc(*"MJPG"), fps,
                                           (bgr.shape[1], bgr.shape[0]))
        if self._writer is not None:
            if self.recording:
                self._writer.write(bgr)
            else:
                self._writer.release()
                self._writer = None

    # -- decode loop -----------------------------------------------------
    def run(self) -> None:
        cap = self._open()
        try:
            if not cap.isOpened():
                raise ConnectionError(f"could not open {self.kind} source")
            self.status = "waiting for picture"
            fails = 0
            pace = 1.0 / float(self.opts.get("fps", 30)) if self.kind == "file" else 0.0
            while not self.stopping:
                ok, bgr = cap.read()
                if not ok or bgr is None:
                    fails += 1
                    self.bad_packets += 1
                    if fails > 50 or self.kind == "file":
                        break
                    continue
                fails = 0
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                h, w = rgb.shape[:2]
                codec = int(cap.get(cv2.CAP_PROP_FOURCC))
                cc = "".join(chr((codec >> 8 * i) & 0xFF) for i in range(4)).strip("\0 ") if codec > 0 else self.kind
                self.info = f"{cc} {w}x{h}"
                self.publish(rgb.tobytes(), w, h, int(bgr.nbytes / 20))
                self._record(bgr)
                if pace:
                    self._stop.wait(pace)
        finally:
            cap.release()
            if self._writer is not None:
                self._writer.release()
                self._writer = None
            if self._sdp_path:
                try:
                    os.unlink(self._sdp_path)
                except OSError:
                    pass
                self._sdp_path = None
        if not self.stopping:
            raise ConnectionError("stream ended")
