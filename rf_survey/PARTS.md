# RF Survey Kit: Parts List

Goal: find out why a Dronetag Scout on a crowded rooftop has short range. The kit
looks for two things:

1. **Overload from strong nearby transmitters** (two-way radio, paging, 900 MHz links,
   cellular) that can deafen the Scout even though they are on other frequencies.
2. **Noise and traffic in the Scout's own band** (2400-2483 MHz), where Bluetooth and
   Wi-Fi Remote ID are broadcast.

Prices are approximate; check current listings before ordering.

## Core kit (~$47-57)

| # | Part | Approx. price | What it does | Buying notes |
|---|------|---------------|--------------|--------------|
| 1 | **RTL-SDR Blog V4** with dipole antenna kit | ~$40 (dongle only ~$32) | Sweeps 24 MHz-1.77 GHz to find strong transmitters that can overload the Scout | Buy the genuine "RTL-SDR Blog" brand (rtl-sdr.com store or their official Amazon listing). Cheap clones drift and have worse filtering. The dipole kit is worth having: its telescopic elements tune to different bands. |
| 2 | **ESP32 dev board** (ESP32-WROOM-32 "DevKit V1" or "DevKitC") | ~$6-8 (often sold as 2-3 packs ~$15) | Runs the 2.4 GHz scanner and sends results to the PC over USB. Can also count Wi-Fi traffic per channel itself. | Get one with a USB-serial chip (CP2102 or CH340) and pin headers already soldered. |
| 3 | **CC2500 2.4 GHz transceiver module**, ideally with an SMA antenna connector (not a CC1101: that one is sub-1 GHz only) | ~$5-12 | Reads signal strength (in dBm) across 2400-2483 MHz, 1 MHz at a time. Catches *anything* in the Scout's band: microwave ovens, video links, cameras, 2.4 GHz backhaul. | **3.3 V only.** Prefer the plain module (no PA/LNA) for simpler, more honest readings. Include a 2.4 GHz antenna if it has an SMA jack. |
| 4 | Female-female jumper wires (Dupont), 10-20 cm | ~$3 | Connects the CC2500 to the ESP32 | A 40-piece ribbon covers this and future projects. |
| 5 | USB data cable for the ESP32 | $0 if you have one | | Micro-USB or USB-C depending on the board. Must be a *data* cable, not charge-only. |

**Total:** ~$55 with the RTL-SDR antenna kit, ~$47 with the dongle only.

### Cheaper alternative to the CC2500

**nRF24L01+ module** (~$3-5): covers 2400-2525 MHz (also reaches the bottom of the
2.5 GHz cellular band), but only reports "signal above about -64 dBm: yes/no" per channel.
It is fine for spotting strong interferers, not for measuring the noise floor. The CC2500
gives real dBm readings, so it is the better pick for this job.

## Worth adding later

| Part | Approx. price | Why |
|------|---------------|-----|
| USB extension cable, 1-2 m | ~$5 | Moves the RTL-SDR away from the mini PC, whose own electronics add noise. |
| 20 dB SMA attenuator | ~$8 | Next to a paging or two-way radio transmitter, the RTL-SDR itself can overload. The attenuator lets you tell real readings from overload. |
| ESP32-S3 dev board | ~$10-15 | Supports Bluetooth 5 Long Range, which the Scout also listens for, so it can pick up those Remote ID broadcasts too. |
| tinySA Ultra | ~$130 | Real handheld spectrum analyzer to 5.3 GHz. Covers the 1.77-2.4 GHz gap (mid-band cellular, 2.3 GHz WCS) that the core kit misses. |

## Not covered by this kit (and how to handle it)

- **1.77-2.4 GHz** (PCS/AWS cellular, 2.3 GHz WCS): use the FCC license lookup below, or
  add a tinySA Ultra later.
- **Microwave backhaul dishes (6-80 GHz):** no cheap receiver can measure them. They are
  narrow-beam and far from 2.4 GHz, so they rarely matter. Identify them instead: read the
  labels on the radios, and (in the US) look the site up in the FCC ULS license search or
  on AntennaSearch.com, which list the licensed frequencies at an address.

## Wiring the CC2500 to the ESP32 (for later)

| CC2500 pin | ESP32 pin |
|------------|-----------|
| VCC | 3V3 (**not** 5V) |
| GND | GND |
| SCLK / SCK | GPIO 18 |
| SO / MISO | GPIO 19 |
| SI / MOSI | GPIO 23 |
| CSn / CS | GPIO 5 |
| GDO0 | GPIO 4 (optional) |
