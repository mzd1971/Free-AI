"""Verify that only the selected image is added to a vision request."""
import base64
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from qwen_chat import chat
from remote_api import APIClient, api_supports_vision


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2XUAAAAASUVORK5CYII=')


class VisionAPITests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.picture = Path(scratch.name) / 'current.png'
        self.picture.write_bytes(PNG)

    def test_deepseek_models_and_endpoint_are_checked(self):
        self.assertTrue(api_supports_vision('https://api.deepseek.com/v1', 'deepseek-flash'))
        self.assertTrue(api_supports_vision('https://api.deepseek.com', 'deepseek-v4-flash-vision-exp'))
        self.assertFalse(api_supports_vision('https://api.deepseek.com', 'deepseek-v4-pro'))
        self.assertFalse(api_supports_vision('https://example.com', 'deepseek-flash'))

    def test_chat_sends_text_history_plus_only_the_current_image(self):
        client = APIClient('https://api.deepseek.com', 'deepseek-flash', 'fixture-key')
        response = BytesIO(b'{"choices":[{"message":{"content":"visible sample"},"finish_reason":"stop"}]}')
        response.headers = {'Content-Type': 'application/json'}
        history = [{'role': 'user', 'content': 'Previous question'}, {'role': 'assistant', 'content': 'Previous answer'}]
        with patch.object(client, '_request', return_value=response) as request:
            self.assertEqual(chat('图片里有什么？', history, image_path=self.picture, api_client=client,
                                  use_memory=False), 'visible sample')
        request.assert_called_once()
        endpoint, _, payload = request.call_args.args
        self.assertEqual(endpoint, '/chat/completions')
        self.assertEqual(payload['messages'][1:-1], history)
        text, picture = payload['messages'][-1]['content']
        self.assertEqual(text, {'type': 'text', 'text': '图片里有什么？'})
        self.assertEqual(picture['type'], 'image_url')
        mime, encoded = picture['image_url']['url'].split(',', 1)
        self.assertEqual(mime, 'data:image/png;base64')
        self.assertEqual(base64.b64decode(encoded), PNG)
        self.assertNotIn(str(self.picture), str(payload))

    def test_unsupported_models_and_non_image_files_do_not_start_requests(self):
        client = APIClient('https://api.deepseek.com', 'deepseek-v4-pro', 'fixture-key')
        with patch.object(client, '_request') as request, self.assertRaisesRegex(ValueError, '不支持图片'):
            client.generate('识别图片', image_path=self.picture)
        request.assert_not_called()
        self.picture.write_text('renamed non-image', encoding='utf-8')
        client = APIClient('https://api.deepseek.com', 'deepseek-flash', 'fixture-key')
        with patch.object(client, '_request') as request, self.assertRaisesRegex(ValueError, '实际格式'):
            client.generate('识别图片', image_path=self.picture)
        request.assert_not_called()
