import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from minicpmo_runner import InferenceResult, MiniCPMOAccessibilityRunner, humanize_search_speech, normalize_result
from server import create_app
from services.search_dialogue import search_feedback
from services.task_memory import TaskMemory, TaskMemoryStore


class SearchDialogueTests(unittest.TestCase):
    def setUp(self):
        self.runner = MiniCPMOAccessibilityRunner(mock=True)
        self.runner.load()
        self.store = TaskMemoryStore()
        self.client = TestClient(create_app(self.runner, app_token='', task_store=self.store))

    def infer(self, spoken='', **data):
        response = self.client.post('/infer', data={'session_id':self.id(), 'spoken_text':spoken, **data},
                                    files={'image':('test.jpg',b'image','image/jpeg')})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_candidate_does_not_complete_until_user_confirms(self):
        candidate = self.infer('帮我找咖啡')
        self.assertTrue(candidate['task']['candidate'])
        self.assertFalse(candidate['task']['found'])
        self.assertFalse(self.store.get(self.id()).done)
        self.assertIn('是你要找的吗',candidate['result']['speech'])
        self.assertTrue(self.store.get(self.id()).candidate)
        self.assertTrue(self.infer('你好')['task']['awaiting_confirmation'])
        with patch.object(self.runner,'infer_image',side_effect=AssertionError('confirmation needs no vision')):
            confirmed = self.infer('对，就是这个')
        self.assertTrue(confirmed['task']['found'])
        self.assertTrue(self.store.get(self.id()).done)
        self.assertEqual(confirmed['task']['phase'],'completed')
        self.assertIn('这次寻找结束',confirmed['result']['speech'])
        idle = self.infer(mode='live')
        self.assertEqual(idle['understanding']['kind'],'watch')

    def test_not_found_reopens_completed_task_without_changing_target(self):
        self.infer('帮我找我的咖啡')
        self.infer('找到了')
        response = self.infer('我还是没有找到。😔')
        self.assertFalse(response['task']['found'])
        self.assertEqual(response['task']['target'],'我的咖啡')
        self.assertEqual(self.store.get(self.id()).target,'我的咖啡')
        self.assertFalse(self.store.get(self.id()).done)
        self.assertEqual(self.infer(mode='live')['understanding']['kind'],'task')

    def test_reject_candidate_keeps_target_and_withdraws_candidate(self):
        self.infer('帮我找咖啡')
        response = self.infer('不是这个')
        self.assertFalse(response['task']['candidate'])
        self.assertFalse(response['task']['found'])
        self.assertEqual(response['task']['target'],'咖啡')
        self.assertIn('不把刚才那个当作目标',response['result']['speech'])
        self.assertFalse(self.store.get(self.id()).candidate)

    def test_question_and_ambiguous_yes_never_complete_task(self):
        previous = TaskMemory('s',intent='find_product',target='咖啡',main_task='找咖啡',candidate=True)
        for text in ('找到了吗','找到了没','拿到了吗','是不是这个','还没找到','找到了但是不是我的'):
            self.assertNotEqual(search_feedback(text,previous),'confirm',text)
        previous.candidate = False
        self.assertEqual(search_feedback('对',previous),'')
        self.assertEqual(search_feedback('拿到了',previous),'confirm')
        self.assertEqual(search_feedback('不找了',previous),'')
        self.assertEqual(search_feedback('找到了',None),'')
        self.infer('帮我找咖啡')
        response = self.infer('找到了吗')
        self.assertFalse(response['task']['found'])
        self.assertEqual(response['task']['target'],'咖啡')

    def test_iced_drink_is_candidate_without_claiming_coffee_or_ownership(self):
        self.runner.infer_image = lambda *a,**kw: InferenceResult('draft',1,parsed=normalize_result({
            'intent':'find_product','target_visible':False,'candidate_visible':True,
            'candidate_name':'冰饮杯','direction':'正前方','confidence':'medium',
            'anchor':'桌子','reference_form':'平面','risk_level':'low'}))
        response = self.infer('帮我找我的咖啡')
        self.assertTrue(response['task']['candidate'])
        self.assertFalse(response['task']['found'])
        self.assertFalse(response['result']['target_visible'])
        self.assertIn('冰饮杯',response['result']['speech'])
        self.assertIn('还不能确认',response['result']['speech'])
        self.assertNotIn('我的咖啡在你',response['result']['speech'])

    def test_safety_rejection_blocks_even_a_visible_drink_candidate(self):
        reviewer = SimpleNamespace(review=lambda *a:{'approved':False,'status':'rejected'})
        self.runner.infer_image = lambda *a,**kw: InferenceResult('draft',1,parsed=normalize_result({
            'intent':'find_product','target_visible':False,'candidate_visible':True,
            'candidate_name':'杯子','direction':'正前方','confidence':'high','risk_level':'high'}))
        self.client = TestClient(create_app(self.runner,app_token='',task_store=self.store,safety_reviewer=reviewer))
        response = self.infer('帮我找咖啡')
        self.assertFalse(response['task']['candidate'])
        self.assertFalse(response['task']['found'])
        self.assertFalse(self.store.get(self.id()).candidate)

    def test_cancel_and_new_goal_clear_candidate_state(self):
        self.infer('帮我找咖啡')
        cancelled = self.infer('不找了')
        self.assertEqual(cancelled['task']['decision'],'cancel')
        self.assertEqual(self.store.get(self.id()).main_task,'')
        response = self.infer('帮我找杯子')
        self.assertEqual(response['task']['target'],'杯子')

    def test_old_saved_tasks_load_without_candidate_field(self):
        import json
        import time
        store = TaskMemoryStore(':memory:')
        store._conn.execute('INSERT INTO task_memory VALUES (?,?,?)',
                            ('old',json.dumps({'main_task':'找咖啡','updated_at':time.time(),'done':True}),time.time()))
        loaded = store.get('old')
        self.assertTrue(loaded.done)
        self.assertFalse(loaded.candidate)
        store.close()

    def test_named_corrections_and_confirmation_keep_original_goal(self):
        previous = TaskMemory('s',intent='find_product',target='我的咖啡',main_task='找我的咖啡',candidate=True)
        for text in ('我还是没有找到我的咖啡','咖啡还没找到','还没拿到'):
            self.assertEqual(search_feedback(text,previous),'retry',text)
        self.assertEqual(search_feedback('这不是我的咖啡',previous),'reject')
        self.assertEqual(search_feedback('对，这就是我的咖啡',previous),'confirm')

    def test_confirmation_stays_pending_when_candidate_leaves_camera(self):
        self.infer('帮我找咖啡')
        original = self.runner.infer_image
        def missing(*a,**kw):
            result = original(*a,**kw)
            result.parsed.update(target_visible=False,candidate_visible=False,direction='未确定')
            return result
        self.runner.infer_image = missing
        response = self.infer(mode='live')
        self.assertFalse(response['task']['candidate'])
        self.assertTrue(response['task']['awaiting_confirmation'])
        self.assertTrue(self.store.get(self.id()).candidate)
        self.assertTrue(self.infer('对，就是这个')['task']['found'])
