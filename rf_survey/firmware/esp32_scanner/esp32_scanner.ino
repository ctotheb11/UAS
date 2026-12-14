// ESP32 2.4 GHz scanner for the RF survey tool.
//
// Works on its own and gets better with a CC2500 module wired on:
//   * Wi-Fi traffic: listens on Wi-Fi channels 1-13 in turn and counts every
//     packet (not just network announcements), estimating how much of the time
//     each channel is busy.
//   * Bluetooth: listens continuously for Bluetooth advertisements, which hears
//     far more of them than Windows does. Flags drone Remote ID (UUID 0xFFFA).
//   * CC2500 (optional): raw signal level across 2400-2483 MHz in 1 MHz steps,
//     which sees non-Wi-Fi interference too (video links, cameras, ...).
//
// Board: ESP32 dev board (ESP32-WROOM-32 DevKit). Partition scheme "Huge APP"
// (Wi-Fi + Bluetooth together don't fit the default 1.2 MB app space).
//
// CC2500 wiring (3.3 V ONLY):
//   VCC -> 3V3   GND -> GND   SCLK -> GPIO 18   SO/MISO -> GPIO 19
//   SI/MOSI -> GPIO 23        CSn -> GPIO 5
//
// Serial output at 460800 baud, one line per record:
//   HELLO,RFSCAN,<fw>,cc2500=<chip version | none>      (at boot, then every round, ~5 s)
//   S,<start MHz>,<step kHz>,<dBm>,...                   CC2500 sweep, 84 values
//   W,<ch>,<dwell ms>,<frames>,<mgmt>,<data>,<ctrl>,<airtime us>,<rssi max>,<rssi avg>,<transmitters>,<remote id frames>
//   RW,<mac>,<ch>,<rssi>                                 Wi-Fi Remote ID transmitter
//   B,<window ms>,<advertisements>,<devices>             one Bluetooth listening window
//   D,<mac>,<rssi max>,<count>,<remote id 0/1>           a device heard in that window
//   RM,<W|B>,<mac>,<rssi>,<50 hex chars>                 one Remote ID message (ASTM F3411,
//                                                        25 bytes), each type once per round
//   AP,<bssid>,<ch>,<rssi>,<secured 0/1>,<ssid hex>          a Wi-Fi network heard on that channel
//   WT,<mac>,<ch>,<frames>,<airtime us>,<rssi>             a top-5 airtime user on that channel
//   DI,<mac>,<rssi>,<company|->,<mfg type|->,<uuid;uuid>,<name hex>   Bluetooth device identity
//   ERR,<message>

#include <SPI.h>
#include <WiFi.h>
#include <esp_wifi.h>
#include <BLE.h>  // arduino-esp32 core 4.x Bluetooth library

static const char *FW_VERSION = "2.3";
static const uint32_t BAUD = 460800;
static const uint32_t DWELL_MS = 200;       // time listening on each Wi-Fi channel
static const uint32_t BLE_WINDOW_S = 2;     // Bluetooth listening window after each Wi-Fi round
static const int NO_RSSI = -127;

// --- serial output (two tasks print, so whole lines go out under a lock) ---
static SemaphoreHandle_t serialLock;

static void emit(const char *line) {
  xSemaphoreTake(serialLock, portMAX_DELAY);
  Serial.write(line);
  Serial.write('\n');
  xSemaphoreGive(serialLock);
}

// =========================================================================
// CC2500
// =========================================================================
static const int PIN_CS = 5, PIN_SCK = 18, PIN_MISO = 19, PIN_MOSI = 23;
static const int START_MHZ = 2400, STEP_KHZ = 1000, STEPS = 84;
static const int SAMPLES_PER_STEP = 4;
static const int RSSI_OFFSET = 72;
static const uint8_t SRES = 0x30, SCAL = 0x33, SRX = 0x34, SIDLE = 0x36;
static const uint8_t REG_FREQ2 = 0x0D, REG_FREQ1 = 0x0E, REG_FREQ0 = 0x0F;
static const uint8_t STATUS_RSSI = 0x34, STATUS_VERSION = 0x31;

