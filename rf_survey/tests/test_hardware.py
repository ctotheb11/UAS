"""Tests for the RTL-SDR and ESP32/CC2500 intake, using simulated hardware."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rfsurvey import live, scanner, sdr  # noqa: E402
from rfsurvey.analyze import analyze  # noqa: E402
from rfsurvey.report import render  # noqa: E402

FAKE = str(Path(__file__).with_name("fake_rtl_power.py"))


def sweep_line(lo_hz, step_hz, values):
    return f"2026-11-19, 10:00:00, {int(lo_hz)}, {int(lo_hz + step_hz * len(values))}, {step_hz}, 1000, " + \
        ", ".join(str(v) for v in values)


def fed_sdr():
    c = sdr.SdrCollector(f_lo_hz=100e6, f_hi_hz=110e6, bin_hz=250e3)
    for _ in range(3):
        vals = [-40.0] * 40
        vals[12] = 0.0        # 103.125 MHz, +40 dB
        vals[13] = -10.0      # same signal, next bin
        vals[30] = -15.0      # 107.625 MHz, +25 dB
        c.feed_line(sweep_line(100e6, 250e3, vals))
    return c


def scanner_line(values):
    return "S,2400,1000," + ",".join(str(v) for v in values)


def fed_scanner(busy_lane_38=True):
    c = scanner.ScannerCollector()
    c.feed_line("HELLO,CC2500,1.0,0x03")
    for k in range(10):
        vals = [-95] * 84
        if busy_lane_38 and k < 5:
            vals[26] = -60  # 2426 MHz (lane 38) busy half the time
        vals[50:70] = [-70] * 20  # a 20 MHz block always busy
        c.feed_line(scanner_line(vals))
    return c


class SdrParsing(unittest.TestCase):
    def test_peaks_and_floor(self):
        snap = fed_sdr().snapshot()
        self.assertEqual(snap["sweeps"], 3)
        self.assertEqual(snap["floor_db"], -40.0)
        top = snap["peaks"][0]
        self.assertAlmostEqual(top["freq_mhz"], 103.125)
        self.assertEqual(top["above_floor_db"], 40.0)
        self.assertEqual(top["band"], "FM broadcast radio")
        self.assertEqual(len(snap["peaks"]), 2)  # adjacent bins merged into one signal

    def test_bad_lines_ignored(self):
        c = sdr.SdrCollector()
        c.feed_line("garbage")
        c.feed_line("a, b, c, d, e, f, g")
        c.feed_line(sweep_line(24e6, 250e3, ["nan", "-40"]))
        self.assertEqual(c.snapshot()["floor_db"], -40.0)

    def test_band_names(self):
        self.assertIn("two-way radio", sdr.band_for(155))
        self.assertIn("ISM", sdr.band_for(915))
        self.assertEqual(sdr.band_for(5), "Unknown")


class SdrProcess(unittest.TestCase):
    def test_run_with_fake_rtl_power(self):
        with mock.patch.dict(os.environ, {"RFSURVEY_RTL_POWER": FAKE}):
            c = sdr.SdrCollector()
            c.run(3)
        snap = c.snapshot()
        self.assertGreater(snap["sweeps"], 0)
        top = snap["peaks"][0]
        self.assertAlmostEqual(top["freq_mhz"], 152.3, delta=0.3)
        self.assertGreater(top["above_floor_db"], 40)
        self.assertIn("two-way radio", top["band"])

    def test_unplugged(self):
        with mock.patch.dict(os.environ, {"RFSURVEY_RTL_POWER": FAKE, "FAKE_RTL_MODE": "nodevice"}):
            with self.assertRaises(sdr.SdrNotFound):
                sdr.SdrCollector().run(5)

    def test_not_installed(self):
        with mock.patch.object(sdr, "find_rtl_power", return_value=None):
            with self.assertRaises(sdr.SdrNotFound):
                sdr.SdrCollector().run(1)

    def test_stop_event(self):
        stop = threading.Event()
        with mock.patch.dict(os.environ, {"RFSURVEY_RTL_POWER": FAKE}):
            c = sdr.SdrCollector()
            t = threading.Thread(target=c.run, args=(None, stop))
            t.start()
            stop.wait(1.5)
            stop.set()
            t.join(10)
        self.assertFalse(t.is_alive())


class Scanner(unittest.TestCase):
    def test_snapshot(self):
        snap = fed_scanner().snapshot()
        self.assertEqual(snap["sweeps"], 10)
        self.assertEqual(snap["floor_dbm"], -95)
        self.assertEqual(snap["lanes"]["38"]["busy_pct"], 50.0)
        self.assertEqual(snap["lanes"]["37"]["busy_pct"], 0.0)
        self.assertEqual(snap["busy_pct"][60], 100.0)
        self.assertEqual(snap["loudest_dbm"], -60)
        self.assertTrue(snap["device"].startswith("HELLO,CC2500"))

    def test_lines(self):
        c = scanner.ScannerCollector()
        self.assertFalse(c.feed_line("boot messages from the ESP32"))
        self.assertTrue(c.feed_line("ERR,CC2500 not responding"))
        self.assertEqual(c.firmware_error, "CC2500 not responding")
        self.assertFalse(c.feed_line("S,2400,1000,x,y"))

    def test_not_plugged_in(self):
        with mock.patch.object(scanner, "candidate_ports", return_value=[]):
            with self.assertRaises(scanner.ScannerNotFound):
                scanner.ScannerCollector().run(1)


def fed_esp32_only():
    """ESP32 without a CC2500: Wi-Fi traffic and Bluetooth only."""
    c = scanner.ScannerCollector()
    c.feed_line("HELLO,RFSCAN,2.0,cc2500=none")
    for _ in range(4):
        for ch in range(1, 14):
            air = {1: 100_000, 6: 140_000, 3: 10_000}.get(ch, 2_000)  # us in a 200 ms dwell
            c.feed_line(f"W,{ch},200,{40 if ch in (1, 6) else 3},10,25,5,{air},-48,-70,{6 if ch == 6 else 2},0")
        c.feed_line("B,2000,600,3")
        c.feed_line("D,AA:BB:CC:DD:EE:01,-55,400,0")
        c.feed_line("D,AA:BB:CC:DD:EE:02,-80,190,0")
        c.feed_line("D,AA:BB:CC:DD:EE:03,-75,10,1")
    c.feed_line("RW,12:34:56:78:9A:BC,6,-71")
    return c


class Esp32(unittest.TestCase):
    def test_snapshot(self):
        snap = fed_esp32_only().snapshot()
        self.assertIs(snap["cc2500"], False)
        self.assertEqual(snap["sweeps"], 0)
        wifi = snap["wifi"]
        ch1 = wifi["channels"][0]
        self.assertEqual(ch1["busy_pct"], 50.0)        # 100 ms of 200 ms
        self.assertEqual(ch1["frames_per_s"], 200.0)
        self.assertEqual(wifi["busiest_channel"], 6)
        self.assertEqual(wifi["busiest_pct"], 70.0)
        self.assertEqual(wifi["lanes"]["37"], {"busy_pct": 50.0, "channel": 1})
        self.assertEqual(wifi["lanes"]["38"]["channel"], 3)
        self.assertEqual(len(wifi["remote_id"]), 1)
        ble = snap["ble"]
        self.assertEqual(ble["adv_per_s"], 300.0)
        self.assertEqual(ble["devices"], 3)
        self.assertEqual(ble["strong"], 1)
        self.assertEqual(ble["remote_id"], 1)
        self.assertEqual(ble["top"][0]["per_s"], 200.0)

    def test_checks_and_report(self):
        survey = {"site": "Roof", "duration_s": 60, "band24": fed_esp32_only().snapshot()}
        res = analyze(survey)
        levels = {c["id"]: c["level"] for c in res["checks"]}
        self.assertEqual(levels["esp_wifi_busy"], "red")     # channel 6 at 70%
        self.assertEqual(levels["esp_lane_wifi"], "red")     # lane 37 at 50%
        self.assertEqual(levels["esp_ble_rate"], "amber")    # 300/s
        self.assertEqual(levels["esp_remote_id"], "info")
        self.assertNotIn("b24_floor", levels)               # no CC2500
        html = render(survey, res)
        self.assertIn("Wi-Fi traffic per channel", html)
        self.assertIn("No CC2500 module is connected", html)
        self.assertIn("needs the CC2500", html)
        self.assertIn("2.4 GHz scanner (ESP32): working (Wi-Fi + Bluetooth, no CC2500)", html)
        self.assertLess(html.index("Wi-Fi traffic per channel"), html.index("No CC2500 module"))

    def test_pc_bluetooth_not_graded_when_esp32_hears_it(self):
        survey = {"band24": fed_esp32_only().snapshot(),
                  "ble": {"devices": [], "adv_per_s": 130.0}}  # PC alone would grade this red
        checks = {c["id"]: c for c in analyze(survey)["checks"]}
        self.assertEqual(checks["ble_rate"]["level"], "info")
        self.assertEqual(checks["esp_ble_rate"]["level"], "amber")
        self.assertEqual(analyze({"ble": {"devices": [], "adv_per_s": 130.0}})["checks"][0]["level"], "red")

    def test_port_busy(self):
        import serial
        err = serial.SerialException("could not open port 'COM3': PermissionError(13, 'Access is denied.', None, 5)")
        with mock.patch.object(scanner, "candidate_ports", return_value=[("COM3", "CP210x")]), \
                mock.patch("serial.Serial", side_effect=err):
            with self.assertRaises(scanner.ScannerError) as ctx:
                scanner.ScannerCollector()._open(threading.Event(), attempts=1)
        self.assertIn("being used by another program", str(ctx.exception))

    def test_waiting(self):
        c = scanner.ScannerCollector()
        c.feed_line("HELLO,RFSCAN,2.0,cc2500=0x03")
        snap = c.snapshot()
        self.assertTrue(snap["cc2500"])
        self.assertIsNone(snap["wifi"])
        self.assertEqual(analyze({"band24": snap})["checks"], [])
        self.assertIn("Waiting", render({"band24": snap}, analyze({"band24": snap})))


class ChecksAndReport(unittest.TestCase):
    def survey(self):
        return {"site": "Roof", "started": "2026-11-19T10:00:00-07:00", "duration_s": 60,
                "sdr": fed_sdr().snapshot(), "band24": fed_scanner().snapshot(),
                "wifi": {"bss": [], "scans": 1, "adapter": "x",
                         "connection": {"ssid": "Phone hotspot", "bssid": "AA", "profile": "Phone hotspot"}}}

    def test_checks(self):
        res = analyze(self.survey())
        levels = {c["id"]: c["level"] for c in res["checks"]}
        self.assertEqual(levels["sdr_strongest"], "red")      # +40 dB
        self.assertEqual(levels["b24_floor"], "green")        # -95 dBm
        self.assertEqual(levels["b24_busy"], "amber")         # ~24% of the band
        self.assertEqual(levels["b24_lanes"], "red")          # lane 38 busy 50%
        sdr_check = next(c for c in res["checks"] if c["id"] == "sdr_strongest")
        self.assertIn("103.125 MHz", sdr_check["plain"])
        self.assertEqual(res["stats"]["wifi_connected_ssid"], "Phone hotspot")

    def test_absent_sources_skipped(self):
        s = self.survey()
        s["sdr"] = {"absent": "RTL-SDR not plugged in."}
        s["band24"] = {"error": "boom"}
        ids = {c["id"] for c in analyze(s)["checks"]}
        self.assertFalse(ids & {"sdr_strongest", "b24_floor"})

    def test_report(self):
        s = self.survey()
        html = render(s, analyze(s))
        self.assertIn("Strong transmitters nearby", html)
        self.assertIn("How busy is each part of the Scout", html)
        self.assertIn("RTL-SDR 24 MHz-1.77 GHz: working", html)
        self.assertIn("This PC is connected to Wi-Fi network", html)
        s["sdr"] = {"absent": "RTL-SDR not plugged in."}
        html = render(s, analyze(s))
        self.assertIn("RTL-SDR 24 MHz-1.77 GHz: not plugged in", html)
        self.assertIn("Not measured: other transmitters", html)


class LiveWithHardware(unittest.TestCase):
    def test_sdr_running_scanner_absent(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"RFSURVEY_RTL_POWER": FAKE}), \
                mock.patch.object(scanner, "candidate_ports", return_value=[]):
            s = live.LiveSession("Roof", duration_s=3, out_dir=Path(d), do_wifi=False, do_ble=False,
                                 do_sdr=True, do_scanner=True)
            s._run()
            self.assertEqual(s.status, "done")
            self.assertIn("band24", s.absent)
            state = s.state()
            self.assertIn("Strong transmitters nearby", state["sdr_html"])
            self.assertEqual(state["band24_html"], "")
            self.assertIn("2.4 GHz scanner (ESP32): not plugged in", state["equipment_html"])
            self.assertTrue(s.report_path.exists())

    def test_absent_shows_while_running(self):
        stop = threading.Event()
        with mock.patch.object(scanner, "candidate_ports", return_value=[]):
            s = live.LiveSession("Roof", do_wifi=False, do_ble=False, do_scanner=True,
                                 out_dir=Path(tempfile.mkdtemp()))
            s.stop = stop
            s.sources["slow"] = mock.Mock(run=lambda *a, **k: stop.wait(10), start=1.0,
                                          snapshot=lambda: {})  # keeps the survey running
            t = threading.Thread(target=s._run)
            t.start()
            for _ in range(50):
                if "band24" in s.absent:
                    break
                stop.wait(0.1)
            self.assertIn("not plugged in", s.state()["equipment_html"])
            self.assertFalse(s.collected.is_set())  # survey still running
            stop.set()
            t.join(10)

    def test_pending_before_start(self):
        s = live.LiveSession("Roof", do_wifi=False, do_ble=False, do_sdr=True, do_scanner=True)
        survey = s.survey_dict()
        self.assertIn("pending", survey["sdr"])
        self.assertIn("connecting", s.state()["equipment_html"])


if __name__ == "__main__":
    unittest.main()
