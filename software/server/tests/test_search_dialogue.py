import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from minicpmo_runner import MiniCPMOAccessibilityRunner, InferenceResult, normalize_result
from server import create_app
from services.task_memory import TaskMemory, TaskMemoryStore, revise_main_task
from services.search_dialogue import CORPUS, search_control
from services.sensing import object_found
from services.fusion import stabilize_live_result


class SearchDialogueTests(unittest.TestCase):
    def test_missing_or_candidate_target_cannot_inherit_old_location(self):
        for match, visible in [('candidate', False), ('exact', True)]:
            result = stabilize_live_result(dict(intent='find_product', direction='未确定',
                target_match=match, target_visible=visible, confidence='high', speech='还没看到咖啡'),
                '正前方', '咖啡在正前方')
            self.assertEqual(result['direction'], '未确定')
            self.assertFalse(object_found(result, 'find_product'))

    def test_corpus_preserves_target_even_after_previous_completion(self):
        old = TaskMemory('s', intent='find_product', target='我的咖啡', main_task='找我的咖啡', done=True)
        for control, lines in CORPUS.items():
            for line in lines:
                with self.subTest(line=line):
                    self.assertEqual(search_control(line, old), control)
                    self.assertEqual(revise_main_task(old, line).target, '我的咖啡')
        for line in ['找到了？没有', '不找了，帮我找水', '找我的手机', '谢谢']:
            self.assertEqual(search_control(line, old), '')

    def test_location_requires_explicit_identity_evidence(self):
        data = dict(direction='正前方', anchor='桌子', confidence='high', speech='咖啡在你正前方')
        self.assertFalse(object_found(data, 'find_product'))
        data.update(target_visible=True, target_match='candidate')
        self.assertFalse(object_found(data, 'find_product'))
        data['target_match'] = 'exact'
        self.assertTrue(object_found(data, 'find_product'))
        data['target_visible'] = False
        self.assertFalse(object_found(data, 'find_product'))

    def test_iced_drink_retry_location_and_user_completion(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.load()
        store = TaskMemoryStore()
        data = dict(intent='find_product', target='我的咖啡', target_visible=False,
                    target_match='candidate', candidate_description='透明杯里的深色冰饮',
                    direction='正前方', confidence='high', anchor='桌子', scene='桌上的冰饮', risk_level='low')
        def infer(*args, **kwargs):
            return InferenceResult(answer='', raw_answer='', parsed=normalize_result(data), latency_ms=0)
        with patch.object(runner, 'infer_image', side_effect=infer), TestClient(create_app(runner, app_token='', task_store=store)) as client:
            def ask(text):
                response = client.post('/infer', files={'image': ('cup.jpg', b'image', 'image/jpeg')},
                                       data={'session_id': 'coffee-loop', 'spoken_text': text, 'mode': 'precise'})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()
            first = ask('找我的咖啡')
            self.assertEqual(first['task']['stage'], 'candidate')
            self.assertFalse(first['task']['found'])
            self.assertIn('还不能确认', first['result']['speech'])
            # A mistaken classifier must not turn retry into cancellation/chat/new target.
            with patch.object(runner, 'classify_utterance', return_value='{"intent":"先停下","kind":"chat"}'):
                retry = ask('我还是没有找到')
            self.assertEqual(retry['result']['target'], '我的咖啡')
            self.assertEqual(retry['understanding']['kind'], 'task')
            data.update(target_match='exact', target_visible=True)
            located = ask('再帮我找找')
            self.assertEqual(located['task']['stage'], 'located')
            self.assertFalse(located['task']['completed'])
            self.assertIn('你找到了吗', located['result']['speech'])
            self.assertFalse(store.get('coffee-loop').done)
            done = ask('我找到了')
            self.assertTrue(done['task']['completed'])
            self.assertTrue(store.get('coffee-loop').done)
            self.assertIn('寻找结束', done['result']['speech'])
            watch = ask('')
            self.assertEqual(watch['understanding']['kind'], 'watch')
            reopened = ask('没找到')
            self.assertEqual(reopened['result']['target'], '我的咖啡')
            self.assertFalse(store.get('coffee-loop').done)
            cancelled = ask('不找了')
            self.assertEqual(cancelled['task']['decision'], 'cancel')
