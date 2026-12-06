import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover
    TestClient = None

from minicpmo_runner import MiniCPMOAccessibilityRunner
from services.task_memory import TaskMemoryStore
from services.sensing import band_from_tof_mm, object_found, sensors_for
from services.utterance import object_location_target, understand_speech

if TestClient is not None:
    from server import create_app


class UtteranceUnderstandingTests(unittest.TestCase):
    def test_rules_still_hear_a_clear_search(self):
        heard = understand_speech("帮我找可乐")
        self.assertEqual(heard["source"], "rule")
        self.assertEqual(heard["intent"], "find_product")
        self.assertEqual(heard["label"], "找东西")

    def test_location_question_keeps_the_object_as_target(self):
        heard = understand_speech("告诉我可乐在哪")
        self.assertEqual((heard["intent"], heard["target"]), ("find_product", "可乐"))
        self.assertEqual(understand_speech("收银台在哪")["intent"], "find_cashier")
        self.assertEqual(object_location_target("我在哪"), "")

    def test_model_json_overrides_a_misleading_sentence(self):
        heard = understand_speech(
            "我要走了",
            '{"intent":"指路","target":"出口","summary":"你是想离开这里"}',
        )
        self.assertEqual(heard["source"], "model")
        self.assertEqual(heard["intent"], "guide_way")
        self.assertEqual(heard["target"], "出口")
        self.assertEqual(heard["summary"], "你是想离开这里")

    def test_model_can_name_a_thing_without_the_word_find(self):
        heard = understand_speech(
            "我渴了想喝点甜的",
            '{"intent":"找东西","target":"甜的饮料","summary":"你想找甜的饮料"}',
        )
        self.assertEqual(heard["intent"], "find_product")
        self.assertEqual(heard["kind"], "task")
        self.assertEqual(heard["target"], "甜的饮料")

    def test_a_sentence_is_not_a_thing_to_find(self):
        heard = understand_speech("没有问他")
        self.assertEqual(heard["kind"], "chat")
        self.assertNotEqual(heard["intent"], "find_product")

    def test_small_talk_is_not_a_search(self):
        heard = understand_speech("今天天气怎么样")
        self.assertEqual(heard["kind"], "chat")
        self.assertEqual(heard["intent"], "")
        news = understand_speech("今天有什么大事发生")
        self.assertEqual(news["kind"], "chat")
        self.assertEqual(news["intent"], "")

    def test_why_questions_stay_in_chat(self):
        why = understand_speech("为什么")
        self.assertEqual(why["kind"], "chat")
        meaning = understand_speech("这是什么意思")
        self.assertEqual(meaning["kind"], "chat")
        way = understand_speech("怎么走")
        self.assertEqual(way["kind"], "task")
        self.assertEqual(way["intent"], "guide_way")

    def test_tof_reading_becomes_a_coarse_band(self):
        self.assertEqual(band_from_tof_mm(300), "半臂")
        self.assertEqual(band_from_tof_mm(500), "一臂")
        self.assertEqual(band_from_tof_mm(1200), "较近")
        self.assertEqual(band_from_tof_mm(3000), "较远")
        self.assertEqual(band_from_tof_mm(""), "无法判断")
        self.assertEqual(sensors_for("task"), {"camera": True, "tof": True})
        self.assertEqual(sensors_for("chat"), {"camera": False, "tof": False})

    def test_object_found_needs_a_place(self):
        seen = {
            "target_visible": True, "target_match": "exact",
            "direction": "右前方",
            "confidence": "medium",
            "anchor": "柜子",
            "speech": "正在帮你找红色的瓶子。在你右前方的柜子。",
        }
        missing = {
            "direction": "未确定",
            "confidence": "low",
            "speech": "还在帮你找红色的瓶子。",
        }
        self.assertTrue(object_found(seen, "find_product"))
        self.assertFalse(object_found(missing, "find_product"))
        self.assertFalse(object_found(seen, "guide_way"))
        hidden = dict(seen, target_visible=False)
        self.assertFalse(object_found(hidden, "find_product"))


