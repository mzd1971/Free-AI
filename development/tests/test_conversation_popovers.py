"""Exercise conversation popovers and their callbacks with the bundled Tk."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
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

    def test_quick_actions_work_across_pages_without_replacing_the_chat_draft(self):
        app = self.app
        with patch.object(app, 'send_chat') as send:
            app.show_general_settings()
            self.settle()
            self.press(app.settings_panel.search_entry, '<Control-Shift-P>')
            palette = self.root._free_ai_popover
            self.assertIs(self.root.focus_get(), palette.search_entry)
            self.assertNotIn('settings', palette.rows)
            self.assertNotIn('permissions', palette.rows)
            palette.query.set('训练工作台')
            self.settle()
            self.assertEqual(list(palette.rows), ['training'])
            self.press(palette.search_entry, '<Return>')
            self.assertEqual(app.current_page, 3)
            self.addCleanup(app.trainer.dispose)

            self.press(app.back_to_chat_button, '<Control-Shift-P>')
            palette = self.root._free_ai_popover
            self.assertNotIn('training', palette.rows)
            palette.rows['model-library'].invoke()
            self.settle()
            self.assertEqual(app.current_page, 1)

            panel = self.open(app.more_button)
            panel.rows['quick-actions'].invoke()
            self.settle()
            palette = self.root._free_ai_popover
            self.press(palette.search_entry, '<Escape>')
            self.assertEqual(app.current_page, 1)
            self.press(app.back_to_chat_button, '<Control-Shift-P>')
            self.root._free_ai_popover.rows['return-chat'].invoke()
            self.settle()
            self.assertEqual(app.current_page, 0)
            self.assert_draft()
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
        app.project.assistant_enabled.set(True)
        app.project.allow_web.set(False)
        app.project.refresh()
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
        self.assertEqual(set(panel.rows), {'settings', 'models', 'memory', 'quick-actions'})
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

    def test_conversation_reference_previews_a_search_hit_and_only_edits_the_draft(self):
        from memory_policy import user_text_blocks

        app, current = self.app, self.identity
        history = app.sessions.create(app.ai_id)
        archive = app.sessions.create(app.ai_id)
        other_ai = app.sessions.create_ai('另一位助手')['id']
        private = app.sessions.create(other_ai)
        for identity in (history, archive, private, current):
            app.sessions.append(identity, 'user', '观测记录\n请记住我喜欢旧版配色。')
            app.sessions.append(identity, 'assistant', '这是一条历史回复。')
        app.sessions.rename_session(history, '共同项目进展', agent_id=app.ai_id)
        app.sessions.append(history, 'user', '这是较新的问题。')
        app.sessions.append(history, 'assistant', '这是较新的回复。')
        app.sessions.set_session_archived(archive, True, agent_id=app.ai_id)
        app.refresh_recent()
        expected_history = app.sessions.messages(current)

        def open_picker():
            menu = self.open(app.add_button)
            picker = menu.rows['conversation-reference'].invoke()
            self.settle()
            self.assertTrue(picker.opened)
            self.assertEqual(list(picker.rows), [history])
            return picker

        with patch.object(app, 'send_chat') as send:
            picker = open_picker()
            preview = picker.rows[history].invoke()
            self.settle()
            self.assertIn('这是较新的回复', preview.preview.get('1.0', 'end-1c'))
            self.assert_draft()
            preview.dismiss()
            self.settle()
            self.assert_draft()

            picker = open_picker()
            picker.query.set('观测记录')
            deadline = time.monotonic() + 3
            while history not in picker.rows and time.monotonic() < deadline:
                self.settle()
                time.sleep(.02)
            self.assertEqual(list(picker.rows), [history])
            preview = picker.rows[history].invoke()
            self.settle()
            selected = preview.preview.get('1.0', 'end-1c')
            self.assertIn('> 对话引用 · 共同项目进展', selected)
            self.assertIn('> 观测记录\n> 请记住我喜欢旧版配色。', selected)
            self.assertIn('> 这是一条历史回复。', selected)
            self.assertNotIn('这是较新的回复', selected)
            self.assert_draft()
            preview.insert_button.invoke()
            self.settle()
            self.assert_draft('保留这段草稿\n\n' + selected)
            self.assertEqual(list(user_text_blocks(app.input.get('1.0', 'end-1c'))), ['保留这段草稿'])
            self.assertEqual(app.sessions.messages(current), expected_history)
            send.assert_not_called()

    def test_selected_text_can_be_quoted_in_place_or_taken_to_an_independent_chat(self):
        from memory_policy import user_text_blocks
        from ui_kit import set_text_size

        app, root = self.app, self.root
        source = self.identity
        app.sessions.append(source, 'user', '排查进度')
        app.sessions.append(source, 'assistant', '原答开头\n**需要追问这一段**\n第二行文字还没结束\n原答结尾')
        app.sessions.set_project_settings(source, {'enabled': True, 'workspace': str(app.sessions.path.parent)})
        self.assertTrue(app.load_conversation(source))
        self.settle()

        def select_excerpt():
            start = app.transcript.search('需要追问这一段', '1.0')
            stop = app.transcript.search('还没结束', start)
            app.transcript.tag_remove('sel', '1.0', 'end')
            app.transcript.tag_add('sel', start, stop)
            self.settle()
            self.assertTrue(app.selection_button.winfo_viewable())

        with (patch.object(app, 'send_chat') as send, patch.object(app, 'stop_generation') as stop,
              patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000))):
            select_excerpt()
            app.busy = True
            self.press(app.transcript, '<Shift-F10>')
            live = root._free_ai_popover
            self.assertTrue(live.opened)
            self.assertEqual(list(live.rows), ['current-draft'])
            live.rows['current-draft'].invoke()
            self.settle()
            combined = app.input.get('1.0', 'end-1c')
            draft, quote = combined.split('\n\n', 1)
            self.assertEqual(draft, '保留这段草稿')
            self.assertIn('第二行文字', quote)
            self.assertNotIn('还没结束', quote)
            self.assertNotIn('原答开头', quote)
            self.assertEqual(list(user_text_blocks(combined)), [draft])
            self.assertTrue(app.busy)
            app.busy = False

            set_text_size(root, 'extra_large')
            app.apply_text_layout()
            width, height = root.minsize()
            root.geometry(f'{width}x{height}+20+20')
            select_excerpt()
            menu = self.open(app.selection_button)
            new_chat = menu.rows['new-chat'].option.command
            child = menu.rows['new-chat'].invoke()
            self.settle()
            self.assertEqual(app.session_id, child)
            self.assertNotEqual(child, source)
            self.assertFalse(app.selection_button.winfo_viewable())
            self.assertTrue(app.excerpt_source_button.winfo_viewable())
            self.assertEqual(app.input.get('1.0', 'end-1c'), quote)
            self.assertFalse(app.project.enabled.get())
            self.assertEqual(app.history, [])
            self.assertEqual(app.sessions.messages(child), [])
            self.assertEqual(app.sessions.draft(source)[0], combined)
            self.assertIsNone(new_chat(), 'An action from a previous conversation must be ignored')

            app.input.insert('end-1c', '\n\n补充追问')
            app.excerpt_source_button.invoke()
            self.settle()
            self.assert_draft(combined)
            self.assertFalse(app.excerpt_source_button.winfo_viewable())
            app.choose_session(child)
            self.settle()
            self.assertTrue(app.excerpt_source_button.winfo_viewable())
            self.assertEqual(app.input.get('1.0', 'end-1c'), quote + '\n\n补充追问')
            send.assert_not_called()
            stop.assert_not_called()

    def test_fork_from_a_searched_message_keeps_the_original_draft_and_later_messages(self):
        app, original = self.app, self.identity
        app.sessions.append(original, 'user', '我们先讨论最小版本。')
        app.sessions.append(original, 'assistant', '旧段落。' * 300 + '原型检查点可以先用 CSV。',
                            reasoning='唯一的思考记录')
        for number in range(7):
            app.sessions.append(original, 'user', f'后续分支试验 {number}')
            app.sessions.append(original, 'assistant', f'试验结果 {number}')
        app.sessions.rename_session(original, '原型设计', agent_id=app.ai_id)
        full_history = app.sessions.messages(original)
        self.assertTrue(app.load_conversation(original))
        self.settle()

        with patch.object(app, 'send_chat') as send:
            menu = self.open(app.more_button)
            picker = menu.rows['fork-conversation'].invoke()
            self.settle()
            self.assertTrue(picker.opened)
            self.assertNotIn('1', picker.rows)
            picker.query.set('原型检查点')
            deadline = time.monotonic() + 3
            while '1' not in picker.rows and time.monotonic() < deadline:
                self.settle()
                time.sleep(.02)
            self.assertEqual(list(picker.rows), ['1'])
            self.assertIn('原型检查点', picker.rows['1'].option.title)
            self.assert_draft()
            self.press(picker.rows['1'], '<Return>')
            branch = app.session_id
            self.assertNotEqual(branch, original)
            self.assertEqual(app.page_title.get(), '原型设计（分支）')
            self.assertEqual(app.history, full_history[:2])
            self.assertEqual(app.sessions.messages(branch), full_history[:2])
            self.assertEqual(app.sessions.reasoning(branch), {})
            self.assertEqual(app.input.get('1.0', 'end-1c'), '')
            self.assertEqual(app.sessions.messages(original), full_history)
            app.choose_session(original)
            self.settle()
            self.assert_draft()
            send.assert_not_called()

    def test_edit_previous_prompt_sends_only_the_edited_question_with_its_prior_context(self):
        app, source = self.app, self.identity
        old_prompt = '写一份交接摘要。\n重点整理设备清单。'
        revised_prompt = '写一份简短的交接摘要，补上联络方式。'
        for role, content in (('user', '我们已有哪些资料？'), ('assistant', '目前有两份设备表。'),
                              ('user', old_prompt), ('assistant', '旧版交接摘要在这里。'),
                              ('user', '后来我们补充了另一轮需求。')):
            app.sessions.append(source, role, content)
        original = app.sessions.messages(source)
        self.assertTrue(app.load_conversation(source))
        self.settle()

        def wait_for(ready):
            deadline = time.monotonic() + 4
            while not ready() and time.monotonic() < deadline:
                self.settle()
                time.sleep(.02)
            self.assertTrue(ready())

        with (patch.object(app.manager, 'ready', return_value=True),
              patch.object(app.memories, 'snapshot', return_value={'read': False, 'write': False}),
              patch('qwen_chat.chat', return_value={'answer': '已按新提问整理。'}) as model):
            picker = self.open(app.more_button).rows['fork-conversation'].invoke()
            picker.query.set('交接摘要')
            wait_for(lambda: list(picker.rows) == ['3', '2'])
            editor = picker.footer_buttons['edit-prompt'].invoke()
            self.assertEqual(editor.query.get(), '交接摘要')
            wait_for(lambda: list(editor.rows) == ['2'])
            self.assert_draft()
            branch = editor.rows['2'].invoke()
            self.settle()
            self.assertEqual(app.session_id, branch)
            self.assertNotEqual(branch, source)
            self.assertEqual(app.sessions.session_agent(branch), app.ai_id)
            self.assertEqual(app.history, original[:2])
            self.assertEqual(app.sessions.messages(branch), original[:2])
            self.assertEqual(app.input.get('1.0', 'end-1c'), old_prompt)
            self.assertEqual(app.sessions.draft(branch, agent_id=app.ai_id)[0], old_prompt)
            model.assert_not_called()

            app.project.assistant_enabled.set(False)
            app.selected_model = 'text-default'
            app.input.replace('1.0', 'end-1c', revised_prompt)
            app.send_chat()
            wait_for(lambda: not app.busy and len(app.sessions.messages(branch)) == 4)
            model.assert_called_once()
            self.assertEqual(model.call_args.args, (revised_prompt, original[:2]))
            self.assertEqual(app.sessions.messages(branch)[2], {'role': 'user', 'content': revised_prompt})
            self.assertEqual(app.sessions.draft(branch, agent_id=app.ai_id)[0], '')
            self.assertEqual(app.sessions.messages(source), original)
            app.choose_session(source)
            self.settle()
            self.assert_draft()

    def test_message_bookmark_search_jumps_to_the_original_and_can_remove_it(self):
        app, source = self.app, self.identity
        app.sessions.append(source, 'user', '把长期约定写在这里。')
        app.sessions.append(source, 'assistant', '复核点是青色目录。')
        app.sessions.append(source, 'user', '这是接下来的问题。')
        app.sessions.rename_session(source, '资料整理', agent_id=app.ai_id)
        self.assertTrue(app.load_conversation(source))
        self.settle()
        key = f'{source}:1'

        def open_bookmarks():
            menu = self.open(app.more_button)
            panel = menu.rows['message-bookmarks'].invoke()
            self.settle()
            self.assertTrue(panel.opened)
            return panel

        def wait_for_bookmark(panel):
            deadline = time.monotonic() + 3
            while key not in panel.rows and time.monotonic() < deadline:
                self.settle()
                time.sleep(.02)
            self.assertEqual(list(panel.rows), [key])
            return panel.rows[key]

        with patch.object(app, 'send_chat') as send:
            panel = open_bookmarks()
            picker = panel.footer_buttons['mark'].invoke()
            self.settle()
            self.assertFalse(picker.rows['1'].option.selected)
            panel = picker.rows['1'].invoke()
            saved = wait_for_bookmark(panel)
            self.assertEqual(saved.option.title, '资料整理')
            self.assertIn('复核点', saved.option.description)
            self.assert_draft()

            app.sessions.set_session_archived(source, True, agent_id=app.ai_id)
            app.new_conversation()
            self.settle()
            panel = open_bookmarks()
            self.assertNotIn('mark', panel.footer_buttons)
            panel.query.set('青色目录')
            saved = wait_for_bookmark(panel)
            self.assertEqual(saved.option.status, '已归档')
            self.press(saved, '<Return>')
            self.assert_draft()
            highlighted = app.transcript.tag_ranges('search-hit')
            self.assertEqual(len(highlighted), 2)
            self.assertEqual(app.transcript.get(*highlighted), '青色目录')

            picker = open_bookmarks().footer_buttons['mark'].invoke()
            self.settle()
            self.assertTrue(picker.rows['1'].option.selected)
            picker.rows['1'].invoke()
            self.settle()
            self.assertEqual(app.sessions.message_bookmarks(app.ai_id), [])
            self.assertIn('复核点', app.sessions.messages(source)[1]['content'])
            self.assert_draft()
            send.assert_not_called()

    def test_message_context_menu_targets_the_clicked_body_and_its_saved_version(self):
        from ui_kit import set_text_size

        app, root, source = self.app, self.root, self.identity
        prompt = '修改下一步问题'
        answer = '重复正文\n**正文第二行**'
        app.sessions.append(source, 'user', '旧问题')
        app.sessions.append(source, 'assistant', answer)
        app.sessions.append(source, 'user', prompt)
        app.sessions.append_project_reply(source, {'status': 'completed', 'answer': answer},
                                          str(app.sessions.path.parent), '任务过程内容\n')
        self.assertTrue(app.load_conversation(source))
        self.settle()
        transcript = app.transcript

        def click(index):
            app.chat_scroll.scroll(index)
            self.settle()
            x, y, width, height = transcript.bbox(index)
            transcript.event_generate('<Button-3>', x=x + width // 2, y=y + height // 2)
            self.settle()
            panel = getattr(root, '_free_ai_popover', None)
            return panel if panel is not None and panel.opened else None

        first = transcript.search('重复正文', '1.0')
        second = transcript.search('重复正文', first + ' + 1 chars')
        with (patch.object(root, 'clipboard_clear') as clear, patch.object(root, 'clipboard_append') as copy,
              patch.object(app, 'send_chat') as send,
              patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000))):
            self.assertIsNone(click(transcript.tag_ranges('answer_heading')[0]))
            menu = click(first)
            self.assertEqual(list(menu.rows), ['copy', 'bookmark', 'fork'])
            menu.rows['copy'].invoke()
            clear.assert_called_once()
            copy.assert_called_once_with(answer)
            app.busy = True
            menu = click(first)
            self.assertEqual(list(menu.rows), ['copy'])
            menu.dismiss()
            app.busy = False
            click(second).rows['bookmark'].invoke()
            self.assertEqual(app.sessions.bookmarked_message_indices(app.ai_id, source), {3})
            menu = click(second)
            self.assertEqual(menu.rows['bookmark'].option.title, '移除书签')
            menu.rows['bookmark'].invoke()
            self.assertEqual(app.sessions.bookmarked_message_indices(app.ai_id, source), set())

            set_text_size(root, 'extra_large')
            app.apply_text_layout()
            width, height = root.minsize()
            root.geometry(f'{width}x{height}+20+20')
            self.settle()
            original = app.sessions.messages(source)
            menu = click(first)
            stale = menu.rows['bookmark'].option.command
            branch = menu.rows['fork'].invoke()
            self.settle()
            self.assertEqual(app.session_id, branch)
            self.assertEqual(app.sessions.messages(branch), original[:2])
            stale()
            self.assertEqual(app.sessions.bookmarked_message_indices(app.ai_id, source), set())
            app.choose_session(source)
            self.settle()
            transcript.mark_set('insert', transcript.search(prompt, '1.0'))
            app.chat_scroll.scroll('insert')
            self.press(transcript, '<Shift-F10>')
            new_branch = root._free_ai_popover.rows['edit-prompt'].invoke()
            self.settle()
            self.assertEqual(app.session_id, new_branch)
            self.assertEqual(app.sessions.messages(new_branch), original[:2])
            self.assertEqual(app.input.get('1.0', 'end-1c'), prompt)
            self.assertEqual(app.sessions.messages(source), original)
            app.choose_session(source)
            self.settle()
            self.assert_draft()
            app.sessions.append(source, 'user', '其他窗口后来新增的一条消息')
            self.assertIsNone(click(transcript.search('重复正文', '1.0')))
            send.assert_not_called()

    def test_copy_code_targets_only_the_hovered_or_clicked_complete_assistant_block(self):
        app, root, source = self.app, self.root, self.identity
        first = '    print("你好")  \n\tprint("缩进")\n\n'
        second = 'echo 第二段\n```\n末行\n'
        answer = ('正文包含 `行内代码`。\n\n```python\n' + first + '```\n\n'
                  '````text\n' + second + '````\n\n```text\n未结束的代码')
        app.sessions.append(source, 'user', '```text\n用户提供的代码\n```')
        app.sessions.append(source, 'assistant', answer)
        original = app.sessions.messages(source)
        self.assertTrue(app.load_conversation(source))
        self.settle()
        transcript = app.transcript
        button = app.chat_code_actions.button

        ranges = transcript.tag_ranges('md_code_block')
        self.assertEqual([transcript.get(start, end) for start, end in zip(ranges[::2], ranges[1::2])],
                         [first, second])

        def point(text, event='<Motion>'):
            index = transcript.search(text, '1.0')
            self.assertTrue(index, text)
            app.chat_scroll.scroll(index)
            self.settle()
            x, y, width, height = transcript.bbox(index)
            x, y = x + width // 2, y + height // 2
            transcript.event_generate(event, x=x, y=y, rootx=transcript.winfo_rootx() + x,
                                      rooty=transcript.winfo_rooty() + y)
            self.settle()

        with (patch.object(root, 'clipboard_clear'), patch.object(root, 'clipboard_append') as copy,
              patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000))):
            point('print("你好")')
            self.assertTrue(button.winfo_viewable())
            transcript.event_generate('<Leave>')
            button.event_generate('<Enter>')
            time.sleep(.26)
            self.settle()
            self.assertTrue(button.winfo_viewable())
            button.invoke()
            copy.assert_called_once_with(first)

            point('echo 第二段', '<Button-3>')
            menu = root._free_ai_popover
            self.assertTrue(menu.opened)
            menu.rows['copy-code'].invoke()
            self.assertEqual(copy.call_args.args, (second,))
            point('echo 第二段', '<Button-3>')
            root._free_ai_popover.rows['copy'].invoke()
            self.assertEqual(copy.call_args.args, (answer,))

            for text in ('行内代码', '未结束的代码', '用户提供的代码'):
                point(text)
                self.assertFalse(button.winfo_viewable(), text)
                point(text, '<Button-3>')
                menu = root._free_ai_popover
                self.assertTrue(menu.opened)
                self.assertNotIn('copy-code', menu.rows)
                menu.dismiss()
                self.settle()

            point('echo 第二段')
            self.assertTrue(button.winfo_viewable())
            other = app.sessions.create()
            app.sessions.append(other, 'assistant', '另一条回复。')
            app.choose_session(other)
            self.settle()
            self.assertFalse(button.winfo_viewable())
            self.assertFalse(transcript.tag_ranges('md_code_block'))
            self.assertEqual(copy.call_count, 3)

        self.assertEqual(app.sessions.messages(source), original)

    def test_find_in_chat_handles_keyboard_navigation_live_text_and_close(self):
        app = self.app
        terms = ('开头的专题结果', '末尾的专题结果')
        app.sessions.append(self.identity, 'user', terms[0])
        for index in range(20):
            app.sessions.append(self.identity, 'assistant', f'中间的讨论 {index}\n用几行正文撑开长对话。')
        app.sessions.append(self.identity, 'assistant', terms[1])
        self.assertTrue(app.load_conversation(self.identity))
        self.settle()
        app.chat_scroll.scroll('moveto', 0)

        def wait_for_count(bar, count):
            deadline = time.monotonic() + 4
            while bar.caption.get() != count and time.monotonic() < deadline:
                self.settle()
                time.sleep(.02)
            self.assertEqual(bar.caption.get(), count)

        def assert_match(prefix):
            start, end = app.transcript.tag_ranges('transcript-find-active')
            self.assertEqual(app.transcript.get(start, end), '专题结果')
            self.assertTrue(app.transcript.get(f'{start} linestart', start).startswith(prefix))
            self.assertIsNotNone(app.transcript.dlineinfo(start))

        with patch.object(app, 'stop_generation') as stop:
            self.press(app.input, '<Control-f>')
            bar = app.chat_find
            self.assertTrue(bar.opened)
            self.assertEqual(self.root.focus_get(), bar.entry)
            bar.query.set('专题结果')
            wait_for_count(bar, '1 / 2')
            assert_match('开头')
            self.press(bar.entry, '<Return>')
            wait_for_count(bar, '2 / 2')
            assert_match('末尾')

            with patch('chat_find_bar.is_ime_event', return_value=True):
                self.press(bar.entry, '<Return>')
            wait_for_count(bar, '2 / 2')
            self.press(bar.entry, '<Shift-Return>')
            wait_for_count(bar, '1 / 2')
            assert_match('开头')

            app.busy = app.cancellable = True
            app.write(app.transcript, '回复中新出现的专题结果\n', append=True)
            wait_for_count(bar, '1 / 3')
            assert_match('开头')
            self.press(bar.entry, '<Shift-Return>')
            wait_for_count(bar, '3 / 3')
            assert_match('回复中')
            self.press(bar.entry, '<Escape>')
            self.assertFalse(bar.opened)
            self.assertFalse(app.transcript.tag_ranges('transcript-find-active'))
            self.assertIs(self.root.focus_get(), app.input)
            stop.assert_not_called()
            self.assert_draft()
            app.busy = app.cancellable = False

        self.root.geometry('920x650+20+20')
        self.settle()
        menu = self.open(app.more_button)
        menu.rows['find-in-chat'].invoke()
        self.settle()
        self.assertTrue(bar.winfo_ismapped())
        self.assertLessEqual(bar.winfo_width(), app.chat_stack.winfo_width())
        app.new_conversation()
        self.settle()
        self.assertFalse(bar.opened)
        self.assertFalse(app.open_conversation_find())

    def test_export_conversation_saves_visible_archived_messages_without_draft_or_internal_text(self):
        app, source = self.app, self.identity
        title = '离线记录/设备交接'
        code = '```python\nprint("交接完成")\n```'
        app.sessions.append(source, 'user', '请给我一份设备交接清单。')
        app.sessions.append(source, 'assistant', '设备清单如下。\n\n' + code,
                            reasoning='内部推理', memory_notice='当前轮的独立记忆提示')
        app.sessions.append(source, 'assistant', '这是补充。\n\n[长期记忆] 本轮向模型提供了 2 条记忆作为参考。')
        app.sessions.rename_session(source, title, agent_id=app.ai_id)
        queued = '排队尚未发送的说明'
        app.sessions.save_draft(source, queued, agent_id=app.ai_id)
        app.sessions.enqueue_followup(source, queued, agent_id=app.ai_id)
        app.sessions.save_draft(source, app.input.get('1.0', 'end-1c'), agent_id=app.ai_id)
        app.sessions.set_session_archived(source, True, agent_id=app.ai_id)
        self.assertTrue(app.load_conversation(source))
        self.settle()
        original = app.sessions.messages(source)
        output = app.sessions.path.parent / '导出的对话.md'

        with (patch.object(app, 'send_chat') as send,
              patch('client_app.filedialog.asksaveasfilename', side_effect=['', str(output)]) as choose):
            self.open(app.more_button).rows['export-conversation'].invoke()
            self.settle()
            self.assertFalse(output.exists())
            self.assert_draft()
            self.assertEqual(self.open(app.more_button).rows['export-conversation'].invoke(), output)
            self.settle()
            send.assert_not_called()
            self.assertEqual(choose.call_args.kwargs['defaultextension'], '.md')
            self.assertTrue(choose.call_args.kwargs['initialfile'].endswith('.md'))
            self.assertNotIn('/', choose.call_args.kwargs['initialfile'])

        contents = output.read_text(encoding='utf-8')
        for value in (title, app.ai_profile['name'], '请给我一份设备交接清单。', code, '这是补充。'):
            self.assertIn(value, contents)
        self.assertLess(contents.index('请给我一份设备交接清单。'), contents.index(code))
        for value in ('保留这段草稿', queued, '内部推理', '当前轮的独立记忆提示', '[长期记忆]'):
            self.assertNotIn(value, contents)
        self.assertIn(output.name, app.status.get())
        self.assertEqual(app.sessions.messages(source), original)
        self.assertEqual([prompt for _, prompt in app.sessions.followups(source, agent_id=app.ai_id)], [queued])
        self.assert_draft()

    def test_review_conversation_sample_requires_a_manual_save_to_the_selected_dataset(self):
        import json

        from training_desktop import FILES, add_training_sample

        app, source = self.app, self.identity
        prompt = '请给我一份现场清单。'
        answer = '先归档设备照片，再记录交接签字。'
        reviewed = '先归档设备照片，核对编号，再记录交接签字。'
        app.sessions.append(source, 'user', prompt)
        app.sessions.append(source, 'assistant', answer, reasoning='与练习题无关的推理')
        app.sessions.append(source, 'user', '交接时有哪些风险？')
        app.sessions.append(source, 'assistant', '确认设备编号和接收人。')
        app.sessions.rename_session(source, '设备交接演练', agent_id=app.ai_id)
        self.assertTrue(app.load_conversation(source))
        self.settle()
        dataset = app.sessions.path.parent / 'reviewed-data'
        dataset.mkdir()
        output = dataset / FILES[0]

        def wait_for(condition):
            deadline = time.monotonic() + 5
            while not condition() and time.monotonic() < deadline:
                self.settle()
                time.sleep(.02)
            self.assertTrue(condition())

        def open_picker():
            picker = self.open(app.more_button).rows['training-sample'].invoke()
            self.settle()
            self.assertTrue(picker.opened)
            return picker

        with patch('training_chat_panel.add_training_sample', wraps=add_training_sample) as save:
            picker = open_picker()
            picker.query.set('现场清单')
            wait_for(lambda: list(picker.rows) == ['1'])
            self.assertIn('现场清单', picker.rows['1'].option.title)
            self.assertIn(answer, picker.rows['1'].option.description)
            picker.rows['1'].invoke()
            self.settle()
            self.assertEqual(app.current_page, 3)
            trainer = app.trainer
            panel = trainer.training_chat
            self.assertTrue(trainer.local_data.winfo_manager())
            self.assertTrue(panel.body.winfo_viewable())
            self.assertEqual(panel.prompt.get('1.0', 'end-1c'), prompt)
            self.assertEqual(panel.answer.get('1.0', 'end-1c'), answer)
            self.assertIn('设备交接演练', panel.review_source.get())
            self.assertFalse(output.exists())
            save.assert_not_called()

            trainer.dataset.set(str(dataset))
            panel.answer.replace('1.0', 'end-1c', reviewed)
            app.return_to_chat()
            self.settle()
            with patch('training_chat_panel.messagebox.askyesno', return_value=False) as confirm:
                open_picker().rows['3'].invoke()
                self.settle()
                confirm.assert_called_once()
            self.assertEqual(app.current_page, 0)
            self.assert_draft()
            self.assertEqual(panel.answer.get('1.0', 'end-1c'), reviewed)
            save.assert_not_called()

            app.open_training()
            panel.save()
            wait_for(lambda: output.exists() and not trainer.busy)
            sample, = (json.loads(line) for line in output.read_text(encoding='utf-8').splitlines())
            self.assertEqual((sample['prompt'], sample['response']), (prompt, reviewed))
            save.assert_called_once_with(str(dataset), prompt, reviewed)
            preview = trainer.local_dataset_preview
            preview.toggle_button.invoke()
            wait_for(lambda: not trainer.busy and reviewed in preview.detail.get('1.0', 'end-1c'))
            app.return_to_chat()
            self.settle()
            self.assert_draft()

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
                                    capture_output=True, text=True, encoding='utf-8', timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ConversationPopoverTests)


if __name__ == '__main__':
    unittest.main()
