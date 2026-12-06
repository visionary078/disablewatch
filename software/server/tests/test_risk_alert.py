import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from minicpmo_runner import MiniCPMOAccessibilityRunner, InferenceResult
from server import create_app
from services.risk_alert import apply_risk_alert
from services.task_memory import TaskMemoryStore


class RiskAlertTests(unittest.TestCase):
    def test_high_risk_interrupts_task_without_location_completion(self):
        result = apply_risk_alert(dict(risk_level='high', confidence='high', obstacles=['台阶'],
            speech='咖啡在前面，继续向前。', target_visible=True, target_match='exact'))
        self.assertTrue(result['speech'].startswith('注意，先停下'))
        self.assertNotIn('继续向前', result['speech'])
        self.assertFalse(result['target_visible'])

    def test_uncertain_or_movement_advice_cannot_assure_passage(self):
        for speech, confidence in [('稍向左。','high'), ('空白画面。','low')]:
            result = apply_risk_alert(dict(speech=speech, confidence=confidence, risk_level='low'))
            self.assertIn('先停下',result['speech'])
            self.assertEqual(result['direction'],'未确定')

    def test_hazard_in_description_is_not_lost_to_wrong_low_risk_field(self):
        result = apply_risk_alert(dict(risk_level='low',confidence='high',speech='眼前是黑色台阶。'))
        self.assertEqual(result['risk_level'],'high')
        self.assertIn('先停下',result['speech'])
        cup = apply_risk_alert(dict(risk_level='low',confidence='high',speech='玻璃杯在桌上。'))
        self.assertEqual(cup['risk_level'],'low')

    def test_negated_hazards_are_ignored_without_hiding_positive_hazards(self):
        clear = apply_risk_alert(dict(risk_level='low',confidence='high',
            obstacles=['无障碍','没有台阶'],scene='前方没有看到障碍。',speech='画面清楚。'))
        self.assertEqual(clear['risk_level'],'low')
        self.assertEqual(clear['speech'],'画面清楚。')
        mixed = apply_risk_alert(dict(risk_level='low',confidence='high',
            obstacles=['无障碍'],scene='前方没有台阶，但左侧有车辆。'))
        self.assertEqual(mixed['risk_level'],'high')
        self.assertIn('车辆',mixed['obstacles'])
        self.assertNotIn('台阶',mixed['obstacles'])

    def test_default_does_not_instantiate_or_call_second_reviewer(self):
        runner = MiniCPMOAccessibilityRunner(mock=True); runner.load()
        runner.infer_image = lambda *a: InferenceResult('draft',0,parsed=dict(intent='avoid_obstacle',
            risk_level='high', confidence='high', speech='继续向前', obstacles=['台阶']))
        with patch.dict('os.environ', {'RISK_SECOND_REVIEW':'0'}), patch('server.SafetyReviewer',side_effect=AssertionError('extra request')):
            with TestClient(create_app(runner, app_token='', task_store=TaskMemoryStore())) as client:
                response=client.post('/infer',files={'image':('stairs.jpg',b'image','image/jpeg')},
                    data={'spoken_text':'前面有障碍吗','session_id':'risk-no-review'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['safety_review'],{'status':'disabled','approved':None})
        self.assertIn('先停下',response.json()['result']['speech'])

    def test_old_frame_cannot_commit_a_location_or_play_speech(self):
        runner = MiniCPMOAccessibilityRunner(mock=True);runner.load();store=TaskMemoryStore()
        with TestClient(create_app(runner,app_token='',task_store=store)) as client:
            response=client.post('/infer',files={'image':('old.jpg',b'image','image/jpeg')},
                data={'spoken_text':'帮我找杯子','session_id':'old-risk','frame_age_ms':'9000'})
        payload=response.json()
        self.assertTrue(payload['expired'])
        self.assertFalse(payload['state_current'])
        self.assertFalse(payload['speak'])
        self.assertFalse(payload['task']['located'])
        self.assertFalse(store.get('old-risk').done)
