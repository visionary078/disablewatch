import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover
    TestClient = None

from minicpmo_runner import MiniCPMOAccessibilityRunner
from services.bench_chain import ChainDesk

JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")


class ChainDeskTests(unittest.TestCase):
    def test_frame_and_fresh_distance_are_separate(self):
        clock = {"now": 100.0}
        desk = ChainDesk(now=lambda: clock["now"])
        code, body = desk.put_frame(JPEG, "image/jpeg")
        self.assertEqual(code, 202)
        self.assertEqual(body["status"], "forward")
        status = desk.status()
        self.assertTrue(status["has_frame"])
        self.assertIsNone(status["tof_mm"])
        code, body = desk.put_tof(b'{"mm":300}')
        self.assertEqual(code, 200)
        self.assertEqual(body["mm"], 300)
        status = desk.status()
        self.assertTrue(status["tof_fresh"])
        self.assertEqual(status["tof_band"], "刚好半臂")
        clock["now"] = 104.0
        stale = desk.status()
        self.assertFalse(stale["tof_fresh"])
        self.assertEqual(stale["tof_band"], "")
        self.assertEqual(stale["tof_mm"], 300)

    def test_bad_frame_and_bad_distance_are_refused(self):
        desk = ChainDesk()
        self.assertEqual(desk.put_frame(b"not-a-jpeg", "text/plain")[0], 400)
        self.assertEqual(desk.put_tof(b'{"mm":0}')[0], 400)
        self.assertEqual(desk.put_tof(b"9000")[0], 400)
        self.assertIsNone(desk.latest_jpeg())


@unittest.skipIf(TestClient is None, "未安装 fastapi，跳过接口测试")
class BenchPageTests(unittest.TestCase):
    def setUp(self):
        from server import create_app

        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        self.client = TestClient(create_app(runner, app_token="secret"), headers={"X-App-Token": "secret"})

    def test_page_and_chain_accept_a_jpeg_and_a_reading(self):
        page = self.client.get("/bench/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("测试版", page.text)
        self.assertIn("手杖照常用", page.text)
        missing = self.client.get("/frame.jpg")
        self.assertEqual(missing.status_code, 404)
        frame = self.client.post("/frame", content=JPEG, headers={"Content-Type": "image/jpeg"})
        self.assertEqual(frame.status_code, 202)
        shot = self.client.get("/frame.jpg")
        self.assertEqual(shot.status_code, 200)
        self.assertTrue(shot.content.startswith(b"\xff\xd8"))
        reading = self.client.post("/tof", json={"mm": 900})
        self.assertEqual(reading.status_code, 200)
        status = self.client.get("/status").json()
        self.assertTrue(status["has_frame"])
        self.assertEqual(status["tof_mm"], 900)
        self.assertEqual(status["tof_band"], "较近")
        health = self.client.get("/health").json()
        self.assertTrue(health["bench_ui"])


    def test_chain_requires_business_token(self):
        for token in ("", "wrong"):
            headers = {"X-App-Token": token}
            for endpoint in ("/status", "/frame.jpg"):
                self.assertEqual(self.client.get(endpoint, headers=headers).status_code, 401)
            self.assertEqual(self.client.post("/frame", content=JPEG, headers=headers).status_code, 401)
            self.assertEqual(self.client.post("/tof", json={"mm": 300}, headers=headers).status_code, 401)

    def test_nonfinite_distance_is_a_client_error(self):
        for value in (b"inf", b"-inf", b"1e309", b'{"mm":1e309}'):
            self.assertEqual(self.client.post("/tof", content=value).status_code, 400)

    def test_chain_rejects_oversized_bodies(self):
        self.assertEqual(self.client.post("/tof", content=b"1" * 1025).status_code, 413)
        self.assertEqual(self.client.post("/frame", content=b"x" * 2065537).status_code, 413)
