"""Tests for the ground station pieces that don't need hardware.

Run from the repo root:  python -m pytest -q tests
"""

import os
import socket
import struct
import sys
import threading
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "rf_survey"))

from cockpit.model import load_models, Model, Rates                      # noqa: E402
from cockpit.inputengine import InputEngine                                # noqa: E402
from cockpit.backends import make_backend, serial_port_of                  # noqa: E402
from rfsurvey.remoteid import decode_message, RemoteIdTracker              # noqa: E402
from rfsurvey.scanner import ScannerCollector                              # noqa: E402
from station.adsb import AdsbClient                                        # noqa: E402
from station.ui import distance_bearing                                    # noqa: E402


# ---------------------------------------------------------------- Remote ID
def location_msg(lat, lon, height_m, speed_ms=10.0, heading=90, status=2):
    ew = 0x02 if heading >= 180 else 0
    flags = (status << 4) | ew
    return (bytes([0x12, flags, heading % 180, int(speed_ms / 0.25), 4])
            + struct.pack("<ii", int(lat * 1e7), int(lon * 1e7))
            + struct.pack("<HHH", int((height_m + 1000) * 2), int((height_m + 1000) * 2), int((height_m + 1000) * 2))
            + bytes(6))


def basic_id(uas_id="1581F5FJD2290012345"):
    return bytes([0x02, 0x12]) + uas_id.encode().ljust(20, b"\0") + bytes(3)


def system_msg(lat, lon):
    return bytes([0x42, 0x01]) + struct.pack("<ii", int(lat * 1e7), int(lon * 1e7)) + bytes(15)


def test_decode_location():
    m = decode_message(location_msg(40.7128, -74.006, 55.5, speed_ms=12.5, heading=270))
    assert m["type"] == 1 and m["status"] == "airborne"
    assert m["lat"] == pytest.approx(40.7128) and m["lon"] == pytest.approx(-74.006)
    assert m["height_m"] == 55.5 and m["speed_ms"] == 12.5 and m["heading_deg"] == 270


def test_decode_basic_id_and_operator():
    b = decode_message(basic_id())
    assert b["uas_id"] == "1581F5FJD2290012345" and b["id_type"] == "serial number"
    assert b["ua_type"] == "multirotor/helicopter"
    s = decode_message(system_msg(40.71, -74.0))
    assert s["operator_lat"] == pytest.approx(40.71)
    op = decode_message(bytes([0x52, 0]) + b"FIN87astrdge12k8".ljust(20, b"\0") + bytes(3))
    assert op["operator_id"] == "FIN87astrdge12k8"


def test_distance_from_strength(tmp_path):
    from station import ranging
    from station.state import UiState
    near, far = ranging.feet(-59, "ble"), ranging.feet(-90, "ble")
    assert near[0] < 3.3 < near[1] and far[0] > near[1]                  # weaker = farther
    known = ranging.feet(-79, "ble", at_3ft=-59)
    guess = ranging.feet(-79, "ble")
    assert guess[0] < known[0] and known[1] < guess[1]                    # measuring narrows it
    assert known[0] < 14 and known[1] > 32.8                              # 20 dB: 33 ft in the open, 14 through rooms
    assert ranging.words((0.4, 3)) == "under 4 ft" and ranging.words((12, 47)) == "10-45 ft"
    assert ranging.steady([(99, -60), (99.5, -90), (100, -62), (10, -20)], -50, now=100) == -62
    s = UiState(str(tmp_path / "s.yaml"))
    s.set_3ft("ble:AA", -55)
    s.save()
    assert UiState(str(tmp_path / "s.yaml"))["at_3ft"] == {"ble:AA": -55.0}
    s.set_3ft("ble:AA", None)
    assert s["at_3ft"] == {}
    assert UiState(str(tmp_path / "none.yaml"))["at_3ft"] == {}           # nothing leaks into the defaults


