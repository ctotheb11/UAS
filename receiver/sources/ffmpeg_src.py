"""FFmpeg-backed sources (via PyAV): one decoder, many link types.

Every real drone video link the fleet uses ends up as one of a handful of
transports. Each `kind` below is just a preset that turns friendly YAML options
into the FFmpeg url/format/options triple; the decode loop is shared.

  kind: uvc    USB video device -> /dev/videoN. Analog 5.8 GHz USB receivers
               (ROTG01/02-style "UVC OTG" receivers, Skydroid) and HDMI->USB
               capture dongles fed from goggles/DVR all appear as this.
  kind: rtsp   rtsp://... (many Wi-Fi drones, IP cameras, OpenIPC's own RTSP).
  kind: udp    raw elementary stream pushed to a UDP port (H.264/H.265/MJPEG
               Annex-B). Many Wi-Fi toy drones, Tello-style port 11111.
  kind: rtp    RTP on a UDP port, e.g. OpenIPC + wfb-ng ground station on
               5600 (H.265 or H.264). An SDP is generated for you.
  kind: http   HTTP MJPEG / MPEG-TS (ESP32-CAM builds, some toy drones).
  kind: url    anything FFmpeg can open; you give url/format/options yourself.
  kind: file   replay a recording (handy for testing the HUD).

Recording is a stream copy (no re-encode): what the drone sent is what you
keep, at zero extra CPU, in a Matroska (.mkv) file that survives a crash.
"""

from __future__ import annotations
import os
import socket
import tempfile
import threading
import time
from fractions import Fraction

import av

from .base import VideoSource

# Low-latency demux defaults. Users can override any of these per feed.
LOW_LATENCY = {
    "fflags": "nobuffer",
    "flags": "low_delay",
    "probesize": "500000",
    "analyzeduration": "500000",
}

SDP_CODEC = {"h264": "H264", "hevc": "H265", "h265": "H265", "mjpeg": "JPEG"}
MS = Fraction(1, 1000)
RAW_FORMAT = {"h264": "h264", "hevc": "hevc", "h265": "hevc", "mjpeg": "mjpeg"}


def _sdp(port: int, codec: str, payload: int) -> str:
    enc = SDP_CODEC.get(codec.lower())
    if not enc:
        raise ValueError(f"rtp codec '{codec}' not supported (h264/h265/mjpeg)")
    if enc == "JPEG":   # static payload type 26, no rtpmap needed
        return ("v=0\no=- 0 0 IN IP4 127.0.0.1\ns=UAS\nc=IN IP4 0.0.0.0\nt=0 0\n"
                f"m=video {port} RTP/AVP 26\n")
    return ("v=0\no=- 0 0 IN IP4 127.0.0.1\ns=UAS\nc=IN IP4 0.0.0.0\nt=0 0\n"
            f"m=video {port} RTP/AVP {payload}\n"
            f"a=rtpmap:{payload} {enc}/90000\n")


