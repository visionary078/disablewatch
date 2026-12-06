import json
import os
import struct
import tempfile
import unittest
import zlib

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover
    TestClient = None

from minicpmo_runner import MiniCPMOAccessibilityRunner
from services.monitor import MonitorStore, inspect_image_meta

if TestClient is not None:
    from server import create_app


def _make_png(w: int = 32, h: int = 24) -> bytes:
    raw = b"".join(b"\x00" + b"\x80\x80\x80" * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack("!I", len(data))
            + tag
            + data
            + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack("!IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _make_minimal_jpeg(w: int = 640, h: int = 480) -> bytes:
    # Minimal SOI + APP0 + SOF0 header + EOI for parser verification
    sof0_payload = struct.pack("!BHHB", 8, h, w, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    sof0 = b"\xff\xc0" + struct.pack("!H", len(sof0_payload) + 2) + sof0_payload
    return b"\xff\xd8" + sof0 + b"\xff\xd9"


class MonitorUnitTests(unittest.TestCase):
    def test_frame_preview_does_not_trust_upload_content_type(self):
        store = MonitorStore()
        meta = inspect_image_meta(_make_png(), "text/html")
        frame = store.store_frame(_make_png(), meta)
        self.assertEqual(store.get_frame(frame)[1], "image/png")
        self.assertEqual(store.store_frame(b"<script>alert(1)</script>", inspect_image_meta(b"<script>alert(1)</script>", "text/html")), "")

    def test_inspect_image_meta_parses_png_and_jpeg_dimensions(self):
        png_meta = inspect_image_meta(_make_png(48, 36), "image/png")
        self.assertEqual(png_meta["format"], "png")
        self.assertEqual(png_meta["width"], 48)
        self.assertEqual(png_meta["height"], 36)
        self.assertGreater(png_meta["bytes"], 24)

        jpg_meta = inspect_image_meta(_make_minimal_jpeg(960, 540))
        self.assertEqual(jpg_meta["format"], "jpeg")
        self.assertEqual(jpg_meta["width"], 960)
        self.assertEqual(jpg_meta["height"], 540)

    def test_frame_ring_evicts_oldest_and_writes_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = os.path.join(tmp, "metrics.jsonl")
            store = MonitorStore(log_path=log_file, max_frames=2)
            f1 = store.store_frame(_make_png(10, 10), {"format": "png", "width": 10, "height": 10, "kb": 0.2})
            f2 = store.store_frame(_make_png(20, 20), {"format": "png", "width": 20, "height": 20, "kb": 0.3})
            f3 = store.store_frame(_make_png(30, 30), {"format": "png", "width": 30, "height": 30, "kb": 0.4})
            self.assertIsNone(store.get_frame(f1))
            self.assertIsNotNone(store.get_frame(f2))
            self.assertIsNotNone(store.get_frame(f3))

            store.record_infer(
                status="ok",
                mode="live",
                kind="watch",
                route="model1",
                model="test-vlm",
                direction="正前方",
                confidence="high",
                risk_level="low",
                found=False,
                spoken_text="",
                speech="正前方安全。",
                error="",
                total_ms=1200,
                classify_ms=0,
                vlm_ms=1100,
                usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                image_meta={"width": 30, "height": 30, "kb": 0.4},
                frame_id=f3,
            )
            store.record_drop(reason="live_busy", mode="live", spoken_text="", image_meta={"width": 30, "height": 30, "kb": 0.4})

            summary = store.summary()
            self.assertEqual(summary["counts"]["infer_total"], 1)
            self.assertEqual(summary["counts"]["infer_dropped_429"], 1)
            self.assertEqual(summary["rates"]["infer_success_rate"], 100.0)
            self.assertEqual(summary["rates"]["direction_hit_rate"], 100.0)
            self.assertEqual(summary["rates"]["drop_429_rate"], 50.0)
            self.assertEqual(summary["latency_ms"]["total"]["p50"], 1200)
            self.assertEqual(summary["tokens"]["total"], 120)

            store.close()
            with open(log_file, encoding="utf-8") as stream:
                lines = stream.read().strip().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0])["type"], "infer")
            self.assertEqual(json.loads(lines[1])["type"], "drop_429")


@unittest.skipIf(TestClient is None, "未安装 fastapi，跳过监控接口测试")
class MonitorAPITests(unittest.TestCase):
    def test_monitor_requires_configured_token_for_metrics_and_frames(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        store = MonitorStore()
        frame_id = store.store_frame(_make_png(), {"format": "png"})
        with TestClient(create_app(runner, app_token="monitor-secret", monitor_store=store)) as client:
            for path in ("/monitor/summary", "/monitor/events", f"/monitor/frame/{frame_id}"):
                self.assertEqual(client.get(path).status_code, 401)
                self.assertEqual(client.get(path, headers={"X-App-Token": "wrong"}).status_code, 401)
                self.assertEqual(client.get(path, headers={"X-App-Token": "monitor-secret"}).status_code, 200)

    def test_monitor_endpoints_track_infer_and_frame_preview(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        store = MonitorStore(log_path="")
        client = TestClient(create_app(runner, app_token="", monitor_store=store))

        page = client.get("/monitor/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("实时监控看板", page.text)

        png = _make_png(64, 48)
        res = client.post(
            "/infer",
            files={"image": ("scene.png", png, "image/png")},
            data={"spoken_text": "帮我找可乐", "mode": "precise", "session_id": "mon-1"},
        )
        self.assertEqual(res.status_code, 200)

        summary = client.get("/monitor/summary").json()
        self.assertEqual(summary["counts"]["infer_total"], 1)
        self.assertEqual(summary["counts"]["infer_ok"], 1)
        frame_id = summary["visual"]["latest_frame_id"]
        self.assertTrue(frame_id)

        events = client.get("/monitor/events?limit=10").json()["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["resolution"], "64x48")

        frame_res = client.get(f"/monitor/frame/{frame_id}")
        self.assertEqual(frame_res.status_code, 200)
        self.assertEqual(frame_res.content, png)

        missing = client.get("/monitor/frame/not-exist")
        self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
