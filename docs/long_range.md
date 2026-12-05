# Long-range phase 2: directional antennas, diversity, and trackers

The stock omnidirectional antennas on the TX module and the aircraft RX are the
right default — they cover the whole sky so the control link never depends on
where the aircraft is. This document is for *after* you've hit the practical
range of omni and want to push kilometers. It's a range-extension layer you add
to the ground station; you never replace the omni, you add alongside it.

> **Why not just bolt a directional antenna on the TX?** A directional antenna
> concentrates energy into a narrow cone — more reach, but it goes deaf
> everywhere else. The aircraft moves all around you, so a fixed/hand-aimed
> directional will drop the link the moment the craft leaves the beam, and a
> dropped *control* link means failsafe or flyaway. The two solutions below both
> keep full-sky coverage while adding directional reach: **diversity** (let the
> system pick the best antenna) and a **tracker** (keep the beam physically
> pointed at the aircraft).

---

## 1. Diversity — the simplest upgrade

Run two antennas into a receiver that continuously picks whichever is receiving
better, moment to moment. Combine a **directional + an omni**:

- aircraft far and roughly ahead → the directional's gain carries the link
- aircraft close, overhead, or behind → the omni keeps coverage

You get the reach of a patch without losing the safety of an omni, and nothing
has to move.

| Link | Where diversity lives | Notes |
|---|---|---|
| **Video (downlink)** | Ground video RX / goggles with two antenna inputs | The common, easy win: patch + omni "true diversity" goggles. Video can afford to degrade, so this is where most people start. |
| **Control uplink (ground → air)** | The aircraft RX antennas, **not** the TX | ELRS "Gemini"/dual-antenna receivers transmit/receive on two antennas for path diversity. On the TX side, true RF diversity needs two radios; most ground setups instead add *gain* with a tracker (section 2). |
| **Telemetry/control downlink (air → ground)** | Ground module with two antennas | Where supported, patch + omni on the ground improves the air→ground direction. |

**Antenna types for the directional half:**
- **Patch** (~8–10 dBi): wide-ish beam (~60–70°), forgiving to aim, good first directional.
- **Yagi / helical** (12+ dBi): narrow beam, big reach, needs accurate pointing → pair with a tracker.

**Polarization:** match it. Linear (dipole) omnis are standard for control.
Video often uses circular polarization (LHCP/RHCP) — both ends must match hand.

---

## 2. Antenna tracker — maximum range

A tracker is a motorized pan/tilt mount that physically keeps a high-gain
directional antenna pointed at the aircraft, so the aircraft is always in the
beam no matter where it flies. This is how you use a 12+ dBi antenna safely.

```
            Aircraft GPS position (via telemetry)
                       │
   Ground station ─► Tracker controller ─► pan servo (azimuth)
   (knows home GPS,                      └► tilt servo (elevation)
    aircraft GPS,                              │
    computes bearing + elevation)        high-gain antenna ))) ─► aimed at aircraft
```

**How it aims:**
1. The aircraft sends its **GPS position** down as telemetry (ELRS telemetry, or
   a MAVLink/INAV/ArduPilot stream).
2. The tracker knows its own **home GPS** and heading.
3. It computes the **bearing** (azimuth) and **elevation angle** to the aircraft
   and drives two servos to point the antenna there.
4. It re-points a few times a second as the aircraft moves.

**What you need:**

| Part | Role | ~Cost |
|---|---|---|
| Pan/tilt mount + 2 servos (or a geared pan for heavy antennas) | Aim the antenna | $20–40 |
| Tracker controller | Reads telemetry, computes angles, drives servos | see below |
| High-gain directional antenna (Yagi/helical/patch) for the band | The reach | $20–60 |
| GPS on the aircraft + telemetry downlink | Tells the tracker where to point | (often already on the craft) |
| Compass/IMU or manual alignment for the tracker's home heading | So "north" is correct | $5 or built in |

**Controller options:**
- **An ESP32 (you have spares)** — a tracker is a natural ESP32 job: parse the
  telemetry stream, do the bearing/elevation math, output two servo PWM signals.
  This fits the UAS toolkit and could become a `tracker/` firmware folder here.
