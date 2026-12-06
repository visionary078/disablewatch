import asyncio
import io
import threading
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from minicpmo_runner import InferenceResult, MiniCPMOAccessibilityRunner
from model_api import ModelProfile, RemoteModelResponse
from server import _build_asr_handler, create_app
from services.asr import ASRHandler
from services.chat_turns import ChatTurnStore
from services.collab import select_route
from services.safety_review import SafetyReviewer, UNCONFIRMED, needs_review


class ConfigurationTests(unittest.TestCase):
    def test_siliconflow_reuses_one_key_and_replaces_legacy_whisper_default(self):
        with patch.dict('os.environ', {'MODEL_API_BASE_URL': 'https://api.siliconflow.cn/v1',
                'MODEL_API_KEY': 'shared-key', 'ASR_API_BASE_URL': 'https://api.siliconflow.cn/v1',
                'ASR_API_KEY': '', 'ASR_MODEL': 'whisper-1'}):
            handler = _build_asr_handler(SimpleNamespace(mock=False))
        self.assertEqual(handler.model, 'FunAudioLLM/SenseVoiceSmall')
        self.assertEqual(handler.api_key, 'shared-key')

    def test_different_asr_origin_does_not_receive_visual_key(self):
        with patch.dict('os.environ', {'MODEL_API_BASE_URL': 'https://api.siliconflow.cn/v1',
                'MODEL_API_KEY': 'private-visual-key', 'ASR_API_BASE_URL': 'https://other.example/v1',
                'ASR_API_KEY': '', 'ASR_MODEL': ''}):
            handler = _build_asr_handler(SimpleNamespace(mock=False))
        self.assertEqual(handler.api_key, '')

    def test_asr_auth_failure_is_service_error_and_hides_provider_body(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        handler = ASRHandler(base_url='https://api.siliconflow.cn/v1', api_key='test', model='FunAudioLLM/SenseVoiceSmall')
        failure = urllib.error.HTTPError('https://api.siliconflow.cn/v1', 401, 'unauthorized', {}, io.BytesIO(b'private-provider-body'))
        with patch('services.asr.urllib.request.urlopen', side_effect=failure):
            with TestClient(create_app(runner, app_token='', asr_handler=handler)) as client:
                response = client.post('/asr', files={'audio': ('speech.wav', b'RIFFaudio', 'audio/wav')})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['detail']['code'], 'asr_auth_failed')
        self.assertNotIn('private-provider-body', response.text)
        self.assertNotIn('没听清', response.text)

    def test_pending_question_is_shared_and_completions_keep_turn_order(self):
        store = ChatTurnStore()
        store.begin('s', '第一句', 1)
        store.begin('s', '第二句', 2)
        self.assertEqual([x['text'] for x in store.recent('s', exclude_turn=2)], ['第一句'])
        store.complete('s', '第二答', 2)
        store.complete('s', '第一答', 1)
        self.assertEqual([x['text'] for x in store.recent('s')], ['第一句', '第一答', '第二句', '第二答'])

    def test_round_robin_uses_idle_lane_without_overcommitting(self):
        self.assertEqual(select_route(False, False, 'hello', 'model2'), 'model2')
        self.assertEqual(select_route(True, False, 'hello'), 'model2')
        self.assertEqual(select_route(False, True, 'hello', 'model2'), 'model1')
        self.assertEqual(select_route(True, True, 'hello'), 'drop')

    def test_shared_history_does_not_merge_session_keys_with_long_common_prefix(self):
        store = ChatTurnStore()
        prefix = 'x' * 128
        store.begin(prefix + 'a', 'first session', 1)
        store.begin(prefix + 'b', 'second session', 1)
        self.assertEqual(store.recent(prefix + 'a')[0]['text'], 'first session')
        self.assertEqual(store.recent(prefix + 'b')[0]['text'], 'second session')


class ReviewTests(unittest.TestCase):
    def test_chat_skips_review_and_safety_advice_requires_it(self):
        self.assertFalse(needs_review({'speech': '你好，我在听。', 'risk_level': 'low'}))
        self.assertTrue(needs_review({'speech': '左边有台阶。', 'risk_level': 'low'}))
        self.assertTrue(needs_review({'intent': 'guide_way', 'risk_level': 'low'}))
        self.assertTrue(needs_review({'speech': '这样处理。', 'risk_level': 'low'}, classification='{"safety_related":true}'))

    def test_review_is_an_independent_non_thinking_request_using_the_same_key(self):
        profile = ModelProfile('primary', 'https://api.siliconflow.cn/v1', 'Qwen/test', api_key='one-shared-key')
        captured = {}
        def complete(selected, image, prompt):
            captured.update(profile=selected, prompt=prompt)
            return RemoteModelResponse('{"approved":true,"direction":"左侧","reason":"图像清楚"}', 'primary', 'Qwen/test')
        gateway = SimpleNamespace(default_profile='primary', profiles={'primary': profile}, client=SimpleNamespace(complete=complete))
        reviewer = SafetyReviewer(SimpleNamespace(gateway=gateway))
        result = reviewer.review('frame.jpg', {'speech': '左边有台阶。', 'direction': '左侧'}, '', 'model2')
        self.assertTrue(result['approved'])
        self.assertEqual(captured['profile'].api_key, 'one-shared-key')
        self.assertFalse(captured['profile'].extra_body['enable_thinking'])
        self.assertIn('独立检查', captured['prompt'])

    def test_malformed_or_conflicting_review_never_approves(self):
        profile = ModelProfile('primary', 'https://api.siliconflow.cn/v1', 'Qwen/test')
        for answer in ('not JSON', '{"approved":true,"direction":"右侧","reason":"opposite"}', '{"approved":"true"}'):
            gateway = SimpleNamespace(default_profile='primary', profiles={'primary': profile},
                client=SimpleNamespace(complete=lambda *a: RemoteModelResponse(answer, 'primary', 'test')))
            self.assertFalse(SafetyReviewer(SimpleNamespace(gateway=gateway)).review('frame.jpg', {'direction': '左侧'}, '', 'model2')['approved'])

    def test_rejected_safety_draft_is_replaced_before_response(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        runner.infer_image = lambda *a: InferenceResult('draft', 1, parsed={
            'speech': '往左走。', 'direction': '左侧', 'risk_level': 'high', 'intent': 'avoid_obstacle'})
        calls = []
        def review(*args):
            calls.append(args)
            return {'approved': False, 'status': 'unavailable'}
        with TestClient(create_app(runner, app_token='', safety_reviewer=SimpleNamespace(review=review))) as client:
            response = client.post('/infer', files={'image': ('test.jpg', b'image', 'image/jpeg')})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['result']['speech'], UNCONFIRMED)
        self.assertEqual(response.json()['result']['direction'], '未确定')
        self.assertEqual(response.json()['raw_answer'], '')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-1], 'model2')


class ReviewConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_conflicting_directions_cannot_complete_the_search(self):
        from services.task_memory import TaskMemoryStore
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        started = [threading.Event(), threading.Event()]
        release = [threading.Event(), threading.Event()]
        count = 0
        def infer(*args):
            nonlocal count
            which = count
            count += 1
            started[which].set()
            if not release[which].wait(3):
                raise RuntimeError('test timeout')
            return InferenceResult('draft', 1, parsed={'speech': '看到了。',
                'direction': '左侧' if which == 0 else '右侧', 'confidence': 'high',
                'target_visible': True, 'anchor': '货架', 'level': '手高这一层',
                'risk_level': 'low', 'intent': 'find_product'})
        runner.infer_image = infer
        store = TaskMemoryStore()
        app = create_app(runner, app_token='', task_store=store)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            async def post():
                return await client.post('/infer', data={'session_id': 'conflict-completion', 'spoken_text': '帮我找可乐'},
                                         files={'image': ('test.jpg', b'image', 'image/jpeg')})
            first = asyncio.create_task(post())
            second = None
            try:
                self.assertTrue(await asyncio.to_thread(started[0].wait, 2))
                second = asyncio.create_task(post())
                self.assertTrue(await asyncio.to_thread(started[1].wait, 2))
                release[0].set()
                await first
                release[1].set()
                response = (await second).json()
                self.assertIn('左右对不上', response['result']['speech'])
                self.assertEqual(response['result']['direction'], '未确定')
                self.assertFalse(response['task']['found'])
                self.assertNotEqual(response['result']['task_decision'], 'done')
                self.assertFalse(store.get('conflict-completion').done)
            finally:
                for event in release:
                    event.set()
                await first
                if second is not None:
                    await second

    async def test_overlapping_chat_shares_pending_question_without_safety_call(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        started, release = threading.Event(), threading.Event()
        contexts = []
        def chat(text, history, notes=''):
            contexts.append((text, history))
            if text == '你好':
                started.set()
                if not release.wait(3):
                    raise RuntimeError('test timeout')
            return '我在听。'
        runner.chat_reply = chat
        def unexpected_review(*args):
            raise AssertionError('ordinary chat must not invoke safety review')
        app = create_app(runner, app_token='', safety_reviewer=SimpleNamespace(review=unexpected_review))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            async def post(text):
                return await client.post('/infer', data={'session_id': 'chat-overlap', 'spoken_text': text},
                                         files={'image': ('test.jpg', b'image', 'image/jpeg')})
            first = asyncio.create_task(post('你好'))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                second = await asyncio.wait_for(post('你还在吗'), timeout=2)
                self.assertEqual(second.status_code, 200)
                self.assertEqual(second.json()['safety_review']['status'], 'not_required')
                self.assertTrue(any(x['text'] == '你好' for x in contexts[1][1]))
            finally:
                release.set()
                await first

    async def test_two_safety_turns_release_generating_lanes_before_cross_review(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        barrier = threading.Barrier(2)
        def infer(*args):
            barrier.wait(timeout=3)
            return InferenceResult('draft', 1, parsed={'speech': '注意台阶。', 'direction': '未确定',
                'risk_level': 'high', 'intent': 'avoid_obstacle'})
        runner.infer_image = infer
        reviewed = []
        def review(*args):
            reviewed.append(args[-1])
            return {'status': 'approved', 'approved': True}
        app = create_app(runner, app_token='', safety_reviewer=SimpleNamespace(review=review))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            async def post(text):
                return await client.post('/infer', data={'session_id': 'cross-review', 'spoken_text': text},
                                         files={'image': ('test.jpg', b'image', 'image/jpeg')})
            responses = await asyncio.wait_for(asyncio.gather(post('帮我找入口'), post('帮我看障碍')), timeout=5)
        self.assertEqual([x.status_code for x in responses], [200, 200])
        self.assertEqual(sorted(reviewed), ['model1', 'model2'])