SPISettings spiSettings(4000000, MSBFIRST, SPI_MODE0);
static bool chipOk = false;
static uint8_t chipVersion = 0;

static void waitChipReady() {
  unsigned long t0 = micros();
  while (digitalRead(PIN_MISO) && micros() - t0 < 2000) {}
}

static void strobe(uint8_t cmd) {
  SPI.beginTransaction(spiSettings);
  digitalWrite(PIN_CS, LOW);
  waitChipReady();
  SPI.transfer(cmd);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
}

static void writeReg(uint8_t addr, uint8_t value) {
  SPI.beginTransaction(spiSettings);
  digitalWrite(PIN_CS, LOW);
  waitChipReady();
  SPI.transfer(addr);
  SPI.transfer(value);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
}

static uint8_t readStatus(uint8_t addr) {
  SPI.beginTransaction(spiSettings);
  digitalWrite(PIN_CS, LOW);
  waitChipReady();
  SPI.transfer(addr | 0xC0);
  uint8_t v = SPI.transfer(0);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
  return v;
}

static void resetChip() {
  digitalWrite(PIN_CS, HIGH);
  delayMicroseconds(30);
  digitalWrite(PIN_CS, LOW);
  delayMicroseconds(30);
  digitalWrite(PIN_CS, HIGH);
  delayMicroseconds(45);
  strobe(SRES);
  delay(2);
}

static void configureChip() {
  const uint8_t regs[][2] = {
    {0x02, 0x06}, {0x0B, 0x0A}, {0x0C, 0x00},
    {0x10, 0x0D},  // MDMCFG4: RX filter bandwidth 812 kHz
    {0x11, 0x3B}, {0x12, 0x73}, {0x13, 0x22}, {0x14, 0xF8}, {0x15, 0x00},
    {0x18, 0x18},  // MCSM0: calibrate going from IDLE to RX
    {0x19, 0x1D}, {0x1A, 0x1C}, {0x1B, 0xC7}, {0x1C, 0x00}, {0x1D, 0xB0},
    {0x21, 0xB6}, {0x22, 0x10}, {0x23, 0xEA}, {0x24, 0x0A}, {0x25, 0x00},
    {0x26, 0x11}, {0x2C, 0x88}, {0x2D, 0x31}, {0x2E, 0x0B},
  };
  for (auto &r : regs) writeReg(r[0], r[1]);
}

static void tune(int mhz) {
  uint32_t word = (uint32_t)(((uint64_t)mhz * 1000000ULL * 65536ULL) / 26000000ULL);
  writeReg(REG_FREQ2, (word >> 16) & 0xFF);
  writeReg(REG_FREQ1, (word >> 8) & 0xFF);
  writeReg(REG_FREQ0, word & 0xFF);
}

static int rssiDbm(uint8_t raw) {
  int v = raw >= 128 ? ((int)raw - 256) / 2 : raw / 2;
  return v - RSSI_OFFSET;
}

static void setupChip() {
  pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_CS, HIGH);
  SPI.begin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_CS);
  delay(50);
  resetChip();
  chipVersion = readStatus(STATUS_VERSION);
  chipOk = chipVersion != 0x00 && chipVersion != 0xFF;
  if (!chipOk) return;
  configureChip();
  strobe(SCAL);
  delay(1);
}

static void sweepChip() {
  static char line[STEPS * 5 + 32];
  int n = snprintf(line, sizeof line, "S,%d,%d", START_MHZ, STEP_KHZ);
  for (int i = 0; i < STEPS; i++) {
    strobe(SIDLE);
    tune(START_MHZ + i * STEP_KHZ / 1000);
    strobe(SRX);
    delayMicroseconds(900);
    int best = -200;
    for (int s = 0; s < SAMPLES_PER_STEP; s++) {
      int v = rssiDbm(readStatus(STATUS_RSSI));
      if (v > best) best = v;
      delayMicroseconds(80);
    }
    n += snprintf(line + n, sizeof line - n, ",%d", best);
  }
  strobe(SIDLE);
  emit(line);
}

