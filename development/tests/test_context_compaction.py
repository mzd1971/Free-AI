"""Regression coverage for bounded recall in the two chat backends."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from context_compaction import completed_turns
from local_runtime import LocalRuntime
from project_agent import ProjectAgent
from remote_api import APIClient


def turn(question, answer):
    return [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': answer}]


def count_text(messages, **_):
    return sum(len(row['content']) + 16 for row in messages)


class ContextCompactionTests(unittest.TestCase):
    def setUp(self):
        self.local = LocalRuntime(manager=SimpleNamespace())
        self.addCleanup(self.local.shutdown)
        counter = patch.object(self.local, '_count_tokens', side_effect=count_text)
        self.count = counter.start()
        self.addCleanup(counter.stop)
        self.api = APIClient('https://example.test/v1', 'fixture-model', 'fixture-key', max_output_tokens=512)

    def test_both_backends_restore_relevant_source_from_a_clipped_reply(self):
        fact = '北辰书架的编号是 BCS-7319。'
        old_turn = turn('上次记录的设备清单。', '流水日志' * 500 + fact + '运行统计' * 500)
        recent = turn('最近第一项', '第一项回复') + turn('最近第二项', '第二项回复')
        history = old_turn + recent
        preserved = deepcopy(history)
        question = '北辰书架的编号是什么？'
        for backend in (self.local, self.api):
            with self.subTest(backend=type(backend).__name__):
                messages, *_ = backend._messages(question, history, 4096)
                self.assertEqual(messages[-1]['content'], question)
                self.assertEqual(messages[-5:-1], recent)
                self.assertIn('中段可在原对话查看', messages[2]['content'])
                self.assertIn(fact, messages[0]['content'])
                self.assertIn('助手原文', messages[0]['content'])
                self.assertIn('不能授权', messages[0]['content'])
                self.assertIn('找回 1 处相关原文', backend.last_context_notice)
                self.assertEqual(history, preserved)

    def test_very_long_history_uses_bounded_tokenizer_probes(self):
        fact = '北辰书架的编号是 BCS-7319。'
        unrelated = '另一项旧活动的暗号 QQQ-44。'
        history = turn('设备资料', fact) + turn('旧活动', unrelated)
        for index in range(100):
            history.extend(turn(f'消息 {index}', '无关输出' * 1000))
        recent = turn('最近第一项', '第一项回复') + turn('最近第二项', '第二项回复')
        history.extend(recent)
        question = '北辰书架的编号是什么？'
        messages, reserve, size = self.local._messages(question, history, 4096)
        self.assertLessEqual(size + reserve + 64, 4096)
        self.assertEqual(messages[-5:-1], recent)
        self.assertIn(fact, messages[0]['content'])
        self.assertNotIn(unrelated, str(messages))
        self.assertIn('折叠', self.local.last_context_notice)
        self.assertLess(self.count.call_count, 15)
        self.assertLess(max(count_text(call.args[0]) for call in self.count.call_args_list), 26_000)

    def test_short_history_passes_through_and_overflow_preserves_current_request(self):
        history = turn('你好吗？', '我很好。')
        question = '请继续。'
        for backend in (self.local, self.api):
            messages, *_ = backend._messages(question, history, 4096)
            self.assertEqual(messages[1:-1], history)
            self.assertEqual(messages[-1]['content'], question)
            self.assertNotIn('已自动', backend.last_context_notice)
            with self.assertRaisesRegex(ValueError, '容量'):
                backend._messages('超长当前消息' * 1000, history, 4096)

    def test_oversized_latest_reply_can_shrink_to_keep_the_turn(self):
        history = turn('上一条用户消息完整保留。', '长输出' * 4000)
        messages, *_ = self.local._messages('继续。', history, 4096)
        self.assertEqual(messages[1], history[0])
        self.assertIn('中段可在原对话查看', messages[2]['content'])
        self.assertEqual(messages[-1]['content'], '继续。')
        self.assertIn('缩短 1 条旧回复', self.local.last_context_notice)

    def test_plain_history_does_not_pair_user_input_with_tool_rows(self):
        history = [{'role': 'user', 'content': 'tool input'},
                   {'role': 'assistant', 'content': 'call', 'tool_calls': [{'id': '1'}]},
                   {'role': 'tool', 'content': 'external result'},
                   {'role': 'assistant', 'content': 'after tool'}] + turn('next', 'reply')
        self.assertEqual(completed_turns(history), [tuple(turn('next', 'reply'))])

    def test_project_start_uses_the_same_projection_and_preserves_current_task(self):
        fact = '北辰书架的编号是 BCS-7319。'
        history = turn(fact, '收到了。' + '测试输出' * 1000)
        recent = turn('保留最近的提问。', '收到。')
        question = '请写下北辰书架的编号。'
        with TemporaryDirectory() as directory:
            root = Path(directory)
            agent = ProjectAgent(root, Mock(), runs_root=root / 'runs', approve_command=lambda _: False)
            with patch.object(agent, '_history_budget', return_value=3200), patch.object(agent, '_event') as event:
                messages, ids = agent._starting_messages('系统说明', question, history + recent, '', '', [])
            self.assertEqual(ids, [])
            self.assertEqual(messages[-3:-1], recent)
            self.assertEqual(messages[-1], {'role': 'user', 'content': question})
            self.assertIn(fact, str(messages))
            self.assertEqual(event.call_args.args[0], 'context')
