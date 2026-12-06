import asyncio
import threading
import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover
    TestClient = None

from minicpmo_runner import InferenceResult, MiniCPMOAccessibilityRunner, compose_find_speech
from services.collab import route_name, speak_this_turn
from services.detail import detail_speech, detail_topic
from services.reference import place_clause
from services.sensing import band_from_tof_mm

if TestClient is not None:
    from server import create_app
    from services.task_memory import TaskMemoryStore


class SpeechLoopTests(unittest.TestCase):
    def test_body_distance_bands(self):
        self.assertEqual(band_from_tof_mm(300), "半臂")
        self.assertEqual(band_from_tof_mm(500), "一臂")
        self.assertEqual(band_from_tof_mm(1500), "较近")
        self.assertEqual(band_from_tof_mm(3000), "较远")

    def test_reference_picks_shelf_table_or_window(self):
        shelf = place_clause(
            {"direction": "正前方", "anchor": "货架", "level": "手高这一层", "place_index": 2}
        )
        self.assertIn("手高这一排", shelf)
        self.assertIn("从你左手边数第2个", shelf)
        table = place_clause(
            {
                "direction": "正前方",
                "anchor": "桌子",
                "reference_form": "平面",
                "level": "手高这一层",
                "slot": "靠左",
                "place_index": 4,
            }
        )
        self.assertIn("靠近你这一侧", table)
        self.assertIn("靠左", table)
        self.assertNotIn("第", table)
        window = place_clause({"direction": "左侧", "anchor": "窗子", "slot": "靠右"})
        self.assertEqual(window, "在你左侧的窗子，靠右")
        fridge = place_clause({"direction": "右前方", "anchor": "冰箱", "slot": "靠左"})
        self.assertEqual(fridge, "在你右前方的冰箱，靠左")
        self.assertNotIn("旁边", fridge)
        shelf_like = place_clause(
            {"direction": "正前方", "anchor": "书架", "level": "再高一层", "place_index": 3}
        )
        self.assertIn("书架", shelf_like)
        self.assertIn("再高一排", shelf_like)
        self.assertIn("从你左手边数第3个", shelf_like)
        self.assertEqual(place_clause({"direction": "正前方", "anchor": ""}), "在你正前方")
        named_plane = place_clause(
            {
                "direction": "正前方",
                "anchor": "货架",
                "reference_form": "平面",
                "place_index": 3,
                "slot": "靠右",
            }
        )
        self.assertIn("靠近你这一侧", named_plane)
        self.assertNotIn("第", named_plane)
        dropped = place_clause(
            {"direction": "左侧", "anchor": "冰箱", "reference_form": "无", "slot": "靠左"}
        )
        self.assertEqual(dropped, "在你左侧")

    def test_find_speech_does_not_repeat_the_search_line(self):
        first = compose_find_speech("可乐", direction="未确定", seen=False, fresh=True)
        self.assertEqual(first, "帮你找可乐。")
        later = compose_find_speech(
            "可乐",
            direction="正前方",
            anchor="货架",
            level="手高这一层",
            place_index=2,
            seen=True,
        )
        self.assertNotIn("正在帮你找", later)
        self.assertIn("从你左手边数第2个", later)
        self.assertNotIn("旁边", later)

    def test_a_heard_sentence_is_not_placed_on_a_shelf(self):
        speech = compose_find_speech(
            "没有问他",
            direction="正前方",
            anchor="货架",
            level="手高这一层",
            slot="中间",
            seen=True,
        )
        self.assertNotIn("货架", speech)
        self.assertNotIn("手高", speech)
        self.assertNotIn("没有问他在你", speech)
        self.assertIn("不是在找东西", speech)

    def test_detail_always_leaves_a_next_step(self):
        self.assertEqual(detail_topic("保质期到哪天"), "保质期")
        missing = detail_speech("保质期", {"direction": "未确定", "text_reading": ""})
        self.assertIn("转到正前方", missing)
        blur = detail_speech("保质期", {"direction": "正前方", "anchor": "货架", "text_reading": ""})
        self.assertIn("没看清", blur)
        self.assertIn("再问我一次", blur)
        wrong = detail_speech("保质期", {"direction": "正前方", "anchor": "货架", "text_reading": "红色"})
        self.assertIn("不像保质期", wrong)
        hit = detail_speech("保质期", {"direction": "正前方", "anchor": "货架", "text_reading": "2027年3月"})
        self.assertIn("2027年3月", hit)
        self.assertNotIn("再问", hit)
        risk = detail_speech("保质期", {"direction": "未确定", "risk_level": "high"})
        self.assertTrue(risk.startswith("注意。先停一下。"))
        self.assertEqual(detail_topic("帮我找可乐"), "")
        self.assertEqual(detail_topic("今天天气怎么样"), "")
        self.assertEqual(detail_topic("开口朝哪"), "开口朝哪")
        self.assertEqual(detail_topic("这个甜不甜"), "甜不甜")
        opening = detail_speech("开口朝哪", {"direction": "正前方", "anchor": "冰箱", "text_reading": ""})
        self.assertIn("没看清", opening)
        self.assertIn("再问我一次", opening)
        sweet = detail_speech("甜不甜", {"direction": "正前方", "anchor": "瓶子", "text_reading": "不甜"})
        self.assertIn("不甜", sweet)
        self.assertNotIn("再问", sweet)
        unsure = detail_speech(
            "配料",
            {"direction": "正前方", "anchor": "瓶子", "text_reading": "", "confidence": "low"},
        )
        self.assertIn("留在正前方", unsure)

    def test_second_sentence_routes_to_model2(self):
        self.assertEqual(route_name(False, "找可乐"), "model1")
        self.assertEqual(route_name(True, ""), "drop")
        self.assertEqual(route_name(True, "保质期呢"), "model2")
        self.assertFalse(speak_this_turn("model1", 1, 2, False))
        self.assertTrue(speak_this_turn("model1", 1, 2, True))
        self.assertTrue(speak_this_turn("model2", 2, 1, False))