// =========================================================================
// Wi-Fi traffic (promiscuous mode: receive only, never transmits)
// =========================================================================
struct ChanStats {
  uint32_t frames, mgmt, data, ctrl, airtime_us, rid;
  int32_t rssi_sum;
  int rssi_max;
};

static portMUX_TYPE wifiMux = portMUX_INITIALIZER_UNLOCKED;
static ChanStats cur;
static const int MAC_SLOTS = 128;
static uint32_t macTable[MAC_SLOTS];
static uint16_t macCount;
// Who is using each channel, and which networks are on it (reset per channel visit).
struct Talker { uint8_t mac[6]; uint32_t frames, air; int8_t rssi; };
static const int TALK_SLOTS = 48;
static Talker talkers[TALK_SLOTS];
static int talkCount;
struct ApInfo { uint8_t bssid[6]; int8_t rssi; uint8_t priv; uint8_t ssidLen; uint8_t ssid[32]; };
static const int AP_SLOTS = 24;
static ApInfo aps[AP_SLOTS];
static int apCount;
static const int RID_SLOTS = 8;
static uint8_t ridMac[RID_SLOTS][6];
static int8_t ridRssi[RID_SLOTS];
static uint8_t ridCount;

static float legacyMbps(uint8_t rate) {
  switch (rate) {
    case 0: return 1;     case 1: case 5: return 2;
    case 2: case 6: return 5.5;  case 3: case 7: return 11;
    case 8: return 48;    case 9: return 24;   case 10: return 12;  case 11: return 6;
    case 12: return 54;   case 13: return 36;  case 14: return 18;  case 15: return 9;
    default: return 1;
  }
}

// Rough time on air for one frame, from its length and data rate.
static uint32_t airtimeUs(const wifi_pkt_rx_ctrl_t &c) {
  float bits = (float)c.sig_len * 8.0f;
  if (c.sig_mode == 0) {
    uint32_t preamble = c.rate <= 3 ? 192 : (c.rate <= 7 ? 96 : 20);
    return preamble + (uint32_t)(bits / legacyMbps(c.rate));
  }
  static const float ht20[8] = {6.5f, 13, 19.5f, 26, 39, 52, 58.5f, 65};
  float mbps = ht20[c.mcs & 7] * (1 + (c.mcs >> 3)) * (c.cwb ? 2.077f : 1.0f) * (c.sgi ? 1.111f : 1.0f);
  return 36 + (uint32_t)(bits / mbps);
}

// --- Remote ID messages (Wi-Fi and Bluetooth): the latest of each type per drone ---
struct RidMsgs {
  uint8_t mac[6];
  char src;          // 'W' Wi-Fi, 'B' Bluetooth
  int8_t rssi;
  uint8_t have;      // bit per message type 0..5
  uint8_t msg[6][25];
};
static const int RIDM_SLOTS = 8;
static RidMsgs ridMsgs[RIDM_SLOTS];
static int ridMsgCount;
static portMUX_TYPE ridMux = portMUX_INITIALIZER_UNLOCKED;

static void storeRidMsg(const uint8_t *mac, char src, int rssi, const uint8_t *m) {
  uint8_t t = m[0] >> 4;
  if (t > 5) return;
  portENTER_CRITICAL(&ridMux);
  int k = 0;
  for (; k < ridMsgCount; k++) if (ridMsgs[k].src == src && memcmp(ridMsgs[k].mac, mac, 6) == 0) break;
  if (k == ridMsgCount && ridMsgCount < RIDM_SLOTS) {
    memcpy(ridMsgs[k].mac, mac, 6);
    ridMsgs[k].src = src;
    ridMsgs[k].rssi = rssi;
    ridMsgs[k].have = 0;
    ridMsgCount++;
  }
  if (k < ridMsgCount) {
    memcpy(ridMsgs[k].msg[t], m, 25);
    ridMsgs[k].have |= 1 << t;
    if (rssi > ridMsgs[k].rssi) ridMsgs[k].rssi = rssi;
  }
  portEXIT_CRITICAL(&ridMux);
}

