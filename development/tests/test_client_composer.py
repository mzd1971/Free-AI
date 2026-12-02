"""Exercise draft ownership and composer behavior with native Tk."""

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


class NativeComposerScenario(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix='case-', dir=os.environ['AI_TRAINING_DATA'])
        self.addCleanup(scratch.cleanup)
        self.data = Path(scratch.name)
        self.errors = []
        self.app = self.open_app()

    def open_app(self):
        import tkinter as tk
        import client_app

        root = tk.Tk()
        root.withdraw()
        with patch.object(client_app, 'ARTIFACTS', self.data), patch(
                'urllib.request.urlopen', side_effect=AssertionError('Composer tests must stay offline.')):
            app = client_app.ClientApp(root)
        root.report_callback_exception = lambda _kind, error, _trace: self.errors.append(error)

        def cleanup():
            try:
                if root.winfo_exists():
                    app.busy = False
                    app.close()
            except tk.TclError:
                pass
            self.assertEqual(self.errors, [])

        self.addCleanup(cleanup)
        return app

    def wait_for_tk(self, milliseconds=300):
        import tkinter as tk

        ready = tk.BooleanVar(self.app.root, value=False)
        self.app.root.after(milliseconds, lambda: ready.set(True))
        self.app.root.wait_variable(ready)

    def text(self):
        return self.app.input.get('1.0', 'end-1c')

    def test_switching_sessions_restores_unsent_text(self):
        first, second = self.app.sessions.create(), self.app.sessions.create()
        self.app.choose_session(first)
        self.app.input.insert('1.0', '未发送草稿  A\n')
        self.app.choose_session(second)
        self.app.input.insert('1.0', '未发送草稿  B')
        self.app.choose_session(first)
        self.assertEqual(self.text(), '未发送草稿  A\n')
        self.app.choose_session(second)
        self.assertEqual(self.text(), '未发送草稿  B')

    def test_context_usage_popover_updates_and_is_scoped_to_the_conversation(self):
        app = self.app
        first, second = app.sessions.create(), app.sessions.create()
        app.choose_session(first)
        app.root.deiconify()
        app.root.update()
        def open_usage():
            return app.more_button.invoke().rows['usage'].invoke()

        options = app.more_button.invoke()
        self.assertNotIn('usage', options.rows)
        options.close()
        panel = app.show_context_usage()
        self.assertTrue(panel.opened)
        self.assertEqual(panel.amount.cget('text'), '暂无用量数据')
        self.assertFalse(panel.progress.winfo_manager())

        usage = {'used': 2048, 'limit': 8192, 'unit': 'bytes', 'source': '内置项目执行器'}
        app.set_context_usage(first, usage)
        self.assertEqual(panel.amount.cget('text'), '2,048 / 8,192 字节')
        self.assertEqual(panel.percent.cget('text'), '25.0%')
        self.assertEqual(float(panel.progress.cget('value')), 25)
        panel.close()
        self.assertFalse(panel.opened)

        app.choose_session(second)
        options = app.more_button.invoke()
        self.assertNotIn('usage', options.rows)
        options.close()
        app.show_context_usage()
        app.set_context_usage(first, usage)
        self.assertEqual(panel.amount.cget('text'), '暂无用量数据')
        app.set_context_usage(second, {'used': 100, 'limit': None, 'unit': 'tokens', 'source': '联网 API 输入'})
        self.assertEqual(panel.amount.cget('text'), '已用 100 tokens')
        self.assertIn('容量未知', panel.source.cget('text'))
        self.assertFalse(panel.progress.winfo_manager())

        app.choose_session(first)
        self.assertFalse(panel.opened)
        open_usage()
        self.assertEqual(panel.percent.cget('text'), '25.0%')
        app.set_context_usage(first, {**usage, 'limit': 0})
        self.assertEqual(panel.amount.cget('text'), '2,048 / 0 字节')
        self.assertEqual(panel.percent.cget('text'), '容量不足')
        self.assertFalse(panel.progress.winfo_manager())

    def test_new_conversation_and_session_attachments_restore_on_restart(self):
        image = self.data / 'fixture.png'
        csv = self.data / 'expense.csv'
        image.write_bytes(b'fixture only')
        csv.write_text('amount\n17\n', encoding='utf-8')
        session = self.app.sessions.create()
        self.app.choose_session(session)
        self.app.input.insert('1.0', '查看图片')
        with patch.object(self.app.manager, 'ready', return_value=True), patch(
                'desktop_app.filedialog.askopenfilename', return_value=str(image)):
            self.app.attach_image()
        self.app.new_conversation()
        self.app.input.insert('1.0', '新会话草稿')
        with patch('client_app.filedialog.askopenfilename', return_value=str(csv)):
            self.app.choose_skill_file()
        self.app.close()

        self.app = self.open_app()
        self.assertIsNone(self.app.session_id)
        self.assertEqual(self.text(), '新会话草稿')
        self.assertEqual(self.app.skill_file, str(csv))
        self.assertEqual(self.app.skill.get(), 'csv_summary')
        self.assertIn('expense.csv', self.app.attachment_label.cget('text'))
        self.app.choose_session(session)
        self.assertEqual(self.text(), '查看图片')
        self.assertEqual(self.app.image_path, str(image))
        self.assertIsNone(self.app.skill_file)
        self.assertIn('fixture.png', self.app.attachment_label.cget('text'))
        self.app.clear_attachments()
        self.app.new_conversation()
        self.app.choose_session(session)
        self.assertIsNone(self.app.image_path)
        self.assertEqual(self.text(), '查看图片')

    def test_autosave_and_failed_switch_keep_the_editor_and_session_intact(self):
        first, second = self.app.sessions.create(), self.app.sessions.create()
        self.app.choose_session(first)
        self.app.input.insert('1.0', '已自动保存')
        self.wait_for_tk()
        self.assertEqual(self.app.sessions.draft(first)[0], '已自动保存')

        self.app.input.insert('end', '仍在编辑')
        with patch.object(self.app.sessions, 'save_draft', side_effect=sqlite3.OperationalError('fixture')):
            self.app.choose_session(second)
        self.assertEqual(self.app.session_id, first)
        self.assertEqual(self.text(), '已自动保存仍在编辑')
        self.assertIn('草稿未能保存', self.app.status.get())

    def test_send_commits_only_current_draft_and_keeps_subsequent_edit(self):
        self.app.select_skill('calculator')
        with patch.object(self.app, 'submit') as submit:
            self.app.input.insert('1.0', '1 + 1')
            self.assertTrue(self.app.flush_draft())
            self.app.send_chat()
        submit.assert_called_once()
        session = self.app.session_id
        self.assertTrue(session)
        self.assertEqual(self.app.sessions.messages(session), [{'role': 'user', 'content': '1 + 1'}])
        self.assertEqual(self.app.sessions.draft(None)[0], '')
        self.assertEqual(self.app.draft_session_id, session)
        self.assertEqual(self.text(), '')

        self.app.input.insert('1.0', '下一条仍在编辑')
        self.wait_for_tk()
        self.assertEqual(self.app.sessions.draft(session)[0], '下一条仍在编辑')

    def test_failed_send_and_missing_attachment_keep_draft(self):
        self.app.select_skill('calculator')
        self.app.input.insert('1.0', '1 + 1')
        self.assertTrue(self.app.flush_draft())
        with patch.object(self.app.sessions, 'append', side_effect=sqlite3.OperationalError('fixture')):
            self.app.send_chat()
        self.assertEqual(self.text(), '1 + 1')
        self.assertEqual(self.app.sessions.draft(None)[0], '1 + 1')
        self.assertIsNone(self.app.session_id)

        self.app.select_skill('csv_summary')
        self.app.skill_file = str(self.data / 'no-longer-present.csv')
        self.app.send_chat()
        self.assertIn('找不到', self.app.chat_hint.get())
        self.assertEqual(self.text(), '1 + 1')

    def test_preparing_answer_appears_in_chat_then_becomes_the_answer_heading(self):
        from client_app import MESSAGE_BODY_TAG

        app = self.app
        app.project.assistant_enabled.set(False)
        app.selected_model = 'text-default'
        app.input.insert('1.0', '介绍一下桌面排版。')
        with patch.object(app.manager, 'ready', return_value=True), patch.object(app, 'submit') as submit:
            app.send_chat()
        chat = lambda: app.transcript.get('1.0', 'end-1c')
        self.assertIn('正在准备回答\n', chat())
        self.assertNotIn('正在准备回答', app.chat_hint.get())
        self.assertFalse(app.transcript.tag_ranges(MESSAGE_BODY_TAG + '1'))
        pulse = app._plain_wait_pulse
        self.assertIn(str(pulse), app.transcript.window_names())
        app._show_plain_reasoning('先确定需要介绍的内容。')
        self.assertFalse(pulse.winfo_exists())
        self.assertIsNone(app._plain_wait_pulse)
        callback = submit.call_args.args[2]
        callback({'answer': '先从清晰的文字层级开始。'})
        self.assertIn('回答\n先从清晰的文字层级开始。', chat())
        self.assertNotIn('正在准备回答', chat())
        span = app.transcript.tag_ranges(MESSAGE_BODY_TAG + '1')
        self.assertEqual(app.transcript.get(*span), '先从清晰的文字层级开始。')
        self.assertEqual(app.sessions.messages(app.session_id)[-1]['content'], '先从清晰的文字层级开始。')

    def test_draft_can_continue_only_the_latest_matching_project_task(self):
        app, root = self.app, self.app.root
        identity = app.sessions.create()
        app.sessions.set_project_settings(identity, {'enabled': True, 'workspace': str(self.data)})
        app.sessions.append(identity, 'user', '检查项目')
        app.sessions.append_project_reply(identity, {
            'answer': '上次检查受阻。', 'status': 'unfinished', 'run_dir': 'fixture',
            'continuation_available': True,
        }, str(self.data), '')
        app.choose_session(identity)
        app._model_available = True
        card = app.project.cards[-1]
        self.assertFalse(app.draft_action_button.winfo_manager())
        app.input.insert('1.0', '先检查刚改的文件')
        root.update()
        self.assertTrue(app.draft_action_button.winfo_manager())
        self.assertEqual(app.draft_action_button.cget('text'), '带上补充继续')
        with patch.object(app.project, 'resume') as resume:
            app.draft_action_button.invoke()
        resume.assert_called_once_with(card)
        self.assertEqual(self.text(), '先检查刚改的文件')
        card.result['task_state'] = {'uncertain': True}
        app._sync_send_button()
        self.assertEqual(app.draft_action_button.cget('text'), '先拟方案')
        card.result.pop('task_state')
        app.project.workspace.set(str(self.data / 'elsewhere'))
        app._sync_send_button()
        self.assertEqual(app.draft_action_button.cget('text'), '先拟方案')
        with patch.object(app.project, 'send') as plan:
            app.draft_action_button.invoke()
        plan.assert_called_once_with(plan_only=True)

    def test_project_file_picker_inserts_a_quoted_reference_into_the_draft(self):
        from conversation_popovers import ProjectFilePopover

        app, root = self.app, self.app.root
        workspace = self.data / 'project'
        notes = workspace / 'docs'
        notes.mkdir(parents=True)
        (notes / '界面 说明.md').write_text('说明正文，选文件时无需读取。', encoding='utf-8')
        (workspace / '.env').write_text('PRIVATE_VALUE=test-only', encoding='utf-8')
        identity = app.sessions.create()
        app.sessions.set_project_settings(identity, {'enabled': True, 'workspace': str(workspace)})
        app.choose_session(identity)
        root.deiconify()
        root.update()
        app.input.focus_force()
        root.update()
        app.input.insert('1.0', '检查 ')
        app.input.event_generate('<KeyPress-at>')
        root.update()
        panel = getattr(root, '_free_ai_popover', None)
        self.assertIsInstance(panel, ProjectFilePopover)
        self.assertEqual(self.text(), '检查 @')
        panel.query.set('界面')
        self.wait_for_tk(450)
        self.assertEqual(list(panel.rows), ['docs/界面 说明.md'])
        panel.search_entry.event_generate('<Return>')
        root.update()
        self.assertFalse(panel.opened)
        self.assertEqual(self.text(), '检查 @"docs/界面 说明.md" ')
        self.assertEqual(app.input.index('insert'), app.input.index('end-1c'))
        self.assertTrue(app.flush_draft())
        app.new_conversation()
        app.choose_session(identity)
        self.assertEqual(self.text(), '检查 @"docs/界面 说明.md" ')
        menu = app.attachment_menu()
        picker = menu.rows['project-file'].invoke()
        self.assertTrue(picker.opened)
        picker.dismiss()
        self.assertEqual(self.text(), '检查 @"docs/界面 说明.md" ')

    def test_project_file_shortcut_previews_before_inserting_a_reference(self):
        from conversation_popovers import ProjectFilePopover
        from ui_kit import FlatButton

        app, root = self.app, self.app.root
        workspace = self.data / 'project'
        notes = workspace / 'docs'
        notes.mkdir(parents=True)
        (notes / '界面 说明.md').write_text('项目文件的正文', encoding='utf-8')
        identity = app.sessions.create()
        app.sessions.set_project_settings(identity, {'enabled': True, 'workspace': str(workspace)})
        app.choose_session(identity)
        root.geometry(f'{app.px(1360)}x{app.px(850)}+0+0')
        root.deiconify()
        root.update()
        app.input.focus_force()
        root.update()
        app.input.insert('1.0', '检查 ')
        app.input.event_generate('<Control-p>')
        root.update()
        panel = getattr(root, '_free_ai_popover', None)
        self.assertIsInstance(panel, ProjectFilePopover)
        panel.query.set('界面')
        self.wait_for_tk(450)
        self.assertTrue(panel.compact)
        self.assertEqual(panel.rows['docs/界面 说明.md'].option.description, 'docs')
        panel.search_entry.event_generate('<Return>')
        self.wait_for_tk(300)
        self.assertEqual(self.text(), '检查 ')
        preview = app._sidebar_preview
        self.assertTrue(preview.winfo_viewable())
        self.assertEqual(preview.title.cget('text'), '界面 说明.md')
        self.assertEqual(preview.location.cget('text'), 'docs')
        children = [child for row in preview.content.winfo_children() for child in row.winfo_children()]
        body, = [child for child in children if child.winfo_class() == 'Text']
        self.assertEqual(body.get('1.0', 'end-1c'), '项目文件的正文')
        reference, = [child for child in preview.content.winfo_children() if isinstance(child, FlatButton)
                      and child.cget('text') == '引用到草稿']
        width, height = root.minsize()
        root.geometry(f'{width}x{height}+0+0')
        self.wait_for_tk(300)
        self.assertTrue(app._project_drawer)
        self.assertLess(reference.winfo_rooty(), body.winfo_rooty())
        self.assertLessEqual(reference.winfo_rootx() + reference.winfo_width(),
                             app.project_summary.winfo_rootx() + app.project_summary.winfo_width())
        self.assertLessEqual(app.project_summary.winfo_rooty() + app.project_summary.winfo_height(),
                             app.composer.winfo_rooty())
        app.input.insert('end-1c', '继续 ')
        app.input.mark_set('insert', 'end-1c')
        reference.invoke()
        self.assertEqual(self.text(), '检查 继续 @"docs/界面 说明.md" ')
        self.assertEqual(app.sessions.messages(identity), [])

        second = self.data / 'other'
        second.mkdir()
        app.project.select_workspace(second)
        root.update()
        self.assertIsNone(preview.active)

    def test_conversation_details_docks_and_isolates_recorded_sources(self):
        from ui_kit import set_text_size

        app, root = self.app, self.app.root
        identity, empty = app.sessions.create(), app.sessions.create()
        app.sessions.append(identity, 'user', '查阅文档')
        app.sessions.append_project_reply(identity, {
            'answer': '已查阅。', 'status': 'completed', 'capability_mode': 'assistant',
            'web_sources': [
                *({'kind': 'search', 'url': f'https://example.net/{index}', 'title': f'参考索引 {index}'}
                  for index in range(7)),
                {'kind': 'search', 'url': 'https://example.org/doc', 'title': '搜索索引'},
                {'kind': 'page', 'url': 'https://example.org/doc', 'title': '已读文档'},
                {'kind': 'page', 'url': 'http://127.0.0.1/private', 'title': '本机地址'},
            ],
            'team_reviews': [{'id': 'review', 'title': '资料核对', 'status': 'completed', 'model': '本地模型'}],
            'native_delegations': [{'name': '文档助手', 'status': 'started'}],
        }, str(self.data), '')
        set_text_size(root, 'normal')
        app.apply_text_layout()
        root.geometry(f'{app.px(1440)}x{app.px(900)}+9000+9000')
        root.deiconify()
        app.choose_session(identity)
        self.wait_for_tk(160)
        self.assertFalse(app.project.enabled.get())
        self.assertTrue(app.details_button.winfo_viewable())
        self.assertFalse(app.project_summary.winfo_viewable())
        app.details_button.invoke()
        self.wait_for_tk(160)
        pane = app._detail_sections
        self.assertTrue(pane.winfo_viewable())
        self.assertFalse(app._project_drawer)
        self.assertFalse(pane._frames['deliverables'].winfo_viewable())
        self.assertEqual(len(pane.item_buttons['sources']), 3)
        source = pane.item_buttons['sources'][0]
        self.assertEqual(source.cget('text'), '已读文档')
        self.assertIn('已读取网页', source.description)
        self.assertIn('已启动', pane.item_buttons['subagents'][-1].description)
        with patch('webbrowser.open', return_value=True) as open_page:
            source.invoke()
        open_page.assert_called_once_with('https://example.org/doc')
        app.refresh_project_summary()
        self.assertIs(pane.item_buttons['sources'][0], source)
        pane.more_buttons['sources'].invoke()
        self.assertEqual(len(pane.item_buttons['sources']), 8)
        self.assertTrue(pane.collapse_buttons['sources'].winfo_manager())
        pane.collapse_buttons['sources'].invoke()
        self.assertEqual(len(pane.item_buttons['sources']), 3)

        set_text_size(root, 'extra_large')
        app.apply_text_layout()
        width, height = root.minsize()
        root.geometry(f'{width}x{height}+9000+9000')
        self.wait_for_tk(160)
        self.assertTrue(app._project_drawer)
        self.assertLessEqual(app.project_summary.winfo_rooty() + app.project_summary.winfo_height(),
                             app.composer.winfo_rooty())
        pane.item_buttons['subagents'][0].invoke()
        self.assertTrue(app.project.cards[0].expanded)
        self.assertFalse(app._project_drawer)
        app.details_button.invoke()
        app.choose_session(empty)
        self.wait_for_tk(160)
        self.assertFalse(app.details_button.winfo_viewable())
        self.assertFalse(app.project_summary.winfo_viewable())
        self.assertFalse(pane.item_buttons['sources'])

    def test_change_list_reads_the_saved_diff_and_clears_it_when_the_workspace_changes(self):
        from time import monotonic
        import tkinter as tk

        from memory_policy import user_text_blocks
        from paths import ARTIFACTS
        from project_snapshot import finish_snapshot, start_snapshot
        from ui_kit import FlatButton, set_text_size

        app, root = self.app, self.app.root
        workspace, other_workspace = self.data / 'project', self.data / 'other-project'
        workspace.mkdir()
        other_workspace.mkdir()
        folder = workspace / 'src'
        folder.mkdir()
        source = folder / 'value.txt'
        source.write_bytes(b'old value\n')
        store = ARTIFACTS / 'project_snapshots'
        snapshot_dir = start_snapshot(store, workspace)
        source.write_bytes(b'saved value\n')
        snapshot = finish_snapshot(store, snapshot_dir, workspace)
        source.write_bytes(b'later edit\n')
        (other_workspace / source.name).write_bytes(b'other workspace\n')

        identity, empty = app.sessions.create(), app.sessions.create()
        app.sessions.set_project_settings(identity, {'enabled': True, 'workspace': str(workspace)})
        app.sessions.append(identity, 'user', '修改 value.txt')
        app.sessions.append_project_reply(identity, {
            'answer': '已经修改。', 'status': 'completed', 'engine': 'builtin',
            'snapshot_dir': snapshot_dir, 'snapshot': snapshot,
        }, str(workspace), '')
        set_text_size(root, 'normal')
        app.apply_text_layout()
        root.geometry(f'{app.px(1440)}x{app.px(900)}+9000+9000')
        root.deiconify()
        app.choose_session(identity)
        root.update()
        draft = '保留这条草稿'
        app.input.insert('1.0', draft)
        history = list(app.history)
        transcript = app.transcript.get('1.0', 'end-1c')

        def wait_for(predicate):
            deadline = monotonic() + 5
            while monotonic() < deadline:
                root.update()
                self.assertFalse(self.errors)
                if predicate():
                    return
                self.wait_for_tk(20)
            self.fail('Saved change preview did not reach the expected state')

        def preview_text(widget):
            if isinstance(widget, tk.Text):
                return widget.get('1.0', 'end-1c')
            return ''.join(preview_text(child) for child in widget.winfo_children())

        def show_change(drawer):
            root.update()
            if not app.project_summary.winfo_manager():
                app.details_button.invoke()
            wait_for(app.project_summary.winfo_viewable)
            buttons = app._detail_sections.item_buttons['changes']
            wait_for(lambda: len(buttons) == 1 and buttons[0].winfo_viewable())
            self.assertEqual(app._project_drawer, drawer)
            self.assertEqual(buttons[0].cget('text'), source.name)
            buttons[0].invoke()
            preview = app._sidebar_preview
            wait_for(lambda: preview.winfo_viewable() and '+saved value' in preview_text(preview))
            diff = preview_text(preview)
            self.assertIn('-old value', diff)
            self.assertNotIn('later edit', diff)
            self.assertNotIn('other workspace', diff)
            self.assertEqual(app.transcript.get('1.0', 'end-1c'), transcript)
            self.assertEqual(app.history, history)
            self.assertEqual(self.text(), draft)
            return preview

        preview = show_change(drawer=False)
        preview.back_button.invoke()
        wait_for(lambda: app._detail_sections.item_buttons['changes'][0].winfo_viewable())
        self.assertIsNone(preview.active)

        set_text_size(root, 'extra_large')
        app.apply_text_layout()
        width, height = root.minsize()
        root.geometry(f'{width}x{height}+9000+9000')
        root.update()
        preview = show_change(drawer=True)
        self.assertLessEqual(app.project_summary.winfo_rooty() + app.project_summary.winfo_height(),
                             app.composer.winfo_rooty())
        action = next(child for child in preview.content.winfo_children()
                      if isinstance(child, FlatButton) and child.cget('text') == '引用所选行')
        body = next(child for pane in preview.content.winfo_children() for child in pane.winfo_children()
                    if isinstance(child, tk.Text))
        self.assertTrue(action.winfo_viewable())
        self.assertEqual(action.cget('state'), 'disabled')
        body.tag_add('sel', '1.0', '2.0')
        root.update()
        self.assertEqual(action.cget('state'), 'disabled')
        body.tag_remove('sel', '1.0', 'end')
        added = body.search('+saved value', '1.0', 'end')
        body.tag_add('sel', added + ' + 2 chars', added + ' + 1 lines linestart')
        root.update()
        self.assertEqual(action.cget('state'), 'normal')
        stale_action = action.command
        with patch.object(app, 'send_chat') as send:
            action.invoke()
            inserted = self.text()
            action.invoke()
            send.assert_not_called()
        self.assertTrue(inserted.startswith(draft + '\n\n'))
        self.assertEqual(inserted, self.text())
        self.assertIn('src/value.txt', inserted)
        self.assertIn('新行 1', inserted)
        self.assertIn('> +saved value', inserted)
        self.assertNotIn('-old value', inserted)
        self.assertNotIn('later edit', inserted)
        self.assertEqual(list(user_text_blocks(inserted)), [draft])
        draft = inserted

        app.project.select_workspace(other_workspace)
        wait_for(lambda: preview.active is None and not app._detail_sections.item_buttons['changes'])
        app.project.select_workspace(workspace)
        show_change(drawer=True)
        app.choose_session(empty)
        wait_for(lambda: preview.active is None and not preview.winfo_viewable())
        stale_action()
        self.assertEqual(self.text(), '')
        self.assertEqual(app.sessions.draft(identity)[0], draft)
        self.assertEqual(source.read_bytes(), b'later edit\n')
        self.assertEqual(app.sessions.messages(identity), history)

    def test_recent_workspace_picker_keeps_draft_and_validates_project_paths(self):
        app, root = self.app, self.app.root
        draft = '先保留这条项目需求'
        active = app.sessions.create()
        app.choose_session(active)
        app.input.insert('1.0', draft)
        with patch('project_chat.filedialog.askdirectory', return_value='') as browse:
            app.show_workspace_picker()
        browse.assert_called_once()
        self.assertEqual(self.text(), draft)

        recent = self.data / 'client-workspaces' / 'demo'
        another = self.data / 'server-workspaces' / 'demo'
        missing = self.data / 'missing-workspace'
        outside = self.data / 'another-ai'
        chosen = self.data / 'browsed-workspace'
        for folder in (recent, another, outside, chosen):
            folder.mkdir(parents=True)
        for folder in (recent, another, recent, missing):
            session = app.sessions.create()
            app.sessions.set_project_settings(session, {'enabled': True, 'workspace': str(folder)})
        other_ai = app.sessions.create_ai('其他 AI')['id']
        app.sessions.set_project_settings(app.sessions.create(other_ai), {'enabled': True, 'workspace': str(outside)})
        app.refresh_recent()

        root.geometry('1080x800+9000+9000')
        root.deiconify()
        root.update()
        with patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000)), patch(
                'project_chat.filedialog.askdirectory', return_value=str(chosen)) as browse:
            picker = app.show_workspace_picker()
            self.assertTrue(picker.opened)
            self.assertIs(picker._anchor, app.input)
            self.assertCountEqual(picker.rows, map(str, (recent, another, missing)))
            picker.query.set('client-workspaces')
            self.assertEqual(list(picker.rows), [str(recent)])
            picker.rows[str(recent)].invoke()
            browse.assert_not_called()
            self.assertEqual(app.sessions.project_settings(active)['workspace'], str(recent))
            self.assertTrue(app.project.enabled.get())
            self.assertEqual(self.text(), draft)

            root.update_idletasks()
            picker = app.project.folder_button.invoke()
            self.assertIs(picker._anchor, app.project.folder_button)
            self.assertEqual(next(iter(picker.rows)), str(recent))
            self.assertTrue(picker.rows[str(recent)].option.selected)
            picker.rows[str(missing)].invoke()
            self.assertEqual(app.project.workspace.get(), str(recent))
            self.assertIn('找不到这个项目目录', app.status.get())

            picker = app.project.folder_button.invoke()
            picker.footer_buttons['browse'].invoke()
        browse.assert_called_once()
        self.assertEqual(app.session_id, active)
        self.assertEqual(app.sessions.project_settings(active)['workspace'], str(chosen))
        self.assertEqual(self.text(), draft)

    def test_queued_followups_run_in_order_and_leave_the_editor_draft(self):
        app = self.app
        app.project.assistant_enabled.set(False)
        app.selected_model = 'text-default'
        release = Event()

        def reply(message, *args, **kwargs):
            if message == '先回答这一条':
                if not release.wait(5):
                    raise RuntimeError('test did not release the first reply')
            return {'answer': '已回复：' + message}

        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=reply) as chat:
            app.input.insert('1.0', '先回答这一条')
            app.send_chat()
            try:
                for followup in ('再补充第二条', '接下来第三条'):
                    app.input.insert('1.0', followup)
                    app.root.update()
                    self.assertEqual(app.draft_action_button.cget('text'), '排队发送')
                    app.draft_action_button.invoke()
                    self.assertEqual(self.text(), '')
                app.input.insert('1.0', '留在输入框里的草稿')
                self.assertTrue(app.followup_view.winfo_manager())
                self.assertEqual([text for _, text in app.sessions.followups(app.session_id)],
                                 ['再补充第二条', '接下来第三条'])
                self.assertEqual(len(app.sessions.messages(app.session_id)), 1)
            finally:
                release.set()
            with patch.object(app.chat_scroll, 'jump_to_latest') as jump:
                self.wait_for_tk(750)
                jump.assert_not_called()
        self.assertFalse(app.busy)
        self.assertFalse(app.followup_view.winfo_manager())
        self.assertEqual(app.sessions.followups(app.session_id), [])
        self.assertEqual(self.text(), '留在输入框里的草稿')
        self.assertEqual(app.sessions.draft(app.session_id)[0], self.text())
        self.assertEqual([row['content'] for row in app.sessions.messages(app.session_id)],
                         ['先回答这一条', '已回复：先回答这一条', '再补充第二条', '已回复：再补充第二条',
                          '接下来第三条', '已回复：接下来第三条'])
        second_call = chat.call_args_list[1]
        self.assertEqual(second_call.args[1][-1]['content'], '已回复：先回答这一条')

    def test_editing_queue_item_at_completion_pauses_and_preserves_both_inputs(self):
        from ui_kit import set_text_size

        app = self.app
        root = app.root
        set_text_size(root, 'extra_large')
        app.apply_text_layout()
        root.geometry(f'{app.px(940)}x{app.px(640)}+9000+9000')
        root.deiconify()
        root.update()
        app.project.assistant_enabled.set(False)
        app.selected_model = 'text-default'
        release = Event()

        def reply(message, *args, **kwargs):
            if not release.wait(5):
                raise RuntimeError('test did not release the model')
            return {'answer': '已回复：' + message}

        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=reply) as chat:
            app.input.insert('1.0', '开始这一轮')
            app.send_chat()
            try:
                for text in ('将要编辑的补充', '移除的补充', '仍然排队的补充'):
                    app.input.insert('1.0', text)
                    app._sync_send_button()
                    app.draft_action_button.invoke()
                app.input.insert('1.0', '正在另写的草稿')
                root.update()
                self.assertTrue(app.followup_view.winfo_viewable())
                self.assertTrue(app.send_button.winfo_viewable())
                self.assertGreater(app.transcript_area.winfo_height(), app.px(80))
                first, second, _ = (key for key, _ in app.sessions.followups(app.session_id))
                app.followup_view._rows[second][2].invoke()
                with patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000)):
                    editor = app.followup_view._rows[first][1].invoke()
                    root.update()
                self.assertTrue(editor.opened)
                editor.editor.focus_force()
                editor.editor.delete('1.0', 'end')
                editor.editor.insert('1.0', '编辑后的补充')
            finally:
                release.set()
            self.wait_for_tk(480)
            chat.assert_called_once()
            self.assertIsNone(app._armed_followups)
            self.assertTrue(editor.opened)
            editor.save_button.invoke()
            self.assertEqual([text for _, text in app.sessions.followups(app.session_id)],
                             ['编辑后的补充', '仍然排队的补充'])
            app.followup_view._resume.invoke()
            self.wait_for_tk(500)
        self.assertEqual([call.args[0] for call in chat.call_args_list],
                         ['开始这一轮', '编辑后的补充', '仍然排队的补充'])
        self.assertEqual(self.text(), '正在另写的草稿')

    def test_stopped_queue_survives_reopen_and_resumes_on_request(self):
        app = self.app
        app.project.assistant_enabled.set(False)
        app.selected_model = 'text-default'
        release = Event()

        def reply(*args, **kwargs):
            if not release.wait(5):
                raise RuntimeError('test did not release cancellation')
            return {'answer': '已收到这条请求。'}

        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=reply) as chat:
            app.input.insert('1.0', '开始第一轮')
            app.send_chat()
            try:
                app.input.insert('1.0', '草稿')
                app.root.update()
                app.draft_action_button.invoke()
                app.input.insert('1.0', '单独输入的草稿')
                app.root.update()
                self.assertEqual(app.draft_action_button.cget('text'), '排队发送')
                app.stop_generation()
            finally:
                release.set()
            self.wait_for_tk(600)
        chat.assert_called_once()
        identity = app.session_id
        self.assertEqual([text for _, text in app.sessions.followups(identity)], ['草稿'])
        self.assertEqual(self.text(), '单独输入的草稿')
        app.close()
        app = self.app = self.open_app()
        app.selected_model = 'text-default'
        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=reply) as chat:
            self.wait_for_tk(120)
            self.assertEqual(app.session_id, identity)
            self.assertIsNone(app._armed_followups)
            self.assertTrue(app.followup_view.winfo_manager())
            chat.assert_not_called()
            app._resume_followups()
            self.wait_for_tk(500)
        chat.assert_called_once()
        self.assertEqual(app.sessions.followups(identity), [])
        self.assertEqual(self.text(), '单独输入的草稿')

    def test_drag_and_keyboard_reorder_existing_queue_without_sending(self):
        from app_state import Sessions

        app, root = self.app, self.app.root
        session = app.sessions.create()
        entries = []
        for text in ('甲', '乙', '丙', '丁'):
            app.sessions.save_draft(session, text)
            entries.append(app.sessions.enqueue_followup(session, text))
        app.choose_session(session)
        app.input.insert('1.0', '独立的未发草稿')
        root.geometry('940x740+9000+9000')
        root.deiconify()
        root.update()

        view = app.followup_view
        canvas = view._list.canvas
        first, second, _, _ = entries
        grip = view._rows[first[0]][4]
        self.assertTrue(grip.winfo_viewable())
        x = grip.winfo_rootx() + grip.winfo_width() // 2

        def press(widget):
            widget.event_generate('<ButtonPress-1>', rootx=x, rooty=widget.winfo_rooty() + 5)

        def motion(widget, y):
            widget.event_generate('<B1-Motion>', rootx=x, rooty=y)
            root.update()

        bottom = canvas.winfo_rooty() + canvas.winfo_height() - 3
        press(grip)
        motion(grip, bottom)
        self.assertTrue(view._drop_line.winfo_manager())
        grip.event_generate('<ButtonRelease-1>', rootx=x, rooty=bottom)
        root.update()
        self.assertEqual(app.sessions.followups(session), [second, first, *entries[2:]])
        self.assertFalse(view._drop_line.winfo_manager())

        grip = view._rows[second[0]][4]
        press(grip)
        motion(grip, bottom)
        self.assertLess(canvas.yview()[1], 1)
        self.wait_for_tk(1000)
        self.assertAlmostEqual(canvas.yview()[1], 1)
        grip.event_generate('<ButtonRelease-1>', rootx=x, rooty=bottom)
        root.update()
        self.assertEqual(app.sessions.followups(session), [first, *entries[2:], second])

        preview = view._rows[second[0]][1]
        preview.focus_force()
        root.update()
        preview.event_generate('<Alt-Up>')
        root.update()
        self.assertEqual(Sessions(app.sessions.path.parent).followups(session),
                         [first, entries[2], second, entries[3]])
        self.assertFalse(app.busy)
        self.assertEqual(app.sessions.messages(session), [])
        self.assertEqual(self.text(), '独立的未发草稿')

    def test_queue_priority_and_pause_keep_the_current_reply_and_draft(self):
        from keyboard_shortcuts import CONTROL, SHIFT
        from ui_kit import set_text_size

        app, root = self.app, self.app.root
        set_text_size(root, 'extra_large')
        app.apply_text_layout()
        width, height = root.minsize()
        root.geometry(f'{width}x{height}+9000+9000')
        root.deiconify()
        root.update()
        app.project.assistant_enabled.set(False)
        app.selected_model = 'text-default'
        release = Event()

        def reply(message, *args, **kwargs):
            if not release.wait(6):
                raise RuntimeError('test did not release the current reply')
            return {'answer': '已回复：' + message}

        def press_return(state=0, keycode=13):
            return app.enter_send(SimpleNamespace(widget=app.input, keysym='Return', keycode=keycode, state=state))

        paused_order = ['优先补充', '第一条补充', '第二条补充', '暂停后加入的补充']
        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=reply) as chat:
            app.input.insert('1.0', '生成中的原问题')
            app.send_chat()
            try:
                app.input.insert('1.0', '第一条补充')
                self.assertIsNone(press_return(SHIFT))
                self.assertIsNone(press_return(keycode=229))
                self.assertEqual(app.sessions.followups(app.session_id), [])
                self.assertEqual(press_return(), 'break')
                app.update_shortcuts('Ctrl+Enter', app.shortcut_keys)
                app.input.insert('1.0', '第二条补充')
                self.assertIsNone(press_return())
                self.assertEqual(press_return(CONTROL), 'break')
                app.input.insert('1.0', '优先补充')
                app._sync_send_button()
                app.draft_action_button.invoke()
                root.update()
                view = app.followup_view
                original = app.sessions.followups(app.session_id)
                first, second, priority = (identity for identity, _ in original)
                self.assertFalse(view._rows[first][3].winfo_manager())
                view._rows[priority][3].invoke()
                root.update()
                self.assertEqual(app.sessions.followups(app.session_id), [original[2], *original[:2]])
                self.assertEqual(view._order, (priority, first, second))
                self.assertFalse(view._rows[priority][3].winfo_manager())
                self.assertTrue(view._rows[first][3].winfo_viewable())
                self.assertTrue(app.send_button.winfo_viewable())
                self.assertGreater(app.transcript_area.winfo_height(), app.px(80))

                view._pause.invoke()
                self.assertIsNone(app._armed_followups)
                self.assertEqual(view._resume.cget('text'), '恢复排队')
                view._resume.invoke()
                self.assertIsNotNone(app._armed_followups)
                view._pause.invoke()
                app.input.insert('1.0', '暂停后加入的补充')
                app._sync_send_button()
                app.draft_action_button.invoke()
                app.input.insert('1.0', '继续编辑的新草稿')
                self.assertIsNone(app._armed_followups)
                self.assertTrue(app.busy)
                self.assertFalse(app.generation_cancel.is_set())
            finally:
                release.set()
            self.wait_for_tk(450)
            chat.assert_called_once()
            self.assertFalse(app.busy)
            self.assertEqual(app.last_answer, '已回复：生成中的原问题')
            self.assertEqual([text for _, text in app.sessions.followups(app.session_id)], paused_order)
            self.assertEqual(view._resume.cget('text'), '继续发送')
            view._resume.invoke()
            self.wait_for_tk(800)
        self.assertEqual([call.args[0] for call in chat.call_args_list], ['生成中的原问题', *paused_order])
        self.assertFalse(view.winfo_manager())
        self.assertEqual(app.sessions.followups(app.session_id), [])
        self.assertEqual(self.text(), '继续编辑的新草稿')
        self.assertEqual(app.sessions.draft(app.session_id)[0], self.text())

    def test_composer_wraps_display_lines_and_drawer_stays_above_send(self):
        root = self.app.root
        root.geometry('1280x900+0+0')
        root.deiconify()
        root.update()
        self.assertEqual(int(self.app.input.cget('height')), 2)

        self.app.input.insert('1.0', '这是一行没有手工换行的长文本。' * 100)
        root.update()
        self.assertGreater(int(self.app.input.cget('height')), 2)
        self.assertLessEqual(int(self.app.input.cget('height')), 8)
        self.assertTrue(self.app.input_scrollbar.winfo_viewable())
        self.assertLess(self.app.input.yview()[1] - self.app.input.yview()[0], 1)

        self.app.text_size_choice.set('特大')
        self.app.change_text_size()
        root.geometry('940x640+0+0')
        self.app.open_memory()
        root.update()
        self.assertGreaterEqual(int(self.app.input.cget('height')), 2)
        self.assertLess(int(self.app.input.cget('height')), 8)
        self.assertTrue(self.app.send_button.winfo_viewable())
        self.assertLessEqual(self.app.send_button.winfo_rootx() + self.app.send_button.winfo_width(),
                             root.winfo_rootx() + root.winfo_width())
        self.assertLessEqual(self.app.send_button.winfo_rooty() + self.app.send_button.winfo_height(),
                             root.winfo_rooty() + root.winfo_height())
        self.assertTrue(self.app.memories.frame.winfo_viewable())
        self.assertLessEqual(self.app.memories.frame.winfo_rooty() + self.app.memories.frame.winfo_height(),
                             self.app.composer.winfo_rooty())
        self.app.input.delete('1.0', 'end')
        root.update()
        self.assertEqual(int(self.app.input.cget('height')), 2)
        self.assertFalse(self.app.input_scrollbar.winfo_viewable())

    def test_home_and_conversation_use_distinct_layouts(self):
        app, root = self.app, self.app.root
        app.text_size_choice.set('标准')
        app.change_text_size()
        root.geometry('1600x960+0+0')
        root.deiconify()
        root.update()
        page = app.pages[0]
        self.assertTrue(app.hero.winfo_viewable())
        self.assertFalse(app.transcript_area.winfo_viewable())
        self.assertGreater(app.composer.winfo_width(), page.winfo_width() * .6)
        home_center = app.chat_stack.winfo_y() + app.chat_stack.winfo_height() / 2
        self.assertAlmostEqual(home_center / page.winfo_height(), .52, delta=.05)
        self.assertFalse(app.context_bar.winfo_viewable())
        self.assertTrue(app.project.permissions_button.winfo_viewable())
        self.assertIs(app.more_button, app.sidebar_rail.buttons['more'])
        self.assertNotIn(app.more_button, app.composer_tools.winfo_children())
        self.assertLess(app.more_button.winfo_rootx(), app.sidebar.winfo_rootx())
        self.assertLess(app.model_button.winfo_rootx(), app.send_button.winfo_rootx())

        # A long validation hint must grow the empty state without hiding setup.
        root.geometry('940x740+0+0')
        app.text_size_choice.set('特大')
        app.change_text_size()
        root.update()
        before = app.chat_stack.winfo_height()
        app.chat_hint.set('所选模型暂时无法处理这张图片，请在模型与扩展选择支持图片的模型，或者先移除附件后再次发送。' * 3)
        root.update()
        self.assertGreater(app.chat_stack.winfo_height(), before)
        self.assertGreaterEqual(app.hint_label.winfo_height(), app.hint_label.winfo_reqheight())
        self.assertLessEqual(app.sidebar.winfo_width(), 280)
        self.assertEqual(app.send_button.winfo_width(), app.send_button.winfo_height())

        app.chat_hint.set('Enter 发送 · Shift + Enter 换行')
        session = app.sessions.create()
        app.sessions.append(session, 'user', '看看这个项目')
        app.sessions.append(session, 'assistant', '**中文排版**保持正文内容。')
        app.choose_session(session)
        app.input.insert('1.0', '未发送的草稿')
        root.update()
        self.assertFalse(app.hero.winfo_viewable())
        self.assertTrue(app.transcript_area.winfo_viewable())
        self.assertAlmostEqual(app.chat_stack.winfo_y() + app.chat_stack.winfo_height(),
                               page.winfo_height() - 12, delta=3)
        app.project.set_mode(True)
        root.update()
        self.assertFalse(app.project_summary.winfo_viewable())
        app.toggle_project_details()
        root.update()
        self.assertTrue(app.project_summary.winfo_viewable())
        self.assertLessEqual(app.project_summary.winfo_rooty() + app.project_summary.winfo_height(),
                             app.context_bar.winfo_rooty())
        self.assertTrue(app.project.permissions_button.winfo_viewable())
        app.toggle_project_details()
        root.update()
        self.assertFalse(app.project_summary.winfo_viewable())
        app.toggle_sidebar()
        root.update()
        self.assertFalse(app.sidebar.winfo_viewable())
        self.assertTrue(app.sidebar_button.winfo_viewable())
        app.toggle_sidebar()
        root.update()
        self.assertTrue(app.sidebar.winfo_viewable())
        self.assertEqual(self.text(), '未发送的草稿')

    def test_plugin_center_preserves_draft_when_browsing_models(self):
        app, root = self.app, self.app.root
        root.deiconify()
        root.focus_force()
        root.update()
        app.input.insert('1.0', '已经写下的要求')
        with patch.object(app, 'send_chat') as send:
            app.plugins_button.invoke()
            self.assertEqual(app.current_page, 2)
            self.assertEqual(app.settings_panel.category, 'plugins')
            app.plugins_panel.query.set('聊天模型')
            root.update()
            from ui_kit import FlatButton

            [action] = [button for row in app.plugins_panel.area.body.winfo_children()
                        for content in row.winfo_children() for button in content.winfo_children()
                        if isinstance(button, FlatButton)]
            action.invoke()
            root.update()
            self.assertEqual(app.current_page, 1)
            self.assertFalse(app.memory_button.winfo_viewable())
            app.back_to_chat_button.invoke()
            root.update()
            self.assertEqual(self.text(), '已经写下的要求')
            self.assertFalse(app.memory_button.winfo_viewable())
            self.assertFalse(app.details_button.winfo_viewable())
            send.assert_not_called()
        self.assertTrue(app.flush_draft())
        self.assertEqual(app.sessions.draft(None)[0], self.text())

    def test_busy_input_is_editable_and_shortcut_does_not_send_or_stop(self):
        root = self.app.root
        root.deiconify()
        root.update()
        self.app.input.focus_force()
        root.update()
        self.app.input.insert('1.0', '先写下一条')
        self.app.busy = True
        self.app._sync_composer_activity()
        root.update()
        with patch.object(self.app, 'send_chat') as send:
            self.app.input.event_generate('<Return>')
            self.app.input.event_generate('<Control-Return>')
            self.app.input.event_generate('<Shift-Return>')
            ime_event = SimpleNamespace(widget=self.app.input, keycode=229, state=0, keysym='Return')
            self.assertIsNone(self.app.enter_send(ime_event))
            root.update()
            send.assert_not_called()
        self.assertEqual(self.text(), '先写下一条\n')
        self.assertTrue(self.app.hint_label.winfo_viewable())
        self.assertFalse(self.app.generation_cancel.is_set())
        self.app.send_or_stop()
        self.assertTrue(self.app.generation_cancel.is_set())
        self.assertEqual(self.text(), '先写下一条\n')

    def test_placeholder_aligns_with_caret_and_click_transfers_focus(self):
        from tkinter import font as tkfont

        app, root = self.app, self.app.root
        root.geometry('1100x760+0+0')
        root.deiconify()
        root.focus_force()
        root.update()
        for choice, geometry in (('标准', '1100x760'), ('大', '940x740'), ('特大', '1100x820')):
            with self.subTest(size=choice):
                app.input.delete('1.0', 'end')
                app.text_size_choice.set(choice)
                app.change_text_size()
                root.geometry(geometry + '+0+0')
                root.update()
                app.more_button.focus_set()
                root.update()
                self.assertIs(root.focus_get(), app.more_button)
                self.assertTrue(app.placeholder.winfo_viewable())
                x, y, _, height, baseline = app.input.dlineinfo('insert')
                font = tkfont.Font(root=root, font=app.placeholder.cget('font'))
                prompt_baseline = (app.placeholder.winfo_y()
                    + app.placeholder.winfo_pixels(app.placeholder.cget('pady')) + font.metrics('ascent'))
                self.assertAlmostEqual(prompt_baseline, y + baseline, delta=1)
                self.assertGreaterEqual(height, font.metrics('linespace'))
                app.placeholder.event_generate('<Button-1>', x=20, y=8)
                app.placeholder.event_generate('<ButtonRelease-1>', x=20, y=8)
                root.update()
                self.assertIs(root.focus_get(), app.input)
                self.assertFalse(app.placeholder.winfo_viewable(), 'The hint must hide as soon as editing starts')

                # Native Text bindings must retain the insertion point after
                # Chinese text and a newline, without putting the hint in data.
                app.input.insert('insert', '你好 Free AI')
                app.input.event_generate('<Shift-Return>')
                root.update()
                self.assertEqual(app.input.index('insert'), '2.0')
                self.assertEqual(self.text(), '你好 Free AI\n')
                self.assertFalse(app.placeholder.winfo_viewable())
                app.input.insert('insert', '第二行')
                app.input.event_generate('<Left>')
                app.input.insert('insert', '✓')
                root.update()
                self.assertEqual(self.text(), '你好 Free AI\n第二✓行')
                self.assertIsNotNone(app.input.bbox('insert'))
                app.more_button.focus_set()
                root.update()
                self.assertFalse(app.placeholder.winfo_viewable(), 'A nonempty draft must never show the hint')
                app.input.focus_set()
                app.input.delete('1.0', 'end')
                root.update()
                self.assertFalse(app.placeholder.winfo_viewable(), 'Clearing while editing must not cover the caret')
                app.more_button.focus_set()
                root.update()
                self.assertTrue(app.placeholder.winfo_viewable())
                self.assertEqual(self.text(), '')
                self.assertEqual(app.placeholder.winfo_x(), app.input.dlineinfo('1.0')[0])

    def test_ime_hint_stays_hidden_during_transient_native_focus_loss(self):
        app, root = self.app, self.app.root
        root.deiconify()
        app.input.focus_force()
        root.update()
        self.assertEqual(self.text(), '')
        self.assertFalse(app.placeholder.winfo_manager())
        with patch.object(root, 'focus_get', return_value=None):
            app.update_placeholder()
        self.assertFalse(app.placeholder.winfo_manager())
        app.more_button.focus_set()
        root.update()
        self.assertTrue(app.placeholder.winfo_manager())

    @unittest.skipUnless(sys.platform == 'win32', 'Windows IME position')
    def test_ime_anchor_follows_moved_composer_with_same_insert_index(self):
        from ctypes import POINTER, Structure, byref, c_void_p
        from ctypes.wintypes import BOOL, DWORD, POINT, RECT, HWND
        from keyboard_shortcuts import _ime_api

        class CompositionForm(Structure):
            _fields_ = [('style', DWORD), ('point', POINT), ('area', RECT)]

        app, root = self.app, self.app.root
        root.deiconify()
        app.input.focus_force()
        app.input.insert('1.0', '第一行\n第二行')
        root.update()
        original = app.input.index('insert')
        position = int(app.chat_stack.place_info()['y'])
        app.chat_stack.place_configure(y=position - 72)
        root.update()
        self.assertEqual(app.input.index('insert'), original)
        imm = _ime_api()
        get_window = imm.ImmGetCompositionWindow
        get_window.argtypes = (c_void_p, POINTER(CompositionForm))
        get_window.restype = BOOL
        hwnd = HWND(root.winfo_id())
        context = imm.ImmGetContext(hwnd)
        self.assertTrue(context, 'The Windows test needs an input-method context')
        form = CompositionForm()
        try:
            self.assertTrue(get_window(context, byref(form)))
        finally:
            imm.ImmReleaseContext(hwnd, context)
        x, y, *_ = app.input.bbox('insert')
        self.assertAlmostEqual(form.point.x, app.input.winfo_rootx() - root.winfo_rootx() + x, delta=1)
        self.assertAlmostEqual(form.point.y, app.input.winfo_rooty() - root.winfo_rooty() + y, delta=1)

    def test_stream_batches_leave_status_boundaries_and_text_order_intact(self):
        app, root = self.app, self.app.root
        rendered = []

        def output(value):
            rendered.append(value)

        for _ in range(320):
            app.events.put(('stream', output, '甲'))
        app.events.put(('update', output, '|复盘|'))
        for _ in range(200):
            app.events.put(('stream', output, '乙'))
        root.after_cancel(app.poll_id)
        app.poll()
        self.assertFalse(app.events.empty(), 'A burst should yield to other Tk work')
        while not app.events.empty():
            root.after_cancel(app.poll_id)
            app.poll()
        self.assertEqual(''.join(rendered), '甲' * 320 + '|复盘|' + '乙' * 200)
        self.assertLess(len(rendered), 20)

    def test_formatting_new_turn_preserves_existing_marks(self):
        app = self.app
        app.append_heading('Free AI', 'assistant')
        app.finish_answer('第一条 **已排版**\n\n```python\n    旧代码\n```', message_index=0)
        app.format_transcript()
        old_tags = app.transcript.tag_ranges('md_bold')
        self.assertEqual(len(old_tags), 2)
        old_code = app.transcript.tag_ranges('md_code_block')
        self.assertEqual(app.transcript.get(*old_code), '    旧代码\n')
        start = app.transcript.index('end-1c')
        app.append_heading('你', 'user')
        app.write(app.transcript, '第二个问题\n\n', True)
        app.append_heading('Free AI', 'assistant')
        app.start_answer()
        app.finish_answer('第二条 **新排版**\n\n~~~python\n    新代码\n~~~', message_index=2)
        with patch.object(app.transcript, 'get', wraps=app.transcript.get) as get:
            app.format_transcript(start)
        get.assert_called_once_with(start, 'end-1c')
        new_tags = app.transcript.tag_ranges('md_bold')
        self.assertEqual(new_tags[:2], old_tags)
        self.assertEqual(app.transcript.get(*new_tags[2:]), '新排版')
        new_code = app.transcript.tag_ranges('md_code_block')
        self.assertEqual(new_code[:2], old_code)
        self.assertEqual(app.transcript.get(*new_code[2:]), '    新代码\n')

    def test_historical_cards_fit_without_forcing_layout_and_render_each_result_once(self):
        import tkinter as tk

        app, root = self.app, self.app.root
        identity = app.sessions.create()
        app.sessions.set_project_settings(identity, {'enabled': True, 'workspace': str(self.data)})
        for index in range(12):
            app.sessions.append(identity, 'user', f'检查项目 {index}')
            app.sessions.append_project_reply(identity, {
                'status': 'completed', 'answer': f'结果 **{index}**',
                'reasoning': '检查项目中的文件与配置。',
            }, str(self.data), '原记录\n')
        root.geometry('1100x740+9000+9000')
        root.deiconify()
        root.update()
        original = tk.Misc.update_idletasks
        with patch.object(tk.Misc, 'update_idletasks', autospec=True, side_effect=original) as layout:
            self.assertTrue(app.load_conversation(identity, message_index=1))
        self.assertFalse(any(isinstance(call.args[0], tk.Frame) for call in layout.call_args_list))
        root.update()
        first, last = app.project.cards[0], app.project.cards[-1]
        self.assertIn('结果 **0**', app.transcript.get('search-message-start', 'search-message-end'))
        self.assertEqual(len(app.chat_outline.marks), 12)
        for card in (first, last):
            self.assertEqual(int(card.frame.cget('height')), card.inner.winfo_reqheight() + 16)
        app.chat_scroll.scroll('moveto', 0)
        root.update()
        collapsed_height = first.frame.winfo_reqheight()
        first.toggle()
        root.update()
        self.assertGreater(first.frame.winfo_reqheight(), collapsed_height)
        app.project.active = first
        result = {'ok': True, 'returncode': 0, 'stdout': '核对完成', 'files': ['report.txt']}
        with patch.object(first, 'refresh_detail', wraps=first.refresh_detail) as redraw:
            first.event({'type': 'tool_result', 'tool': 'run_command', 'result': result})
        redraw.assert_called_once()
        self.assertTrue(first.activity.endswith('退出码：0\n核对完成\nreport.txt\n'))
        self.assertEqual(app.sessions.project_runs(identity)[0]['activity'], first.activity)
        first.toggle()
        root.update()
        self.assertEqual(first.frame.winfo_reqheight(), first.inner.winfo_reqheight() + 16)
        self.assertFalse(app.chat_scroll.following)


class ClientComposerTests(unittest.TestCase):
    def test_native_composer(self):
        with tempfile.TemporaryDirectory(prefix='client-composer-', dir=ROOT / 'development') as scratch:
            code = ('import sys, unittest; sys.path.insert(0, "development/tests"); '
                    'from test_client_composer import NativeComposerScenario; '
                    'suite=unittest.defaultTestLoader.loadTestsFromTestCase(NativeComposerScenario); '
                    'result=unittest.TextTestRunner(verbosity=2).run(suite); sys.exit(not result.wasSuccessful())')
            bundled = ROOT / 'runtime/python/python.exe'
            executable = str(bundled) if bundled.is_file() else sys.executable
            result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code], cwd=ROOT,
                                    env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                                    text=True, encoding='utf-8', timeout=120,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ClientComposerTests)
