import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from minicpmo_runner import InferenceResult, MiniCPMOAccessibilityRunner, normalize_result
from server import create_app
from services.search_dialogue import search_control
from services.task_memory import TaskMemory, TaskMemoryStore


class SearchReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.runner = MiniCPMOAccessibilityRunner(mock=True)
        self.runner.load()
        self.store = TaskMemoryStore()
        self.data = dict(intent='find_product',target_visible=False,target_match='candidate',
                         candidate_description='透明杯里的深色冰饮',direction='正前方',confidence='high',
                         anchor='桌子',reference_form='平面',scene='桌上的饮品',risk_level='low')
        self.runner.infer_image = lambda *a,**kw: InferenceResult('',1,parsed=normalize_result(self.data))
        self.client = TestClient(create_app(self.runner,app_token='',task_store=self.store))

    def ask(self, text='', **data):
        response = self.client.post('/infer',data={'session_id':self.id(),'spoken_text':text,**data},
                                    files={'image':('test.jpg',b'image','image/jpeg')})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_candidate_preserves_location_without_claiming_exact_identity(self):
        response = self.ask('帮我找我的咖啡')
        self.assertEqual(response['task']['stage'],'candidate')
        self.assertEqual(response['result']['direction'],'正前方')
        self.assertIn('正前方',response['result']['speech'])
        self.assertIn('还不能确认',response['result']['speech'])
        self.assertFalse(response['result']['target_visible'])
        self.assertFalse(response['task']['completed'])

    def test_screenshot_negation_with_emoji_restores_completed_goal(self):
        self.ask('帮我找我的咖啡')
        self.assertTrue(self.ask('拿到了')['task']['completed'])
        with patch.object(self.runner,'classify_utterance',side_effect=AssertionError('rule wins')):
            reopened = self.ask('我还是没有找到。😔')
        self.assertEqual(reopened['result']['target'],'我的咖啡')
        self.assertFalse(self.store.get(self.id()).done)
        self.assertFalse(reopened['task']['completed'])

    def test_safety_rejection_removes_candidate_status_and_final_text_is_reviewed(self):
        self.data['risk_level']='high'
        reviewed=[]
        def review(image, parsed, *a):
            reviewed.append(parsed)
            return {'approved':False,'status':'rejected'}
        self.client = TestClient(create_app(self.runner,app_token='',task_store=self.store,
                                           safety_reviewer=SimpleNamespace(review=review)))
        response = self.ask('帮我找咖啡')
        self.assertIn('是你要找的吗',reviewed[0]['speech'])
        self.assertEqual(response['task']['stage'],'searching')
        self.assertFalse(response['task']['awaiting_confirmation'])
        self.assertEqual(response['result']['target_match'],'absent')
        self.assertEqual(response['result']['candidate_description'],'')
        self.assertNotIn('是你要找的吗',response['result']['speech'])

    def test_candidate_corpus_is_sanitized_before_review_and_not_rewritten_after(self):
        self.data.update(risk_level='high',candidate_description='两米外的冰饮')
        reviewed=[]
        def review(image, parsed, *a):
            reviewed.append(parsed['speech'])
            return {'approved':True,'status':'approved'}
        self.client = TestClient(create_app(self.runner,app_token='',task_store=self.store,
                                           safety_reviewer=SimpleNamespace(review=review)))
        response = self.ask('帮我找咖啡')
        self.assertNotIn('两米',reviewed[0])
        self.assertEqual(response['result']['speech'],reviewed[0])
        self.assertTrue(reviewed[0].startswith('注意'))

    def test_pending_confirmation_survives_chat_and_a_missing_frame(self):
        self.ask('帮我找咖啡')
        self.assertTrue(self.ask('你好')['task']['awaiting_confirmation'])
        self.data.update(target_match='absent',target_visible=False,candidate_description='',direction='未确定')
        missing = self.ask(mode='live')
        self.assertEqual(missing['task']['stage'],'searching')
        self.assertTrue(missing['task']['awaiting_confirmation'])
        with patch.object(self.runner,'infer_image',side_effect=AssertionError('no confirmation vision')):
            self.assertTrue(self.ask('对，就是这个')['task']['completed'])

    def test_named_negations_and_questions_cannot_complete_task(self):
        previous = TaskMemory('s',intent='find_product',target='我的咖啡',main_task='找我的咖啡')
        for text in ('我还是没有找到我的咖啡','咖啡还没找到','还没拿到','这不是我的咖啡'):
            self.assertEqual(search_control(text,previous),'retry',text)
        for text in ('找到了吗','拿到了吗','找到了？没有','对','找到了但是不是我的'):
            self.assertNotEqual(search_control(text,previous),'complete',text)
        previous.search_status='candidate'
        self.assertEqual(search_control('对，就是这个',previous),'complete')

    def test_reject_candidate_keeps_goal_and_withdraws_current_observation(self):
        self.ask('帮我找我的咖啡')
        response = self.ask('这不是我的咖啡。😔')
        self.assertEqual(response['task']['stage'],'searching')
        self.assertFalse(response['task']['awaiting_confirmation'])
        self.assertEqual(self.store.get(self.id()).target,'我的咖啡')
        self.assertIn('先排除',response['result']['speech'])
        self.assertNotIn('冰饮',response['result']['speech'])

    def test_low_confidence_candidate_does_not_request_confirmation(self):
        self.data['confidence']='low'
        response = self.ask('帮我找咖啡')
        self.assertEqual(response['task']['stage'],'searching')
        self.assertFalse(response['task']['awaiting_confirmation'])

    def test_safety_words_added_by_candidate_corpus_trigger_review(self):
        self.data['candidate_description']='旁边有开水的杯子'
        reviewed=[]
        def review(image, parsed, *a):
            reviewed.append(parsed['speech'])
            return {'approved':False,'status':'rejected'}
        self.client = TestClient(create_app(self.runner,app_token='',task_store=self.store,
                                           safety_reviewer=SimpleNamespace(review=review)))
        response = self.ask('帮我找咖啡')
        self.assertEqual(len(reviewed),1)
        self.assertIn('开水',reviewed[0])
        self.assertFalse(response['task']['awaiting_confirmation'])

    def test_reading_candidate_label_does_not_erase_pending_confirmation(self):
        self.ask('帮我找咖啡')
        response = self.ask('上面写着什么')
        self.assertTrue(response['task']['awaiting_confirmation'])
        self.assertIn(self.store.get(self.id()).search_status,{'candidate','located'})
        self.assertTrue(self.ask('对，就是这个')['task']['completed'])
