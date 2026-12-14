"""Video source registry. Add a new link type by writing a VideoSource subclass
(or a new decoder `kind`) and registering it here.

The decoder is PyAV (FFmpeg) where it loads, else OpenCV: on Windows with Smart
App Control on, PyAV's DLLs are blocked but OpenCV's are not. Force one with the
environment variable UAS_VIDEO_DECODER=av or =opencv.
"""

import os

from .test_pattern import TestPatternSource

FFMPEG_KINDS = ("uvc", "rtsp", "udp", "rtp", "http", "url", "file")


def _decoder():
    want = os.environ.get("UAS_VIDEO_DECODER", "").lower()
    if want != "opencv":
        try:
            from .ffmpeg_src import FFmpegSource
            return FFmpegSource
        except ImportError:
            if want == "av":
                raise
    from .cv_src import CvSource
    return CvSource


_DECODER = None


def decoder_name() -> str:
    global _DECODER
    if _DECODER is None:
        _DECODER = _decoder()
    return _DECODER.name


def make_source(source: str, **opts):
    global _DECODER
    if source == "test":
        return TestPatternSource(**opts)
    if source in FFMPEG_KINDS:
        if _DECODER is None:
            _DECODER = _decoder()
        return _DECODER(kind=source, **opts)
    raise ValueError(f"unknown source '{source}', have: test, {', '.join(FFMPEG_KINDS)}")
