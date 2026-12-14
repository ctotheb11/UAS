"""FFmpeg options for OpenCV's video decoder.

OpenCV only reads them from the environment the program was *started* with
(setting os.environ at run time is too late, even before `import cv2`), so the
apps relaunch themselves once with the variable set. One set of options has
to suit every feed: low delay, and the protocols RTP/SDP (OpenIPC) needs.
"""

from __future__ import annotations
import os
import subprocess
import sys

VAR = "OPENCV_FFMPEG_CAPTURE_OPTIONS"
OPTIONS = ("fflags;nobuffer|flags;low_delay|probesize;500000|analyzeduration;500000|"
           "reorder_queue_size;0|protocol_whitelist;file,udp,rtp,rtsp,tcp,http,https,tls,crypto,data")


def relaunch_with_video_env(module: str) -> None:
    """If the variable isn't set yet, run `python -m <module> <same args>` with it
    set and exit with its result. Returns (does nothing) when already set."""
    if VAR in os.environ:
        return
    env = dict(os.environ, **{VAR: OPTIONS})
    sys.exit(subprocess.call([sys.executable, "-m", module, *sys.argv[1:]], env=env))
