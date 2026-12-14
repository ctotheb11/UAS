"""Control backend interface.

A backend takes a 16-channel frame (microseconds, 1000-2000, index 0 = CH1)
plus an `armed` flag and delivers it to a radio link or drone. The cockpit is
written against this interface only, so the same keyboard + HUD + model
profiles drive any transport: Wi-Fi toy drone, ELRS via an ESP32 bridge, etc.

Backends must never raise from send(); a dead link should degrade, not crash
the cockpit. Report problems through `status` and return False from send().
"""

from __future__ import annotations

CENTER_US = 1500
MIN_US = 1000
MAX_US = 2000


class ControlBackend:
    name = "base"

    def __init__(self, **opts):
        self.opts = opts
        self._status = "init"
        self._telem = {}          # so read_telemetry() works even if connect() failed part-way

    # -- lifecycle -------------------------------------------------------
    def connect(self) -> None:
        """Open the link. May raise; the cockpit catches and shows the error."""
        self._status = "ready"

    def close(self) -> None:
        self._status = "closed"

    # -- per-frame -------------------------------------------------------
    def send(self, channels_us, armed: bool) -> bool:
        """Deliver one control frame. Return True on success. Never raises."""
        raise NotImplementedError

    def read_telemetry(self) -> dict:
        """Return a dict with any of: rssi, lq, voltage, mode, text. Optional."""
        return {}

    # -- optional hooks --------------------------------------------------
    def set_band(self, band: int) -> None:
        """0 = 2.4 GHz, 1 = 900 MHz. Ignored by backends with a single link."""
        pass

    @property
    def status(self) -> str:
        return self._status


class OfflineBackend(ControlBackend):
    """Stands in for an aircraft whose link couldn't be opened: sends nothing, never raises,
    and says why. A half-connected backend is never kept around."""
    name = "offline"

    def __init__(self, reason: str, inner_name: str = ""):
        super().__init__()
        self.inner_name = inner_name
        self._status = f"not connected: {reason}"

    def send(self, channels_us, armed: bool) -> bool:
        return False
