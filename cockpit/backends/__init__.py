"""Backend registry. Add a new transport by writing a ControlBackend subclass
and registering it here."""

from .dummy import DummyBackend
from .skyrider_wifi import SkyRiderWifiBackend
from .esp32_bridge import Esp32BridgeBackend
from .mavlink import MavlinkBackend
from .tello import TelloBackend

REGISTRY = {
    "dummy": DummyBackend,
    "skyrider_wifi": SkyRiderWifiBackend,
    "esp32_bridge": Esp32BridgeBackend,
    "mavlink": MavlinkBackend,
    "tello": TelloBackend,
}


def make_backend(name: str, **opts):
    if name not in REGISTRY:
        raise ValueError(f"unknown backend '{name}', have: {', '.join(REGISTRY)}")
    return REGISTRY[name](**opts)


def serial_port_of(backend: str, opts: dict) -> str | None:
    """The COM port a profile's link uses, so other tools (the RF scanner) never open it."""
    if backend == "esp32_bridge":
        return str(opts.get("port", ""))
    if backend == "mavlink":
        conn = str(opts.get("connection", ""))
        if conn.upper().startswith("COM") or conn.startswith("/dev/"):
            return conn
    return None