def test_tracker_merges_wifi_and_bluetooth_and_expires():
    t = RemoteIdTracker()
    t.feed("B", "AA:AA:AA:AA:AA:01", -70, basic_id().hex(), now=100)
    t.feed("B", "AA:AA:AA:AA:AA:01", -70, location_msg(40.0, -75.0, 30).hex(), now=100)
    t.feed("W", "BB:BB:BB:BB:BB:02", -55, basic_id().hex(), now=101)
    t.feed("W", "BB:BB:BB:BB:BB:02", -55, location_msg(40.001, -75.0, 32).hex(), now=101)
    ds = t.drones(now=102)
    assert len(ds) == 1
    d = ds[0]
    assert d["links"] == ["Bluetooth", "Wi-Fi"] and d["rssi"] == -55
    assert d["lat"] == pytest.approx(40.001) and d["height_m"] == 32
    assert t.drones(now=200) == []


def test_no_position_keeps_last_good_one():
    t = RemoteIdTracker()
    t.feed("B", "M", -60, location_msg(40.0, -75.0, 10).hex(), now=1)
    t.feed("B", "M", -60, location_msg(0, 0, 10).hex(), now=2)     # 0,0 = no fix
    assert t.drones(now=3)[0]["lat"] == pytest.approx(40.0)


def test_scanner_parses_rm_lines():
    c = ScannerCollector()
    assert c.feed_line("RM,W,11:22:33:44:55:66,-48," + location_msg(51.5, -0.12, 80).hex().upper())
    assert c.feed_line("RM,W,11:22:33:44:55:66,-48," + basic_id("DRONE1").hex())
    d = c.remote_id.drones()[0]
    assert d["uas_id"] == "DRONE1" and d["lat"] == pytest.approx(51.5) and d["link"] == "Wi-Fi"


def test_scanner_skips_flight_ports(monkeypatch):
    import rfsurvey.scanner as sc
    monkeypatch.setattr(sc, "candidate_ports", lambda: [("COM4", "CP210x")])
    c = ScannerCollector(exclude_ports=lambda: {"com4"})
    with pytest.raises(sc.ScannerNotFound):
        c._open(attempts=1)


# ---------------------------------------------------------------- ADS-B
def test_adsb_sbs_parsing():
    a = AdsbClient.__new__(AdsbClient)
    a.lock, a._ac, a.messages = threading.Lock(), {}, 0
    assert a.feed_line("MSG,1,1,1,ABC123,1,,,,,UAL12   ,,,,,,,,,,,", now=10)
    assert a.feed_line("MSG,3,1,1,ABC123,1,,,,,,3500,,,40.5,-74.2,,,0,0,0,0", now=11)
    assert a.feed_line("MSG,4,1,1,ABC123,1,,,,,,,140,270,,,-512,,0,0,0,0", now=11)
    assert not a.feed_line("garbage")
    ac = a.aircraft(now=12)[0]
    assert ac["callsign"] == "UAL12" and ac["alt_ft"] == 3500 and ac["lat"] == 40.5 and ac["track"] == 270
    assert a.aircraft(now=100) == []


def test_distance_bearing():
    d, b = distance_bearing(40.0, -75.0, 40.01, -75.0)
    assert d == pytest.approx(1113, rel=0.01) and b == pytest.approx(0, abs=0.5)
    d, b = distance_bearing(40.0, -75.0, 40.0, -74.99)
    assert b == pytest.approx(90, abs=0.5)


# ---------------------------------------------------------------- flying
def model(**kw):
    base = dict(key="t", name="t", backend="dummy", channel_map={"roll": 1, "pitch": 2, "throttle": 3, "yaw": 4,
                                                                 "arm": 5}, rates=Rates(expo=0.0))
    base.update(kw)
    return Model(**base)