// p = first message byte (after the counter). A message pack (type 0xF) holds several.
static void storeRidPayload(const uint8_t *mac, char src, int rssi, const uint8_t *p, int n) {
  if (n < 25) return;
  if ((p[0] >> 4) == 0xF) {
    if (n < 3 || p[1] != 25) return;
    for (int i = 0; i < p[2] && 3 + (i + 1) * 25 <= n; i++) storeRidMsg(mac, src, rssi, p + 3 + i * 25);
  } else {
    storeRidMsg(mac, src, rssi, p);
  }
}

static void emitRidMessages() {
  static RidMsgs copy[RIDM_SLOTS];
  portENTER_CRITICAL(&ridMux);
  int n = ridMsgCount;
  memcpy(copy, ridMsgs, sizeof(RidMsgs) * n);
  ridMsgCount = 0;
  portEXIT_CRITICAL(&ridMux);
  char line[96];
  for (int k = 0; k < n; k++) {
    for (int t = 0; t < 6; t++) {
      if (!(copy[k].have & (1 << t))) continue;
      int len = snprintf(line, sizeof line, "RM,%c,%02X:%02X:%02X:%02X:%02X:%02X,%d,", copy[k].src, copy[k].mac[0],
                         copy[k].mac[1], copy[k].mac[2], copy[k].mac[3], copy[k].mac[4], copy[k].mac[5], copy[k].rssi);
      for (int b = 0; b < 25; b++) len += snprintf(line + len, sizeof line - len, "%02X", copy[k].msg[t][b]);
      emit(line);
    }
  }
}

// Offset of the Remote ID vendor element's OUI+type (FA 0B BC 0D), or -1.
static int findRemoteIdIe(const uint8_t *p, int len) {
  for (int i = 2; i + 4 <= len; i++)
    if (p[i - 2] == 0xDD && p[i] == 0xFA && p[i + 1] == 0x0B && p[i + 2] == 0xBC && p[i + 3] == 0x0D) return i;
  return -1;
}

