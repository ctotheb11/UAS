"""Serve a synthetic live Motion-JPEG stream over HTTP, the way an ESP32-CAM
does, so the receiver can be tested end to end on any computer (needs only
OpenCV and numpy, no FFmpeg encoder).

  python tools/mjpeg_test_server.py            # http://127.0.0.1:8081/stream
  python tools/mjpeg_test_server.py --port 8090 --size 1280x720

Then pick the 'mjpeg_test' feed in the receiver / ground station.
"""

from __future__ import annotations
import argparse
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

BOUNDARY = b"uasframe"


class Frames:
    def __init__(self, w: int, h: int, fps: int):
        self.w, self.h, self.fps = w, h, fps
        self.jpeg = b""
        self.cond = threading.Condition()
        threading.Thread(target=self._make, daemon=True).start()

    def _make(self):
        yy, xx = np.mgrid[0:self.h, 0:self.w]
        n, t0 = 0, time.monotonic()
        while True:
            img = np.empty((self.h, self.w, 3), np.uint8)
            img[..., 0] = 128
            img[..., 1] = (yy * 255 // self.h) % 256
            img[..., 2] = (xx * 255 // self.w + n * 2) % 256
            bx = (n * 8) % self.w
            img[:, bx:bx + 20] = 255
            cv2.putText(img, f"UAS test {n:06d}", (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 3)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
            with self.cond:
                self.jpeg = buf.tobytes()
                self.cond.notify_all()
            n += 1
            delay = t0 + n / self.fps - time.monotonic()
            if delay > 0:
                time.sleep(delay)


def handler(frames: Frames):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path != "/stream":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=" + BOUNDARY.decode())
            self.end_headers()
            try:
                while True:
                    with frames.cond:
                        frames.cond.wait(1.0)
                        jpg = frames.jpeg
                    self.wfile.write(b"--" + BOUNDARY + b"\r\nContent-Type: image/jpeg\r\n"
                                     + f"Content-Length: {len(jpg)}\r\n\r\n".encode() + jpg + b"\r\n")
            except (ConnectionError, OSError):
                pass
    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--size", default="640x360")
    ap.add_argument("--fps", type=int, default=25)
    a = ap.parse_args()
    w, h = (int(v) for v in a.size.split("x"))
    srv = ThreadingHTTPServer((a.host, a.port), handler(Frames(w, h, a.fps)))
    print(f"serving MJPEG at http://{a.host}:{a.port}/stream   Ctrl+C to stop", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