@unittest.skipIf(TestClient is None, "未安装 fastapi，跳过接口测试")
class SpeechLoopServerTests(unittest.TestCase):
    def test_overlapping_sentence_does_not_wait_or_finish_the_search(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}

        def infer_image(*_args, **_kwargs):
            calls["n"] += 1
            which = calls["n"]
            if which == 1:
                started.set()
                self.assertTrue(release.wait(3))
            return InferenceResult(
                "看到了",
                1,
                parsed={
                    "intent": "find_product",
                    "direction": "正前方" if which == 1 else "左侧",
                    "confidence": "medium",
                    "anchor": "货架",
                    "level": "手高这一层",
                    "place_index": 2,
                    "speech": "看到了。",
                    "text_reading": "",
                    "risk_level": "low",
                },
            )

        runner.infer_image = infer_image
        app = create_app(runner, app_token="secret", task_store=TaskMemoryStore())
        first_client = TestClient(app)
        second_client = TestClient(app)
        holder = {}

        def first():
            holder["response"] = first_client.post(
                "/infer",
                files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
                data={"spoken_text": "帮我找可乐", "session_id": "overlap", "mode": "precise"},
                headers={"X-App-Token": "secret"},
            )

        thread = threading.Thread(target=first)
        thread.start()
        self.assertTrue(started.wait(3))
        second = second_client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"spoken_text": "保质期到哪天", "session_id": "overlap", "mode": "precise"},
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(second.status_code, 200)
        body = second.json()
        self.assertEqual(body["understanding"]["agent"], "model2")
        self.assertIn("没看清", body["result"]["speech"])
        self.assertFalse(body["task"]["found"])
        self.assertEqual(body["task"]["intent"], "find_product")
        self.assertEqual(body["result"]["target"], "可乐")
        self.assertNotEqual(body["task"]["main_task"], "")
        release.set()
        thread.join(3)
        self.assertIn("左右对不上", holder["response"].json()["result"]["speech"])
        self.assertTrue(holder["response"].json()["speak"])


