import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import server
from minicpmo_runner import MiniCPMOAccessibilityRunner
from model_api import OpenAICompatibleVisionClient, load_model_gateway
from prompts import ALLOWED_DIRECTIONS
from server import create_app
from services.collab import CONFLICT_LINE
from services.detail import detail_topic
from services.fusion import direction_from_text
from services.long_memory import blend_recall
from services.monitor import MonitorStore
from services.risk_alert import apply_risk_alert
from services.safety_review import needs_review
from services.sensing import band_from_tof_mm
from services.task_memory import TaskMemory, TaskMemoryStore, revise_main_task
from services.tts import SpeechCache, synthesize_speech
from services.utterance import understand_speech
from services.web_search import snippets_from_html, _extract_place


class ReviewRegressionTests(unittest.TestCase):
    def test_app_token_not_leaked_as_default_session_id(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        monitor = MonitorStore()
        store = TaskMemoryStore()
        with TestClient(
            create_app(runner, app_token="super-secret-token", task_store=store, monitor_store=monitor)
        ) as client:
            res = client.post(
                "/infer",
                files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
                data={"spoken_text": "帮我找可乐", "mode": "precise"},
                headers={"X-App-Token": "super-secret-token"},
            )
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertNotIn("super-secret-token", body["task"]["session_id"])
            # Public business routes no longer derive sessions from APP_TOKEN.
            self.assertEqual(body["task"]["session_id"], "local")
            events = client.get("/monitor/events", headers={"X-App-Token": "super-secret-token"}).json()["events"]
            self.assertTrue(events)
            self.assertNotIn("super-secret-token", json.dumps(events, ensure_ascii=False))

    def test_prune_session_maps_clears_cancelled_turns_and_preserves_active_sibling_locks(self):
        active_infer = asyncio.Lock()
        active_second = asyncio.Lock()
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(active_infer.acquire())
            turn_clock = {"sess-active": 1, "sess-old-cancelled": 20, "sess-2": 2, "sess-3": 3}
            cancelled = {"sess-old-cancelled": 20, "orphan-1": 5, "orphan-2": 6}
            infer_locks = {"sess-active": active_infer, "old-1": asyncio.Lock(), "old-2": asyncio.Lock()}
            second_locks = {"sess-active": active_second, "old-1": asyncio.Lock(), "old-2": asyncio.Lock()}
            with patch.object(server, "TURN_CLOCK", turn_clock), \
                 patch.object(server, "LIVE_LAST", {}), \
                 patch.object(server, "VISUAL_TURNS", {}), \
                 patch.object(server, "NEXT_ROUTE", {}), \
                 patch.object(server, "INFER_LOCKS", infer_locks), \
                 patch.object(server, "SECOND_LOCKS", second_locks), \
                 patch.object(server, "ASR_LOCKS", {}):
                server._prune_session_maps(max_keys=1, cancelled_turns=cancelled)
            self.assertNotIn("sess-old-cancelled", cancelled)
            self.assertNotIn("orphan-1", cancelled)
            self.assertLessEqual(len(cancelled), 1)
            self.assertIn("sess-active", second_locks)
            self.assertIs(second_locks["sess-active"], active_second)
        finally:
            if active_infer.locked():
                active_infer.release()
            loop.close()

    def test_load_model_gateway_preserves_backup_and_fast8b_profiles_with_primary_env(self):
        profiles_path = Path(__file__).resolve().parents[1] / "model_profiles.json"
        env = {
            "MODEL_PROFILE": "backup",
            "MODEL_API_BASE_URL": "https://api.siliconflow.cn/v1",
            "MODEL_NAME": "Qwen/Qwen3-VL-30B-A3B-Instruct",
            "MODEL_API_KEY": "primary-key",
            "BACKUP_MODEL_API_KEY": "backup-key",
        }
        with patch.dict(os.environ, env, clear=False):
            gateway = load_model_gateway(str(profiles_path))
        self.assertEqual(gateway.default_profile, "backup")
        self.assertEqual(gateway.profiles["backup"].base_url, "https://your-backup-provider.example/v1")
        self.assertEqual(gateway.profiles["backup"].model, "your-backup-vision-model")
        self.assertEqual(gateway.profiles["backup"].api_key, "backup-key")

        with patch.dict(os.environ, {**env, "MODEL_PROFILE": "fast_8b"}, clear=False):
            fast_gateway = load_model_gateway(str(profiles_path))
        self.assertEqual(fast_gateway.profiles["fast_8b"].model, "Qwen/Qwen3-VL-8B-Instruct")

    def test_content_to_text_handles_none_without_literal_string(self):
        self.assertEqual(OpenAICompatibleVisionClient._content_to_text(None), "")

    def test_fusion_never_emits_rear_directions(self):
        self.assertIn(direction_from_text("声音在左后方"), ALLOWED_DIRECTIONS)
        self.assertEqual(direction_from_text("东西在后方"), "未确定")

    def test_conflict_line_starts_with_caution(self):
        self.assertTrue(CONFLICT_LINE.startswith("注意"))

    def test_detail_topic_does_not_hijack_cancel_or_street_crossing(self):
        self.assertEqual(detail_topic("算了，不看保质期了"), "")
        self.assertEqual(detail_topic("能不能过马路"), "")

    def test_risk_alert_detects_hazard_before_comma_negation(self):
        result = apply_risk_alert({"scene": "前方有台阶，没有扶手。", "risk_level": "medium", "confidence": "high"})
        self.assertEqual(result["risk_level"], "high")
        self.assertIn("台阶", result["speech"])
        self.assertTrue(result["speech"].startswith("注意"))

    def test_needs_review_parses_markdown_fenced_json(self):
        fenced = '```json\n{"safety_related": true}\n```'
        self.assertTrue(needs_review({"risk_level": "low"}, spoken="前面能走吗", classification=fenced))

    def test_revise_main_task_preserves_target_on_refine_and_rebuilds_fresh_find(self):
        prev = TaskMemory(
            session_id="s1",
            intent="find_product",
            target="可乐",
            main_task="帮我找可乐",
            question="请帮我找可乐，尽量告诉我在哪一边。",
        )
        r1 = revise_main_task(prev, "看到了吗")
        self.assertEqual(r1.target, "可乐")
        r2 = revise_main_task(prev, "不是这个，再往左边一点")
        self.assertEqual(r2.target, "可乐")
        self.assertIn("用户补充", r2.question)
        r3 = revise_main_task(prev, "帮我找雪碧")
        self.assertIn("雪碧", r3.target)
        self.assertIn("雪碧", r3.question)
        self.assertNotIn("可乐", r3.question)

    def test_task_memory_store_rejects_expired_sqlite_rows(self):
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite")
        handle.close()
        try:
            store = TaskMemoryStore(db_path=handle.name)
            mem = TaskMemory(session_id="stale-1", intent="find_product", target="可乐", main_task="找可乐")
            store.save(mem)
            expired_ts = time.time() - 3600
            store._conn.execute("UPDATE task_memory SET updated_at = ?, payload_json = ? WHERE session_id = ?", (
                expired_ts,
                json.dumps({**mem.to_dict(), "updated_at": expired_ts}, ensure_ascii=False),
                "stale-1",
            ))
            store._conn.commit()
            store.close()

            reloaded = TaskMemoryStore(db_path=handle.name)
            self.assertIsNone(reloaded.get("stale-1"))
            reloaded.close()
        finally:
            try:
                os.unlink(handle.name)
            except OSError:
                pass

    def test_web_search_place_extraction_and_html_unescape(self):
        self.assertEqual(_extract_place("今天北京市下雨吗"), "北京")
        self.assertEqual(_extract_place("请问一下成都市天气"), "成都")
        self.assertEqual(_extract_place("明天青岛市天气怎么样"), "青岛市")
        snippets = snippets_from_html('<a class="result__snippet">Tom &amp; Jerry &quot;sunny&quot; weather</a>')
        self.assertEqual(snippets, ['Tom & Jerry "sunny" weather'])

    def test_utterance_routes_weather_with_youmeiyou_to_chat(self):
        self.assertEqual(understand_speech("今天有没有下雨")["kind"], "chat")
        self.assertEqual(understand_speech("帮我看看今天有没有下雨")["kind"], "chat")

    def test_tof_band_rejects_inf_and_bool(self):
        self.assertEqual(band_from_tof_mm("inf"), "无法判断")
        self.assertEqual(band_from_tof_mm(float("inf")), "无法判断")
        self.assertEqual(band_from_tof_mm(True), "无法判断")

    def test_recall_and_journal_sanitize_meters_and_preserve_caution(self):
        self.assertEqual(blend_recall("你常找离门口3米的咖啡。", "注意，先停下。画面里有台阶。"), "注意，先停下。画面里有台阶。")
        clean = blend_recall("记住：离门口3米。", "咖啡在正前方。")
        self.assertNotIn("3米", clean)

        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        with patch.object(runner, "reply_from_notes", return_value="你记过离门口3米有药盒。"), \
             TestClient(create_app(runner, app_token="")) as client:
            res = client.post("/journal/ask", json={"question": "药在哪", "notes": []})
            self.assertEqual(res.status_code, 200)
            self.assertNotIn("3米", res.json()["speech"])

    def test_max_upload_bytes_arg_overrides_env(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        with patch.dict(os.environ, {"MAX_UPLOAD_BYTES": "9999999"}, clear=False), \
             TestClient(create_app(runner, app_token="", max_upload_bytes=5)) as client:
            res = client.post(
                "/infer",
                files={"image": ("scene.jpg", b"1234567890", "image/jpeg")},
                data={"mode": "precise"},
            )
            self.assertEqual(res.status_code, 413)

    def test_tts_shields_shared_task_from_caller_cancel(self):
        async def run():
            cache = SpeechCache()
            started = asyncio.Event()
            release = asyncio.Event()

            async def slow_render(text: str) -> bytes:
                started.set()
                await release.wait()
                return b"mp3-bytes"

            t1 = asyncio.create_task(synthesize_speech("测试播报", cache=cache, render=slow_render))
            t2 = asyncio.create_task(synthesize_speech("测试播报", cache=cache, render=slow_render))
            await started.wait()
            t1.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t1
            release.set()
            audio = await t2
            self.assertEqual(audio, b"mp3-bytes")

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