def test_profiles_load_with_new_aircraft():
    models, order, active = load_models()
    assert {"tello", "ardupilot", "px4"} <= set(order)
    assert models["tello"].throttle_style == "centered"
    ports = {serial_port_of(m.backend, m.backend_opts) for m in models.values()} - {None}
    assert "COM5" in ports          # ArduPilot radio port: the RF scanner must never open it


def test_latched_throttle_safety():
    e = InputEngine(model())
    e.update(1.0, {"throttle_up"})
    assert e.channels_us()[2] == 1000                   # disarmed: forced idle
    assert "blocked" in e.toggle_arm()                  # throttle up: no arming
    e.throttle_cut()
    assert e.toggle_arm() == "ARMED"


def test_centered_throttle_holds_and_springs_back():
    e = InputEngine(model(throttle_style="centered"))
    assert e.channels_us()[2] == 1500                   # hold height while disarmed
    assert e.toggle_arm() == "ARMED"
    for _ in range(30):
        e.update(0.05, {"throttle_up"})
    assert e.channels_us()[2] == 2000                   # climb
    for _ in range(30):
        e.update(0.05, set())
    assert e.channels_us()[2] == 1500                   # released: hold


def test_sticks_override_keys():
    e = InputEngine(model())
    e.toggle_arm()
    e.update(0.1, {"roll_left"}, {"roll": 0.5, "throttle": 0.25})
    ch = e.channels_us()
    assert ch[0] == 1750 and ch[2] == 1250


# ---------------------------------------------------------------- backends
def test_mavlink_backend_against_fake_vehicle():
    from pymavlink import mavutil
    port = 14562
    be = make_backend("mavlink", connection=f"udpin:127.0.0.1:{port}", flavor="ardupilot", rate_hz=50)
    be.connect()
    from pymavlink.dialects.v20 import ardupilotmega as apm
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)       # the "drone", on its own port
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.05)

    class Out:
        def write(self, b):
            sock.sendto(b, ("127.0.0.1", port))
    veh = type("Veh", (), {})()
    veh.mav = apm.MAVLink(Out(), srcSystem=1, srcComponent=1)
    got = {"rc": None, "arm": None}
    stop = threading.Event()

    def vehicle():
        last = 0
        while not stop.is_set():
            if time.time() - last > 0.2:
                last = time.time()
                veh.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_QUADROTOR, mavutil.mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
                                       mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED if got["arm"] else 0, 0, 4)
                veh.mav.global_position_int_send(0, int(40.1e7), int(-75.2e7), 0, 12000, 0, 0, 0, 9000)
                veh.mav.sys_status_send(0, 0, 0, 0, 15800, 0, 77, 0, 0, 0, 0, 0, 0)
            try:
                data = sock.recv(4096)
            except OSError:
                continue
            for m in veh.mav.parse_buffer(data) or []:
                if m.get_type() == "RC_CHANNELS_OVERRIDE":
                    got["rc"] = (m.chan1_raw, m.chan3_raw)
                elif m.get_type() == "COMMAND_LONG" and m.command == 400:
                    got["arm"] = m.param1 == 1
    th = threading.Thread(target=vehicle, daemon=True)
    th.start()
    try:
        deadline = time.time() + 8
        ch = [1500] * 16
        ch[0], ch[2] = 1600, 1300
        while time.time() < deadline and not (got["rc"] and got["arm"] and be.read_telemetry().get("lat")):
            be.send(ch, True)
            time.sleep(0.02)
        assert got["rc"] == (1600, 1300), (be.status, got, be.read_telemetry())
        assert got["arm"] is True
        t = be.read_telemetry()
        assert t["lat"] == pytest.approx(40.1) and t["alt"] == 12.0 and t["voltage"] == 15.8 and t["heading"] == 90
        time.sleep(0.4)
        assert be.read_telemetry().get("vehicle_armed") is True
    finally:
        stop.set()
        be.close()
        th.join(2)
        sock.close()


