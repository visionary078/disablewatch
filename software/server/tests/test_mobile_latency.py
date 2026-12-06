import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from model_api import ModelGateway, ModelProfile, RemoteModelResponse
from prompts import build_accessibility_prompt
from services.asr import ASRHandler, ASRServiceError
from services.utterance import has_explicit_intent
from services.detail import detail_topic
from services.safety_review import needs_review


class MobileLatencyTests(unittest.TestCase):
    def test_watch_budget_is_per_request_and_preserves_precise_profile(self):
        profile = ModelProfile('primary', 'https://example.test/v1', 'vision', max_tokens=700,
                               timeout=30, extra_body={'max_tokens':700,'enable_thinking':False})
        gateway = ModelGateway({'primary':profile}, 'primary')
        received = []
        def complete(selected, *args, **kwargs):
            received.append(selected)
            return RemoteModelResponse('{}','primary','vision')
        gateway.client = SimpleNamespace(complete=complete)
        gateway.complete('image.jpg','watch',max_tokens=192)
        gateway.complete('image.jpg','precise')
        self.assertEqual(received[0].extra_body['max_tokens'],192)
        self.assertEqual(received[0].timeout,4)
        self.assertEqual(received[1].extra_body['max_tokens'],700)
        self.assertEqual(profile.max_tokens,700)

    def test_short_watch_prompt_still_requires_hazard_checks_and_no_movement(self):
        prompt = build_accessibility_prompt('look',mode='watch')
        self.assertIn('台阶',prompt)
        self.assertIn('risk_level=high',prompt)
        self.assertIn('不建议向前或左右移动',prompt)
        self.assertNotIn('place_index',prompt)
        self.assertLess(len(prompt),len(build_accessibility_prompt('look',mode='live')))

    def test_only_unambiguous_nonmedical_commands_skip_classification(self):
        self.assertTrue(has_explicit_intent('帮我找杯子'))
        self.assertTrue(has_explicit_intent('不找了'))
        for text in ('不要帮我找杯子','看看这个药怎么吃','为什么你说帮我找杯子','前面安全吗'):
            self.assertFalse(has_explicit_intent(text),text)

    def test_obstacle_question_keeps_safety_review_and_is_not_label_reading(self):
        self.assertTrue(has_explicit_intent('前面有障碍吗'))
        self.assertEqual(detail_topic('前面有障碍吗'),'')
        self.assertTrue(needs_review({'risk_level':'low'},'前面有障碍吗'))


class ASRDeadlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_retry_recovers_transient_failure(self):
        handler=ASRHandler(base_url='https://example.test/v1',api_key='test')
        failure=ASRServiceError('asr_timeout','timeout')
        with patch('services.asr._transcribe_remote',side_effect=[failure,'杯子']) as request:
            result=await handler.transcribe(b'audio','speech.wav')
        self.assertEqual(result['text'],'杯子')
        self.assertEqual(request.call_count,2)
        self.assertEqual(request.call_args.args[-1],4)

    async def test_authentication_failure_is_not_retried(self):
        handler=ASRHandler(base_url='https://example.test/v1',api_key='test')
        with patch('services.asr._transcribe_remote',side_effect=ASRServiceError('asr_auth_failed','auth')) as request:
            with self.assertRaises(ASRServiceError):
                await handler.transcribe(b'audio','speech.wav')
        self.assertEqual(request.call_count,1)

    async def test_overall_deadline_returns_an_explicit_timeout(self):
        handler=ASRHandler(base_url='https://example.test/v1',timeout=0.03)
        async def stalled(*args):
            await asyncio.Event().wait()
        with patch('services.asr.asyncio.to_thread',side_effect=stalled):
            with self.assertRaises(ASRServiceError) as error:
                await handler.transcribe(b'audio','speech.wav')
        self.assertEqual(error.exception.code,'asr_timeout')
