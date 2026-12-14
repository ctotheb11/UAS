"""Send a synthetic live video stream so you can prove the receiver end to end
without a drone: encode -> network -> decode -> display, on one machine or
across your LAN.

  python tools/send_test_stream.py                      # raw H.264 -> udp 127.0.0.1:5000
                                                        #   (the 'loopback' feed)
  python tools/send_test_stream.py --rtp --port 5600 --codec hevc
                                                        # RTP like OpenIPC/wfb-ng
  python tools/send_test_stream.py --host 192.168.1.50  # to another computer

Then: python -m receiver --feed loopback
"""

from __future__ import annotations
import argparse
import time

import av
import numpy as np


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--codec", default="h264", choices=["h264", "hevc"])
    ap.add_argument("--rtp", action="store_true", help="RTP instead of raw elementary stream")
    ap.add_argument("--size", default="1280x720")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--seconds", type=float, default=0, help="stop after N s (0 = forever)")
    a = ap.parse_args()

    w, h = (int(v) for v in a.size.split("x"))
    url = f"{'rtp' if a.rtp else 'udp'}://{a.host}:{a.port}?pkt_size=1316"
    out = av.open(url, "w", format="rtp" if a.rtp else a.codec)
    enc = {"h264": "libx264", "hevc": "libx265"}[a.codec]
    st = out.add_stream(enc, rate=a.fps)
    cc = st.codec_context
    cc.width, cc.height, cc.pix_fmt = w, h, "yuv420p"
    cc.options = ({"preset": "ultrafast", "tune": "zerolatency", "g": str(a.fps)}
               if a.codec == "h264" else
               {"preset": "ultrafast", "tune": "zerolatency",
                "x265-params": f"keyint={a.fps}:repeat-headers=1:log-level=error"})
    print(f"sending {a.codec} {w}x{h}@{a.fps} -> {url}   Ctrl+C to stop")

    # moving gradient + sweeping bar, cheap to generate
    yy, xx = np.mgrid[0:h, 0:w]
    t0 = time.monotonic()
    n = 0
    try:
        while not a.seconds or time.monotonic() - t0 < a.seconds:
            img = np.empty((h, w, 3), np.uint8)
            img[..., 0] = (xx * 255 // w + n * 2) % 256
            img[..., 1] = (yy * 255 // h) % 256
            img[..., 2] = 128
            bx = (n * 12) % w
            img[:, bx:bx + 24] = 255
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            frame.pts = n
            for pkt in st.encode(frame):
                out.mux(pkt)
            n += 1
            delay = t0 + n / a.fps - time.monotonic()
            if delay > 0:
                time.sleep(delay)
    except KeyboardInterrupt:
        pass
    finally:
        for pkt in st.encode():
            out.mux(pkt)
        out.close()
    print(f"sent {n} frames")


if __name__ == "__main__":
    main()