static void onWifiPacket(void *buf, wifi_promiscuous_pkt_type_t type) {
  const wifi_promiscuous_pkt_t *p = (const wifi_promiscuous_pkt_t *)buf;
  const wifi_pkt_rx_ctrl_t &c = p->rx_ctrl;
  if (c.rx_state != 0 || c.rssi >= 0 || c.sig_len < 14) return;  // damaged or implausible packet
  const uint8_t *f = p->payload;
  int len = c.sig_len > 4 ? c.sig_len - 4 : 0;  // without the checksum
  uint32_t air = airtimeUs(c);
  uint8_t sub = (f[0] >> 4) & 0xF;
  int ridAt = (type == WIFI_PKT_MGMT && (sub == 8 || sub == 13) && len > 28) ? findRemoteIdIe(f + 24, len - 24) : -1;
  bool rid = ridAt >= 0;
  if (rid) {
    const uint8_t *ie = f + 24 + ridAt;                // OUI(3) type(1) counter(1) messages...
    int ieEnd = ridAt + ie[-1];                        // element length counts from the OUI
    if (ieEnd > len - 24) ieEnd = len - 24;
    storeRidPayload(f + 10, 'W', c.rssi, ie + 5, ieEnd - ridAt - 5);
  }
  bool hasTa = type != WIFI_PKT_CTRL && len >= 16;
  // network name from beacons / probe responses: body = timestamp(8) interval(2) capability(2) IEs
  bool isAp = type == WIFI_PKT_MGMT && (sub == 8 || sub == 5) && len >= 38;
  uint8_t ssidLen = 0, priv = 0;
  const uint8_t *ssid = nullptr;
  if (isAp) {
    const uint8_t *body = f + 24;
    priv = (body[10] >> 4) & 1;
    if (body[12] == 0 && body[13] <= 32 && 38 + body[13] <= len) { ssidLen = body[13]; ssid = body + 14; }
  }
  uint32_t h = 0;
  if (hasTa) {
    h = 2166136261u;
    for (int i = 10; i < 16; i++) h = (h ^ f[i]) * 16777619u;
    if (h == 0) h = 1;
  }

  portENTER_CRITICAL(&wifiMux);
  cur.frames++;
  if (type == WIFI_PKT_MGMT) cur.mgmt++;
  else if (type == WIFI_PKT_DATA) cur.data++;
  else if (type == WIFI_PKT_CTRL) cur.ctrl++;
  cur.airtime_us += air;
  cur.rssi_sum += c.rssi;
  if (c.rssi > cur.rssi_max) cur.rssi_max = c.rssi;
  if (h) {
    for (int k = 0, slot = h % MAC_SLOTS; k < MAC_SLOTS; k++, slot = (slot + 1) % MAC_SLOTS) {
      if (macTable[slot] == h) break;
      if (macTable[slot] == 0) { macTable[slot] = h; macCount++; break; }
    }
  }
  if (hasTa) {
    int k = 0;
    for (; k < talkCount; k++) if (memcmp(talkers[k].mac, f + 10, 6) == 0) break;
    if (k == talkCount && talkCount < TALK_SLOTS) {
      memcpy(talkers[k].mac, f + 10, 6);
      talkers[k].frames = 0; talkers[k].air = 0; talkers[k].rssi = c.rssi;
      talkCount++;
    }
    if (k < talkCount) {
      talkers[k].frames++;
      talkers[k].air += air;
      if (c.rssi > talkers[k].rssi) talkers[k].rssi = c.rssi;
    }
  }
  if (isAp) {
    int k = 0;
    for (; k < apCount; k++) if (memcmp(aps[k].bssid, f + 16, 6) == 0) break;
    if (k == apCount && apCount < AP_SLOTS) {
      memcpy(aps[k].bssid, f + 16, 6);
      aps[k].rssi = c.rssi; aps[k].priv = priv; aps[k].ssidLen = ssidLen;
      if (ssidLen) memcpy(aps[k].ssid, ssid, ssidLen);
      apCount++;
    } else if (k < apCount && c.rssi > aps[k].rssi) aps[k].rssi = c.rssi;
  }
  if (rid) {
    cur.rid++;
    int k = 0;
    for (; k < ridCount; k++) if (memcmp(ridMac[k], f + 10, 6) == 0) break;
    if (k == ridCount && ridCount < RID_SLOTS) { memcpy(ridMac[ridCount], f + 10, 6); ridRssi[ridCount] = c.rssi; ridCount++; }
    else if (k < ridCount && c.rssi > ridRssi[k]) ridRssi[k] = c.rssi;
  }
  portEXIT_CRITICAL(&wifiMux);
}

static void resetChannelStats() {
  portENTER_CRITICAL(&wifiMux);
  memset(&cur, 0, sizeof cur);
  cur.rssi_max = NO_RSSI;
  memset(macTable, 0, sizeof macTable);
  macCount = 0;
  ridCount = 0;
  talkCount = 0;
  apCount = 0;
  portEXIT_CRITICAL(&wifiMux);
}

