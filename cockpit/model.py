"""Model profiles and keymap loading.

A model profile describes one aircraft: which backend transports its control,
how keys map to channels, and the stick rates/expo. Switching models in the
cockpit swaps all of this at once, so one controller flies the whole fleet.
"""

from __future__ import annotations
from dataclasses import dataclass, field
import os
import yaml

CONFIG_DIR = os.path.join(os.path.dirname(__file__), "config")


@dataclass
class Rates:
    rpy_rate: float = 1.0      # max RPY deflection as a fraction of full (0-1)
    expo: float = 0.3          # 0 = linear, 1 = full cubic softening of center
    throttle_rate: float = 1.0 # full-throttle-per-second while a throttle key is held
    axis_slew: float = 8.0     # how fast RPY chases the target, fraction/second


@dataclass
class Model:
    key: str
    name: str
    backend: str
    backend_opts: dict = field(default_factory=dict)
    channel_map: dict = field(default_factory=dict)  # name -> 1-based channel
    rates: Rates = field(default_factory=Rates)
    arm_requires_throttle_low: bool = True
    # latched: throttle holds where you leave it (multirotor/ELRS/MAVLink manual).
    # centered: throttle springs back to the middle = "hold height" (Tello-style
    # drones and MAVLink position/altitude modes take climb/descend commands).
    throttle_style: str = "latched"


def load_models(path: str | None = None):
    path = path or os.path.join(CONFIG_DIR, "models.yaml")
    with open(path) as f:
        data = yaml.safe_load(f)
    models = {}
    for key, m in data["models"].items():
        models[key] = Model(
            key=key,
            name=m.get("name", key),
            backend=m["backend"],
            backend_opts=m.get("backend_opts", {}) or {},
            channel_map=m.get("channel_map", {}),
            rates=Rates(**(m.get("rates", {}) or {})),
            arm_requires_throttle_low=m.get("arm_requires_throttle_low", True),
            throttle_style=m.get("throttle_style", "latched"),
        )
    order = list(models.keys())
    active = data.get("active", order[0])
    return models, order, active


def load_keymap(path: str | None = None) -> dict:
    path = path or os.path.join(CONFIG_DIR, "keymap.yaml")
    with open(path) as f:
        return yaml.safe_load(f)
