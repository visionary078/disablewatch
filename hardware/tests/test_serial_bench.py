import importlib.util
import json
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
def module(name):
    spec = importlib.util.spec_from_file_location(name, BASE / (name + ".py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
hub = module("debug_hub")
serial_bench = module("serial_bench")

class SerialBenchTests(unittest.TestCase):
    def setUp(self):
        self.server = hub.BenchServer(("127.0.0.1", 0))
        self.manager = serial_bench.SerialManager(self.server)
        self.server.serial_manager = self.manager
    def tearDown(self): self.server.server_close()
    def ingest(self, role, line): self.manager.ingest(role, line, "boot")
    def test_real_tof_json_and_invalid_target_expiry(self):
        self.ingest("tof", '{"type":"tof","valid":true,"mm":420,"zones":[{"mm":420,"status":5}]}')
        s = self.server.snapshot()
        self.assertEqual(s["tof_mm"], 420); self.assertTrue(s["tof_fresh"])
        self.assertEqual(s["tof_quality"]["zones"][0]["status"], 5)
        self.ingest("tof", '{"type":"tof","valid":false,"mm":-1}')
        self.assertFalse(self.server.snapshot()["tof_fresh"])
    def test_existing_range_firmware_mm_is_parsed_without_http(self):
        self.ingest("tof", "发给 192.168.43.1  842 mm → -1")
        self.assertEqual(self.server.snapshot()["tof_mm"], 842)
        self.ingest("tof", "ToF init error 255")
        self.assertFalse(self.server.snapshot()["tof_fresh"])
    def test_noise_and_bad_ranges_do_not_create_readings(self):
        for text in ("GPIO3=1", "boot 255", "hold=650ms", "-1 mm", "99999 mm", "80.5 mm", '{"type":"tof","valid":true,"mm":"800"}'):
            self.ingest("tof", text)
        self.assertIsNone(self.server.snapshot()["tof_mm"])
    def test_touch_edges_gestures_and_state_are_independent(self):
        self.ingest("touch", "TOUCH_DOWN")
        self.ingest("touch", '{"event":"voice_start","pressed":true,"enabled":true,"seq":2}')
        self.assertTrue(self.server.snapshot()["button_pressed"])
        self.assertEqual(self.server.snapshot()["button_presses"], 1)
        self.ingest("touch", "TOUCH_UP")
        self.ingest("touch", '{"event":"voice_stop","pressed":false,"enabled":true,"seq":3}')
        self.assertFalse(self.server.snapshot()["button_pressed"])
        self.assertEqual(self.server.snapshot()["control_action"], "voice_stop")
        self.ingest("touch", '{"event":"power_off","pressed":false,"enabled":false,"seq":4}')
        self.assertFalse(self.server.snapshot()["device_enabled"])
    def test_double_tap_toggles_shared_mode(self):
        self.ingest("touch", '{"event":"precise_toggle","pressed":false,"enabled":true,"seq":8}')
        self.assertTrue(self.server.snapshot()["precise_active"])
        self.assertEqual(self.server.snapshot()["control_action"], "precise_start")
        self.ingest("touch", '{"event":"precise_toggle","pressed":false,"enabled":true,"seq":9}')
        self.assertFalse(self.server.snapshot()["precise_active"])
        self.assertEqual(self.server.snapshot()["control_action"], "precise_cancel")
    def test_reconnect_starts_new_press_counter_and_disconnect_expires(self):
        self.ingest("touch", "TOUCH_DOWN")
        self.manager.ingest("touch", "STATUS GPIO3=0 enabled=1 held=0 wifi=1", "newboot")
        self.assertEqual(self.server.snapshot()["button_presses"], 0)
        self.manager.configure("touch", "")
        self.assertFalse(self.server.snapshot()["button_fresh"])
    def test_surrounding_wifi_network_names_are_not_logged(self):
        self.ingest("tof", "unrelated ch1 -55 dBm")
        self.assertEqual(self.manager.snapshot()["tof"]["lines"], [])

if __name__ == "__main__": unittest.main()
