"""Backend registry. Add a new transport by writing a ControlBackend subclass
and registering it here."""

from .dummy import DummyBackend
from .skyrider_wifi import SkyRiderWifiBackend
from .esp32_bridge import Esp32BridgeBackend

REGISTRY = {
    "dummy": DummyBackend,
    "skyrider_wifi": SkyRiderWifiBackend,
    "esp32_bridge": Esp32BridgeBackend,
}


def make_backend(name: str, **opts):
    if name not in REGISTRY:
        raise ValueError(f"unknown backend '{name}', have: {', '.join(REGISTRY)}")
    return REGISTRY[name](**opts)
