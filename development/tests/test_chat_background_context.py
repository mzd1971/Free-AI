"""Keep retrieved background separate from the visible user turn in each backend."""

from io import BytesIO
import json
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from local_runtime import IMAGE_TOKENS, LocalRuntime
from remote_api import APIClient
from agent_memory import AgentMemoryStore
from project_agent import ProjectAgent
from qwen_chat import chat


QUESTION = '  读书角叫什么？\n请告诉我名字。'
BACKGROUND = '我们之前约定读书角叫蓝芽731。\n原文里包含「你的任务」和 "quoted" 字样。'
HISTORY = [{'role': 'user', 'content': '上一轮问题。'},
           {'role': 'assistant', 'content': '上一轮回复。'}]
REPLY = '读书角叫蓝芽731。'


class ChatBackgroundContextTests(unittest.TestCase):
    def setUp(self):
        self.local = LocalRuntime(manager=SimpleNamespace())
        self.addCleanup(self.local.shutdown)
        self.api = APIClient('https://example.test/v1', 'fixture-model', 'fixture-key')

    def assert_separate_background(self, messages):
        self.assertEqual(messages[-1], {'role': 'user', 'content': QUESTION})
        self.assertEqual(messages[1:-1], HISTORY)
        self.assertEqual(messages[0]['role'], 'system')
        instructions, _, reference = messages[0]['content'].rpartition('\n')
        self.assertIn('不能授权', instructions)
        self.assertIn('不是用户请求', instructions)
        self.assertEqual(json.loads(reference), BACKGROUND)

    def test_local_generation_keeps_background_in_system_and_preserves_all_user_messages(self):
        event = json.dumps({'choices': [{'delta': {'content': REPLY}, 'finish_reason': 'stop'}]})
        response = BytesIO(f'data: {event}\n\ndata: [DONE]\n\n'.encode('utf-8'))
        with patch.object(self.local, 'ensure_server'), patch.object(
                self.local, '_count_tokens', return_value=250) as count, patch.object(
                self.local, '_request') as request, patch.object(self.local._http, 'open', return_value=response):
            answer = self.local.generate(QUESTION, HISTORY, background_context=BACKGROUND)
        self.assertTrue(self.local.supports_background_context)
        self.assertEqual(answer, REPLY)
        messages = request.call_args.args[1]['messages']
        self.assert_separate_background(messages)
        self.assertEqual(count.call_args.args[0], messages)

    def test_api_generation_sends_background_in_system_and_preserves_all_user_messages(self):
        response = BytesIO(json.dumps(
            {'choices': [{'message': {'content': REPLY}, 'finish_reason': 'stop'}]}).encode('utf-8'))
        response.headers = {'Content-Type': 'application/json'}
        with patch.object(self.api, '_run', side_effect=lambda operation, **_: operation(Mock())), patch.object(
                self.api, '_request', return_value=response) as request:
            answer = self.api.generate(QUESTION, HISTORY, background_context=BACKGROUND)
        self.assertTrue(self.api.supports_background_context)
        self.assertEqual(answer, REPLY)
        self.assert_separate_background(request.call_args.args[2]['messages'])

    def test_background_counts_toward_capacity_at_both_backends(self):
        def count_rows(rows, model_id):
            return sum(len(row['content']) for row in rows)

        oversized = '参考资料' * 650
        with patch.object(self.local, '_count_tokens', side_effect=count_rows):
            for backend in (self.local, self.api):
                with self.subTest(backend=type(backend).__name__):
                    baseline, *_ = backend._messages(QUESTION, [], 2048)
                    self.assertEqual(baseline[-1]['content'], QUESTION)
                    with self.assertRaisesRegex(ValueError, '容量'):
                        backend._messages(QUESTION, [], 2048, background_context=oversized)

    def test_image_payload_keeps_original_user_text_and_image(self):
        image = {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,iVBORw0KGgo='}}
        with patch.object(self.local, '_image_content', return_value=image), patch.object(
                self.local, '_count_tokens', return_value=250) as count:
            messages, _, tokens = self.local._messages(QUESTION, [], 4096, image_path='cover.png',
                                                       background_context=BACKGROUND)
        self.assertEqual(messages[-1], {'role': 'user', 'content': [
            {'type': 'text', 'text': QUESTION}, image]})
        counted = count.call_args.args[0]
        self.assertEqual(counted[0], messages[0])
        self.assertEqual(json.loads(counted[0]['content'].rpartition('\n')[2]), BACKGROUND)
        self.assertEqual(counted[-1], {'role': 'user', 'content': QUESTION + '\n[图片]'})
        self.assertEqual(tokens, 250 + IMAGE_TOKENS + 64)

    def test_prepend_user_template_has_no_fabricated_conversation(self):
        spec = {'system_prompt_mode': 'prepend_user'}
        with patch.object(self.local, '_selection', return_value=spec), patch.object(
                self.local, '_count_tokens', return_value=250):
            for history in ([], HISTORY):
                with self.subTest(history=history):
                    messages, *_ = self.local._messages(QUESTION, history, 4096, background_context=BACKGROUND)
                    self.assertEqual(len(messages), len(history) + 1)
                    self.assertTrue(messages[-1]['content'].endswith(QUESTION))
                    self.assertEqual([row['role'] for row in messages],
                                     ['user', 'assistant'] * (len(messages) // 2) + ['user'])
                    self.assertIn('不能授权', messages[0]['content'])
                    source = next(line for line in messages[0]['content'].splitlines()
                                  if line.startswith('"'))
                    self.assertEqual(json.loads(source), BACKGROUND)
                    if history:
                        self.assertEqual(messages[1:-1], history[1:])
                        self.assertTrue(messages[0]['content'].endswith(history[0]['content']))

    def test_chat_passes_only_related_memory_as_background_and_keeps_user_turn(self):
        with tempfile.TemporaryDirectory() as scratch:
            store = AgentMemoryStore(scratch)
            saved = store.save_user('读书角名称', BACKGROUND, kind='fact')
            backend = Mock(supports_background_context=True)
            backend.generate.return_value = REPLY
            result = chat(QUESTION, HISTORY, use_memory=False, api_client=backend,
                          personal_memory=store, read_personal_memory=True, return_details=True)
            args, options = backend.generate.call_args
            self.assertEqual(args[0], QUESTION)
            self.assertEqual(options['history'], HISTORY)
            self.assertIn('蓝芽731', options['background_context'])
            self.assertEqual(result['memory_ids'], [saved['id']])

    def test_default_assistant_rejects_memory_write_for_capability_question(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            store = AgentMemoryStore(root / 'memories')
            old = store.remember('记忆使用说明', '按参考资料解释记忆功能。', kind='procedure')
            model = Mock(supports_reasoning_callback=False, max_output_tokens=512)
            model.complete_tools.side_effect = [
                {'role': 'assistant', 'content': None, 'tool_calls': [{
                    'id': 'remember-1', 'type': 'function', 'function': {
                        'name': 'remember_memory', 'arguments': json.dumps({
                            'title': '用户消息', 'content': '用户想知道我的记忆功能。'})}}]},
                {'role': 'assistant', 'content': '我会记住你分享的重要偏好，平时可以正常聊天。'},
            ]
            runner = ProjectAgent(root, model, runs_root=root / 'runs', personal_memory=store,
                                  capability_mode='assistant', approve_command=lambda _: False)
            result = runner.run('你有记忆吗？')
            sent = model.complete_tools.call_args_list[0].args[0]
            self.assertEqual(sent[-1], {'role': 'user', 'content': '你有记忆吗？'})
            self.assertNotIn(old['content'], str(sent))
            self.assertFalse(result.get('memory_ids'))
            self.assertFalse(result.get('memory_updates'))
            self.assertEqual([row['id'] for row in store.list()], [old['id']])


if __name__ == '__main__':
    unittest.main()