- **Open-source trackers** — e.g. the amv-open360tracker lineage and
  ArduPilot/MAVLink "antenna tracker" firmware, if the aircraft runs those stacks.
- **Commercial** — ready-made trackers exist if you'd rather buy.

**Alignment matters:** the tracker must know true north and be level, or every
bearing is off by that error. Calibrate the home heading before flying.

---

## 3. When to add each (don't over-build)

| Range goal | Setup |
|---|---|
| Normal LOS / most flying | Omni TX + omni RX (stock). Done. |
| Several km, video gets snowy first | **Video** patch + omni diversity goggles. Cheapest real upgrade. |
| Push control-link range | 900 MHz, drop packet rate (50 Hz), dual-antenna (Gemini) RX, good omni placement on the craft. |
| Extreme range, one general direction | **Tracker** with a high-gain directional on the ground, aircraft GPS telemetry feeding it. |

Add in that order. Each step assumes the previous one is solid — a tracker won't
save a link that's failing from a bad aircraft antenna or no failsafe.

---

## 4. Legal (US, amateur)

- **Part 97.215** limits model telecommand to **1 W transmitter output** — it does
  **not** limit antenna gain, so a tracked high-gain antenna is legal headroom.
  Keep the callsign label on the transmitter.
- More EIRP means more reach **and** more responsibility: fly within line of sight
  per FAA rules regardless of how far the radio can technically reach, and make
  sure the aircraft's **failsafe** (return-to-home / controlled land) is proven
  before you trust any long-range setup.

---

## 5. How this fits the UAS project

- The cockpit, bridge, and per-aircraft profiles are **unchanged** — long range is
  a ground-station RF layer, not a controller change.
- A tracker is a good future **`tracker/`** firmware target for a spare ESP32:
  telemetry in → servo angles out. If/when you build it, it lives beside
  `firmware/esp32_crsf_bridge/`.
- Diversity is mostly an antenna/receiver choice, documented here so the wiring
  and binding in the main README don't change when you add it.

---

## 6. Worked example: dual-band log-periodic (Yagi) on the ground

A cheap, effective ground-side directional: a **dual-band log-periodic** antenna
(e.g. Tupavco TP512-class), **~9 dBi**, covering **806–960 MHz and 1.7–2.5 GHz**
on an **N** connector. One antenna serves the whole fleet because its two ranges
line up with both ELRS bands:

| Antenna range | ELRS band it covers | When |
|---|---|---|
| 1.7–2.5 GHz | **2.4 GHz** (BetaFPV Micro TX) | now |
| 806–960 MHz | **900 MHz** module | when added later |

Coverage is a property of the antenna, not the module — so with only the 2.4 TX
today you use its 2.4 range, and the same antenna carries over to 900 later with
nothing to re-buy.

**Hook-up (BetaFPV Micro TX, 2.4):**
1. The module jack is **SMA**; the antenna is **N**. Get an **N-to-SMA pigtail**,
   matching genders (antenna usually N-female, module SMA-female → cable with
   N-male + SMA-male).
2. Remove the stock Moxon, fit the pigtail, screw the antenna on.
3. Mount on a tripod/mast at the ground station, point down the flight line.

**Use it right:**
- Directional → **ground side only**, aimed at the aircraft; the **aircraft RX
  stays omni**.
- **Match polarization:** for a vertical whip on the craft, mount the antenna
  with its elements vertical.
- Best as the directional half of a **diversity** pair with an omni; solo it
  suits **one-direction long-range cruising**, not flying all around yourself.

**Caveats:**
- A broadband log-periodic's "9 dBi" is a nominal/peak figure that varies across
  the range — solid directional gain on 2.4, but a purpose-built 2.4-only panel
  would edge it. Fine for extending the link in one direction, and it doubles as
  the 900 ground antenna later.
- Legal: the 9 dBi is legal headroom under **Part 97.215** (limit is 1 W TX
  output, not EIRP). Keep VLOS and a proven failsafe.