static void listenOnChannel(int ch) {
  esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE);
  resetChannelStats();
  uint32_t t0 = millis();
  vTaskDelay(pdMS_TO_TICKS(DWELL_MS));

  ChanStats s;
  uint16_t transmitters;
  uint8_t nRid;
  uint8_t macs[RID_SLOTS][6];
  int8_t rssis[RID_SLOTS];
  static Talker *tk = (Talker *)malloc(sizeof(Talker) * TALK_SLOTS);   // allocated once, at the first channel
  static ApInfo *ap = (ApInfo *)malloc(sizeof(ApInfo) * AP_SLOTS);
  portENTER_CRITICAL(&wifiMux);
  s = cur;
  transmitters = macCount;
  nRid = ridCount;
  memcpy(macs, ridMac, sizeof macs);
  memcpy(rssis, ridRssi, sizeof rssis);
  int nTk = tk ? talkCount : 0, nAp = ap ? apCount : 0;
  if (nTk) memcpy(tk, talkers, sizeof(Talker) * nTk);
  if (nAp) memcpy(ap, aps, sizeof(ApInfo) * nAp);
  portEXIT_CRITICAL(&wifiMux);
  uint32_t dwell = millis() - t0;

  char line[160];
  int avg = s.frames ? (int)(s.rssi_sum / (int32_t)s.frames) : NO_RSSI;
  snprintf(line, sizeof line, "W,%d,%lu,%lu,%lu,%lu,%lu,%lu,%d,%d,%u,%lu", ch, (unsigned long)dwell,
           (unsigned long)s.frames, (unsigned long)s.mgmt, (unsigned long)s.data, (unsigned long)s.ctrl,
           (unsigned long)s.airtime_us, s.rssi_max, avg, transmitters, (unsigned long)s.rid);
  emit(line);
  for (int n = 0; n < 5; n++) {               // top airtime users, biggest first
    int best = -1;
    for (int k = 0; k < nTk; k++)
      if (tk[k].air > 0 && (best < 0 || tk[k].air > tk[best].air)) best = k;
    if (best < 0) break;
    const Talker &t = tk[best];
    snprintf(line, sizeof line, "WT,%02X:%02X:%02X:%02X:%02X:%02X,%d,%lu,%lu,%d", t.mac[0], t.mac[1], t.mac[2],
             t.mac[3], t.mac[4], t.mac[5], ch, (unsigned long)t.frames, (unsigned long)t.air, t.rssi);
    emit(line);
    tk[best].air = 0;
  }
  for (int k = 0; k < nAp; k++) {
    const ApInfo &a = ap[k];
    int len = snprintf(line, sizeof line, "AP,%02X:%02X:%02X:%02X:%02X:%02X,%d,%d,%d,", a.bssid[0], a.bssid[1],
                       a.bssid[2], a.bssid[3], a.bssid[4], a.bssid[5], ch, a.rssi, a.priv);
    for (int b = 0; b < a.ssidLen && len < (int)sizeof line - 3; b++)
      len += snprintf(line + len, sizeof line - len, "%02X", a.ssid[b]);
    emit(line);
  }
  for (int k = 0; k < nRid; k++) {
    snprintf(line, sizeof line, "RW,%02X:%02X:%02X:%02X:%02X:%02X,%d,%d", macs[k][0], macs[k][1], macs[k][2],
             macs[k][3], macs[k][4], macs[k][5], ch, rssis[k]);
    emit(line);
  }
}

// =========================================================================
// Bluetooth advertisements (passive scan: receive only)
// =========================================================================
struct BleDev {
  uint8_t mac[6];
  int8_t rssi_max;
  uint16_t count;
  bool rid;
  // identity, from the advertisement itself
  char name[17];
  uint16_t company;   // Bluetooth SIG company id from manufacturer data, 0xFFFF = none
  int16_t mfgType;    // first byte after the company id, -1 = none
  uint16_t svc[3];    // 16-bit service UUIDs (listed or service data)
  uint8_t nsvc;
};
static const int BLE_SLOTS = 192;
static BleDev bleDevs[BLE_SLOTS];
static int bleDevCount;
static uint32_t bleAdvTotal;
static portMUX_TYPE bleMux = portMUX_INITIALIZER_UNLOCKED;
static bool bleOk = false;

// Service data 0xFFFA: len, 0x16, FA FF, app code 0x0D, counter, message(s). Returns the
// offset of the AD structure or -1.
static int findRemoteIdAdv(const uint8_t *p, size_t n) {
  for (size_t i = 0; i + 1 < n;) {
    uint8_t len = p[i];
    if (len == 0 || i + 1 + len > n) break;
    if (p[i + 1] == 0x16 && len >= 3 && p[i + 2] == 0xFA && p[i + 3] == 0xFF) return (int)i;
    i += 1 + len;
  }
  return -1;
}

