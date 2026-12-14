"""Keyboard -> channels engine.

Pitch/roll/yaw are momentary: held = deflect, released = spring back to center
(the feel keyboard flyers expect from a sim). Throttle latches: it holds its
value and the up/down keys ramp it. Expo softens the center for fine control.

Safety: while disarmed, throttle output is forced to minimum and the arm
channel is held low, regardless of key state.
"""

from __future__ import annotations
from .model import Model, Rates

CENTER_US = 1500
MIN_US = 1000
MAX_US = 2000


def _expo(x: float, e: float) -> float:
    return (1.0 - e) * x + e * x * x * x


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class InputEngine:
    def __init__(self, model: Model):
        self.set_model(model)  # also sets throttle: 0..1 (latched), 0.5 = hold (centered)
        self.armed = False
        self.mode = 1          # 1..3 -> CH low/mid/high
        self.roll = 0.0        # current, -1..1
        self.pitch = 0.0
        self.yaw = 0.0

    def set_model(self, model: Model):
        self.model = model
        self.rates: Rates = model.rates
        self.centered = model.throttle_style == "centered"
        self.throttle = 0.5 if self.centered else 0.0

    # -- discrete actions (called once on key press) ---------------------
    def toggle_arm(self) -> str:
        if self.armed:
            self.armed = False
            return "disarmed"
        if self.centered:
            if abs(self.throttle - 0.5) > 0.05:
                return "arm blocked: throttle stick not centered"
        elif self.model.arm_requires_throttle_low and self.throttle > 0.02:
            return "arm blocked: throttle not at idle"
        self.armed = True
        return "ARMED"

    def disarm(self):
        self.armed = False

    def set_mode(self, m: int):
        self.mode = _clamp(m, 1, 3)

    def throttle_cut(self):
        self.throttle = 0.5 if self.centered else 0.0

    # -- continuous update (called every frame with the held-key set) ----
    def update(self, dt: float, held: set, analog: dict | None = None):
        """`analog` (optional, from a gamepad or RC transmitter): roll/pitch/yaw in
        -1..1, and either `throttle` (absolute 0..1, an RC throttle stick) or
        `throttle_rate` (-1..1, a self-centering gamepad stick). A stick that is
        out of its dead zone wins over the keys for that axis."""
        r = self.rates
        analog = analog or {}
        # momentary axes: target from held keys, slew toward it (0 when released)
        tgt_roll = (("roll_right" in held) - ("roll_left" in held)) * r.rpy_rate
        tgt_pitch = (("pitch_forward" in held) - ("pitch_back" in held)) * r.rpy_rate
        tgt_yaw = (("yaw_right" in held) - ("yaw_left" in held)) * r.rpy_rate
        step = r.axis_slew * dt
        self.roll = self._axis("roll", self.roll, tgt_roll, step, analog)
        self.pitch = self._axis("pitch", self.pitch, tgt_pitch, step, analog)
        self.yaw = self._axis("yaw", self.yaw, tgt_yaw, step, analog)

        keys = ("throttle_up" in held) - ("throttle_down" in held)
        if "throttle" in analog:                       # RC throttle stick: absolute
            t = _clamp(analog["throttle"], 0.0, 1.0)
            self.throttle = t
        elif self.centered:                            # springs back to 0.5 = hold
            rate = analog.get("throttle_rate", 0.0) or keys
            self.throttle = self._slew(self.throttle, 0.5 + 0.5 * _clamp(rate, -1, 1), r.axis_slew * dt)
        else:                                          # latched: keys/stick ramp it
            rate = analog.get("throttle_rate", 0.0) or keys
            self.throttle += rate * r.throttle_rate * dt
        self.throttle = _clamp(self.throttle, 0.0, 1.0)

    def _axis(self, name, cur, key_target, step, analog):
        if name in analog and analog[name] != 0.0:
            return _clamp(analog[name], -1.0, 1.0) * self.rates.rpy_rate   # sticks are direct
        return self._slew(cur, key_target, step)

    @staticmethod
    def _slew(cur, tgt, step):
        if cur < tgt:
            return min(cur + step, tgt)
        if cur > tgt:
            return max(cur - step, tgt)
        return cur

    # -- output ----------------------------------------------------------
    def channels_us(self):
        """Return a 16-int list in microseconds, filled per the model's map."""
        e = self.rates.expo
        roll = _expo(self.roll, e)
        pitch = _expo(self.pitch, e)
        yaw = _expo(self.yaw, e)
        if not self.armed:   # safety: idle (latched) / hold (centered) while disarmed
            throttle = 0.5 if self.centered else 0.0
        else:
            throttle = self.throttle

        ch = [CENTER_US] * 16
        ch[2] = CENTER_US if self.centered else MIN_US  # default throttle before mapping

        def put(name, value_us):
            idx = self.model.channel_map.get(name)
            if idx:
                ch[idx - 1] = int(_clamp(value_us, MIN_US, MAX_US))

        put("roll", CENTER_US + roll * 500)
        put("pitch", CENTER_US + pitch * 500)
        put("yaw", CENTER_US + yaw * 500)
        put("throttle", MIN_US + throttle * 1000)
        put("arm", MAX_US if self.armed else MIN_US)
        put("mode", {1: MIN_US, 2: CENTER_US, 3: MAX_US}[self.mode])
        return ch
