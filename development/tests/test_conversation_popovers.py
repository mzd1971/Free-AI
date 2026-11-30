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

    def press(self, widget, sequence):
        widget.focus_force()
        self.settle()
        widget.event_generate(sequence)
        self.settle()

    def test_quick_actions_search_and_keyboard_preserve_existing_draft(self):
        app = self.app
        with (patch.object(app, 'send_chat') as send,
              patch.object(app.manager, 'ready', return_value=False)):
            self.press(app.input, '<Control-Shift-P>')
            palette = self.root._free_ai_popover
            self.assertTrue(palette.opened)
            self.assertEqual(palette.title_label.cget('text'), '快捷操作')
            self.assertIn('model', palette.rows)
            self.assertNotIn('files', palette.rows)
            self.assert_draft()
            palette.search_entry.insert('end', 'model')
            self.settle()
            self.assertEqual(list(palette.rows), ['model'])

            with patch('conversation_popovers.is_ime_event', return_value=True):
                self.press(palette.search_entry, '<Return>')
            self.assertTrue(palette.opened)
            self.press(palette.search_entry, '<Down>')
            choice = palette.rows['model']
            self.assertIs(self.root.focus_get(), choice)
            self.press(choice, '<Return>')

            picker = self.root._free_ai_popover
            self.assertFalse(palette.winfo_exists())
            self.assertTrue(picker.opened)
            self.assertEqual(picker.title_label.cget('text'), '选择本机模型')
            self.assertEqual(app.current_page, 0)
            self.assert_draft()
            send.assert_not_called()

    def test_typed_slash_keeps_literal_on_escape_and_preserves_attachment_on_selection(self):
        app = self.app
        attachment = str(app.sessions.path.parent / 'fixture.png')
        app.image_path = attachment
        app._refresh_draft_attachments()
        app.input.mark_set('insert', 'end-1c')
        with patch.object(app, 'send_chat') as send:
            self.press(app.input, '<slash>')
            self.assert_draft('保留这段草稿/')
            self.assertIsNone(getattr(self.root, '_free_ai_popover', None))

            app.input.delete('1.0', 'end')
            self.press(app.input, '<slash>')
            palette = self.root._free_ai_popover
            self.assertTrue(palette.opened)
            self.press(palette.search_entry, '<Escape>')
            self.assertFalse(palette.opened)
            self.assert_draft('/')
            self.assertEqual(app.image_path, attachment)

            app.input.delete('1.0', 'end')
            app.toggle_sidebar()
            self.settle()
            self.assertFalse(app.sidebar.winfo_manager())
            self.press(app.input, '<slash>')
            palette = self.root._free_ai_popover
            palette.query.set('search')
            self.settle()
            self.assertEqual(list(palette.rows), ['search'])
            self.press(palette.search_entry, '<Return>')
            search = self.root._free_ai_popover
            self.assertTrue(search.opened)
            self.assertEqual(search.title_label.cget('text'), '查找对话')
            self.assert_draft('')
            self.assertEqual(app.image_path, attachment)
            send.assert_not_called()

    def test_model_picker_lists_only_downloaded_and_forwards_search_terms(self):
        app = self.app
        with (patch.object(app.manager, 'ready', side_effect=lambda identity, **_: identity == 'text-default'),
              patch.object(app.manager, 'install', side_effect=AssertionError('选择模型不能开始下载')) as install,
              patch('qwen_chat.shutdown')):
            panel = self.open(app.model_button)
            self.assertEqual(panel.rows['text-default'].option.status, '')
            self.assertEqual(list(panel.rows), ['text-default'])
            self.assertEqual(set(panel.footer_buttons), {'online-search', 'api-settings'})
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
            panel.query.set('DeepSeek')
            self.settle()
            self.assertEqual(panel.rows, {})
            self.assertTrue(panel.footer_buttons['online-search'].winfo_viewable())
            repo = {'repo_id': 'fixture/DeepSeek-GGUF', 'downloads': 1234,
                    'url': 'https://huggingface.co/fixture/DeepSeek-GGUF'}
            browser = app.hf_model_panel
            with (patch('hf_model_panel.hf_models.search_models', return_value=[repo]) as search,
                  patch.object(browser, '_start_read_worker', side_effect=lambda work: work())):
                panel.footer_buttons['online-search'].invoke()
                if browser._read_poll is not None:
                    browser.after_cancel(browser._read_poll)
                    browser._read_poll = None
                browser._poll_reads()
                self.settle()
                search.assert_called_once_with('DeepSeek')
            self.assertFalse(panel.opened)
            self.assertEqual(app.current_page, 1)
            self.assertEqual(app.cap_section, 'hf-models')
            result = browser.result_buttons[repo['repo_id']]
            self.assertEqual(result.cget('text'), 'DeepSeek-GGUF')
            self.assertTrue(result.bind('<MouseWheel>'))
            self.assertEqual(app.selected_model, 'text-default')
            install.assert_not_called()
        self.assert_draft()

    def test_model_setup_and_missing_model_leave_current_conversation_open(self):
        app = self.app
        self.assertIs(app.ai_button.master, app.memory_button.master)
        self.assertEqual(app.ai_button.cget('text'), 'Free AI')
        self.assertEqual(app.send_button.cget('state'), 'disabled')
        self.assertFalse(app.hint_label.winfo_viewable())

        for mode, automatic in ((False, False), (False, True), (True, True)):
            app.project.set_mode(mode)
            app.project.assistant_enabled.set(automatic)
            app.project.workspace.set(str(app.sessions.path.parent))
            app.input.focus_force()
            app.input.event_generate('<Return>')
            self.settle()
            self.assertEqual(app.current_page, 0)
            self.assertIn('草稿已保留', app.hint_label.cget('text'))
            self.assert_draft()

        app.project.set_mode(False)
        picker = self.open(app.model_button)
        setup = picker.footer_buttons['api-settings'].invoke()
        self.settle()
        self.assertTrue(setup.opened)
        self.assertEqual(app.current_page, 0)
        provider = setup.form.provider_picker
        provider.focus_force()
        self.root.tk.call('ttk::combobox::Post', str(provider))
        self.settle()
        self.assertTrue(setup.opened)
        self.root.tk.call('ttk::combobox::Unpost', str(provider))
        provider.focus_force()
        provider.current(1)
        provider.event_generate('<<ComboboxSelected>>')
        setup.form.base_url.set('http://127.0.0.1:1/v1')
        setup.form.model.set('fixture-chat')
        self.settle()
        setup.form.enable()
        self.settle()
        self.assertTrue(setup.opened)
        self.assertIn('API 密钥', setup.form.notice.get())
        setup.form.key.set('offline-test-key')
        setup.form.remember.set(False)
        with (patch('qwen_chat.shutdown'), patch('urllib.request.urlopen',
                                                side_effect=AssertionError('配置时不应请求网络')) as network):
            setup.form.enable()
            network.assert_not_called()
        self.settle()
        self.assertFalse(setup.opened)
        self.assertEqual(app.backend, 'api')
        self.assertEqual(app.api_settings.public()['provider'], 'custom')
        self.assertEqual(app.api_panel.model.get(), 'fixture-chat')
        self.assertEqual(app.current_page, 0)
        self.assertEqual(app.send_button.cget('state'), 'normal')
        self.assert_draft()

    def test_empty_model_picker_opens_search_without_an_implicit_network_request(self):
        app = self.app
        self.assertFalse(app.download_panel.winfo_manager())
        with (patch.object(app.manager, 'ready', return_value=False),
              patch('hf_model_panel.hf_models.search_models') as search):
            panel = self.open(app.model_button)
            self.assertEqual(panel.rows, {})
            search.assert_not_called()
            panel.footer_buttons['online-search'].invoke()
            self.settle()
            self.assertEqual(app.current_page, 1)
            self.assertEqual(app.cap_section, 'hf-models')
            self.assertEqual(self.root.focus_get(), app.hf_model_panel.entry)
            search.assert_not_called()
        self.assert_draft()

    def test_more_options_navigate_to_skill_and_context_and_use_answer_callbacks(self):
        from app_state import CONTEXTS

        app = self.app
        panel = self.open(app.sidebar_rail.buttons['more'])
        self.assertTrue({'settings', 'models', 'memory', 'quick-actions', 'context', 'deliverables'}.issubset(panel.rows))
        self.assertTrue({'copy', 'save', 'read', 'correct'}.isdisjoint(panel.rows))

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
        for key in ('copy', 'save', 'export-office', 'read'):
            self.assertTrue(panel.rows[key].option.enabled)
        with patch.object(self.root, 'clipboard_append') as copy:
            panel.rows['copy'].invoke()
            copy.assert_called_once_with('回答内容')
        self.assertFalse(panel.opened)
        self.assert_draft()

        app.select_page(2)
        self.settle()
        panel = self.open(app.more_button)
        self.assertEqual(set(panel.rows), {'settings', 'models', 'memory'})
        panel.close()
        app.return_to_chat()
        self.assert_draft()

    def test_attachment_options_use_file_actions_and_keep_existing_draft(self):
        app = self.app
        with patch.object(app.manager, 'ready', side_effect=AssertionError('打开附件面板不能检查大模型文件')):
            panel = self.open(app.add_button)
        self.assertNotIn('clear', panel.rows)
        fixture = app.sessions.path.parent / 'table-fixture.csv'
        fixture.write_text('value\n17\n', encoding='utf-8')
        with patch('client_app.filedialog.askopenfilename', return_value=str(fixture)):
            panel.rows['csv'].invoke()
        self.assertEqual(app.skill_file, str(fixture))
        self.assertEqual(app.skill.get(), 'csv_summary')
        panel = self.open(app.add_button)
        self.assertNotIn('clear', panel.rows)
        self.assertIn(fixture.name, app.attachment_label.cget('text'))
        self.assertTrue(app.clear_attachments_button.winfo_viewable())
        app.image_path = str(fixture.with_suffix('.png'))
        panel.close()
        panel = self.open(app.add_button)
        panel.rows['remove-image_path'].invoke()
        self.assertIsNone(app.image_path)
        self.assertEqual(app.skill_file, str(fixture))
        app.clear_attachments_button.invoke()
        self.assertIsNone(app.skill_file)
        self.assert_draft()

        panel = self.open(app.add_button)
        self.assertNotIn('permissions', panel.rows)
        app.project.permissions_button.invoke()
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
        app.last_episode = app.knowledge.record('先前的问题', app.last_answer)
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
