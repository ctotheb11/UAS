"""Game controllers and RC transmitters as flight sticks.

Plug in an Xbox-style gamepad, or an RC transmitter in USB joystick mode
(EdgeTX/OpenTX radios: plug in USB, pick "USB Joystick (HID)"), and it flies
alongside the keyboard. Which axis is which lives in config/sticks.yaml; a
profile is picked by the controller's name. Hot-plugging works.

If the controller is unplugged in flight, the sticks fall back to the keyboard:
roll/pitch/yaw re-center and a latched throttle holds its last value.
"""

from __future__ import annotations
import os

import pygame
import yaml

from .model import CONFIG_DIR


def load_stick_config(path: str | None = None) -> dict:
    path = path or os.path.join(CONFIG_DIR, "sticks.yaml")
    with open(path) as f:
        return yaml.safe_load(f)


class Sticks:
    def __init__(self, config: dict | None = None):
        self.cfg = config or load_stick_config()
        self.dead = float(self.cfg.get("deadzone", 0.08))
        self.joy = None
        self.profile_name = ""
        self.profile: dict = {}
        self._arm_switch = None     # last state of an arm switch axis/button
        pygame.joystick.init()
        self._pick()

    # -- devices ---------------------------------------------------------
    def _pick(self):
        self.joy = None
        if pygame.joystick.get_count() == 0:
            return
        self.joy = pygame.joystick.Joystick(0)
        name = self.joy.get_name().lower()
        for pname, prof in (self.cfg.get("profiles") or {}).items():
            if any(m.lower() in name for m in prof.get("match", [""])):
                self.profile_name, self.profile = pname, prof
                break
        self._arm_switch = None

    def handle_event(self, ev) -> str | None:
        """Feed pygame events. Returns a message when a controller comes or goes,
        or an action name ('arm_toggle', 'disarm', 'arm', ...) for a mapped button."""
        if ev.type == pygame.JOYDEVICEADDED:
            if self.joy is None:
                self._pick()
                return f"controller: {self.name} ({self.profile_name})" if self.joy else None
        elif ev.type == pygame.JOYDEVICEREMOVED:
            if self.joy is not None and ev.instance_id == self.joy.get_instance_id():
                self.joy = None
                self._pick()
                return "CONTROLLER LOST - keyboard has the sticks"
        elif ev.type == pygame.JOYBUTTONDOWN and self.joy is not None:
            if ev.instance_id == self.joy.get_instance_id():
                for action, btn in (self.profile.get("buttons") or {}).items():
                    if btn == ev.button:
                        return "action:" + action
        return None

    @property
    def name(self) -> str:
        return self.joy.get_name() if self.joy else ""

    # -- per frame -------------------------------------------------------
    def _axis(self, idx):
        if idx is None or self.joy is None or idx >= self.joy.get_numaxes():
            return None
        return self.joy.get_axis(idx)

    def read(self) -> dict:
        """Analog input for InputEngine.update(). Empty when no controller."""
        if self.joy is None:
            return {}
        axes = self.profile.get("axes") or {}
        inv = self.profile.get("invert") or {}
        out = {}
        for name, idx in axes.items():
            v = self._axis(idx)
            if v is None:
                continue
            if inv.get(name):
                v = -v
            if name == "throttle":                       # absolute stick: -1..1 -> 0..1
                out["throttle"] = (v + 1.0) / 2.0
            else:
                out[name] = 0.0 if abs(v) < self.dead else v
        return out

    def arm_switch(self) -> str | None:
        """For an RC transmitter with an arm switch on an aux channel: returns
        'arm' / 'disarm' when the switch changes position."""
        idx = self.profile.get("arm_axis")
        v = self._axis(idx)
        if v is None:
            return None
        on = v > float(self.profile.get("arm_threshold", 0.5))
        prev, self._arm_switch = self._arm_switch, on
        if prev is None:
            return None            # first reading: never arm on connect
        if on != prev:
            return "arm" if on else "disarm"
        return None

    def raw_axes(self) -> list[float]:
        if self.joy is None:
            return []
        return [round(self.joy.get_axis(i), 2) for i in range(self.joy.get_numaxes())]