def test_tello_backend_commands():
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(0.5)
    be = make_backend("tello", ip="127.0.0.1", port=srv.getsockname()[1], video=False)
    be.connect()
    try:
        seen = []
        ch = [1500] * 16
        ch[1], ch[2] = 2000, 1250                       # forward, descend
        be.send(ch, False)
        time.sleep(0.06)
        be.send(ch, True)                               # arm -> takeoff
        for _ in range(6):
            try:
                seen.append(srv.recvfrom(1024)[0].decode())
            except socket.timeout:
                break
        assert seen[0] == "command"
        assert "takeoff" in seen
        assert "rc 0 100 -50 0" in seen
        st = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        st.sendto(b"pitch:0;roll:0;yaw:45;vgx:30;vgy:40;vgz:0;templ:40;temph:42;tof:10;h:120;bat:76;time:3;",
                  ("127.0.0.1", 8890))
        st.close()
        time.sleep(0.6)
        t = be.read_telemetry()
        assert t["battery_pct"] == 76 and t["alt"] == 1.2 and t["speed"] == 5.0
    finally:
        be.close()
        srv.close()


# ---------------------------------------------------------------- identification
def test_identity_lines_and_labels():
    from rfsurvey.scanner import ScannerCollector
    from rfsurvey.identify import classify_ble, classify_ssid, identify_peak
    c = ScannerCollector("COMX")
    c.feed_line("W,6,200,10,10,0,0,0,-60,-50,3,40000")
    assert c.feed_line("AP,60:60:1F:AA:BB:CC,6,-55,1," + "DJI-Mavic3".encode().hex().upper())
    assert c.feed_line("AP,00:11:22:33:44:55,6,-70,0,")
    assert c.feed_line("WT,60:60:1F:AA:BB:CC,6,120,40000,-55")
    assert c.feed_line("DI,7A:00:00:00:00:01,-66,004C,12,,")
    assert c.feed_line("DI,7A:00:00:00:00:02,-70,-,-,FFFA,")
    assert c.feed_line("DI,7A:00:00:00:00:03,-72,-,-,," + "JBL Flip 5".encode().hex())
    nets = c.book.networks()
    assert nets[0]["kind"] == "drone" and nets[0]["ssid"] == "DJI-Mavic3"
    assert nets[1]["what"] == "hidden network" and not nets[1]["secured"]
    t = c.book.airtime_users()[0]
    assert t["busy_pct"] == 20.0 and t["network"] == "DJI-Mavic3"
    kinds = {d["mac"][-2:]: d["what"] for d in c.book.bluetooth()}
    assert kinds["01"].startswith("Apple Find My") and kinds["02"] == "drone Remote ID"
    assert kinds["03"] == "headphones / speaker"
    assert classify_ble(0x004C, 0x07, [], "")[1] == "AirPods / Beats"
    assert classify_ssid("TELLO-5A1B2C")[1] == "Tello drone"
    assert classify_ssid("HomeNet")[0] == "network"
    assert "ADS-B" in identify_peak(1090.0)
    assert "hopping" in identify_peak(915.0, 6.0)
    assert "FM" in identify_peak(98.1)
    assert "FPV video" in identify_peak(1280.0, 8.0)


def test_rtl_433_json():
    from station.ism import IsmDecoder, describe
    d = IsmDecoder()
    assert not d.feed_line("rtl_433 version 23.11")
    assert d.feed_line('{"time":"2026-12-14 10:00:00","model":"Acurite-Tower","id":1234,"channel":"A",'
                       '"battery_ok":1,"temperature_C":21.44,"humidity":55,"mic":"CHECKSUM","freq":433.92,'
                       '"rssi":-8.1}', now=100.0)
    d.feed_line('{"model":"Acurite-Tower","id":1234,"temperature_C":21.5,"humidity":56}', now=130.0)
    devs = d.devices(now=131.0)
    assert len(devs) == 1 and devs[0]["count"] == 2 and devs[0]["age_s"] == 1
    assert devs[0]["freq_mhz"] == 433.92
    assert describe(devs[0]["readings"]) == "temperature C 21.5  humidity 56"
    assert d.devices(now=1000.0) == []


