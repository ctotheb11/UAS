# Rooftop RF Survey for Dronetag Scout sites

Checks whether a rooftop has enough radio activity to cut a Dronetag Scout's
detection range. You run a short survey where the Scout is (or will be) mounted
and get a report with a green / amber / red verdict.

## Roadmap

| Phase | Hardware | Finds | Status |
|-------|----------|-------|--------|
| 1 | Mini PC's built-in Wi-Fi + Bluetooth | Crowded Wi-Fi and Bluetooth in the Scout's 2.4 GHz band, Wi-Fi sitting on the Remote ID channels, Remote ID drones heard | **Built** |
| 2 | RTL-SDR Blog V4 | Strong transmitters 24 MHz-1.77 GHz (two-way radio, paging, 900 MHz links, cellular) that can overload the Scout | **Built**, tested with simulated data; needs a real-dongle test |
| 3a | ESP32 on its own | Wi-Fi traffic per channel (time carrying packets), continuous Bluetooth listening, Remote ID | **Built** |
| 3b | ESP32 + CC2500 | Raw signal level across 2400-2483 MHz: catches non-Wi-Fi interference (video links, microwave ovens, cameras, 2.4 GHz backhaul) | **Built**, waiting for the CC2500 to test |

See [PARTS.md](PARTS.md) for the shopping list.

## Connecting the hardware

Each receiver has its **own USB cable** to the mini PC. The CC2500 has no USB: it plugs
into the ESP32, and the ESP32 passes its readings to the PC.

```
              USB extension (1-2 m)
Mini PC ──USB────────────────────── RTL-SDR dongle ── antenna
   │
   └────USB cable ── ESP32 board ══ 7 jumper wires ══ CC2500 module ── antenna
   (built-in Wi-Fi + Bluetooth are inside the PC)
```

- You need **two free USB ports**. If you run short, use a small *powered* USB hub.
- Every survey looks for both add-ons automatically. Anything not plugged in is shown as
  "not plugged in" and skipped, so the shortcut works with any combination.
- `python -m rfsurvey check` shows what's detected.

### RTL-SDR setup (once)

1. Plug in the dongle.
2. Run **Zadig** (zadig.akeo.ie): Options > List All Devices, pick the dongle (**"NESDR SMArt v5"** or
   **"Bulk-In, Interface (Interface 0)"**; USB ID **0BDA 2838**), choose **WinUSB**, click
   **Install Driver** (or **Replace Driver**).
3. Unzip the rtl_433 Windows release into `tools/rtl_433` (see "Software to install" below).
4. Run `python -m rfsurvey check`: it should say "RTL-SDR software: OK".

If readings look odd right next to a very strong transmitter, the dongle itself may be
overloading: lower the gain (`--sdr-gain 10`) or add the 20 dB attenuator.

### ESP32 setup (once)

The ESP32 is useful on its own and better with a CC2500 wired on:

- **On its own:** counts every Wi-Fi packet on channels 1-13 (how busy each channel really is,
  not just how many networks exist) and listens to Bluetooth continuously (hears far more than
  Windows). Both flag drone Remote ID, and from firmware 2.2 the ESP32 also passes on the Remote ID
  messages themselves (`RM` lines), so the UAS Ground Station's DETECT tab can show each drone's ID,
  position, height, speed and pilot location. Firmware 2.3 adds identities: Wi-Fi network names per
  channel (`AP`), the top airtime users per channel (`WT`) and what each Bluetooth device says about
  itself (`DI`: manufacturer, service types, name), shown on the ground station's IDENTIFY tab.
- **With a CC2500:** also measures raw signal level across 2400-2483 MHz, which catches non-Wi-Fi
  interference such as video links and cameras.