static void onAdvertisement(const BLEAdvertisedDevice &dev) {
    uint8_t mac[6] = {0};
    unsigned int b[6];
    if (sscanf(dev.getAddress().toString().c_str(), "%x:%x:%x:%x:%x:%x", &b[0], &b[1], &b[2], &b[3], &b[4], &b[5]) == 6)
      for (int i = 0; i < 6; i++) mac[i] = (uint8_t)b[i];
    int rssi = dev.getRSSI();
    const uint8_t *payload = dev.getPayload();
    int ridAt = findRemoteIdAdv(payload, dev.getPayloadLength());
    bool rid = ridAt >= 0;
    if (rid && payload[ridAt] >= 5 && payload[ridAt + 4] == 0x0D)
      storeRidPayload(mac, 'B', rssi, payload + ridAt + 6, payload[ridAt] - 5);

    char name[17] = {0};
    uint16_t company = 0xFFFF, svc[3];
    int16_t mfgType = -1;
    int nsvc = 0;
    size_t n = dev.getPayloadLength();
    for (size_t i = 0; i + 1 < n;) {
      uint8_t l = payload[i];
      if (l == 0 || i + 1 + l > n) break;
      uint8_t t = payload[i + 1];
      const uint8_t *d = payload + i + 2;
      int dl = l - 1;
      if ((t == 0x09 || t == 0x08) && !name[0]) memcpy(name, d, dl < 16 ? dl : 16);
      else if (t == 0xFF && dl >= 2) { company = d[0] | (d[1] << 8); if (dl >= 3) mfgType = d[2]; }
      else if (t == 0x02 || t == 0x03) { for (int j = 0; j + 1 < dl && nsvc < 3; j += 2) svc[nsvc++] = d[j] | (d[j + 1] << 8); }
      else if (t == 0x16 && dl >= 2 && nsvc < 3) svc[nsvc++] = d[0] | (d[1] << 8);
      i += 1 + l;
    }

    portENTER_CRITICAL(&bleMux);
    bleAdvTotal++;
    int k = 0;
    for (; k < bleDevCount; k++) if (memcmp(bleDevs[k].mac, mac, 6) == 0) break;
    if (k == bleDevCount && bleDevCount < BLE_SLOTS) {
      memcpy(bleDevs[k].mac, mac, 6);
      bleDevs[k].rssi_max = rssi;
      bleDevs[k].count = 0;
      bleDevs[k].rid = false;
      bleDevs[k].name[0] = 0;
      bleDevs[k].company = 0xFFFF;
      bleDevs[k].mfgType = -1;
      bleDevs[k].nsvc = 0;
      bleDevCount++;
    }
    if (k < bleDevCount) {
      if (rssi > bleDevs[k].rssi_max) bleDevs[k].rssi_max = rssi;
      if (bleDevs[k].count < 65535) bleDevs[k].count++;
      bleDevs[k].rid |= rid;
      BleDev &b = bleDevs[k];
      if (!b.name[0] && name[0]) memcpy(b.name, name, sizeof name);
      if (b.company == 0xFFFF && company != 0xFFFF) { b.company = company; b.mfgType = mfgType; }
      for (int j = 0; j < nsvc && b.nsvc < 3; j++) {
        bool have = false;
        for (int q = 0; q < b.nsvc; q++) have |= b.svc[q] == svc[j];
        if (!have) b.svc[b.nsvc++] = svc[j];
      }
    }
    portEXIT_CRITICAL(&bleMux);
}

static void setupBle() {
  if (!BLE.begin("")) return;
  BLEScan scan = BLE.getScan();
  if (!scan) return;
  scan.onResult(onAdvertisement);
  scan.setFilterDuplicates(false);  // report every advertisement, not just new devices
  scan.setActiveScan(false);        // listen only, never transmit
  scan.setInterval(100);            // ms
  scan.setWindow(99);               // ms: listening almost all the time
  bleOk = true;
}

