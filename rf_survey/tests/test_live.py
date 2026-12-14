"""Offline tests for the collectors and the live dashboard (no radios needed)."""
import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rfsurvey import ble, live, wifi  # noqa: E402
from rfsurvey.store import save  # noqa: E402


def sighting(bssid, ch, rssi, ssid="Net"):
    f = 2407 + 5 * ch
    return {"bssid": bssid, "ssid": ssid, "freq_mhz": f, "channel": ch, "band": "2.4", "rssi_dbm": rssi,
            "link_quality": 50, "remote_id": False, "width_mhz": 20, "center_mhz": float(f)}


def adv(rssi, name=None, service=None, maker=None):
    return SimpleNamespace(rssi=rssi, local_name=name, service_data=service or {}, manufacturer_data=maker or {})


def filled_collectors():
    w = wifi.WifiCollector()
    w.adapter = "Fake adapter"
    w.merge([sighting("AA", 1, -50, "Roof<link>"), sighting("BB", 6, -80)])
    w.merge([sighting("AA", 1, -60, ""), sighting("CC", 11, -66)])
    b = ble.BleCollector()
    dev = SimpleNamespace(address="11:22", name=None)
    b.on_advertisement(dev, adv(-55, "Tag", {ble.REMOTE_ID_UUID: b"\x0d"}, {0x004C: b""}))
    b.on_advertisement(dev, adv(-127))  # unknown RSSI must be ignored
    b.on_advertisement(SimpleNamespace(address="33:44", name="Phone"), adv(-90))
    return w, b


class Collectors(unittest.TestCase):
    def test_wifi_merge_and_snapshot(self):
        w, _ = filled_collectors()
        snap = w.snapshot()
        self.assertEqual(snap["scans"], 2)
        aa = next(r for r in snap["bss"] if r["bssid"] == "AA")
        self.assertEqual((aa["rssi_max"], aa["rssi_avg"], aa["seen_in_scans"]), (-50, -55.0, 2))
        self.assertEqual(aa["ssid"], "Roof<link>")  # blank SSID in a later scan doesn't erase it
        self.assertNotIn("rssi_dbm", aa)
        self.assertEqual(snap["bss"][0]["bssid"], "AA")  # loudest first

    def test_ble_snapshot(self):
        _, b = filled_collectors()
        snap = b.snapshot()
        self.assertEqual(snap["adv_total"], 3)
        tag = next(d for d in snap["devices"] if d["address"] == "11:22")
        self.assertEqual((tag["adv_count"], tag["rssi_max"], tag["rssi_avg"]), (2, -55, -55.0))
        self.assertTrue(tag["remote_id"])
        self.assertEqual(tag["maker"], "Apple")
        json.dumps(snap)  # must be JSON-serialisable (no sets)


class LiveState(unittest.TestCase):
    def setUp(self):
        w, b = filled_collectors()
        self.session = live.LiveSession("Test roof", wifi_collector=w, ble_collector=b)

    def test_state_shape(self):
        self.session.sample()
        self.session.sample()
        s = self.session.state()
        json.dumps(s)
        self.assertIn("3 Wi-Fi networks", s["counts"])
        self.assertIn("2 Bluetooth devices", s["counts"])
        self.assertIn("<svg", s["wifi_html"])
        self.assertIn("Roof&lt;link&gt;", s["wifi_html"])
        self.assertNotIn("Roof<link>", s["wifi_html"])
        self.assertIn("What to try", s["findings_html"])  # the -50 dBm AP is close enough to flag
        self.assertEqual(len(s["history"]), 2)
        self.assertIsNone(s["report_url"])

    def test_failed_source_hidden(self):
        self.session.errors["wifi"] = "Windows blocked Wi-Fi scanning."
        s = self.session.state()
        self.assertFalse(s["has_wifi"])
        self.assertEqual(s["wifi_html"], "")
        self.assertIn("Wi-Fi survey failed", s["errors_html"])
        self.assertTrue(s["has_ble"])

    def test_discard_saves_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            s = live.LiveSession("Throwaway", out_dir=Path(d), do_wifi=False, do_ble=False)
            s.discard()
            s._run()
            self.assertEqual(s.status, "discarded")
            self.assertTrue(s.done.is_set())
            self.assertIsNone(s.report_path)
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_stop_saves(self):
        with tempfile.TemporaryDirectory() as d:
            s = live.LiveSession("Keeper", out_dir=Path(d), do_wifi=False, do_ble=False)
            s.stop.set()
            s._run()
            self.assertEqual(s.status, "done")
            self.assertEqual(sorted(p.suffix for p in Path(d).iterdir()), [".html", ".json"])

    def test_saved_survey_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            j, h, analysis = save(self.session.survey_dict(), Path(d))
            self.assertTrue(j.exists() and h.exists())
            self.assertIn(analysis["overall"], ("green", "amber", "red"))


class Server(unittest.TestCase):
    def setUp(self):
        w, b = filled_collectors()
        self.session = live.LiveSession("Test roof", wifi_collector=w, ble_collector=b)
        self.server, self.port = live.serve(self.session, port=18766)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def req(self, method, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_page_and_state(self):
        status, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Stop &amp; save", body)
        status, body = self.req("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["site"], "Test roof")

    def test_stop_needs_header(self):
        self.assertEqual(self.req("POST", "/api/stop")[0], 404)
        self.assertFalse(self.session.stop.is_set())
        self.assertEqual(self.req("POST", "/api/stop", {"X-RFSurvey": "1"})[0], 200)
        self.assertTrue(self.session.stop.is_set())

    def test_discard_endpoint(self):
        self.assertEqual(self.req("POST", "/api/discard")[0], 404)  # header required
        self.assertFalse(self.session.discarded)
        self.assertEqual(self.req("POST", "/api/discard", {"X-RFSurvey": "1"})[0], 200)
        self.assertTrue(self.session.discarded and self.session.stop.is_set())
        self.assertIn(b"Close without saving", self.req("GET", "/")[1])

    def test_foreign_host_rejected(self):
        self.assertEqual(self.req("GET", "/api/state", {"Host": "evil.example:80"})[0], 403)

    def test_report_404_until_saved(self):
        self.assertEqual(self.req("GET", "/report")[0], 404)


if __name__ == "__main__":
    unittest.main()
