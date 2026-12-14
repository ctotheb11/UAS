"""Video source registry. Add a new link type by writing a VideoSource subclass
(or a new FFmpegSource `kind`) and registering it here."""

from .test_pattern import TestPatternSource
from .ffmpeg_src import FFmpegSource

FFMPEG_KINDS = ("uvc", "rtsp", "udp", "rtp", "http", "url", "file")


def make_source(source: str, **opts):
    if source == "test":
        return TestPatternSource(**opts)
    if source in FFMPEG_KINDS:
        return FFmpegSource(kind=source, **opts)
    raise ValueError(f"unknown source '{source}', have: test, {', '.join(FFMPEG_KINDS)}")