static void listenBluetooth() {
  portENTER_CRITICAL(&bleMux);
  bleDevCount = 0;
  bleAdvTotal = 0;
  portEXIT_CRITICAL(&bleMux);

  esp_wifi_set_promiscuous(false);  // give the shared radio to Bluetooth
  BLEScan scan = BLE.getScan();
  uint32_t t0 = millis();
  scan.startBlocking(BLE_WINDOW_S * 1000);
  uint32_t window = millis() - t0;
  scan.clearResults();
  esp_wifi_set_promiscuous(true);

  BleDev *copy = (BleDev *)malloc(sizeof(BleDev) * BLE_SLOTS);  // borrowed only while reporting
  if (!copy) { emit("ERR,low memory, skipped Bluetooth report"); return; }
  portENTER_CRITICAL(&bleMux);
  int n = bleDevCount;
  uint32_t total = bleAdvTotal;
  memcpy(copy, bleDevs, sizeof(BleDev) * n);
  portEXIT_CRITICAL(&bleMux);

  char line[140];
  snprintf(line, sizeof line, "B,%lu,%lu,%d", (unsigned long)window, (unsigned long)total, n);
  emit(line);
  for (int k = 0; k < n; k++) {
    const BleDev &d = copy[k];
    snprintf(line, sizeof line, "D,%02X:%02X:%02X:%02X:%02X:%02X,%d,%u,%d", d.mac[0], d.mac[1], d.mac[2], d.mac[3],
             d.mac[4], d.mac[5], d.rssi_max, d.count, d.rid ? 1 : 0);
    emit(line);
  }
  for (int k = 0; k < n; k++) {                // identities, for devices that say anything about themselves
    const BleDev &d = copy[k];
    if (!d.name[0] && d.company == 0xFFFF && !d.nsvc) continue;
    int len = snprintf(line, sizeof line, "DI,%02X:%02X:%02X:%02X:%02X:%02X,%d,", d.mac[0], d.mac[1], d.mac[2],
                       d.mac[3], d.mac[4], d.mac[5], d.rssi_max);
    if (d.company != 0xFFFF) len += snprintf(line + len, sizeof line - len, "%04X,", d.company);
    else len += snprintf(line + len, sizeof line - len, "-,");
    if (d.mfgType >= 0) len += snprintf(line + len, sizeof line - len, "%02X,", d.mfgType);
    else len += snprintf(line + len, sizeof line - len, "-,");
    for (int q = 0; q < d.nsvc; q++) len += snprintf(line + len, sizeof line - len, q ? ";%04X" : "%04X", d.svc[q]);
    len += snprintf(line + len, sizeof line - len, ",");
    for (int b = 0; d.name[b] && b < 16 && len < (int)sizeof line - 3; b++)
      len += snprintf(line + len, sizeof line - len, "%02X", (uint8_t)d.name[b]);
    emit(line);
  }
  free(copy);
}

// =========================================================================

static void sayHello() {
  char line[64];
  if (chipOk) snprintf(line, sizeof line, "HELLO,RFSCAN,%s,cc2500=0x%02X", FW_VERSION, chipVersion);
  else snprintf(line, sizeof line, "HELLO,RFSCAN,%s,cc2500=none", FW_VERSION);
  emit(line);
}

static void radioTask(void *) {
  for (;;) {
    sayHello();  // every round (~5 s), so the PC knows the setup soon after connecting
    for (int ch = 1; ch <= 13; ch++) listenOnChannel(ch);
    if (bleOk) listenBluetooth();
    emitRidMessages();
  }
}

void setup() {
  Serial.setTxBufferSize(8192);
  Serial.begin(BAUD);
  serialLock = xSemaphoreCreateMutex();
  delay(100);
  setupChip();

  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  // Every valid packet type, but not damaged ones (FCSFAIL), which carry garbage lengths and rates.
  wifi_promiscuous_filter_t filter = {.filter_mask = WIFI_PROMIS_FILTER_MASK_MGMT | WIFI_PROMIS_FILTER_MASK_DATA |
                                                     WIFI_PROMIS_FILTER_MASK_CTRL | WIFI_PROMIS_FILTER_MASK_MISC};
  esp_wifi_set_promiscuous_filter(&filter);
  wifi_promiscuous_filter_t ctrlFilter = {.filter_mask = WIFI_PROMIS_CTRL_FILTER_MASK_ALL};
  esp_wifi_set_promiscuous_ctrl_filter(&ctrlFilter);
  esp_wifi_set_promiscuous_rx_cb(onWifiPacket);
  esp_wifi_set_promiscuous(true);
  setupBle();

  sayHello();
  xTaskCreatePinnedToCore(radioTask, "radio", 8192, nullptr, 1, nullptr, 0);
}

void loop() {
  if (chipOk) sweepChip();  // CC2500 sweeps run alongside Wi-Fi and Bluetooth listening
  else delay(1000);
}
