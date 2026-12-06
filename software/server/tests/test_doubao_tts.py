import base64
import json
import unittest
from unittest.mock import patch
from services.tts import SpeechCache, synthesize_speech
import asyncio

from services.doubao_tts import audio_from_stream


class DoubaoTtsTests(unittest.TestCase):
    def test_joins_audio_chunks_and_skips_the_ending_mark(self):
        raw = "\n".join(
            [
                json.dumps({"code": 0, "data": base64.b64encode(b"abc").decode("ascii")}),
                json.dumps({"code": 0, "data": None, "sentence": {"text": "你"}}),
                json.dumps({"code": 0, "data": base64.b64encode(b"def").decode("ascii")}),
                json.dumps({"code": 20000000, "message": "ok", "data": None}),
            ]
        )
        self.assertEqual(audio_from_stream(raw), b"abcdef")

    def test_error_without_audio_raises(self):
        raw = json.dumps({"code": 55000000, "message": "resource ID is mismatched"})
        with self.assertRaises(RuntimeError) as caught:
            audio_from_stream(raw)
        self.assertIn("mismatched", str(caught.exception))

    def test_partial_audio_followed_by_provider_failure_is_not_played(self):
        raw = '\n'.join([json.dumps({'code': 0, 'data': base64.b64encode(b'partial').decode()}),
                         json.dumps({'code': 55000000, 'message': 'failed'})])
        with self.assertRaises(RuntimeError):
            audio_from_stream(raw)

    def test_current_tts_service_selects_doubao_and_reuses_its_cache(self):
        async def exercise():
            cache = SpeechCache()
            with patch.dict('os.environ', {'DOUBAO_API_KEY': 'test-only'}), \
                 patch('services.doubao_tts.synthesize', return_value=b'mp3') as render:
                self.assertEqual(await synthesize_speech('找到咖啡了吗？', cache=cache), b'mp3')
                self.assertEqual(await synthesize_speech('找到咖啡了吗？', cache=cache), b'mp3')
                self.assertEqual(render.call_count, 1)
        asyncio.run(exercise())
