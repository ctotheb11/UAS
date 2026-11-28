// UAS CRSF bridge  -  ESP32 (ESP-WROOM-32)
//
// Laptop cockpit  --USB serial-->  ESP32  --CRSF 420k-->  ELRS TX module
//
// Two modules can be wired at once (2.4 GHz on UART1, 900 MHz on UART2); the
// cockpit's band byte selects which one transmits. The ESP32 builds the
// timing-critical CRSF stream at a steady rate and enforces its own failsafe
// if the laptop stops sending.
//
// Laptop -> ESP32 frame (little-endian):
//   0xAA 0x55  band(1)  ch1..ch16 (uint16 microseconds)  crc8      (36 bytes)
// ESP32 -> laptop telemetry:
//   0xAA 0x56  rssi(int8) lq(uint8) volt_cv(uint16)  crc8          (8 bytes)
// crc8 = DVB-S2 (poly 0xD5) over every byte after the 2-byte header.
//
// Wiring (change pins to taste; avoid strapping pins 0/2/12/15):
//   UART1 (2.4 module): TX=GPIO17 -> module CRSF-in, RX=GPIO16 <- module tlm
//   UART2 (900 module): TX=GPIO26 -> module CRSF-in, RX=GPIO25 <- module tlm
//   Each module: 5V + GND (give the module a solid 5V supply, not the ESP32 3V3)

#include <Arduino.h>

static const uint32_t USB_BAUD  = 921600;
static const uint32_t CRSF_BAUD = 420000;
static const uint32_t CRSF_TX_INTERVAL_US = 4000;   // 250 Hz
static const uint32_t FAILSAFE_TIMEOUT_MS = 150;

HardwareSerial& Mod24 = Serial1;   // 2.4 GHz
HardwareSerial& Mod900 = Serial2;  // 900 MHz
static const int M24_RX = 16, M24_TX = 17;
static const int M900_RX = 25, M900_TX = 26;

uint16_t channels_us[16];
uint8_t  band = 0;                 // 0 = 2.4, 1 = 900
uint32_t last_frame_ms = 0;

// ---- CRC8 DVB-S2 (poly 0xD5) ----
uint8_t crc8(const uint8_t* p, int len) {
  uint8_t c = 0;
  for (int i = 0; i < len; i++) {
    c ^= p[i];
    for (int b = 0; b < 8; b++)
      c = (c & 0x80) ? (uint8_t)((c << 1) ^ 0xD5) : (uint8_t)(c << 1);
  }
  return c;
}

// map 1000..2000 us -> 172..1811 CRSF ticks (992 = center)
uint16_t us_to_crsf(uint16_t us) {
  if (us < 1000) us = 1000; if (us > 2000) us = 2000;
  return (uint16_t)(172 + (uint32_t)(us - 1000) * (1811 - 172) / 1000);
}

// Build CRSF RC_CHANNELS_PACKED (0x16): 16 x 11-bit, into a full frame.
int build_crsf_rc(uint8_t* out) {
  uint16_t c[16];
  for (int i = 0; i < 16; i++) c[i] = us_to_crsf(channels_us[i]) & 0x07FF;
  uint8_t payload[22]; int bit = 0;
  memset(payload, 0, sizeof(payload));
  for (int i = 0; i < 16; i++) {
    for (int b = 0; b < 11; b++) {
      if (c[i] & (1 << b)) payload[bit >> 3] |= (1 << (bit & 7));
      bit++;
    }
  }
  out[0] = 0xC8;              // sync / address
  out[1] = 24;               // length = type(1) + payload(22) + crc(1)
  out[2] = 0x16;             // RC_CHANNELS_PACKED
  memcpy(out + 3, payload, 22);
  out[25] = crc8(out + 2, 23);
  return 26;
}

// ---- laptop frame parser ----
uint8_t rbuf[40]; int rlen = 0;

void parse_usb() {
  while (Serial.available()) {
    uint8_t byte = Serial.read();
    if (rlen == 0 && byte != 0xAA) continue;
    if (rlen == 1 && byte != 0x55) { rlen = 0; if (byte == 0xAA) rlen = 1; continue; }
    rbuf[rlen++] = byte;
    if (rlen == 36) {                    // full frame
      uint8_t* body = rbuf + 2;          // band + 32 ch bytes = 33
      if (crc8(body, 33) == rbuf[35]) {
        band = body[0] ? 1 : 0;
        for (int i = 0; i < 16; i++)
          channels_us[i] = body[1 + i * 2] | (body[2 + i * 2] << 8);
        last_frame_ms = millis();
      }
      rlen = 0;
    }
    if (rlen >= (int)sizeof(rbuf)) rlen = 0;
  }
}

void apply_failsafe() {
  for (int i = 0; i < 16; i++) channels_us[i] = 1500;
  channels_us[2] = 1000;   // throttle idle
  channels_us[4] = 1000;   // arm low
}

void setup() {
  Serial.begin(USB_BAUD);
  Mod24.begin(CRSF_BAUD, SERIAL_8N1, M24_RX, M24_TX);
  Mod900.begin(CRSF_BAUD, SERIAL_8N1, M900_RX, M900_TX);
  apply_failsafe();
  last_frame_ms = millis();
}

uint32_t last_tx_us = 0;

void loop() {
  parse_usb();

  if (millis() - last_frame_ms > FAILSAFE_TIMEOUT_MS) apply_failsafe();

  uint32_t now = micros();
  if (now - last_tx_us >= CRSF_TX_INTERVAL_US) {
    last_tx_us = now;
    uint8_t frame[26];
    int n = build_crsf_rc(frame);
    (band == 0 ? Mod24 : Mod900).write(frame, n);
  }

  // (optional) parse LinkStatistics from the active module here and send a
  // 0xAA 0x56 telemetry frame back to the laptop. Left as a stub for now.
}
