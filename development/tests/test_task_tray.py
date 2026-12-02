import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from task_tray import TaskTray
from win_task_tray import _avatar_resource, _bounded


class TaskTrayTests(unittest.TestCase):
    def setUp(self):
        root = Mock()
        root.state.return_value = 'iconic'
        sessions = Mock()
        self.card = SimpleNamespace(assistant_index=2)
        self.app = SimpleNamespace(root=root, sessions=sessions, _closing=False, busy=False,
                                   ai_profile={'id': 'test-ai', 'name': '小白'}, session_id='first', current_page=2,
                                   project=SimpleNamespace(cards=[self.card]), status=Mock(),
                                   choose_session=Mock(), select_page=Mock(), _jump_to_project_card=Mock())
        self.tray = TaskTray(self.app)
        self.tray.native = self.native = Mock()
        self.native.poll.return_value = []

    def test_outcomes_show_identity_source_and_review_status(self):
        self.tray.approval('first', 2, 'builtin')
        self.tray.finished('first', 2, {'engine': 'builtin', 'status': 'completed',
                                       'fixed_check': {'status': 'passed'}})
        self.tray.finished('second', 3, {'engine': 'harness', 'status': 'review'})
        self.tray.finished('second', 4, {'engine': 'harness', 'status': 'failed'})
        self.assertEqual(self.native.notify.call_args_list, [
            call(('first', 2), '等待审批 · 小白', '内置执行器 · 点击返回对话'),
            call(('first', 2), '任务结束 · 验收通过 · 小白', '内置执行器 · 点击返回对话'),
            call(('second', 3), '任务结束 · 待验收 · 小白', 'DeepSeek Harness · 点击返回对话'),
            call(('second', 4), '任务出错 · 小白', 'DeepSeek Harness · 点击返回对话'),
        ])

    def test_background_mode_suppresses_foreground_completion_but_keeps_failures(self):
        self.tray.set_preferences('background', False)
        self.native.is_foreground.return_value = True
        self.tray.approval('first', 2, 'builtin')
        self.tray.finished('first', 2, {'engine': 'builtin', 'status': 'completed'})
        self.native.notify.assert_not_called()
        self.tray.finished('second', 3, {'engine': 'harness', 'status': 'failed'})
        self.native.is_foreground.return_value = False
        self.tray.finished('second', 4, {'engine': 'harness', 'status': 'review'})
        self.assertEqual(self.native.notify.call_args_list, [
            call(('second', 3), '任务出错 · 小白', 'DeepSeek Harness · 点击返回对话'),
            call(('second', 4), '任务结束 · 待验收 · 小白', 'DeepSeek Harness · 点击返回对话'),
        ])

    def test_completion_can_be_disabled_independently_of_approval(self):
        self.tray.set_preferences('off', True)
        self.tray.finished('first', 2, {'engine': 'builtin', 'status': 'completed'})
        self.tray.approval('first', 2, 'harness')
        self.native.notify.assert_called_once_with(('first', 2), '等待审批 · 小白', 'DeepSeek Harness · 点击返回对话')
        self.native.is_foreground.assert_not_called()

    def test_click_can_reveal_live_approval_without_reloading_conversation(self):
        self.app.busy = True
        self.native.poll.return_value = [('first', 2)]
        self.tray.poll()
        self.app.choose_session.assert_not_called()
        self.app.select_page.assert_called_once_with(0)
        self.app._jump_to_project_card.assert_called_once_with(self.card)
        self.app.root.deiconify.assert_called_once()

    def test_click_defers_switching_to_another_conversation_until_idle(self):
        self.app.busy = True
        self.native.poll.side_effect = [[('second', 2)], []]
        self.tray.poll()
        self.app.choose_session.assert_not_called()
        self.app.busy = False
        self.app.choose_session.side_effect = lambda identity: setattr(self.app, 'session_id', identity)
        self.tray.poll()
        self.app.choose_session.assert_called_once_with('second')
        self.app._jump_to_project_card.assert_called_once_with(self.card)

    def test_avatar_is_stable_for_an_identity_and_text_fits_windows_buffers(self):
        self.assertEqual(_avatar_resource('first-ai'), _avatar_resource('first-ai'))
        self.assertNotEqual(_avatar_resource('first-ai'), _avatar_resource('second-ai'))
        self.assertEqual(_bounded('小🐋', 3), '小')
