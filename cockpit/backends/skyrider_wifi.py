"""Sky Rider (Eagle 3 Pro / DRW328) Wi-Fi backend.

The toy drone is controlled by small UDP packets the phone app sends many times
a second over the drone's own Wi-Fi. This backend sends those packets from the
laptop instead, so your keyboard cockpit flies the drone you already own.

>>> THE EXACT PACKET FORMAT MUST BE FILLED IN FROM A CAPTURE <<<
The format below is a *typical* toy-drone layout and a starting guess, not the
verified Sky Rider format. Decode the real one by recording the app with
Wireshark / PCAPdroid (see README), then edit build_packet() and the IP/port.
Until then this backend will send, but the drone will likely ignore it.
"""

from __future__ import annotations
import socket
from .base import ControlBackend, MIN_US, MAX_US


def _us_to_byte(us: int) -> int:
    """Map a 1000-2000us channel to a 0-255 stick byte (128 = center)."""
    us = max(MIN_US, min(MAX_US, us))
    return int(round((us - MIN_US) * 255 / (MAX_US - MIN_US)))


class SkyRiderWifiBackend(ControlBackend):
    name = "skyrider_wifi"

    def connect(self) -> None:
        self.ip = self.opts.get("ip", "172.16.10.1")
        self.port = int(self.opts.get("port", 8080))
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self._status = f"udp {self.ip}:{self.port}"

    def build_packet(self, channels_us, armed: bool) -> bytes:
        # Channel order is AETR: CH1 roll, CH2 pitch, CH3 throttle, CH4 yaw.
        roll = _us_to_byte(channels_us[0])
        pitch = _us_to_byte(channels_us[1])
        throttle = _us_to_byte(channels_us[2])
        yaw = _us_to_byte(channels_us[3])

        # ---- EDIT THIS BLOCK TO MATCH THE DECODED FORMAT --------------------
        # Common toy layout: [header][throttle][yaw][pitch][roll][flags][csum][footer]
        flags = 0x00
        if armed:
            flags |= 0x01          # guess: bit0 = motors/arm
        # takeoff/land/stop bits would go here too, driven by extra channels.
        body = bytes([throttle, yaw, pitch, roll, flags])
        checksum = 0
        for b in body:
            checksum ^= b          # guess: XOR checksum
        packet = bytes([0x66]) + body + bytes([checksum & 0xFF, 0x99])
        # --------------------------------------------------------------------
        return packet

    def send(self, channels_us, armed: bool) -> bool:
        try:
            self.sock.sendto(self.build_packet(channels_us, armed), (self.ip, self.port))
            return True
        except OSError as e:
            self._status = f"send error: {e}"
            return False

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass
        self._status = "closed"
