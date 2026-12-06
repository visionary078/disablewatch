import base64
import hashlib
import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from minicpmo_runner import MiniCPMOAccessibilityRunner
from server import create_app
from services.task_memory import TaskMemoryStore

ALICE = 'alice-' + 'a' * 40
BOB = 'bob-' + 'b' * 40
PROVIDER = 'provider-key-that-must-stay-on-server'
OWNER = 'website-token-that-must-stay-on-server'


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.runner = MiniCPMOAccessibilityRunner(mock=True)
        self.runner.api_key = PROVIDER
        self.store = TaskMemoryStore()
        with patch.dict('os.environ', {'MCP_CLIENT_TOKENS': json.dumps({'alice': ALICE, 'bob': BOB})}):
            app = create_app(self.runner, task_store=self.store, max_upload_bytes=16)
        self.client = TestClient(app, base_url='http://localhost')
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def rpc(self, method, params=None, token=ALICE, url='/mcp', **kwargs):
        headers = {'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-06-18'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        return self.client.post(url, json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}},
                                headers=headers, **kwargs)

    def call(self, name, arguments, token=ALICE):
        response = self.rpc('tools/call', {'name': name, 'arguments': arguments}, token)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['result']

    def content(self, result):
        self.assertFalse(result.get('isError'), result)
        return json.loads(result['content'][0]['text'])

    def test_initialize_and_list_tools_without_provider_credentials(self):
        response = self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                            'clientInfo': {'name': 'test', 'version': '1'}})
        self.assertEqual(response.status_code, 200, response.text)
        listed = self.rpc('tools/list')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual({t['name'] for t in listed.json()['result']['tools']},
                         {'analyze_image', 'cancel_task', 'ask_question'})
        for secret in (PROVIDER, OWNER, ALICE, BOB):
            self.assertNotIn(secret, response.text + listed.text)

    def test_only_independent_mcp_tokens_are_accepted(self):
        for token in (None, 'wrong', PROVIDER, OWNER):
            response = self.rpc('tools/list', token=token)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers['www-authenticate'], 'Bearer')

    def test_image_and_cancel_tools_keep_callers_separate(self):
        original = self.runner.infer_image
        def unseen(*args, **kwargs):
            result = original(*args, **kwargs)
            result.parsed['target_visible'] = False
            return result
        self.runner.infer_image = unseen
        alice = self.content(self.call('analyze_image', {
            'image_base64': base64.b64encode(b'fake-jpeg').decode(),
            'spoken_text': '帮我找可乐', 'session_id': 'shared'}))
        sid = alice['task']['session_id']
        self.assertEqual(alice['task']['client'], 'mcp')
        self.assertFalse(self.store.get(sid).done)
        self.content(self.call('cancel_task', {'session_id': 'shared'}, token=BOB))
        self.assertFalse(self.store.get(sid).done)
        self.content(self.call('cancel_task', {'session_id': 'shared'}))
        self.assertEqual(self.store.get(sid).main_task, '')
        for secret in (PROVIDER, OWNER, ALICE, BOB):
            self.assertNotIn(secret, json.dumps(alice))

    def test_text_tool_needs_no_model_key_from_caller(self):
        answer = self.content(self.call('ask_question', {'text': '你好'}))
        self.assertTrue(answer['speech'])
        self.assertNotIn(PROVIDER, json.dumps(answer))

    def test_anonymous_web_request_cannot_cancel_a_predictable_mcp_session(self):
        original = self.runner.infer_image
        def unseen(*args, **kwargs):
            result = original(*args, **kwargs)
            result.parsed['target_visible'] = False
            return result
        self.runner.infer_image = unseen
        answer = self.content(self.call('analyze_image', {
            'image_base64': base64.b64encode(b'fake-jpeg').decode(),
            'spoken_text': '帮我找可乐', 'session_id': 'shared'}))
        actual = answer['task']['session_id']
        guessed = hashlib.sha256(json.dumps(['mcp', 'alice', 'shared'], ensure_ascii=False).encode()).hexdigest()
        response = self.client.post('/task/cancel', data={'session_id': guessed})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.store.get(actual).done)
        self.assertIn('可乐', self.store.get(actual).main_task)

    def test_invalid_and_oversized_images_return_tool_errors(self):
        for image in ('!!!', base64.b64encode(b'x' * 17).decode()):
            self.assertTrue(self.call('analyze_image', {'image_base64': image}).get('isError'))

    def test_transport_rejects_unknown_host_and_origin(self):
        self.assertEqual(self.rpc('tools/list', url='http://evil.invalid/mcp').status_code, 421)
        response = self.client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            headers={'Authorization': 'Bearer ' + ALICE, 'Origin': 'https://evil.invalid',
                     'Accept': 'application/json, text/event-stream'})
        self.assertEqual(response.status_code, 403)

    def test_transport_limits_the_encoded_request(self):
        response = self.client.post('/mcp', content=b'x' * 65561, headers={'Authorization': 'Bearer ' + ALICE})
        self.assertEqual(response.status_code, 413)


class MCPConfigurationTests(unittest.TestCase):
    def test_unconfigured_endpoint_fails_closed(self):
        with patch.dict('os.environ', {'MCP_CLIENT_TOKENS': '{}'}):
            client = TestClient(create_app(MiniCPMOAccessibilityRunner(mock=True)))
        self.assertEqual(client.post('/mcp', json={}).status_code, 503)

    def test_provider_key_cannot_be_configured_as_client_token(self):
        runner = MiniCPMOAccessibilityRunner(mock=True)
        runner.api_key = PROVIDER
        with patch.dict('os.environ', {'MCP_CLIENT_TOKENS': json.dumps({'alice': PROVIDER})}):
            with self.assertRaises(ValueError):
                create_app(runner)


    def test_duplicate_caller_tokens_are_rejected(self):
        with patch.dict('os.environ', {'MCP_CLIENT_TOKENS': json.dumps({'alice': ALICE, 'bob': ALICE})}):
            with self.assertRaises(ValueError):
                create_app(MiniCPMOAccessibilityRunner(mock=True))