class FFmpegSource(VideoSource):
    name = "ffmpeg"
    can_record = True

    def __init__(self, kind: str = "url", **opts):
        super().__init__(**opts)
        self.kind = kind
        self._sdp_path: str | None = None
        self._ka_stop = threading.Event()
        self._out = None            # recording container
        self._out_stream = None
        self.bad_packets = 0

    # -- preset -> (url, format, options) --------------------------------
    def _target(self):
        o = self.opts
        k = self.kind
        options = dict(LOW_LATENCY)
        fmt = o.get("format")

        if k == "uvc":
            url = str(o.get("device", "/dev/video0"))
            fmt = "v4l2"
            options = {}
            if o.get("size"):
                options["video_size"] = str(o["size"])          # e.g. 720x480
            if o.get("fps"):
                options["framerate"] = str(o["fps"])
            if o.get("input_format"):
                options["input_format"] = str(o["input_format"])  # mjpeg/yuyv422
        elif k == "rtsp":
            url = o["url"]
            options["rtsp_transport"] = o.get("transport", "udp")
        elif k == "udp":
            port = int(o.get("port", 5000))
            bind = o.get("bind", "0.0.0.0")
            url = f"udp://{bind}:{port}?overrun_nonfatal=1&fifo_size=1000000"
            fmt = fmt or RAW_FORMAT.get(str(o.get("codec", "h264")).lower(), "h264")
        elif k == "rtp":
            port = int(o.get("port", 5600))
            sdp = _sdp(port, str(o.get("codec", "h265")), int(o.get("payload", 96)))
            fd, self._sdp_path = tempfile.mkstemp(suffix=".sdp", prefix="uas_")
            with os.fdopen(fd, "w") as f:
                f.write(sdp)
            url, fmt = self._sdp_path, "sdp"
            options["protocol_whitelist"] = "file,udp,rtp"
            options["reorder_queue_size"] = "0"
        elif k == "http":
            url = o["url"]
        elif k == "file":
            url = o["path"]
            options = {}
        elif k == "url":
            url = o["url"]
        else:
            raise ValueError(f"unknown ffmpeg kind '{k}'")

        options.update({str(a): str(b) for a, b in (o.get("options") or {}).items()})
        return url, fmt, options

    # -- optional "start video" keep-alive -------------------------------
    def _keepalive(self):
        """Some Wi-Fi drones only stream while the app keeps poking them. Send
        the captured poke packet (hex) to host:port every `interval` seconds."""
        ka = self.opts.get("keepalive") or {}
        host, port = ka.get("host"), ka.get("port")
        data = bytes.fromhex(str(ka.get("hex", "")).replace(" ", ""))
        if not (host and port and data):
            return
        interval = float(ka.get("interval", 1.0))
        proto = str(ka.get("proto", "udp")).lower()

        def loop():
            sock = None
            while not self._ka_stop.is_set():
                try:
                    if sock is None:
                        if proto == "tcp":
                            sock = socket.create_connection((host, int(port)), timeout=2)
                        else:
                            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    if proto == "tcp":
                        sock.sendall(data)
                    else:
                        sock.sendto(data, (host, int(port)))
                except OSError:
                    if sock:
                        sock.close()
                    sock = None
                self._ka_stop.wait(interval)
            if sock:
                sock.close()

        self._ka_stop.clear()
        threading.Thread(target=loop, name=f"ka-{self.name}", daemon=True).start()

    # -- recording -------------------------------------------------------
    def _rec_open(self, in_stream):
        os.makedirs(os.path.dirname(self.record_path) or ".", exist_ok=True)
        self._out = av.open(self.record_path, "w", format="matroska")
        self._out_stream = self._out.add_stream_from_template(in_stream)
        self._rec_t0 = time.monotonic()
        self._rec_last = -1

    def _rec_close(self):
        if self._out is not None:
            try:
                self._out.close()
            except Exception:
                pass
        self._out = None
        self._out_stream = None

    def stop_recording(self) -> None:
        self.recording = False      # the decode thread closes the file

    # -- decode loop -----------------------------------------------------
    def run(self) -> None:
        url, fmt, options = self._target()
        read_timeout = float(self.opts.get("timeout", 3.0))
        self._keepalive()
        try:
            container = av.open(url, format=fmt, options=options,
                                timeout=(read_timeout * 2, read_timeout))
        except Exception:
            self._ka_stop.set()
            raise
        try:
            vs = container.streams.video[0]
            vs.thread_type = "SLICE"     # frame threading would add latency
            cc = vs.codec_context
            self.status = "waiting for picture"
            for packet in container.demux(vs):
                if self.stopping:
                    break
                if packet.size == 0:
                    continue
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError:
                    # joined mid-stream (no keyframe yet) or a corrupted
                    # packet from a weak link: skip it, keep the link up
                    self.bad_packets += 1
                    frames = ()
                for frame in frames:
                    rgb = frame.to_ndarray(format="rgb24")
                    self.info = f"{cc.name} {frame.width}x{frame.height}"
                    self.publish(rgb.tobytes(), frame.width, frame.height, packet.size)
                # recording: stream-copy the packet after decoding it
                if self.recording and self._out is None and packet.is_keyframe:
                    try:
                        self._rec_open(vs)
                    except Exception as e:
                        self.error = f"record: {e}"
                        self.recording = False
                if self._out is not None:
                    if not self.recording:
                        self._rec_close()
                    else:
                        if packet.dts is None:
                            # raw elementary streams (udp kind) carry no
                            # timestamps: stamp them with arrival time
                            ms = int((time.monotonic() - self._rec_t0) * 1000)
                            ms = max(ms, self._rec_last + 1)
                            self._rec_last = ms
                            if packet.duration and packet.time_base:
                                packet.duration = max(1, int(packet.duration
                                                      * packet.time_base * 1000))
                            packet.pts = packet.dts = ms
                            packet.time_base = MS
                        packet.stream = self._out_stream
                        try:
                            self._out.mux(packet)
                        except Exception:
                            pass
        finally:
            self._ka_stop.set()
            self._rec_close()
            container.close()
            if self._sdp_path:
                try:
                    os.unlink(self._sdp_path)
                except OSError:
                    pass
                self._sdp_path = None
        if not self.stopping:
            raise ConnectionError("stream ended")
