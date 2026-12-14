"""Decode drone Remote ID broadcasts (ASTM F3411 / Open Drone ID).

The ESP32 scanner firmware (2.2+) passes on every Remote ID message it hears as
an `RM,<W|B>,<mac>,<rssi>,<hex>` line: 25 bytes, one message type each. This
module turns them into one record per drone: its ID, where it is, how high and
fast it's going, and where its pilot is.

Message types: 0 Basic ID, 1 Location/Vector, 2 Authentication, 3 Self-ID,
4 System (pilot location), 5 Operator ID.
"""
from __future__ import annotations

import struct
import threading
import time
from typing import Optional

UA_TYPES = ["unspecified", "aeroplane", "multirotor/helicopter", "gyroplane", "hybrid VTOL", "ornithopter",
            "glider", "kite", "free balloon", "captive balloon", "airship", "parachute", "rocket",
            "tethered aircraft", "ground obstacle", "other"]
ID_TYPES = ["none", "serial number", "CAA registration", "UTM ID", "session ID"]
STATUS = ["undeclared", "on ground", "airborne", "EMERGENCY", "Remote ID failure"]
STALE_S = 30.0   # forget a drone this long after its last message


def _text(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("ascii", "replace").strip()


def _alt(raw: int) -> Optional[float]:
    return None if raw == 0 else round(raw * 0.5 - 1000, 1)


def _latlon(lat_raw: int, lon_raw: int) -> tuple[Optional[float], Optional[float]]:
    if lat_raw == 0 and lon_raw == 0:
        return None, None
    lat, lon = lat_raw * 1e-7, lon_raw * 1e-7
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None
    return round(lat, 7), round(lon, 7)


def decode_message(m: bytes) -> Optional[dict]:
    """Decode one 25-byte message. Returns a dict with 'type' and its fields, or None."""
    if len(m) < 25:
        return None
    t = m[0] >> 4
    if t == 0:
        id_type, ua_type = m[1] >> 4, m[1] & 0xF
        return {"type": 0, "id_type": ID_TYPES[id_type] if id_type < len(ID_TYPES) else str(id_type),
                "ua_type": UA_TYPES[ua_type], "uas_id": _text(m[2:22])}
    if t == 1:
        flags = m[1]
        status = flags >> 4
        direction = m[2] + (180 if flags & 0x02 else 0)
        speed = None if m[3] == 255 else (m[3] * 0.25 if not flags & 0x01 else m[3] * 0.75 + 255 * 0.25)
        vspeed = struct.unpack("<b", m[4:5])[0]
        lat, lon = _latlon(*struct.unpack("<ii", m[5:13]))
        p_alt, g_alt, height = struct.unpack("<HHH", m[13:19])
        return {
            "type": 1,
            "status": STATUS[status] if status < len(STATUS) else str(status),
            "heading_deg": direction if direction <= 360 else None,
            "speed_ms": None if speed is None else round(speed, 2),
            "vspeed_ms": None if vspeed == 63 else vspeed * 0.5,
            "lat": lat, "lon": lon,
            "alt_baro_m": _alt(p_alt), "alt_geo_m": _alt(g_alt),
            "height_m": _alt(height),
            "height_ref": "ground" if flags & 0x04 else "takeoff",
        }
    if t == 3:
        return {"type": 3, "description": _text(m[2:25])}
    if t == 4:
        lat, lon = _latlon(*struct.unpack("<ii", m[2:10]))
        op_alt = struct.unpack("<H", m[18:20])[0]
        return {"type": 4, "operator_lat": lat, "operator_lon": lon, "operator_alt_m": _alt(op_alt),
                "area_count": struct.unpack("<H", m[10:12])[0]}
    if t == 5:
        return {"type": 5, "operator_id": _text(m[2:22])}
    if t == 2:
        return {"type": 2}
    return None


class RemoteIdTracker:
    """One record per drone, merged across Wi-Fi and Bluetooth by its broadcast ID."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._by_mac: dict[str, dict] = {}
        self.messages = 0

    def feed(self, src: str, mac: str, rssi: int, hex_msg: str, now: Optional[float] = None) -> Optional[dict]:
        try:
            msg = decode_message(bytes.fromhex(hex_msg))
        except ValueError:
            return None
        if msg is None:
            return None
        now = time.time() if now is None else now
        key = f"{src}:{mac}"
        with self.lock:
            self.messages += 1
            d = self._by_mac.setdefault(key, {"mac": mac, "link": "Wi-Fi" if src == "W" else "Bluetooth",
                                              "first_seen": now})
            d["last_seen"] = now
            d["rssi"] = rssi
            fields = {k: v for k, v in msg.items() if k != "type"}
            if msg["type"] == 1:
                # keep the last good position if this message has none
                if fields["lat"] is None:
                    fields.pop("lat"), fields.pop("lon")
                else:
                    trail = d.setdefault("trail", [])
                    if not trail or trail[-1] != (fields["lat"], fields["lon"]):
                        trail.append((fields["lat"], fields["lon"]))
                        del trail[:-60]
            d.update(fields)
        return msg

    def drones(self, now: Optional[float] = None) -> list[dict]:
        """Current drones, newest first. Records for the same ID over Wi-Fi and Bluetooth are merged."""
        now = time.time() if now is None else now
        merged: dict[str, dict] = {}
        with self.lock:
            for key in [k for k, d in self._by_mac.items() if now - d["last_seen"] > STALE_S]:
                del self._by_mac[key]
            for d in self._by_mac.values():
                ident = d.get("uas_id") or d["mac"]
                cur = merged.get(ident)
                if cur is None:
                    merged[ident] = dict(d, links=[d["link"]])
                    continue
                newer, older = (d, cur) if d["last_seen"] > cur["last_seen"] else (cur, d)
                out = dict(older)
                out.update(newer)
                out["links"] = sorted(set(cur["links"]) | {d["link"]})
                out["rssi"] = max(cur["rssi"], d["rssi"])
                merged[ident] = out
        for d in merged.values():
            d["age_s"] = round(now - d["last_seen"], 1)
        return sorted(merged.values(), key=lambda d: d["age_s"])
