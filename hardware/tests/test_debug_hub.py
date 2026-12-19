import importlib.util
import json
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

spec = importlib.util.spec_from_file_location("debug_hub", Path(__file__).resolve().parents[1] / "debug_hub.py")
hub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hub)


class BenchTests(unittest.TestCase):
    def setUp(self):
        self.server = hub.BenchServer(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, data=None):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        try:
            response = urlopen(Request(self.base + path, data=data), timeout=3)
        except HTTPError as error:
            response = error
        with response:
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            return response.status, response.read()

    def status(self):
        return json.loads(self.request("/status")[1])

    def test_frame_preview_and_live_status(self):
        self.assertFalse(self.status()["has_frame"])
        self.assertEqual(self.request("/frame.jpg")[0], 404)
        self.assertEqual(self.request("/frame", b"not JPEG")[0], 400)
        jpeg = b"\xff\xd8fixture\xff\xd9"
        self.assertEqual(self.request("/frame", jpeg)[0], 204)
        self.assertEqual(self.request("/frame.jpg")[1], jpeg)
        self.assertEqual(self.status()["frame_seq"], 1)
        for path in ("/debug/", "/debug/app.js", "/debug/style.css"):
            self.assertEqual(self.request(path)[0], 200)

    def test_tof_validation_and_expiry(self):
        for value in (0, -1, 8001, True, "842", 1.5):
            self.assertEqual(self.request("/tof", {"mm": value})[0], 400)
        self.assertEqual(self.request("/tof", {"mm": 842})[0], 200)
        self.assertTrue(self.status()["tof_fresh"])
        self.server.tof_at = time.monotonic() - 4
        self.assertFalse(self.status()["tof_fresh"])

    def test_button_retries_restart_and_out_of_order(self):
        event = dict(boot_id="one", seq=1, pressed=True, presses=1, event_age_ms=0)
        self.assertEqual(self.request("/button", event)[0], 200)
        self.assertEqual(self.request("/button", event)[0], 200)
        self.assertEqual(self.status()["button_presses"], 1)
        released = dict(event, seq=2, pressed=False)
        self.assertEqual(self.request("/button", released)[0], 200)
        self.request("/button", event)
        self.assertFalse(self.status()["button_pressed"])
        self.request("/button", dict(event, boot_id="two", seq=0, presses=0, pressed=False))
        self.assertEqual(self.status()["button_presses"], 0)
        self.assertEqual(self.request("/button", dict(event, pressed="true"))[0], 400)
        self.assertEqual(self.request("/button", dict(event, seq=-1))[0], 400)
        self.server.button_at = time.monotonic() - 4
        self.assertFalse(self.status()["button_fresh"])

    def test_no_voice_or_fake_readings_on_pc(self):
        self.assertEqual(self.request("/say", {"spoken_text": "找门"})[0], 501)
        self.assertIsNone(self.status()["tof_mm"])
        self.assertEqual(self.request("/../../README.md")[0], 404)


if __name__ == "__main__":
    unittest.main()
