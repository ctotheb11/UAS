"""MAVLink backend: ArduPilot and PX4 aircraft (home-built and commercial).

Connects over a telemetry radio (SiK, ELRS MAVLink, ...) on a COM port, or over
UDP from a Wi-Fi link / companion computer / SITL simulator, and:
  * sends stick input: RC_CHANNELS_OVERRIDE (ArduPilot) or MANUAL_CONTROL (PX4)
  * arms / disarms with the MAVLink arm command when the cockpit arms/disarms
  * reads telemetry: flight mode, armed state, battery, GPS position, heading,
    speed, link RSSI. Position feeds the ground station's map.

Profile options (models.yaml backend_opts):
  connection: "udpin:0.0.0.0:14550"  |  "COM5"  |  "tcp:127.0.0.1:5760"
  baud: 57600                         (serial only)
  flavor: ardupilot | px4             (picks the stick message)
  rate_hz: 25                         stick messages per second

Vehicle setup: ArduPilot accepts RC override from the ground station by default
(it times out after RC_OVERRIDE_TIME, 3 s, if the link drops, then the normal
RC/failsafe takes over). PX4 needs COM_RC_IN_MODE set to allow joystick input.
Disarm is the normal (not forced) command: ArduPilot refuses it while flying,
so land first; the HUD shows the vehicle's real armed state.
"""

from __future__ import annotations
import os
import threading
import math
import time

from .base import ControlBackend

ARM_CMD = 400   # MAV_CMD_COMPONENT_ARM_DISARM


class MavlinkBackend(ControlBackend):
    name = "mavlink"

    def connect(self) -> None:
        os.environ.setdefault("MAVLINK20", "1")   # MAVLink 2: 18-channel override, before pymavlink loads
        from pymavlink import mavutil   # imported lazily so other backends don't need it
        self._mavutil = mavutil
        conn = str(self.opts.get("connection", "udpin:0.0.0.0:14550"))
        baud = int(self.opts.get("baud", 57600))
        self.flavor = str(self.opts.get("flavor", "ardupilot")).lower()
        self.period = 1.0 / float(self.opts.get("rate_hz", 25))
        self.m = mavutil.mavlink_connection(conn, baud=baud, source_system=255, source_component=190,
                                            autoreconnect=True)
        self.target = None              # (system, component) once a heartbeat arrives
        self._telem: dict = {}
        self._lock = threading.Lock()
        self._last_send = 0.0
        self._armed_req = None
        self._last_hb = 0.0
        self._stop = threading.Event()
        self._conn = conn
        self._status = f"{conn}: waiting for heartbeat"
        threading.Thread(target=self._rx, name="mavlink-rx", daemon=True).start()

    # -- receive ---------------------------------------------------------
    def _rx(self):
        mu = self._mavutil
        while not self._stop.is_set():
            try:
                msg = self.m.recv_match(blocking=True, timeout=0.5)
            except Exception as e:            # serial unplugged etc.
                self._status = f"{self._conn}: {e}"
                self._stop.wait(1.0)
                continue
            if msg is None:
                continue
            t = msg.get_type()
            with self._lock:
                d = self._telem
                if t == "HEARTBEAT" and msg.type != mu.mavlink.MAV_TYPE_GCS:
                    if self.target is None:
                        self.target = (msg.get_srcSystem(), msg.get_srcComponent())
                    self._last_hb = time.time()
                    d["mode"] = mu.mode_string_v10(msg)
                    d["vehicle_armed"] = bool(msg.base_mode & mu.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                elif t == "SYS_STATUS":
                    if msg.voltage_battery not in (0, 65535):
                        d["voltage"] = round(msg.voltage_battery / 1000, 2)
                    if msg.battery_remaining >= 0:
                        d["battery_pct"] = msg.battery_remaining
                elif t == "GLOBAL_POSITION_INT":
                    if msg.lat or msg.lon:
                        d["lat"], d["lon"] = msg.lat / 1e7, msg.lon / 1e7
                    d["alt"] = round(msg.relative_alt / 1000, 1)
                    if msg.hdg != 65535:
                        d["heading"] = msg.hdg / 100
                elif t == "GPS_RAW_INT":
                    d["sats"] = msg.satellites_visible
                    d["gps_fix"] = msg.fix_type
                elif t == "ATTITUDE":
                    d["roll"] = round(math.degrees(msg.roll), 1)
                    d["pitch"] = round(math.degrees(msg.pitch), 1)
                elif t == "VFR_HUD":
                    d["speed"] = round(msg.groundspeed, 1)
                elif t in ("RADIO_STATUS", "RC_CHANNELS"):
                    if getattr(msg, "rssi", 255) != 255:
                        d["rssi"] = msg.rssi
                elif t == "STATUSTEXT":
                    d["text"] = msg.text
        try:
            self.m.close()
        except Exception:
            pass

    # -- send ------------------------------------------------------------
    def send(self, channels_us, armed: bool) -> bool:
        now = time.time()
        if self.target is None:
            return True
        if now - self._last_hb > 3.0:
            self._status = f"{self._conn}: LINK LOST (no heartbeat {now - self._last_hb:.0f} s)"
        else:
            with self._lock:
                mode = self._telem.get("mode", "?")
                va = self._telem.get("vehicle_armed")
            state = "ARMED" if va else "disarmed"
            mismatch = "  (vehicle refused arm/disarm?)" if va is not None and va != armed and \
                now - (self._arm_sent or 0) > 2 else ""
            self._status = f"{self._conn} sys {self.target[0]} {mode} {state}{mismatch}"
        try:
            sysid, comp = self.target
            if armed != self._armed_req:
                self._armed_req = armed
                self._arm_sent = now
                self.m.mav.command_long_send(sysid, comp, ARM_CMD, 0, 1 if armed else 0, 0, 0, 0, 0, 0, 0)
            if now - self._last_send < self.period:
                return True
            self._last_send = now
            ch = [int(c) for c in channels_us[:16]] + [0] * (18 - len(channels_us[:16]))
            if self.flavor == "px4":
                def n(us):  # 1000..2000 -> -1000..1000
                    return int((us - 1500) * 2)
                self.m.mav.manual_control_send(sysid, n(ch[1]), n(ch[0]), int((ch[2] - 1000)), n(ch[3]), 0)
            else:
                try:
                    self.m.mav.rc_channels_override_send(sysid, comp, *ch[:18])
                except TypeError:            # pymavlink loaded as MAVLink 1 elsewhere: 8 channels
                    self.m.mav.rc_channels_override_send(sysid, comp, *ch[:8])
            return True
        except Exception as e:
            self._status = f"send error: {e}"
            return False

    _arm_sent = None

    def read_telemetry(self) -> dict:
        lock = getattr(self, "_lock", None)
        if lock is None:
            return {}
        with lock:
            return dict(self._telem)

    def close(self) -> None:
        if hasattr(self, "_stop"):
            self._stop.set()
        self._status = "closed"