# ---------------------------------------------------------------- interface logic
def test_network_groups():
    from rfsurvey.identify import network_groups
    rows = [dict(ssid="Office", bssid=f"00:11:22:33:44:0{i}", channel=c, rssi=r, secured=True, kind="network",
                 what="network", vendor="Cisco Systems") for i, (c, r) in enumerate([(1, -70), (11, -60), (1, -80)])]
    rows.append(dict(ssid="", bssid="AA:00:00:00:00:01", channel=6, rssi=-75, secured=True, kind="network",
                     what="hidden network", vendor=""))
    rows.append(dict(ssid="", bssid="AA:00:00:00:00:02", channel=6, rssi=-77, secured=True, kind="network",
                     what="hidden network", vendor=""))
    g = network_groups(rows)
    office = next(x for x in g if x["ssid"] == "Office")
    assert office["aps"] == 3 and office["channels"] == [1, 11] and office["rssi"] == -60
    assert office["key"] == "wifi:Office" and office["vendor"] == "Cisco Systems"
    assert sum(1 for x in g if not x["ssid"]) == 2          # hidden networks stay separate


def test_ui_state_round_trip(tmp_path):
    from station.state import UiState
    p = tmp_path / "ui.yaml"
    s = UiState(str(p))
    assert s["scale"] == 1.0 and s["mine"] == []
    s["tab"] = "identify"
    assert s.toggle_mine("ble:AA") and s.is_mine("ble:AA")
    s.save()
    s2 = UiState(str(p))
    assert s2["tab"] == "identify" and s2.is_mine("ble:AA")
    assert not s2.toggle_mine("ble:AA")


def test_history_and_alerts():
    from station.history import History
    from station.alerts import Alerts
    h, a = History(), Alerts()
    a.sound = False
    snap = {"wifi": {"channels": [{"channel": 6, "busy_pct": 72.0}]}}
    tracker = {"mac": "11:22:33:44:55:66", "kind": "tracker", "what": "Tile tracker", "rssi": -60, "mine": False}
    for i in range(0, 700, 2):
        h.sample(snap, {"ble:11:22:33:44:55:66": -60}, now=1000.0 + i)
    assert h.present_for("ble:11:22:33:44:55:66", now=1698.0) >= 600
    assert len(h.channel_series(6)) == 300 and h.channel_series(6)[-1] == 72.0
    drone_net = {"ssid": "TELLO-ABC", "kind": "drone", "what": "Tello drone", "channel": 6, "rssi": -50,
                 "mine": False}
    drones = [{"mac": "AA", "uas_id": "1581F5TEST", "height_m": 40.0}]
    a.check(drones, [drone_net], [tracker], snap, h, set(), now=1698.0)
    levels = sorted(x.level for x in a.log)
    assert levels == ["busy", "drone", "drone", "tracker"]
    a.check(drones, [drone_net], [tracker], snap, h, set(), now=1700.0)
    assert len(a.log) == 4                                   # each thing alerts once
    assert a.banner(now=1700.0) is not None
    a.dismiss()
    assert a.banner() is None
    b = Alerts()
    b.sound = False
    b.check([], [dict(drone_net, mine=True)], [], None, h, {"rid:1581F5TEST"})
    assert not b.log                                         # your own devices never alert


def test_failed_aircraft_link_never_crashes():
    """Regression: Tab to an ELRS quad whose bridge isn't plugged in used to crash the station."""
    from cockpit.backends import make_backend
    from cockpit.backends.base import OfflineBackend
    be = make_backend("esp32_bridge", port="COM_DOES_NOT_EXIST", baud=921600)
    try:
        be.connect()
        raise AssertionError("connect should fail")
    except Exception:
        pass
    assert be.read_telemetry() == {}                  # half-connected backends no longer blow up
    off = OfflineBackend("could not open port 'COM9'", "esp32_bridge")
    assert off.send([1500] * 16, True) is False
    assert off.read_telemetry() == {} and off.status.startswith("not connected")
    mav = make_backend("mavlink", connection="udpin:0.0.0.0:14550")
    assert mav.read_telemetry() == {}                 # before connect() too


