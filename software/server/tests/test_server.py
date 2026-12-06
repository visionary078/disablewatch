import unittest
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover - environment without FastAPI
    TestClient = None

from minicpmo_runner import InferenceResult, MiniCPMOAccessibilityRunner
from services.task_memory import TaskMemoryStore

if TestClient is not None:
    from server import create_app


@unittest.skipIf(TestClient is None, "未安装 fastapi，跳过接口测试")
class ServerMiniProgramTests(unittest.TestCase):
    def setUp(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        self.client = TestClient(create_app(runner, app_token="secret"))

    def test_health_does_not_require_token(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["glasses_ui"])

    def test_infer_does_not_require_app_token(self):
        response = self.client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"question": "入口在哪个方向？"},
        )
        self.assertEqual(response.status_code, 200)

    def test_infer_allows_access_when_server_has_no_token(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        client = TestClient(create_app(runner, app_token=""))
        response = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"question": "入口在哪个方向？"},
        )
        self.assertEqual(response.status_code, 200)
        leaked = client.get("/local-app-token")
        self.assertEqual(leaked.status_code, 404)

    def test_infer_mock_accepts_live_mode_and_distance_band(self):
        response = self.client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={
                "question": "前方安全吗？",
                "spoken_text": "前方安全吗？",
                "mode": "live",
                "distance_band": "较近",
            },
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["result"]["distance_band"], "较近")
        self.assertNotIn("米", body["result"]["speech"])

    def test_infer_spoken_text_searches_product(self):
        response = self.client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={
                "question": "请判断当前是否安全，并告诉我目标在哪个方向。",
                "spoken_text": "帮我找可乐",
                "session_id": "voice-cola",
                "mode": "precise",
            },
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["task"]["intent"], "find_product")
        self.assertEqual(body["task"]["main_task"], "帮我找可乐")
        self.assertIn("可乐在你正前方", body["result"]["speech"])
        self.assertIn("货架", body["result"]["speech"])
        self.assertEqual(body["result"]["target"], "可乐")
        self.assertTrue(body["task"]["located"])
        self.assertEqual(body["task"]["decision"], "located")
        self.assertTrue(body["sensors"]["camera"])
        self.assertTrue(body["sensors"]["tof"])

        live = self.client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={
                "question": "前方安全吗？",
                "session_id": "voice-cola",
                "mode": "live",
            },
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(live.status_code, 200)
        live_body = live.json()
        self.assertTrue(live_body["task"]["located"])
        self.assertEqual(live_body["understanding"]["kind"], "task")
        self.assertEqual(live_body["understanding"]["agent"], "vision")
        self.assertTrue(live_body["sensors"]["camera"])
        self.assertNotIn("正在帮你找可乐", live_body["result"]["speech"] or "")

    def test_infer_rejects_oversize_image(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        client = TestClient(create_app(runner, app_token="secret", max_upload_bytes=8))
        response = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"1234567890", "image/jpeg")},
            data={"question": "入口在哪个方向？"},
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 413)

    def test_public_glasses_resources_do_not_disclose_token(self):
        for resource in ("/glasses/boot.js", "/glasses/", "/glasses/app.js"):
            response = self.client.get(resource)
            self.assertNotIn('window.__GLASSES_LOCAL_TOKEN="secret"', response.text)
            if resource.endswith("boot.js"):
                self.assertEqual(response.status_code, 404)

    def test_nonascii_token_header_does_not_crash_models(self):
        response = self.client.get("/models", headers=[(b"X-App-Token", b"\xff")])
        self.assertEqual(response.status_code, 200)

    def test_invalid_utf8_json_is_a_client_error(self):
        response = self.client.post("/journal/remember", content=b'{"text":"\xff"}',
                                    headers={"X-App-Token": "secret"})
        self.assertEqual(response.status_code, 400)

    def test_glasses_page_is_served(self):
        page = self.client.get("/glasses/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("text/html", page.headers.get("content-type", ""))
        self.assertIn("看见下一步", page.text)
        redirect = self.client.get("/glasses", follow_redirects=False)
        self.assertIn(redirect.status_code, (301, 302, 307, 308))

    def test_roadshow_page_and_print_poster_are_public(self):
        redirect = self.client.get("/roadshow", follow_redirects=False)
        self.assertEqual(redirect.status_code, 307)
        self.assertEqual(redirect.headers["location"], "/roadshow/")
        page = self.client.get("/roadshow/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("手机取景手势区", page.text)
        poster = self.client.get("/roadshow/poster.pdf")
        self.assertEqual(poster.status_code, 200)
        self.assertIn("application/pdf", poster.headers["content-type"])
        self.assertTrue(poster.content.startswith(b"%PDF-"))
        poster_image = self.client.get("/roadshow/poster.png")
        self.assertEqual(poster_image.status_code, 200)
        self.assertIn("image/png", poster_image.headers["content-type"])
        self.assertTrue(poster_image.content.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_glasses_look_page_is_served(self):
        page = self.client.get("/glasses/look.html")
        self.assertEqual(page.status_code, 200)
        self.assertIn("text/html", page.headers.get("content-type", ""))
        self.assertIn("看见眼前", page.text)
        self.assertIn("体验一下", page.text)
        self.assertIn("超市", page.text)
        self.assertIn("sunglasses.glb", page.text)
        self.assertNotIn("Khronos", page.text)

    def test_infer_accepts_glasses_client_and_session(self):
        response = self.client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={
                "question": "前方安全吗？",
                "mode": "live",
                "session_id": "glasses-demo",
                "client": "glasses",
            },
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 200)
        task = response.json()["task"]
        self.assertEqual(task["session_id"], "glasses-demo")
        self.assertEqual(task["client"], "glasses")


class LiveInferenceTests(unittest.TestCase):
    def setUp(self):
        self.runner = MiniCPMOAccessibilityRunner(mock=True)
        self.runner.load()
        self.client = TestClient(create_app(self.runner, app_token="secret", task_store=TaskMemoryStore()))

    def infer_live(self, session_id, parsed, spoken_text=""):
        with patch.object(self.runner, "infer_image", return_value=InferenceResult("", 0, parsed=parsed)):
            response = self.client.post(
                "/infer",
                files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
                data={"session_id": session_id, "mode": "live", "spoken_text": spoken_text},
                headers={"X-App-Token": "secret"},
            )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_high_risk_frame_keeps_its_warning_and_current_direction(self):
        self.infer_live("live-warning", {"direction": "右侧", "speech": "目标在右侧。"})
        warning = "注意，当前画面可能存在较高风险。未能确认目标。"
        body = self.infer_live("live-warning", {"direction": "未确定", "risk_level": "high", "speech": warning})
        self.assertEqual(body["result"]["direction"], "未确定")
        self.assertTrue(body["result"]["speech"].startswith("注意"))
        self.assertIn("先停下", body["result"]["speech"])
        self.assertNotIn("目标在右侧", body["result"]["speech"])
        self.assertEqual(body["result"]["action"], body["result"]["speech"])

    def test_previous_direction_cannot_complete_a_search(self):
        first = self.infer_live("live-found", {"direction": "右侧", "confidence": "low"}, "帮我找可乐")
        self.assertFalse(first["task"]["found"])
        current = {"direction": "未确定", "confidence": "medium", "anchor": "货架"}
        body = self.infer_live("live-found", current)
        self.assertEqual(body["result"]["direction"], "未确定")
        self.assertFalse(body["task"]["found"])
        self.assertEqual(body["task"]["intent"], "find_product")
        self.assertTrue(body["sensors"]["tof"])

    def test_high_risk_warning_is_not_replayed_on_a_later_frame(self):
        self.infer_live("live-warning-stale", {"direction": "右侧", "risk_level": "high", "speech": "注意右侧有台阶。"})
        body = self.infer_live("live-warning-stale", {"direction": "未确定", "risk_level": "low", "speech": "方向未确定。"})
        self.assertEqual(body["result"]["direction"], "未确定")
        self.assertEqual(body["result"]["speech"], "继续观察周围。")


if __name__ == "__main__":
    unittest.main()
