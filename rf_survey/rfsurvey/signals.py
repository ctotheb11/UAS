"""What's on each frequency (US), whether it's open, and why not when it isn't;
and turning a sweep into a list of named signals.

  access   open       broadcast for anyone; you can hear or read it here
           undecoded  not encrypted, but this receiver or app can't turn it into something to hear or see
           mixed      some users are open, some encrypted or digital
           encrypted  scrambled; only the intended receiver can read it
           private    readable by some receivers, but US law protects it (pagers, phone bands)
  mode     how to listen: "wfm", "nfm", "am" (sound), "ism" / "adsb" (decoded data), or None
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

BIN = 100e3
LO, HI = 24e6, 1766e6
HDMI = 49.5                         # MHz
CLOCK = 28.8                        # MHz, the RTL-SDR's crystal
NOAA = [162.400, 162.425, 162.450, 162.475, 162.500, 162.525, 162.550]


@dataclass(frozen=True)
class Service:
    lo: float            # MHz
    hi: float
    kind: str
    label: str
    access: str
    mode: str | None
    why: str             # what it is, and why it can or can't be heard or seen


_CELL = ("Phone calls, texts and mobile data between phones and towers (4G LTE / 5G). Encrypted with AES or SNOW 3G, "
         "using keys in each phone's SIM, so nobody nearby can listen in or track people. US law also bars "
         "listening to cellular bands, so this app never tries.")
_PS = ("Police, fire, EMS and utilities, mostly digital P25 trunked radio. Some channels are in the clear, but many "
       "agencies encrypt (AES-256) to protect officers, victims and investigations. Digital voice sounds like a "
       "buzz here: this app plays analog FM only.")
_LMR = ("Businesses, public safety and utilities on two-way radio. Analog FM voices can be heard when somebody talks. "
        "A steady buzz means digital (DMR, NXDN, P25), which may also be encrypted to keep company or police "
        "traffic private.")
_TV = ("Broadcast television. It isn't encrypted, but a channel is 6 MHz wide and the RTL-SDR can only capture "
       "2.4 MHz at once, so it can't rebuild the picture. A USB or network ATSC TV tuner on the same antenna can.")
_NAV = "Aviation navigation beacons. Open, but made for instruments: there's nothing to hear or see."
_PAGE = ("Pagers (hospitals, on-call staff) and fixed links. Often not encrypted at all, but US law protects pager "
         "messages, so this app shows the signal and doesn't decode it.")

SERVICES = [
    Service(24.0, 26.96, "other", "Shortwave / mixed users", "open", "am", "International broadcast and utility signals."),
    Service(26.96, 27.41, "twoway", "CB radio", "open", "am", "Citizens Band: open to everyone, AM voice."),
    Service(27.41, 50.0, "twoway", "Low-band two-way radio", "open", "nfm", _LMR),
    Service(50.0, 54.0, "ham", "6 m amateur radio", "open", "nfm",
            "Amateur radio. Encryption is forbidden on amateur bands, so everything here is open."),
    Service(54.0, 72.0, "tv", "TV channels 2-4", "undecoded", None, _TV),
    Service(72.0, 76.0, "other", "RC model control", "undecoded", None,
            "Older radio-control sets. Open, but it's servo positions, not sound."),
    Service(76.0, 88.0, "tv", "TV channels 5-6", "undecoded", None, _TV),
    Service(88.0, 108.0, "fm", "FM radio", "open", "wfm",
            "Broadcast radio, meant for everyone. The station's name and song text are sent along with it (RDS)."),
    Service(108.0, 118.0, "air", "Aviation navigation (VOR / ILS)", "undecoded", None, _NAV),
    Service(118.0, 137.0, "air", "Aircraft voice", "open", "am",
            "Pilots and air traffic control, in plain AM so that every aircraft can hear every other. Quiet until "
            "somebody talks."),
    Service(137.0, 138.0, "sat", "Weather satellites", "undecoded", None,
            "Open image downlinks, only during a satellite pass; they need their own decoder."),
    Service(138.0, 144.0, "mil", "Military / government", "mixed", "nfm",
            "Government users. Some plain FM, mostly digital and encrypted (AES) for security."),
    Service(144.0, 148.0, "ham", "2 m amateur radio", "open", "nfm",
            "Amateur radio. Encryption is forbidden on amateur bands, so everything here is open."),
    Service(148.0, 150.8, "mil", "Government / Civil Air Patrol", "mixed", "nfm",
            "Government users. Some plain FM, some digital and encrypted."),
    Service(150.8, 156.0, "twoway", "VHF two-way radio", "mixed", "nfm", _LMR),
    Service(156.0, 162.0, "marine", "Marine VHF / two-way", "open", "nfm",
            "Ship radio near water; inland, railroads and businesses. Analog FM is open."),
    Service(162.0, 162.39, "twoway", "Government two-way", "mixed", "nfm", _LMR),
    Service(162.39, 162.56, "weather", "NOAA weather radio", "open", "nfm",
            "The National Weather Service's 24-hour spoken forecast and warnings, for everyone."),
    Service(162.56, 174.0, "twoway", "Government two-way", "mixed", "nfm", _LMR),
    Service(174.0, 216.0, "tv", "TV channels 7-13", "undecoded", None, _TV),
    Service(216.0, 222.0, "data", "Telemetry / positive train control", "undecoded", None,
            "Data links, including train safety systems. Machine data, with no public decoder here."),
    Service(222.0, 225.0, "ham", "1.25 m amateur radio", "open", "nfm",
            "Amateur radio. Encryption is forbidden on amateur bands, so everything here is open."),
    Service(225.0, 400.0, "mil", "Military aviation", "mixed", "am",
            "Military aircraft. Training and air traffic control are often plain AM; tactical traffic is encrypted or "
            "frequency-hopping (HAVE QUICK / SATURN) so opponents can't follow."),
    Service(400.0, 420.0, "mil", "Government / weather balloons", "mixed", "nfm",
            "Federal agencies, mostly digital P25 and often encrypted (AES); also weather balloons."),
    Service(420.0, 433.05, "ham", "70 cm amateur radio", "open", "nfm",
            "Amateur radio. Encryption is forbidden on amateur bands, so everything here is open."),
    Service(433.05, 434.79, "sensor", "433 MHz sensors and remotes", "open", "ism",
            "Weather stations, doorbells, tire sensors, remotes. Most broadcast in the open and are decoded here by "
            "name. Car keys use rolling codes: you see that one was pressed, but it can't be reused."),
    Service(434.79, 450.0, "ham", "70 cm amateur radio", "open", "nfm",
            "Amateur radio. Encryption is forbidden on amateur bands, so everything here is open."),
    Service(450.0, 470.0, "twoway", "UHF two-way radio (incl. FRS / GMRS)", "mixed", "nfm", _LMR),
    Service(470.0, 608.0, "tv", "TV channels 14-36", "undecoded", None, _TV),
    Service(608.0, 617.0, "other", "Wireless mics / radio astronomy", "undecoded", None,
            "Medical telemetry, wireless microphones, and a quiet zone for astronomy."),
    Service(617.0, 652.0, "cell", "Cellular 600 MHz (towers)", "encrypted", None, _CELL),
    Service(652.0, 663.0, "other", "600 MHz guard band / wireless mics", "undecoded", None, "Mostly empty by design."),
    Service(663.0, 698.0, "cell", "Cellular 600 MHz (phones)", "encrypted", None, _CELL),
    Service(698.0, 758.0, "cell", "Cellular 700 MHz", "encrypted", None, _CELL),
    Service(758.0, 768.0, "cell", "FirstNet (first-responder cellular)", "encrypted", None, _CELL),
    Service(768.0, 776.0, "safety", "700 MHz public safety", "mixed", "nfm", _PS),
    Service(776.0, 798.0, "cell", "Cellular 700 MHz (phones)", "encrypted", None, _CELL),
    Service(798.0, 806.0, "safety", "700 MHz public safety", "mixed", "nfm", _PS),
    Service(806.0, 817.0, "safety", "800 MHz public safety (radios)", "mixed", "nfm", _PS),
    Service(817.0, 824.0, "cell", "Cellular 800 MHz (phones)", "encrypted", None, _CELL),
    Service(824.0, 849.0, "cell", "Cellular 850 MHz (phones)", "encrypted", None, _CELL),
    Service(849.0, 851.0, "data", "Aircraft Wi-Fi uplink", "encrypted", None,
            "Internet for aircraft cabins. Encrypted, like any internet provider's link."),
    Service(851.0, 862.0, "safety", "800 MHz public safety (towers)", "mixed", "nfm", _PS),
    Service(862.0, 894.0, "cell", "Cellular 850 MHz (towers)", "encrypted", None, _CELL),
    Service(894.0, 902.0, "data", "900 MHz business data", "encrypted", None,
            "Utilities' private LTE and aircraft internet. Encrypted to protect the grid and customers."),
    Service(902.0, 928.0, "sensor", "915 MHz sensors, meters, RC links", "mixed", "ism",
            "Shared band. Simple sensors are open and decoded here by name. Smart meters, LoRaWAN and RC links (ELRS, "
            "Crossfire) hop between frequencies; meters and LoRaWAN encrypt their readings (AES-128) for privacy."),
    Service(928.0, 960.0, "paging", "Pagers and fixed links", "private", None, _PAGE),
    Service(960.0, 1085.0, "air", "Aviation navigation (DME)", "undecoded", None, _NAV),
    Service(1085.0, 1095.0, "adsb", "Aircraft positions (ADS-B 1090)", "open", "adsb",
            "Every airliner broadcasts its flight number, position, height and speed, unencrypted, so that other "
            "aircraft and controllers can see it."),
    Service(1095.0, 1215.0, "air", "Aviation navigation (DME / TACAN)", "undecoded", None, _NAV),
    Service(1215.0, 1240.0, "gps", "GPS L2", "mixed", None,
            "Satellite timing. The civil signal is open; the military code (P(Y) / M) is encrypted so it can't be "
            "faked."),
    Service(1240.0, 1300.0, "video", "1.2 GHz amateur / analog video", "undecoded", None,
            "Amateur radio and analog FPV video. Analog video is open, but it needs a 1.2 GHz video receiver: the "
            "signal is wider than the RTL-SDR can capture."),
    Service(1300.0, 1390.0, "other", "Long-range radar", "undecoded", None, "Radar pulses: nothing to decode."),
    Service(1390.0, 1525.0, "data", "Telemetry / fixed links", "undecoded", None,
            "Flight-test telemetry and data links; formats aren't public."),
    Service(1525.0, 1559.0, "sat", "Satellite downlinks (Inmarsat)", "mixed", None,
            "Ship and aircraft satellite links. Needs a dish or patch antenna and its own decoder."),
    Service(1559.0, 1610.0, "gps", "GPS / GNSS", "mixed", None,
            "Satellite timing, far below the noise here. The civil signal is open; the military code is encrypted so "
            "it can't be faked. A strong signal here would be interference."),
    Service(1610.0, 1627.0, "sat", "Satellite phones", "encrypted", None,
            "Iridium and Globalstar handsets. Calls are private and scrambled, like any phone call."),
    Service(1627.0, 1710.0, "sat", "Satellite / weather satellites", "undecoded", None,
            "Weather-satellite images are open but need a dish; the rest is satellite data."),
    Service(1710.0, 1780.0, "cell", "Cellular 1.7 GHz (phones)", "encrypted", None, _CELL),
]

WIFI_WHY = {
    True: ("Encrypted with WPA2 / WPA3 (AES), using a key made from the Wi-Fi password, so that only people on the "
           "network can read its traffic. The name, address and channel are sent in the open so devices can find it."),
    False: ("This network has no password, so its radio link isn't encrypted. Most websites and apps still encrypt "
            "their own data (HTTPS). Reading other people's traffic isn't allowed, so the app only lists it."),
}
BLE_WHY = ("What you see is the device's advertisement, sent in the open so others can find it. Once two devices pair, "
           "their connection is encrypted (AES-128) to keep calls, music and data private. Most phones and watches "
           "also change address every ~15 minutes so they can't be followed.")


def service_at(mhz: float) -> Service:
    for s in SERVICES:
        if s.lo <= mhz < s.hi:
            return s
    return Service(0, 1e6, "other", "Unknown", "undecoded", None, "Not a band this app knows.")


def audio_mode(mhz: float) -> str | None:
    """The listening mode when this frequency may be heard here, else None."""
    m = service_at(mhz).mode
    return m if m in ("wfm", "nfm", "am") else None


def may_record(mhz: float) -> bool:
    return service_at(mhz).access not in ("encrypted", "private")


def spot(mhz: float) -> dict:
    """A place on the dial where nothing has been heard, described like a signal so it can be opened."""
    s = service_at(mhz)
    if s.kind == "fm":                                # stations sit on odd tenths
        mhz = min(107.9, max(88.1, round(round((mhz - 0.1) * 5) / 5 + 0.1, 1)))
    mode = s.mode
    if mode == "ism" and min(abs(mhz - 433.92), abs(mhz - 914.9)) > 0.6:
        mode = None                                   # the sensor decoder stays on its own frequency: show this one
    return dict(freq_mhz=round(mhz, 4), width_mhz=0.0, above_floor_db=None, kind=s.kind, what=s.label, access=s.access,
                mode=mode, name="")


def may_listen(mhz: float, width_mhz: float = 0.0) -> bool:
    """False when any part of the chosen band is private (cellular, pagers...). Bands are far wider than a
    selection can be, so both ends and the middle cover it."""
    return all(may_record(mhz + k * width_mhz / 2) for k in (-1, 0, 1))


def tv_channels():
    for ch in range(2, 37):
        lo = (54 + (ch - 2) * 6 if ch <= 4 else 76 + (ch - 5) * 6 if ch <= 6 else
              174 + (ch - 7) * 6 if ch <= 13 else 470 + (ch - 14) * 6)
        yield ch, float(lo)


def local_floor(avg: np.ndarray) -> np.ndarray:
    """Noise around each bin: the 20th percentile within +/-25 MHz, never below the overall floor."""
    if not len(avg):
        return avg
    base = float(np.median(avg))
    step, half = 20, 250
    out = np.empty(len(avg))
    for i in range(0, len(avg), step):
        out[i:i + step] = max(base, float(np.percentile(avg[max(0, i - half):i + half + 1:4], 20)))
    return out


def _raster(mhz: float) -> float:
    """The channel a measured carrier belongs to."""
    if 118 <= mhz < 137:
        return round(mhz * 40) / 40                # 25 kHz steps
    if 162.39 <= mhz < 162.56:
        return min(NOAA, key=lambda f: abs(f - mhz))
    return round(mhz * 400) / 400 if mhz < 960 else round(mhz, 2)      # 2.5 kHz


def find_signals(avg: np.ndarray, peak: np.ndarray, exact: np.ndarray, lo_hz: float = LO,
                 bin_hz: float = BIN) -> list[dict]:
    """Named signals in a sweep. avg / peak: dB per bin (NaN = not swept yet); exact: MHz of the
    strongest carrier inside each bin."""
    have = ~np.isnan(avg)
    if have.sum() < 20:
        return []
    fill = float(np.nanmedian(avg))
    a, p = np.where(have, avg, fill), np.where(have, peak, fill)
    floor = local_floor(a)
    above, top = a - floor, p - floor
    n = len(a)
    idx = lambda mhz: int(round((mhz * 1e6 - lo_hz) / bin_hz))
    used = np.zeros(n, bool)
    out: list[dict] = []

    def add(mhz, width, snr, i0, i1, **extra):
        s = service_at(mhz)
        out.append(dict(freq_mhz=round(mhz, 4), width_mhz=round(width, 3), above_floor_db=round(float(snr), 1),
                        kind=s.kind, what=s.label, access=s.access, mode=s.mode, name="", **extra))
        used[max(0, i0):i1] = True

    # FM stations: 200 kHz channels on odd tenths
    chans = [(88.1 + 0.2 * k) for k in range(100)]
    lv = []
    for f in chans:
        i = idx(f) - 1
        lv.append(above[i:i + 2].mean() if 0 <= i < n - 1 and have[i:i + 2].all() else -99)
    for k, f in enumerate(chans):
        if lv[k] >= 9 and lv[k] >= max(lv[k - 1] if k else -99, lv[k + 1] if k < 99 else -99):
            add(round(f, 1), 0.2, lv[k], idx(f) - 1, idx(f) + 1)
    i0, i1 = idx(88), idx(108)
    used[max(0, i0):max(0, i1)] = True

    # TV: 6 MHz of flat signal with the ATSC pilot 310 kHz above the bottom edge
    for ch, f in tv_channels():
        i, j = idx(f), idx(f + 6)
        if i < 0 or j > n or not have[i:j].all():
            continue
        body = a[i + 5:j - 5]
        level = float(np.median(body) - np.median(floor[i:j]))
        pilot = float(a[i + 2:i + 5].max() - np.median(body))
        ragged = float(np.percentile(body, 90) - np.percentile(body, 10))
        if level >= 5 and ragged < 9 and (pilot >= 3 or level >= 14):
            add(f + 3, 6.0, level, i, j, channel=ch, pilot=pilot >= 3)
            out[-1]["what"] = f"TV channel {ch} (over the air)"

    # everything else: runs of bins well above the noise around them
    hot = (top >= 12) & have & ~used
    runs, start, last = [], None, None
    for i in np.nonzero(hot)[0]:
        if start is None:
            start = i
        elif i - last > 3 or service_at((lo_hz + i * bin_hz) / 1e6) != service_at((lo_hz + last * bin_hz) / 1e6):
            runs.append((start, last))
            start = i
        last = i
    if start is not None:
        runs.append((start, last))
    for i, j in runs:
        k = i + int(np.argmax(p[i:j + 1]))
        width = (j - i + 1) * bin_hz / 1e6
        if width <= 0.3:
            f = _raster(float(exact[k]))
            width = min(width, 0.025 if f < 960 else width)
        else:
            f = (lo_hz + (i + j + 1) / 2 * bin_hz) / 1e6
        s = service_at(f)
        if s.kind == "tv" and width >= 1:
            continue                                  # the ragged edge of a channel already listed, or noise
        if f > 300 and width < 0.3 and abs(float(exact[k]) / CLOCK - round(float(exact[k]) / CLOCK)) * CLOCK < 0.08:
            continue                                  # a harmonic of the dongle's own crystal, not on the air
        add(f, width, top[k], i, j + 1)
        if s.kind in ("video", "adsb") and width < 2:
            out[-1].update(kind="other", what="Steady narrow signal (likely interference from electronics)", mode=None,
                           access="undecoded", why="Too narrow to be what normally uses this band.")
        if s.kind == "tv":
            out[-1].update(kind="other", what="Narrow signal in the TV band (wireless mic or interference)",
                           mode="nfm", access="open",
                           why="Wireless microphones share the TV band. Most are plain FM; digital ones may be "
                               "encrypted. A steady tone with no voice is interference.")
    # a row of steady tones at multiples of 49.5 MHz is a nearby 1080p HDMI / monitor cable (148.5 MHz clock)
    tones = [s for s in out if s["width_mhz"] < 0.3 and s["kind"] not in ("fm", "tv") and
             abs(s["freq_mhz"] - round(s["freq_mhz"] / HDMI) * HDMI) < 0.07]
    if len(tones) >= 4:
        for s in tones:
            s.update(kind="other", what="Probably a monitor / HDMI cable near the antenna", access="open", mode=None,
                     why="Interference, not a broadcast: steady tones at every multiple of 49.5 MHz match the clock of "
                         "a 1080p monitor cable. Moving the antenna away from the screen and PC weakens them.")
    for s in out:
        s["key"] = f"sig:{s['freq_mhz']:.3f}"
    return sorted(out, key=lambda s: s["freq_mhz"])