@unittest.skipIf(TestClient is None, "未安装 fastapi，跳过接口测试")
class UtteranceInferTests(unittest.TestCase):
    def test_location_is_not_a_detail_and_price_keeps_its_own_label(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        client = TestClient(create_app(runner, app_token="secret", task_store=TaskMemoryStore()))
        for text, expected_intent, expected_detail, target in (
            ("告诉我可乐在哪", "find_product", "", "可乐"),
            ("这瓶水多少钱", "read_price", "价格", None),
        ):
            with self.subTest(text=text):
                response = client.post(
                    "/infer",
                    files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
                    data={"spoken_text": text, "session_id": text, "client": "phone", "mode": "precise"},
                    headers={"X-App-Token": "secret"},
                )
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body["task"]["intent"], expected_intent)
                self.assertEqual(body["understanding"]["detail"], expected_detail)
                if target:
                    self.assertEqual(body["result"]["target"], target)

    def test_infer_uses_model_intent_instead_of_keywords(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        runner.classify_utterance = lambda text: (
            '{"intent":"指路","target":"出口","summary":"你是想离开这里"}'
        )
        client = TestClient(create_app(runner, app_token="secret", task_store=TaskMemoryStore()))
        response = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"spoken_text": "我要走了", "session_id": "intent", "user_id": "user-intent", "mode": "precise"},
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["understanding"]["source"], "model")
        self.assertEqual(body["understanding"]["label"], "指路")
        self.assertEqual(body["understanding"]["summary"], "你是想离开这里")
        self.assertEqual(body["task"]["intent"], "guide_way")
        self.assertIn("先停下", body["result"]["speech"])
        self.assertIn("手杖", body["result"]["speech"])
        self.assertNotIn("正在帮你找", body["result"]["speech"])
        self.assertEqual(body["understanding"]["kind"], "task")
        self.assertTrue(body["sensors"]["camera"])
        self.assertTrue(body["sensors"]["tof"])

    def test_small_talk_skips_the_camera_model(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        client = TestClient(create_app(runner, app_token="secret", task_store=TaskMemoryStore()))
        response = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"spoken_text": "今天天气怎么样", "session_id": "chat", "user_id": "user-chat", "mode": "precise"},
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["understanding"]["kind"], "chat")
        self.assertNotIn("正在帮你找", body["result"]["speech"])
        self.assertNotIn("天气", body["task"]["main_task"])
        self.assertFalse(body["sensors"]["camera"])
        self.assertFalse(body["sensors"]["tof"])
        self.assertNotIn("米", body["result"]["speech"])

    def test_cancel_clears_the_find_task(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        store = TaskMemoryStore()
        client = TestClient(create_app(runner, app_token="secret", task_store=store))
        headers = {"X-App-Token": "secret"}
        started = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"spoken_text": "帮我找可乐", "session_id": "cancel", "user_id": "user-cancel", "mode": "precise"},
            headers=headers,
        )
        self.assertEqual(started.status_code, 200)
        self.assertIn("可乐", started.json()["result"]["speech"])
        stopped = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={"spoken_text": "停止寻找", "session_id": "cancel", "user_id": "user-cancel", "mode": "precise"},
            headers=headers,
        )
        self.assertEqual(stopped.status_code, 200)
        body = stopped.json()
        self.assertEqual(body["task"]["decision"], "cancel")
        self.assertEqual(body["task"]["main_task"], "")
        self.assertIn("不找了", body["result"]["speech"])
        button = client.post("/task/cancel", data={"session_id": "cancel"}, headers=headers)
        self.assertEqual(button.status_code, 200)
        self.assertEqual(button.json()["main_task"], "")

    def test_weather_note_is_spoken(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        client = TestClient(create_app(runner, app_token="secret", task_store=TaskMemoryStore()))
        response = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={
                "spoken_text": "天气咋样",
                "session_id": "weather",
                "mode": "precise",
                "web_notes": "你这边现在晴，大约23度。",
            },
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 200)
        speech = response.json()["result"]["speech"]
        self.assertIn("23度", speech)
        self.assertNotIn("我在听", speech)
        self.assertNotIn("无法准确判断", speech)

    def test_task_uses_tof_millimetres_as_a_band(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        client = TestClient(create_app(runner, app_token="secret", task_store=TaskMemoryStore()))
        response = client.post(
            "/infer",
            files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
            data={
                "spoken_text": "帮我找可乐",
                "session_id": "tof",
                "user_id": "user-tof",
                "mode": "precise",
                "tof_mm": "500",
            },
            headers={"X-App-Token": "secret"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["understanding"]["kind"], "task")
        self.assertEqual(body["result"]["distance_band"], "一臂")
        self.assertIn("一臂远", body["result"]["speech"])
        self.assertNotIn("看起来已接近", body["result"]["speech"])
        self.assertTrue(body["task"]["located"])
        self.assertTrue(body["sensors"]["camera"])
        self.assertTrue(body["sensors"]["tof"])
        self.assertNotIn("米", body["result"]["speech"])
        self.assertNotIn("500", body["result"]["speech"])


    def test_explanations_reach_chat_through_the_infer_endpoint(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        client = TestClient(create_app(runner, app_token="explain", task_store=TaskMemoryStore()))
        for text in ("为什么天是蓝的", "这是什么意思", "为什么价格上涨"):
            with self.subTest(text=text):
                response = client.post("/infer",
                    files={"image": ("scene.jpg", b"fake-jpeg", "image/jpeg")},
                    data={"spoken_text": text, "session_id": text},
                    headers={"X-App-Token": "explain"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["understanding"]["kind"], "chat")
                self.assertFalse(response.json()["sensors"]["camera"])
