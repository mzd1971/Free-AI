"""Keep retrieved reference material distinct from the current user request."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from project_agent import ProjectAgent


class MemoryPromptOrderTests(unittest.TestCase):
    def test_current_request_is_last_after_both_reference_sources(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch)
            agent = ProjectAgent(folder, object(), runs_root=folder / 'runs',
                                 capability_mode='assistant', approve_command=lambda _: False)
            messages, ids = agent._starting_messages(
                'fixture system', '你是谁', [], '先查实际结果。',
                '本次用户指令优先。用户偏好用中文。', ['memory-1'])
            current = messages[-1]['content']
            self.assertEqual(current, '你是谁')
            self.assertIn('长期记忆资料：', messages[0]['content'])
            self.assertIn('历史经验资料：', messages[0]['content'])
            self.assertIn('不是用户请求', messages[0]['content'])
            self.assertEqual(ids, ['memory-1'])

    def test_no_memory_leaves_request_unchanged_and_budget_drops_whole_reference(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch)
            agent = ProjectAgent(folder, object(), runs_root=folder / 'runs',
                                 capability_mode='assistant', approve_command=lambda _: False)
            messages, ids = agent._starting_messages('system', '当前任务', [], '', '', [])
            self.assertEqual(messages[-1]['content'], '当前任务')
            self.assertEqual(ids, [])
            with patch.object(agent, '_history_budget', return_value=400):
                messages, ids = agent._starting_messages(
                    'system', '当前任务', [], '', 'memory' * 1000, ['dropped'])
            self.assertEqual(messages[-1]['content'], '当前任务')
            self.assertEqual(ids, [])


if __name__ == '__main__':
    unittest.main()