1. (Optional) Wire the CC2500 to the ESP32 using the table in [PARTS.md](PARTS.md). **3.3 V only.**
2. Install **Arduino IDE 2**, then in Boards Manager install **"esp32 by Espressif Systems"**.
3. Open `firmware/esp32_scanner/esp32_scanner.ino`. Pick the board **"ESP32 Dev Module"**, its
   COM port, and **Tools > Partition Scheme > "Huge APP"** (Wi-Fi + Bluetooth don't fit otherwise).
   Click **Upload**.
4. Open Tools > Serial Monitor at **460800** baud. You should see `HELLO,RFSCAN,2.0,cc2500=...`
   then lines starting with `W,` (Wi-Fi), `B,`/`D,` (Bluetooth) and, with a CC2500, `S,`.
   `cc2500=none` means no CC2500 was found: fine if none is wired, a wiring problem if one is.
5. Close the Serial Monitor (only one program can use the port), then run `python -m rfsurvey check`.

The ESP32 only listens: it never transmits, so it doesn't disturb the measurements.

Options if needed: `--scanner-port COM5` to pick the port, `--no-scanner` / `--no-sdr` to skip one.

## Software to install on the mini PC

### Needed now (phase 1)

1. **Python 3** from python.org. In the installer, tick **"Add python.exe to PATH"**.
2. The Python package used by this tool. From this folder, run:
   ```
   python -m pip install -r requirements.txt
   ```
3. **Turn on Location services.** Windows blocks Wi-Fi scanning without it:
   Settings > Privacy & security > Location > turn on **Location services** and
   **Let desktop apps access your location**.
4. Make sure **Bluetooth is on** (Settings > Bluetooth & devices).

### For the RTL-SDR (phase 2)

5. **Zadig** (zadig.akeo.ie): switches the dongle to the WinUSB driver so SDR software can use it.
6. **rtl_433 Windows release** (github.com/merbanan/rtl_433, Releases page), unzipped into
   `tools/rtl_433`: its `librtlsdr.dll` runs the sweep (`rfsurvey/pysweep.py`). If `rtl_power.exe`
   is in `tools/` it is used instead, but Windows Smart App Control blocks the unsigned copy in the
   RTL-SDR Blog release. Leave Smart App Control on.
7. **SDR++** (github.com/AlexandreRouma/SDRPlusPlus): free program with a live waterfall
   display. Handy for looking at a suspicious signal by eye and identifying it.

### For the ESP32 + CC2500 (phase 3)

8. **Arduino IDE 2** (arduino.cc) plus the **"esp32 by Espressif Systems"** board package
   (install it from the IDE's Boards Manager).
9. **USB-serial driver** for your ESP32 board: **CP210x** (Silicon Labs) or **CH340** (WCH),
   depending on the chip printed on the board. Windows 11 often installs it automatically.

### Nice to have

10. **App Installer (winget)** from the Microsoft Store. It is missing on this PC; with it,
    most of the above installs with one command each.
11. **Git**, to keep versions of this tool and your survey results.
12. **Visual Studio Code**, if you want to edit the code or thresholds.
13. On your phone: Dronetag's **Drone Scanner** app (or OpenDroneID OSM on Android), to
    cross-check that a test drone's Remote ID is being broadcast.

**Not useful here:** Wireshark. The Intel Wi-Fi card can't capture raw Wi-Fi traffic on Windows.

## Usage

### Easiest: the desktop shortcut

Double-click **RF Survey** on the desktop. A black window opens and asks for the site
name; type it and press Enter. Your browser then opens the live dashboard, which updates
every 2 seconds. Press **Stop & save** on the page when you're done; the report is saved
in the `surveys` folder. Then close the black window.

The shortcut runs `Start RF Survey.bat` in `Documents\RF Survey`, which runs
`python -m rfsurvey live`.

### From a terminal

Live dashboard (runs until you press Stop & save):

```
python -m rfsurvey live --site "Main St roof NE corner"
```

First check that scanning works:

```
python -m rfsurvey check
```

Survey a site (2 minutes by default). Put the PC where the Scout is or will be mounted:

```
python -m rfsurvey survey --site "Main St roof NE corner" --open
```

Each survey saves a `.json` (raw data) and `.html` (report) in `surveys/`.

Compare a site against a known-good rooftop:

```
python -m rfsurvey survey --site "Oak Ave roof" --baseline surveys/20261119-101500_good-roof.json --open
```

Rebuild a report (e.g. after changing thresholds):

```
python -m rfsurvey report surveys/20261119-101500_good-roof.json --open
```

Options: `--duration SECONDS`, `--note "text"`, `--no-wifi`, `--no-ble`, `--out FOLDER`.

## Field procedure

1. **Survey a good site first.** Pick a rooftop where your Scout has the range you expect.
   That survey becomes your baseline.
2. **Survey the bad site** at the exact Scout position, with `--baseline` pointing at the good one.
3. **Survey 2-3 alternative positions** on the same roof: farther from the antenna cluster,
   lower, or with a parapet wall between the Scout and the antennas.
4. **Fly a test drone** at a known distance during one survey. The Remote ID rows show
   whether the PC heard it, which is a quick sanity check.
5. Tune the thresholds in `rfsurvey/analyze.py` once you see which numbers separate good
   sites from bad ones.

## What the verdict does and doesn't mean

- With only the PC's radios, a survey measures Wi-Fi and Bluetooth **traffic**. A green
  result then doesn't rule out other transmitters; the report says what wasn't measured.
- Disconnect the PC from Wi-Fi before surveying (leave Wi-Fi turned on). The report and
  live page warn you if it's still connected.
- The PC's antennas are not the Scout's antennas, so readings are relative. Comparing
  sites with the same PC is what makes them meaningful.
- Windows reports Bluetooth legacy advertising only, so Bluetooth 5 Long Range Remote ID
  won't show up in the Remote ID count.

## Tests

```
python -m unittest discover -s tests
```
