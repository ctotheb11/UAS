"""Synthetic test pattern: no hardware. Colour bars with a sweeping box so you
can see motion, frame drops and the HUD without any drone on the air."""

from __future__ import annotations
import time

import numpy as np

from .base import VideoSource

BARS = [(235, 235, 235), (235, 235, 16), (16, 235, 235), (16, 235, 16),
        (235, 16, 235), (235, 16, 16), (16, 16, 235), (16, 16, 16)]


class TestPatternSource(VideoSource):
    name = "test"

    def run(self) -> None:
        w = int(self.opts.get("width", 640))
        h = int(self.opts.get("height", 360))
        fps = float(self.opts.get("fps", 30))
        base = np.zeros((h, w, 3), dtype=np.uint8)
        bw = w // len(BARS)
        for i, c in enumerate(BARS):
            base[:, i * bw:(i + 1) * bw] = c
        base[int(h * 0.7):, :] = (32, 32, 32)
        self.info = f"test {w}x{h}"
        box = max(8, h // 8)
        t0 = time.monotonic()
        n = 0
        while not self.stopping:
            img = base.copy()
            x = int((n * 6) % (w - box))
            y = int(h * 0.7) + (h - int(h * 0.7) - box) // 2
            img[y:y + box, x:x + box] = (255, 255, 255)
            self.publish(img.tobytes(), w, h, img.nbytes // 50)
            n += 1
            # pace to the target rate without drifting
            delay = t0 + n / fps - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
