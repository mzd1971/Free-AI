"""Exercise snapshots and explicit checks through the native conversation UI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def exercise(test):
    import tkinter as tk
    from client_app import ClientApp
    from test_project_ui import FixtureModel
    from ui_kit import FlatButton

    scratch = Path(os.environ['AI_TRAINING_DATA'])
    workspace = scratch / 'workspace'
    workspace.mkdir()
    source = workspace / 'value.py'
    source.write_text('value = 0\n', encoding='utf-8')
    (workspace / 'old.txt').write_text('original', encoding='utf-8')
    root = tk.Tk()
    root.withdraw()
    test.addCleanup(root.destroy)
    errors = []
    app = ClientApp(root)
    root.report_callback_exception = lambda cls, error, tb: errors.append(error)
    test.addCleanup(lambda: root.after_cancel(app.poll_id))
    app.backend, app.selected_model = 'local', 'text-default'
    app.open_project_assistant()
    with patch('project_chat.filedialog.askdirectory', return_value=str(workspace)):
        app.project.choose_workspace()
    root.geometry('1100x760+9000+9000')
    root.deiconify()
    root.update()
    if app.project_summary.winfo_viewable():
        app.toggle_project_details()
        root.update()
    with patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000)):
        actions = app.open_quick_actions()
        root.update()
        actions.query.set('概览')
        test.assertEqual(list(actions.rows), ['overview'])
        actions.rows['overview'].invoke()
        root.update()
    test.assertTrue(app.project_summary.winfo_viewable())

    def summary():
        return '\n'.join(detail.cget('text') for section, detail in app._summary_fields if section.winfo_manager())

    def check_row(status):
        row, = app._detail_sections.item_buttons['checks']
        test.assertEqual(row.cget('text'), '手动检查')
        test.assertEqual(row.description, status)
        return row

    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    def inspect_check(status):
        check_row(status).invoke()
        root.update()
        preview = app._sidebar_preview
        test.assertTrue(preview.winfo_viewable())
        text, = (widget for widget in descendants(preview) if isinstance(widget, tk.Text))
        test.assertEqual(text.cget('state'), 'disabled')
        return preview, text.get('1.0', 'end-1c')

    def settle():
        until = time.monotonic() + 15
        while time.monotonic() < until:
            root.update()
            test.assertFalse(errors, errors)
            card = app.project.active
            if card and card.request:
                card.decide(True)
            if not app.busy:
                return
            time.sleep(.01)
        test.fail('conversation worker did not finish')

    def draft(text):
        app.input.delete('1.0', 'end')
        app.input.insert('1.0', text)

    def export_delivery(filename=None):
        root.update()
        button = app._summary_export_button
        test.assertTrue(button.winfo_viewable())
        test.assertEqual(button.cget('text'), '导出交付记录')
        entered = app.input.get('1.0', 'end-1c')
        history = list(app.history)
        saved_history = app.sessions.messages(identity)
        transcript = app.transcript.get('1.0', 'end-1c')
        existing = set(scratch.glob('*.md'))
        output = scratch / filename if filename else None
        with patch('client_app.filedialog.asksaveasfilename', return_value=str(output) if output else '') as dialog:
            button.invoke()
        root.update()
        dialog.assert_called_once()
        test.assertEqual(dialog.call_args.kwargs['title'], '导出交付记录')
        test.assertEqual(app.input.get('1.0', 'end-1c'), entered)
        test.assertEqual(app.history, history)
        test.assertEqual(app.sessions.messages(identity), saved_history)
        test.assertEqual(app.transcript.get('1.0', 'end-1c'), transcript)
        test.assertFalse(app.busy)
        if output is None:
            test.assertEqual(set(scratch.glob('*.md')), existing)
            return ''
        report = output.read_text(encoding='utf-8-sig')
        if entered:
            test.assertNotIn(entered, report)
        test.assertNotIn(str(workspace), report)
        test.assertNotIn(workspace.as_posix(), report)
        return report

    command = [sys.executable, '-B', '-c', 'from value import value; assert value == 2; print("ACCEPTED")']
    edit = [sys.executable, '-B', '-c',
            'from pathlib import Path; Path("value.py").write_text("value = 1\\n"); '
            'Path("new.txt").write_text("created"); Path("old.txt").unlink(); '
            'Path("z-note.txt").write_text("notes")']
    with patch.object(app.manager, 'ready', return_value=True), patch('local_project_model.LocalProjectModel') as model:
        model.return_value = FixtureModel([('run_command', {'argv': edit})], final='已执行修改。✅\U0001f680')
        draft('通过命令修改项目')
        app.send_chat()
        settle()
        first = app.project.cards[-1]
        identity = app.session_id
        test.assertEqual(first.result['snapshot']['count'], 4, first.result)
        counts = dict(zip(first.result['snapshot']['files'], first.result['snapshot']['line_counts']))
        test.assertEqual(counts, {'new.txt': [1, 0], 'old.txt': [0, 1], 'value.py': [1, 1], 'z-note.txt': [1, 0]})
        test.assertFalse(first.expanded)
        receipt = first.change_receipt
        test.assertIn(first.result['answer'], app.transcript.get(first.answer_mark, str(first.change_area)))
        test.assertEqual(receipt._title.cget('text'), '改动 4 个文件')
        test.assertEqual(receipt._added_total.cget('text'), '+3')
        test.assertEqual(receipt._removed_total.cget('text'), '-2')
        test.assertNotIn('z-note.txt', receipt.file_buttons)
        test.assertEqual(receipt.list_button.cget('text'), '再显示 1 个文件')
        receipt.list_button.invoke()
        test.assertIn('z-note.txt', receipt._list.get(0))
        receipt._list.selection_set(0)
        receipt._open_selection(None)
        test.assertIn('z-note.txt', first.review_text.get('1.0', 'end-1c'))
        test.assertFalse(first.expanded)
        first.close_review()
        receipt.list_button.invoke()
        sections = app._detail_sections
        change_buttons = sections.item_buttons['changes']
        test.assertEqual([button.cget('text') for button in change_buttons], ['new.txt', 'old.txt', 'value.py'])
        sections.more_buttons['changes'].invoke()
        test.assertEqual([button.cget('text') for button in change_buttons],
                         ['new.txt', 'old.txt', 'value.py', 'z-note.txt'])
        sections.collapse_buttons['changes'].invoke()
        children = tuple(app.summary_content.winfo_children())
        with patch.object(app, 'layout_chat') as layout:
            app.refresh_project_summary()
            layout.assert_not_called()
        test.assertEqual(tuple(app.summary_content.winfo_children()), children)
        with patch.object(app.chat_scroll, 'scroll', wraps=app.chat_scroll.scroll) as jump:
            app._summary_jump_button.invoke()
            jump.assert_called_once_with(str(first.frame))
        app.select_page(2)
        root.update()
        first.status.set('测试期间的隐藏任务状态')
        app.refresh_project_summary()
        test.assertNotIn('测试期间的隐藏任务状态', summary())
        app.return_to_chat()
        root.update()
        test.assertIn('测试期间的隐藏任务状态', summary())
        first.change_receipt.file_buttons['value.py'].invoke()
        file_diff = first.review_text.get('1.0', 'end-1c')
        test.assertIn('-value = 0\n+value = 1\n', file_diff)
        test.assertNotIn('old.txt', file_diff)
        test.assertNotIn('new.txt', file_diff)
        test.assertEqual(source.read_text(), 'value = 1\n')
        first.close_review()
        first.change_receipt.review_button.invoke()
        diff = first.review_text.get('1.0', 'end-1c')
        test.assertIn('old.txt', diff)
        test.assertIn('new.txt', diff)
        test.assertIn('value = 1', diff)
        test.assertIn('z-note.txt', diff)
        first.check_command.set('freeai-missing-test-program-72345')
        app.project.verify(first)
        settle()
        test.assertEqual(first.result['acceptance']['status'], 'error')
        test.assertEqual(first.result['status'], 'unfinished')
        test.assertTrue(first.can_resume())
        first.toggle_check()
        first.check_command.set(json.dumps(command))
        first.run_check_button.invoke()
        settle()
        test.assertEqual(first.result['acceptance']['status'], 'failed', first.result)
        test.assertEqual(first.result['status'], 'unfinished')
        test.assertTrue(first.can_resume())
        test.assertIn('AssertionError', first.activity)
        test.assertIn('AssertionError', app.history[-1]['content'])
        from client_app import MESSAGE_BODY_TAG

        answer_span = app.transcript.tag_ranges(MESSAGE_BODY_TAG + str(first.assistant_index))
        test.assertEqual(app.transcript.get(*answer_span), app.history[-1]['content'].strip('\r\n'))
        test.assertIn('回答\n' + app.history[-1]['content'], app.transcript.get('1.0', 'end'))
        test.assertIn('AssertionError', app.sessions.messages(identity)[-1]['content'])
        draft('预览期间保留这条草稿。')
        history = list(app.history)
        export_delivery()
        failed = export_delivery('failed-delivery.md')
        for filename in counts:
            test.assertIn(filename, failed)
        test.assertIn('未通过', failed)
        test.assertRegex(failed, r'退出码[^\d\r\n]*1\b')
        test.assertNotIn('Traceback', failed)
        test.assertNotIn('AssertionError', failed)
        preview, record = inspect_check('未通过')
        test.assertIn('退出码', record)
        test.assertIn('标准错误', record)
        test.assertIn('AssertionError', record)
        copy, = (widget for widget in descendants(preview)
                 if isinstance(widget, FlatButton) and widget.cget('text') == '复制记录')
        with patch.object(preview, 'clipboard_clear'), patch.object(preview, 'clipboard_append') as copied:
            copy.invoke()
        copied.assert_called_once_with(record)
        test.assertEqual(app.input.get('1.0', 'end-1c'), '预览期间保留这条草稿。')
        test.assertEqual(app.history, history)
        test.assertFalse(app.busy)

        def adopt_repair():
            action, = (widget for widget in descendants(preview)
                       if isinstance(widget, FlatButton) and widget.cget('text') == '带入修复草稿')
            action.invoke()
            root.update()
            test.assertIsNone(preview.active)
            test.assertFalse(app.busy)
            test.assertEqual(app.history, history)

        adopt_repair()
        follow_up = app.input.get('1.0', 'end-1c')
        test.assertTrue(follow_up.startswith('预览期间保留这条草稿。\n\n'))
        test.assertIn('AssertionError', follow_up)
        test.assertIn('退出码：1', follow_up)
        test.assertEqual(app.sessions.draft(identity)[0], follow_up)
        inspect_check('未通过')
        adopt_repair()
        test.assertEqual(app.input.get('1.0', 'end-1c'), follow_up)

        model.return_value = FixtureModel([
            ('read_file', {'path': 'value.py'}),
            ('replace_text', {'path': 'value.py', 'old': 'value = 1', 'new': 'value = 2'}),
            ('run_command', {'argv': command, 'purpose': 'check'}),
        ])
        root.update()
        test.assertTrue(app.draft_action_button.winfo_manager())
        test.assertEqual(app.draft_action_button.cget('text'), '带上补充继续')
        app.draft_action_button.invoke()
        test.assertTrue(app.busy)
        test.assertFalse(app._summary_export_button.winfo_manager())
        test.assertEqual(app.input.get('1.0', 'end-1c'), '')
        next_draft = '通过验收后再解释这次修改。'
        draft(next_draft)
        app._sync_send_button()
        test.assertEqual(app.draft_action_button.cget('text'), '排队发送')
        app.draft_action_button.invoke()
        settle()
        second = app.project.cards[-1]
        test.assertIn('AssertionError', json.dumps(model.return_value.requests))
        user_task = next(message['content'] for message in reversed(model.return_value.requests[0])
                         if message['role'] == 'user')
        test.assertEqual(user_task.count('AssertionError'), 1, user_task)
        test.assertIn(follow_up, user_task)
        test.assertEqual(app.sessions.messages(identity)[-2]['content'], follow_up)
        test.assertEqual(source.read_text(), 'value = 2\n')
        test.assertEqual(second.result['status'], 'review')
        test.assertIsNone(app._armed_followups)
        test.assertEqual(app.input.get('1.0', 'end-1c'), '')
        test.assertEqual([text for _, text in app.sessions.followups(identity)], [next_draft])
        test.assertTrue(second.result['acceptance']['stale'])
        second.check_command.set(json.dumps(command))
        app.project.verify(second)
        settle()
        test.assertEqual(second.result['acceptance']['status'], 'passed', second.result['acceptance'])
        test.assertIn('ACCEPTED', second.activity)
        test.assertIn('这条检查已通过', second.progress.cget('text'))
        passed = export_delivery('passed-delivery.md')
        test.assertIn('value.py', passed)
        test.assertNotIn('old.txt', passed)
        test.assertIn('已通过', passed)
        test.assertRegex(passed, r'退出码[^\d\r\n]*0\b')
        test.assertNotRegex(passed, r'(?m)^[ \t>]*ACCEPTED[ \t]*$')
        preview, record = inspect_check('已通过')
        test.assertIn('标准输出', record)
        test.assertIn('ACCEPTED', record.split('标准输出', 1)[1])
        test.assertFalse(any(isinstance(widget, FlatButton) and widget.cget('text') == '带入修复草稿'
                             for widget in descendants(preview)))

        # A crash after the archives were saved but before the final card update.
        interrupted = {**second.result, 'status': 'running'}
        interrupted.pop('snapshot')
        app.sessions.update_project_reply(identity, second.assistant_index, interrupted, str(workspace), second.activity)

        app.new_conversation()
        test.assertIsNone(preview.active)
        app.load_conversation(identity)
        first, second = app.project.cards
        root.update()
        test.assertTrue(Path(second.result['snapshot_dir']).is_dir())
        test.assertEqual(second.result['acceptance']['status'], 'passed')
        test.assertTrue(second.result['acceptance']['stale'])
        preview, record = inspect_check('需重新运行')
        test.assertIn('重新检查', record)
        preview.back_button.invoke()
        stale = export_delivery('reopened-delivery.md')
        test.assertIn('需重新运行', stale)
        test.assertIn('当时已通过', stale)
        test.assertEqual(second.result['snapshot']['count'], 1)
        test.assertEqual(dict(zip(first.result['snapshot']['files'], first.result['snapshot']['line_counts'])), counts)
        test.assertTrue(first.change_receipt.winfo_manager())
        # The card's snapshot controls are shared by the optional Harness engine.
        second.result['engine'] = 'harness'
        second.finish(second.result)
        second.change_receipt.file_buttons['value.py'].invoke()
        test.assertIn('-value = 1\n+value = 2\n', second.review_text.get('1.0', 'end-1c'))
        test.assertEqual(second.undo_button.cget('state'), 'normal')
        test.assertTrue(app.transcript.compare(second.answer_mark, '<', str(second.change_area)))
        second.change_receipt.undo_button.invoke()
        test.assertTrue(second.undo_box.winfo_manager())
        test.assertFalse(second.review_box.winfo_manager())
        test.assertFalse(second.expanded)
        app.project.undo(second)
        test.assertEqual(source.read_text(), 'value = 2\n')
        second.undo_select_all.invoke()
        app.project.undo(second)
        test.assertEqual(source.read_text(), 'value = 1\n')
        test.assertEqual(second.change_receipt.undo_button.cget('state'), 'disabled')
        test.assertEqual(second.change_receipt.undo_button.cget('text'), '已执行撤回')
        test.assertFalse(second.can_resume())
        test.assertNotIn('这条检查已通过', second.status.get())
        (workspace / 'new.txt').write_text('user changed it', encoding='utf-8')
        app.project.undo(first)
        test.assertEqual(source.read_text(), 'value = 0\n')
        test.assertEqual((workspace / 'old.txt').read_text(), 'original')
        test.assertEqual((workspace / 'new.txt').read_text(), 'user changed it')
        test.assertIn('new.txt', first.activity)
        test.assertIn('回答\n' + app.history[first.assistant_index]['content'], app.transcript.get('1.0', 'end'))

        app.project.set_permission_mode('readonly')
        with patch('project_verification.run_verification') as blocked:
            app.project.verify(first)
            blocked.assert_not_called()


class ProjectWorkflowTests(unittest.TestCase):
    def test_real_files_command_fail_repair_check_reopen_and_restore(self):
        with tempfile.TemporaryDirectory(prefix='workflow-', dir=ROOT / 'development') as scratch:
            command = ('import sys, unittest; sys.path.insert(0, "development/tests"); '
                       'from test_project_workflow import exercise; '
                       'case = unittest.FunctionTestCase(lambda: exercise(case)); '
                       'sys.exit(not unittest.TextTestRunner().run(case).wasSuccessful())')
            result = subprocess.run([sys.executable, '-E', '-s', '-B', '-X', 'utf8', '-c', command],
                env=dict(os.environ, AI_TRAINING_DATA=scratch), cwd=ROOT, capture_output=True,
                encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
