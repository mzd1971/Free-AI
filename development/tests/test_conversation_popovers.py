"""Exercise conversation popovers and their callbacks with the bundled Tk."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


class NativeConversationPopovers(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from client_app import ClientApp

        scratch = tempfile.TemporaryDirectory(prefix='case-', dir=os.environ['AI_TRAINING_DATA'])
        self.addCleanup(scratch.cleanup)
        root = self.root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        with patch('client_app.ARTIFACTS', Path(scratch.name)):
            self.app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(self.app.poll_id))
        self.errors = []
        root.report_callback_exception = lambda _kind, error, _trace: self.errors.append(error)
        root.geometry('1140x780+20+20')
        root.deiconify()
        root.update()
        root.focus_force()
        self.identity = self.app.sessions.create()
        self.app.choose_session(self.identity)
        self.app.input.insert('1.0', '保留这段草稿')
        self.app.input.focus_force()
        self.settle()

    def settle(self):
        for _ in range(4):
            self.root.update()
        self.assertEqual(self.errors, [])

    def open(self, button):
        panel = button.invoke()
        self.settle()
        self.assertTrue(panel.opened)
        self.assertIs(self.root._free_ai_popover, panel)
        self.assertTrue(panel.winfo_viewable())
        self.assertFalse(self.root.tk.call('grab', 'current', self.root._w))
        return panel

    def assert_draft(self, text='保留这段草稿'):
        self.assertEqual(self.app.session_id, self.identity)
        self.assertEqual(self.app.input.get('1.0', 'end-1c'), text)

    def test_model_search_selects_ready_model_and_routes_missing_model_to_catalog(self):
        app = self.app
        with (patch.object(app.manager, 'ready', side_effect=lambda identity, **_: identity == 'text-default'),
              patch.object(app.manager, 'install', side_effect=AssertionError('选择模型不能开始下载')) as install,
              patch('qwen_chat.shutdown')):
            panel = self.open(app.model_button)
            self.assertEqual(panel.rows['text-default'].option.status, '已下载')
            self.assertEqual(panel.rows['text-qwen3-0-6b'].option.status, '未下载')
            self.assertEqual(panel.rows['api'].option.title, '联网 API')
            self.assertFalse(panel.rows['text-default'].option.selected)
            panel.search_entry.insert('end', ' aBcXYZ ')
            self.assertEqual(panel.rows, {})
            panel.query.set('QWEN3.5 4b')
            self.settle()
            self.assertEqual(list(panel.rows), ['text-default'])
            row = panel.rows['text-default']
            row.focus_force()
            self.settle()
            row.event_generate('<Return>')
            self.settle()
            self.assertFalse(panel.opened)
            self.assertEqual(app.selected_model, 'text-default')
            self.assertEqual(app.sessions.get('client_model'), 'text-default')

            panel = self.open(app.model_button)
            self.assertTrue(panel.rows['text-default'].option.selected)
            panel.query.set('0.6b')
            self.settle()
            panel.rows['text-qwen3-0-6b'].invoke()
            self.settle()
            self.assertFalse(panel.opened)
            self.assertEqual(app.current_page, 1)
            self.assertEqual(app.cap_section, 'models')
            self.assertEqual(app.selected_model, 'text-default')
            install.assert_not_called()
        self.assert_draft()

    def test_more_options_navigate_to_skill_and_context_and_use_answer_callbacks(self):
        from app_state import CONTEXTS

        app = self.app
        panel = self.open(app.more_button)
        for key in ('copy', 'save', 'read', 'correct'):
            self.assertFalse(panel.rows[key].option.enabled)
            panel.rows[key].invoke()
            self.assertTrue(panel.opened)

        skills = panel.rows['skill'].invoke()
        self.settle()
        self.assertFalse(panel.opened)
        self.assertIs(self.root._free_ai_popover, skills)
        self.assertTrue(skills.rows['general'].option.selected)
        skills.query.set('json')
        self.settle()
        self.assertEqual(list(skills.rows), ['json_check'])
        self.assertEqual(skills.rows['json_check'].option.status, '无需模型')
        skills.rows['json_check'].invoke()
        self.settle()
        self.assertEqual(app.skill.get(), 'json_check')
        self.assertEqual(app.sessions.get('client_skill'), 'json_check')

        panel = self.open(app.more_button)
        context = panel.rows['context'].invoke()
        self.settle()
        first, _, longest = CONTEXTS
        self.assertTrue(context.rows[first].option.selected)
        self.assertEqual(context.rows[longest].option.status, '32K')
        context.rows[longest].invoke()
        self.settle()
        self.assertEqual(app.context.get(), longest)
        self.assertEqual(app.sessions.get('context'), longest)
        self.assertFalse(context.opened)

        app.last_answer = '回答内容'
        panel = self.open(app.more_button)
        self.assertTrue(panel.rows['copy'].option.enabled)
        with patch.object(self.root, 'clipboard_append') as copy:
            panel.rows['copy'].invoke()
            copy.assert_called_once_with('回答内容')
        self.assertFalse(panel.opened)
        self.assert_draft()

    def test_attachment_options_use_file_actions_and_keep_existing_draft(self):
        app = self.app
        with patch.object(app.manager, 'ready', side_effect=AssertionError('打开附件面板不能检查大模型文件')):
            panel = self.open(app.add_button)
        self.assertFalse(panel.rows['clear'].option.enabled)
        fixture = app.sessions.path.parent / 'table-fixture.csv'
        fixture.write_text('value\n17\n', encoding='utf-8')
        with patch('client_app.filedialog.askopenfilename', return_value=str(fixture)):
            panel.rows['csv'].invoke()
        self.assertEqual(app.skill_file, str(fixture))
        self.assertEqual(app.skill.get(), 'csv_summary')
        panel = self.open(app.add_button)
        self.assertIn(fixture.name, panel.rows['clear'].option.description)
        app.image_path = str(fixture.with_suffix('.png'))
        panel.close()
        panel = self.open(app.add_button)
        panel.rows['remove-image_path'].invoke()
        self.assertIsNone(app.image_path)
        self.assertEqual(app.skill_file, str(fixture))
        panel = self.open(app.add_button)
        panel.rows['clear'].invoke()
        self.assertIsNone(app.skill_file)
        self.assert_draft()

        panel = self.open(app.add_button)
        panel.rows['permissions'].invoke()
        self.settle()
        self.assertFalse(panel.opened)
        self.assertTrue(app.project.controls.opened)
        self.assertIs(self.root._free_ai_popover, app.project.controls)

    def test_switching_pages_and_starting_tasks_close_open_panels(self):
        app = self.app
        panel = self.open(app.model_button)
        app.model_button.event_generate('<ButtonPress-1>', x=10, y=10)
        self.settle()
        self.assertTrue(panel.opened)
        app.model_button.event_generate('<ButtonRelease-1>', x=10, y=10)
        self.settle()
        self.assertFalse(panel.opened)
        panel = self.open(app.model_button)
        app.select_page(2)
        self.settle()
        self.assertFalse(panel.opened)
        app.return_to_chat()
        self.settle()

        panel = self.open(app.more_button)
        app.last_answer = '先前的回答'
        with patch('client_app.threading.Thread') as worker:
            app.submit('测试任务', lambda: None, lambda _: None)
            worker.return_value.start.assert_called_once()
        self.settle()
        self.assertTrue(app.busy)
        self.assertFalse(panel.opened)
        panel = self.open(app.more_button)
        for key in ('context', 'skill', 'copy', 'save', 'read', 'correct'):
            self.assertFalse(panel.rows[key].option.enabled)
        self.assert_draft()

    def test_capability_management_keeps_removal_confirmation_and_busy_guards(self):
        app = self.app
        app.show_capabilities('models')
        button = app.capability_manage_button(app.cap_host, 'text-default')
        self.settle()
        panel = self.open(button)
        with patch.object(app, 'package_details') as details:
            panel.rows['source'].invoke()
            details.assert_called_once_with('text-default')
        panel = self.open(button)
        with (patch('client_app.messagebox.askyesno', return_value=False) as confirm,
              patch.object(app.manager, 'uninstall') as uninstall):
            panel.rows['remove'].invoke()
            confirm.assert_called_once()
            uninstall.assert_not_called()
        app.busy = True
        panel = self.open(button)
        self.assertFalse(panel.rows['verify'].option.enabled)
        self.assertFalse(panel.rows['remove'].option.enabled)
        self.assertTrue(panel.rows['source'].option.enabled)
        self.assert_draft()


class ConversationPopoverTests(unittest.TestCase):
    def test_native_conversation_popovers(self):
        with tempfile.TemporaryDirectory(prefix='conversation-popovers-', dir=ROOT / 'development') as scratch:
            command = ('import unittest; from development.tests.test_conversation_popovers import NativeConversationPopovers; '
                       'suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeConversationPopovers); '
                       'result = unittest.TextTestRunner(verbosity=2).run(suite); '
                       'raise SystemExit(not result.wasSuccessful())')
            result = subprocess.run([str(ROOT / 'runtime/python/python.exe'), '-E', '-s', '-B', '-X', 'utf8', '-c', command],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=scratch),
                                    capture_output=True, text=True, encoding='utf-8', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ConversationPopoverTests)


if __name__ == '__main__':
    unittest.main()
