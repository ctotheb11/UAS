"""Stand-in for rtl_power, used by the tests.

Prints rtl_power-style CSV sweeps with a -40 dB noise floor, a strong signal at
152.3 MHz (+45 dB) and a medium one at 929.6 MHz (+28 dB).
Set FAKE_RTL_MODE=nodevice to mimic an unplugged dongle.
"""
import os
import random
import sys
import time

if os.environ.get("FAKE_RTL_MODE") == "nodevice":
    print("No supported devices found.", file=sys.stderr, flush=True)
    sys.exit(1)

rng = sys.argv[sys.argv.index("-f") + 1]
lo, hi, step = (float(v) for v in rng.split(":"))
chunk = 40 * step
signals = {152.3e6: 45.0, 929.6e6: 28.0}
random.seed(1)
while True:
    f = lo
    while f < hi:
        vals = []
        for i in range(40):
            centre = f + (i + 0.5) * step
            level = -40.0 + random.uniform(-1.5, 1.5)
            for sf, boost in signals.items():
                if abs(centre - sf) < step:
                    level = -40.0 + boost
            vals.append(f"{level:.2f}")
        print(f"2026-11-19, 10:00:00, {int(f)}, {int(f + chunk)}, {step:.2f}, 1000, " + ", ".join(vals))
        f += chunk
    sys.stdout.flush()
    time.sleep(0.1)
