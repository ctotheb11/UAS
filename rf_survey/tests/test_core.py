"""Offline tests (no radios needed). Run: python -m unittest discover -s tests"""
import ctypes
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rfsurvey import wifi  # noqa: E402
from rfsurvey.analyze import analyze, compare  # noqa: E402
from rfsurvey.report import render  # noqa: E402


def ap(ssid, ch, rssi, width=20, center=None, remote_id=False):
    f = 2407 + 5 * ch
    return {"bssid": f"AA:BB:CC:00:00:{ch:02X}", "ssid": ssid, "freq_mhz": f, "channel": ch, "band": "2.4",
            "rssi_max": rssi, "rssi_avg": rssi - 2, "rssi_samples": [rssi], "width_mhz": width,
            "center_mhz": center or float(f), "remote_id": remote_id, "link_quality": 50, "seen_in_scans": 1}


def sample(busy: bool) -> dict:
    bss = [ap("Office<1>", 1, -45 if busy else -80), ap("Cam & Co", 6, -60), ap("Link", 11, -72)]
    if busy:
        bss += [ap(f"Net{i}", ch, -60) for i, ch in enumerate([1, 3, 6, 9, 11, 13, 13, 4, 8])]
    devs = [{"address": f"11:22:33:44:55:{i:02X}", "name": "", "adv_count": 100, "rssi_max": -60 if busy else -90,
             "rssi_avg": -65, "remote_id": i == 0, "manufacturer_ids": [76], "maker": "Apple", "adv_per_s": 1.0}
            for i in range(20 if busy else 3)]
    return {"site": "Test roof", "started": "2026-11-19T10:00:00-05:00", "duration_s": 60, "note": "",
            "wifi": {"adapter": "Fake", "scans": 3, "bss": bss},
            "ble": {"elapsed_s": 60, "adv_total": 36000 if busy else 600, "adv_per_s": 600.0 if busy else 10.0,
                    "devices": devs}}


class WifiParsing(unittest.TestCase):
    def test_struct_size_matches_windows(self):
        self.assertEqual(ctypes.sizeof(wifi.WLAN_BSS_ENTRY), 360)

    def test_channels(self):
        self.assertEqual(wifi.freq_to_channel(2412), (1, "2.4"))
        self.assertEqual(wifi.freq_to_channel(2472), (13, "2.4"))
        self.assertEqual(wifi.freq_to_channel(2484), (14, "2.4"))
        self.assertEqual(wifi.freq_to_channel(5180), (36, "5"))

    def test_remote_id_and_ht40(self):
        ssid = bytes([0, 4]) + b"test"
        rid = bytes([221, 6]) + wifi.REMOTE_ID_VENDOR_PREFIX + b"\x00\x01"
        ht = bytes([61, 22, 1, 0x05]) + bytes(20)  # primary ch1, secondary above, 40 MHz
        info = wifi.inspect_ies(ssid + rid + ht, 2412)
        self.assertTrue(info["remote_id"])
        self.assertEqual((info["width_mhz"], info["center_mhz"]), (40, 2422.0))
        self.assertFalse(wifi.inspect_ies(ssid + bytes([221, 2, 1]), 2412)["remote_id"])  # truncated IE


class Analysis(unittest.TestCase):
    def test_quiet_site_is_green(self):
        self.assertEqual(analyze(sample(False))["overall"], "green")

    def test_busy_site_is_red(self):
        res = analyze(sample(True))
        self.assertEqual(res["overall"], "red")
        levels = {c["id"]: c["level"] for c in res["checks"]}
        self.assertEqual(levels["ble_rate"], "red")
        self.assertEqual(levels["wifi_loudest_24"], "amber")
        self.assertEqual(levels["ble_channels_blocked"], "red")
        self.assertEqual(res["stats"]["remote_id_ble"], 1)

    def test_failed_source_is_skipped(self):
        s = sample(False)
        s["wifi"] = {"error": "denied"}
        res = analyze(s)
        self.assertNotIn("wifi_aps_24", res["stats"])
        self.assertIn("ble_devices", res["stats"])

    def test_compare(self):
        rows = compare(analyze(sample(True))["stats"], analyze(sample(False))["stats"])
        self.assertTrue(any(r["label"] == "Bluetooth devices" and r["delta"] == 17 for r in rows))


class Report(unittest.TestCase):
    def test_render_escapes_and_includes_sections(self):
        busy, quiet = sample(True), sample(False)
        html = render(busy, analyze(busy), quiet, analyze(quiet))
        self.assertIn("Office&lt;1&gt;", html)
        self.assertNotIn("Office<1>", html)
        self.assertIn("Compared with a good site", html)
        self.assertIn("<svg", html)
        self.assertIn("Very busy", html)
        self.assertIn("What to try", html)

    def test_plain_findings(self):
        res = analyze(sample(True))
        loud = next(c for c in res["checks"] if c["id"] == "wifi_loudest_24")
        self.assertIn('"Office<1>" at -45 dBm', loud["plain"])
        self.assertIsNotNone(loud["tip"])
        self.assertEqual(res["findings"][0]["level"], "red")  # most serious first
        quiet = analyze(sample(False))
        self.assertTrue(all(c["tip"] is None for c in quiet["checks"]))

    def test_render_with_errors(self):
        s = sample(False)
        s["wifi"] = {"error": "Windows blocked Wi-Fi scanning."}
        s["ble"] = {"error": "Bluetooth off"}
        html = render(s, analyze(s))
        self.assertIn("Wi-Fi survey failed", html)
        self.assertIn("No data", html)


if __name__ == "__main__":
    unittest.main()