def test_can_i_view_it():
    from station import viewable
    v = viewable.for_peak(1280.0, 8.0)
    assert v.can and v.action == ("video", viewable.ANALOG_FEED) and v.badge == "VIEW VIDEO"
    assert not viewable.for_peak(915.0, 6.0).can                 # hopping control link
    assert not viewable.for_peak(740.0, 10.0).can                # cellular
    drone = {"ssid": "TELLO-5A1B2C", "kind": "drone", "mine": False}
    assert not viewable.for_network(drone).can                   # someone else's drone Wi-Fi: identify only
    assert viewable.for_network(dict(drone, mine=True)).action == ("video", "tello")
    assert viewable.for_ble({"kind": "drone"}).action == ("detect", None)


def test_video_signal_alert_has_view_action():
    from station.alerts import Alerts
    from station.history import History
    a = Alerts()
    a.sound = False
    peaks = [{"freq_mhz": 1280.2, "width_mhz": 8.0, "above_floor_db": 25}, {"freq_mhz": 98.1, "width_mhz": 0.2}]
    a.check([], [], [], None, History(), set(), peaks=peaks)
    assert [x.level for x in a.log] == ["video"] and a.log[0].action == ("video", "analog58")
    a.check([], [], [], None, History(), set(), peaks=peaks)
    assert len(a.log) == 1


def test_python_sweep_finds_a_tone(tmp_path):
    import io
    import numpy as np
    from rfsurvey import pysweep, sdr

    class FakeDongle:                       # noise everywhere, plus one carrier at 101.1 MHz
        def measure(self, center, bin_hz):
            n = pysweep.READ // 2
            rng = np.random.default_rng(1)
            iq = 0.02 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
            off = 101.1e6 - center
            if abs(off) < pysweep.RATE / 2:
                iq = iq + 0.5 * np.exp(2j * np.pi * off * np.arange(n) / pysweep.RATE)
            raw = np.empty(2 * n)
            raw[0::2], raw[1::2] = iq.real, iq.imag
            return pysweep.bin_levels(np.clip(raw * 127.5 + 127.5, 0, 255).astype(np.uint8), bin_hz)

    out = io.StringIO()
    assert pysweep.sweep(FakeDongle(), 96e6, 106e6, 250e3, out) == 5
    c = sdr.SdrCollector(f_lo_hz=96e6, f_hi_hz=106e6)
    for line in out.getvalue().splitlines():
        c.feed_line(line)
    snap = c.snapshot()
    assert snap["sweeps"] == 1 and len(snap["peaks"]) == 1
    assert abs(snap["peaks"][0]["freq_mhz"] - 101.1) <= 0.125


def test_raised_noise_is_not_one_giant_signal():
    from rfsurvey import sdr
    c = sdr.SdrCollector(f_lo_hz=24e6, f_hi_hz=324e6)
    for i in range(c.n):
        f = 24 + (i + 0.5) * 0.25
        # noise raised 20 dB over 80 MHz, rising and falling over ~28 MHz (as measured on site)
        v = -58.0 + 20.0 * max(0.0, min(1.0, (f - 121) / 28, (229 - f) / 28))
        c.sum[i], c.cnt[i], c.max[i] = v, 1, v
    k = int((162.4 - 24) / 0.25)
    c.sum[k] = c.max[k] = -18.0                           # a real signal inside it
    peaks = [p for p in c.snapshot()["peaks"]]
    assert len(peaks) == 1 and peaks[0]["width_mhz"] == 0.25 and 20 <= peaks[0]["above_floor_db"] <= 25
