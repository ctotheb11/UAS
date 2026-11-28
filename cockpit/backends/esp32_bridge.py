"""ESP32 CRSF-bridge backend (for ELRS 2.4 / 900 builds).

The laptop sends simple channel frames over USB serial to an ESP32 running the
companion firmware (firmware/esp32_crsf_bridge). The ESP32 builds the timing-
critical CRSF stream at 420000 baud, routes it to the selected band's module,
and enforces its own failsafe. Keeping CRSF on the microcontroller avoids USB
timing jitter.

Laptop -> ESP32 frame (little-endian):
    0xAA 0x55  band(1)  ch1..ch16 (uint16 us each, 32 bytes)  crc8
ESP32 -> laptop telemetry frame:
    0xAA 0x56  rssi(int8) lq(uint8) volt_cv(uint16)  crc8
crc8 = DVB-S2 (poly 0xD5) over all bytes after the 2-byte header.
"""

from __future__ import annotations
import struct
from .base import ControlBackend


def crc8_dvb_s2(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0xD5) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
    return crc


class Esp32BridgeBackend(ControlBackend):
    name = "esp32_bridge"

    def connect(self) -> None:
        import serial  # pyserial, imported lazily so other backends don't need it
        self.band = int(self.opts.get("band", 0))
        port = self.opts.get("port", "/dev/ttyUSB0")
        baud = int(self.opts.get("baud", 921600))
        self.ser = serial.Serial(port, baud, timeout=0)
        self._rxbuf = bytearray()
        self._telem = {}
        self._status = f"{port}@{baud} band={'2.4' if self.band == 0 else '900'}"

    def set_band(self, band: int) -> None:
        self.band = 0 if band == 0 else 1
        self._status = f"band={'2.4' if self.band == 0 else '900'}"

    def send(self, channels_us, armed: bool) -> bool:
        try:
            body = bytes([self.band]) + struct.pack("<16H", *(int(c) for c in channels_us[:16]))
            self.ser.write(b"\xAA\x55" + body + bytes([crc8_dvb_s2(body)]))
            self._read_telemetry_nonblocking()
            return True
        except Exception as e:
            self._status = f"serial error: {e}"
            return False

    def _read_telemetry_nonblocking(self) -> None:
        try:
            data = self.ser.read(256)
        except Exception:
            return
        if not data:
            return
        self._rxbuf += data
        # scan for 0xAA 0x56 telemetry frames (fixed 5-byte body + crc)
        while len(self._rxbuf) >= 8:
            if self._rxbuf[0] == 0xAA and self._rxbuf[1] == 0x56:
                body = bytes(self._rxbuf[2:7])
                if crc8_dvb_s2(body) == self._rxbuf[7]:
                    rssi = struct.unpack("<b", body[0:1])[0]
                    lq = body[1]
                    volt = struct.unpack("<H", body[2:4])[0] / 100.0
                    self._telem = {"rssi": rssi, "lq": lq, "voltage": volt}
                    del self._rxbuf[:8]
                    continue
            del self._rxbuf[0]  # resync

    def read_telemetry(self) -> dict:
        return dict(self._telem)

    def close(self) -> None:
        try:
            self.ser.close()
        except Exception:
            pass
        self._status = "closed"