@unittest.skipIf(TestClient is None, "fastapi required")
class SpeechOrderingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import httpx
        self.store = TaskMemoryStore()
        self.runner = MiniCPMOAccessibilityRunner(mock=True)
        self.runner.load()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(
                self.runner, app_token="ordering", task_store=self.store)),
            base_url="http://test", headers={"X-App-Token": "ordering"})

    async def asyncTearDown(self):
        await self.client.aclose()

    async def post(self, spoken=""):
        return await self.client.post("/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"session_id": self.id(), "spoken_text": spoken})

    async def test_late_result_preserves_new_goal_and_next_frame_is_fresh(self):
        started = threading.Event()
        release = threading.Event()
        original = self.runner.infer_image
        count = 0
        def vision(*args, **kwargs):
            nonlocal count
            count += 1
            which = count
            if which == 1:
                started.set()
                if not release.wait(5):
                    raise RuntimeError("test release timeout")
            result = original(*args, **kwargs)
            result.parsed["direction"] = "左侧" if which == 2 else "右侧"
            return result
        self.runner.infer_image = vision
        first = asyncio.create_task(self.post("帮我找可乐"))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 3))
            second = await self.post("帮我找入口")
            self.assertEqual(second.status_code, 200)
            self.assertEqual(self.store.get(self.id()).intent, "find_entrance")
        finally:
            release.set()
        old = (await first).json()
        self.assertEqual(self.store.get(self.id()).intent, "find_entrance")
        self.assertFalse(old["state_current"])
        fresh = (await self.post("帮我找入口")).json()
        self.assertNotIn("左右对不上", fresh["result"]["speech"])
        self.assertTrue(fresh["speak"])

    async def test_silent_frame_and_third_sentence_drop_when_both_routes_busy(self):
        started = [threading.Event(), threading.Event()]
        release = threading.Event()
        original = self.runner.infer_image
        count = 0
        def vision(*args, **kwargs):
            nonlocal count
            which = count
            count += 1
            started[which].set()
            if not release.wait(5):
                raise RuntimeError("test release timeout")
            return original(*args, **kwargs)
        self.runner.infer_image = vision
        first = asyncio.create_task(self.post("帮我找可乐"))
        second = None
        try:
            self.assertTrue(await asyncio.to_thread(started[0].wait, 3))
            second = asyncio.create_task(self.post("帮我找入口"))
            self.assertTrue(await asyncio.to_thread(started[1].wait, 3))
            self.assertEqual((await self.post()).status_code, 429)
            self.assertEqual((await self.post("帮我找收银台")).status_code, 429)
        finally:
            release.set()
            await first
            if second:
                await second
        self.assertEqual(count, 2)


    async def _cancel_while_vision_runs(self, *, voice=False, new_goal=False):
        started = threading.Event()
        release = threading.Event()
        original = self.runner.infer_image
        count = 0
        def vision(*args, **kwargs):
            nonlocal count
            count += 1
            which = count
            if which == 1:
                started.set()
                if not release.wait(5):
                    raise RuntimeError("test release timeout")
            result = original(*args, **kwargs)
            result.parsed["direction"] = "左侧" if which == 1 else "右侧"
            result.parsed["target_visible"] = True
            return result
        self.runner.infer_image = vision
        pending = asyncio.create_task(self.post("帮我找可乐"))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 3))
            if voice:
                cancel = await self.post("不找了")
                self.assertEqual(cancel.json()["task"]["decision"], "cancel")
                self.assertTrue(cancel.json()["speak"])
            else:
                cancel = await self.client.post("/task/cancel", data={"session_id": self.id()})
            self.assertEqual(cancel.status_code, 200)
            self.assertEqual(self.store.get(self.id()).main_task, "")
            if new_goal:
                latest = await self.post("帮我找入口")
                self.assertEqual(latest.status_code, 200)
                self.assertTrue(latest.json()["speak"])
                self.assertNotIn("左右对不上", latest.json()["result"]["speech"])
        finally:
            release.set()
        old = (await pending).json()
        self.assertFalse(old["state_current"])
        self.assertFalse(old["speak"])
        if new_goal:
            self.assertEqual(self.store.get(self.id()).intent, "find_entrance")
        else:
            self.assertEqual(self.store.get(self.id()).main_task, "")
            self.assertTrue(self.store.get(self.id()).done)

    async def test_button_cancel_invalidates_inflight_vision(self):
        await self._cancel_while_vision_runs()

    async def test_voice_cancel_suppresses_the_older_vision(self):
        await self._cancel_while_vision_runs(voice=True)

    async def test_new_goal_after_cancel_ignores_old_direction_conflicts(self):
        await self._cancel_while_vision_runs(new_goal=True)
