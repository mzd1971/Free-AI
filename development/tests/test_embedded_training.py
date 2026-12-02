"""Exercise the embedded trainer with native Tk and isolated app data."""

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]


class NativeEmbeddedTrainingScenario(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from client_app import ClientApp
        from paths import ARTIFACTS

        self.assertEqual(ARTIFACTS, Path(os.environ['AI_TRAINING_DATA']))
        self.root = root = tk.Tk()
        self.destroyed = False
        root.withdraw()
        root.bind('<Destroy>', self._track_destroy, add='+')
        self.addCleanup(self._destroy_if_open)

        for target in (
            'subprocess.Popen',
            'urllib.request.urlopen',
            'capability_manager.PackageManager.install',
            'training_extension.install_training',
            'training_desktop.train_process',
        ):
            self.enterContext(patch(target, side_effect=AssertionError(f'Unexpected call to {target}')))

        self.app = ClientApp(root)
        # Each scenario seeds its own draft; the database intentionally persists
        # across native roots and may restore the preceding scenario's text.
        self.app.input.delete('1.0', 'end')
        for target in ('tkinter.Tk.__init__', 'tkinter.Toplevel.__init__'):
            self.enterContext(patch(target, side_effect=AssertionError(f'Unexpected call to {target}')))
        self.callback_errors = []
        root.report_callback_exception = self.record_callback_error
        root.geometry('1200x760+9000+9000')
        root.deiconify()
        root.update()

    def _track_destroy(self, event):
        if event.widget is self.root:
            self.destroyed = True

    def _destroy_if_open(self):
        if not self.destroyed:
            for identity in self.root.tk.splitlist(self.root.tk.call('after', 'info')):
                self.root.after_cancel(identity)
            self.root.destroy()

    def record_callback_error(self, kind, error, traceback):
        self.callback_errors.append(error)

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            self.root.update()
            self.assertFalse(self.callback_errors, self.callback_errors)
            time.sleep(.01)
        self.assertTrue(condition(), 'Timed out waiting for the Tk task to settle')

    @contextmanager
    def blocked_job(self, submit, **options):
        started, release = threading.Event(), threading.Event()
        results = []

        def work():
            started.set()
            if not release.wait(10):
                raise TimeoutError('The test did not release the background job')
            return 'fixture complete'

        submit('测试后台任务', work, results.append, **options)
        try:
            self.assertTrue(started.wait(2), 'The background thread did not start')
            yield results
        finally:
            release.set()

    def test_navigation_shares_root_and_preserves_both_pages(self):
        from paths import RUNS_ROOT
        from trainer_studio import PAGE_TITLES
        from ui_kit import COLORS

        root, app = self.root, self.app
        self.assertEqual(len(app.pages), 4)
        self.assertIsNone(app.trainer)
        app.sessions.set('trainer_theme', 'dark')
        conversation = app.sessions.create()
        app.load_conversation(conversation)
        app.input.insert('1.0', '还没发送的对话草稿')
        draft = app.input.get('1.0', 'end-1c')
        transcript = app.transcript.get('1.0', 'end-1c')
        episode = app.knowledge.record('用于检查共享经验库的记录', '从客户端写入')
        interrupted_run = RUNS_ROOT / 'qwen-lora-embedded-fixture'
        interrupted_run.mkdir(parents=True)
        root.update()
        title, geometry, minsize = root.title(), root.geometry(), root.minsize()
        protocol = root.protocol('WM_DELETE_WINDOW')
        callback = root.report_callback_exception
        palette = dict(COLORS)

        self.assertTrue(app.plugins_button.winfo_viewable())
        app.plugins_button.invoke()
        self.assertEqual(app.current_page, 2)
        self.assertEqual(app.settings_panel.category, 'plugins')
        app.open_plugin_action('training')
        root.update()
        self.assertEqual(app.current_page, 3)
        trainer = app.trainer
        self.assertIs(trainer.root, root)
        self.assertIs(trainer.train_scroll.winfo_toplevel(), root)
        ancestor = trainer.train_scroll
        while ancestor is not root and ancestor is not app.pages[3]:
            ancestor = ancestor.master
        self.assertIs(ancestor, app.pages[3])
        self.assertEqual(len(trainer.pages), 3)
        self.assertEqual(tuple(button.cget('text') for button in trainer.nav), PAGE_TITLES)
        self.assertTrue(trainer.train_scroll.winfo_viewable())
        self.assertEqual(dict(COLORS), palette)
        self.assertEqual(root.title(), title)
        self.assertEqual(root.geometry(), geometry)
        self.assertEqual(root.minsize(), minsize)
        self.assertEqual(root.protocol('WM_DELETE_WINDOW'), protocol)
        self.assertIs(root.report_callback_exception, callback)

        dataset = str(interrupted_run / '练习数据')
        trainer.dataset.set(dataset)
        trainer.epochs.set('7')
        trainer.learning_rate.set('0.0003')
        trainer.toggle_parameters()
        trainer.agent_target.set(True)
        for page, category in ((0, None), (1, None), (2, 'general'), (2, 'plugins'), (0, None)):
            app.select_page(page)
            if category:
                app.settings_panel.select_category(category)
            root.update()
            self.assertEqual(app.current_page, page)
            self.assertTrue(app.pages[page].winfo_viewable())
            if category:
                self.assertEqual(app.settings_panel.category, category)
            self.assertFalse(trainer.train_scroll.winfo_viewable())
            app.open_training()
            root.update()
            self.assertEqual(app.current_page, 3)
            self.assertIs(app.trainer, trainer)
            self.assertTrue(trainer.train_scroll.winfo_viewable())
            self.assertTrue(trainer.parameters.winfo_viewable())
        self.assertEqual(trainer.dataset.get(), dataset)
        self.assertEqual(trainer.epochs.get(), '7')
        self.assertEqual(trainer.learning_rate.get(), '0.0003')
        self.assertTrue(trainer.agent_target.get())

        trainer.nav[1].invoke()
        root.update()
        self.assertTrue(trainer.run_tree.winfo_viewable())
        self.assertEqual([row['path'] for row in trainer.run_rows.values()], [interrupted_run])
        trainer.nav[2].invoke()
        self.wait_for(lambda: episode in trainer.knowledge_panel.episodes and not trainer.busy)
        self.assertTrue(trainer.knowledge_panel.episode_tree.winfo_viewable())
        self.assertIn(episode, trainer.knowledge_panel.episode_tree.get_children())
        trainer.select_page(0)
        root.update()
        self.assertTrue(trainer.train_scroll.winfo_viewable())
        app.back_to_chat_button.invoke()
        root.update()
        self.assertEqual(app.current_page, 0)
        self.assertEqual(app.session_id, conversation)
        self.assertEqual(app.input.get('1.0', 'end-1c'), draft)
        self.assertEqual(app.transcript.get('1.0', 'end-1c'), transcript)
        self.assertFalse(self.callback_errors, self.callback_errors)

    def test_local_dataset_preview_pages_searches_and_discards_a_previous_folder(self):
        import json

        from training_desktop import FILES

        app = self.app
        folder = Path(os.environ['AI_TRAINING_DATA']) / 'preview-fixture'
        folder.mkdir()
        rows = [{'id': f'练习-{index:02}', 'prompt': f'问题 {index}',
                 'response': '独有的回答词' if index == 12 else f'参考回答 {index}'} for index in range(13)]
        validation = {'id': '检查-01', 'prompt': '验证这个案例', 'response': '核对验证结果'}
        for split, samples in ((FILES[0], rows), (FILES[1], [validation])):
            (folder / split).write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in samples),
                                        encoding='utf-8')
        before = {path.name: path.read_bytes() for path in folder.iterdir()}

        app.open_training()
        trainer = app.trainer
        trainer.dataset.set(str(folder))
        trainer.select_training_data_source('local', animate=False)
        preview = trainer.local_dataset_preview
        preview.toggle_button.invoke()
        self.wait_for(lambda: not trainer.busy and preview.notice.get() == '第 1 页 · 12 条')
        self.assertEqual(len(preview.tree.get_children()), 12)
        self.assertIn('练习-00', preview.detail.get('1.0', 'end-1c'))
        preview.more.invoke()
        self.wait_for(lambda: not trainer.busy and preview.notice.get() == '第 2 页 · 1 条')
        self.assertIn('练习-12', preview.detail.get('1.0', 'end-1c'))
        preview.previous.invoke()
        self.wait_for(lambda: not trainer.busy and preview.notice.get() == '第 1 页 · 12 条')
        preview.query.set('独有的回答词')
        preview.search_button.invoke()
        self.wait_for(lambda: not trainer.busy and preview.notice.get() == '第 1 页 · 1 条')
        self.assertIn('练习-12', preview.detail.get('1.0', 'end-1c'))

        preview.query.set('')
        preview.split.current(1)
        preview.split.event_generate('<<ComboboxSelected>>')
        self.wait_for(lambda: not trainer.busy and '检查-01' in preview.detail.get('1.0', 'end-1c'))
        preview.split.current(3)
        preview.split.event_generate('<<ComboboxSelected>>')
        self.wait_for(lambda: not trainer.busy and '缺少' in preview.notice.get())
        self.assertFalse(preview.tree.get_children())

        second_folder = folder.parent / 'preview-next-fixture'
        second_folder.mkdir()
        started, release = threading.Event(), threading.Event()

        def delayed_preview(*_args, **_kwargs):
            started.set()
            if not release.wait(5):
                raise TimeoutError('preview fixture was not released')
            return [rows[0]], False

        with patch('local_dataset_panel.read_local_preview', side_effect=delayed_preview):
            preview.search_button.invoke()
            try:
                self.assertTrue(started.wait(2))
                trainer.dataset.set(str(second_folder))
            finally:
                release.set()
            self.wait_for(lambda: not trainer.busy)
        self.assertIn('数据文件夹已变更', preview.notice.get())
        self.assertFalse(preview.tree.get_children())

        started.clear()
        release.clear()
        with patch('local_dataset_panel.read_local_preview', side_effect=delayed_preview):
            preview.search_button.invoke()
            try:
                self.assertTrue(started.wait(2))
                trainer.stop_training()
                self.assertTrue(trainer.cancel_event.is_set())
            finally:
                release.set()
            self.wait_for(lambda: not trainer.busy and '已停止' in preview.notice.get())
        self.assertFalse(preview.tree.get_children())
        self.assertEqual({path.name: path.read_bytes() for path in folder.iterdir()}, before)

    def test_edit_saved_training_sample_keeps_original_target_and_rejects_conflicts(self):
        import json

        from training_desktop import FILES

        app = self.app
        root = Path(os.environ['AI_TRAINING_DATA'])
        original, other = root / 'editable-fixture', root / 'edit-other-fixture'
        original.mkdir()
        other.mkdir()
        first = {'id': '训练-01', 'prompt': '  长问题' + '甲' * 1250 + '  ',
                 'response': '原回答', 'source': '手工样本'}
        second = {'id': '训练-02', 'prompt': '同组另一题', 'response': '另一题的回答'}
        holdout = {'id': '验证-01', 'prompt': '检查集中的问题', 'response': '检查用回答'}
        train = original / FILES[0]

        def write_rows(path, *rows):
            path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')

        def read_train():
            return [json.loads(line) for line in train.read_text(encoding='utf-8').splitlines()]

        write_rows(train, first, second)
        write_rows(original / FILES[1], holdout)
        for index, filename in enumerate(FILES[2:], 2):
            write_rows(original / filename, {'id': f'检查-{index}', 'prompt': f'其他检查问题 {index}', 'response': '检查回答'})
        write_rows(other / FILES[0], first)
        before_other = (other / FILES[0]).read_bytes()
        before_holdout = (original / FILES[1]).read_bytes()

        app.open_training()
        trainer = app.trainer
        trainer.dataset.set(str(original))
        trainer.select_training_data_source('local', animate=False)
        preview = trainer.local_dataset_preview
        preview.toggle_button.invoke()
        self.wait_for(lambda: not trainer.busy and preview.notice.get() == '第 1 页 · 2 条')
        preview.split.current(1)
        preview.split.event_generate('<<ComboboxSelected>>')
        self.wait_for(lambda: not trainer.busy and '验证-01' in preview.detail.get('1.0', 'end-1c'))
        self.assertFalse(preview.row_actions.winfo_manager())
        preview.split.current(0)
        preview.split.event_generate('<<ComboboxSelected>>')

        def open_editor():
            self.wait_for(lambda: not trainer.busy and preview.edit_button.cget('state') == 'normal')
            preview.edit_button.invoke()
            self.wait_for(lambda: not trainer.busy and bool(preview.editor.winfo_manager()))

        open_editor()
        self.assertEqual(preview.edit_prompt.get('1.0', 'end-1c'), first['prompt'])
        preview.edit_prompt.replace('1.0', 'end-1c', holdout['prompt'])
        preview.save_button.invoke()
        self.wait_for(lambda: not trainer.busy and '检查' in preview.edit_notice.get())
        self.assertEqual(read_train(), [first, second])

        preview.edit_prompt.replace('1.0', 'end-1c', first['prompt'])
        preview.edit_response.replace('1.0', 'end-1c', '人工修正后的回答')
        trainer.dataset.set(str(other))
        self.assertIn(str(original), preview.edit_source.get())
        preview.save_button.invoke()
        self.wait_for(lambda: not trainer.busy and not preview.editor.winfo_manager())
        updated = {**first, 'response': '人工修正后的回答'}
        self.assertEqual(read_train(), [updated, second])
        self.assertEqual((other / FILES[0]).read_bytes(), before_other)

        trainer.dataset.set(str(original))
        preview.search_button.invoke()
        open_editor()
        preview.edit_response.replace('1.0', 'end-1c', '尚未保存的修改')
        outside = {**updated, 'response': '另一个窗口的版本'}
        write_rows(train, outside, second)
        preview.save_button.invoke()
        self.wait_for(lambda: not trainer.busy and '已变化' in preview.edit_notice.get())
        self.assertEqual(read_train(), [outside, second])
        self.assertEqual(preview.edit_response.get('1.0', 'end-1c'), '尚未保存的修改')
        preview.cancel_button.invoke()
        self.assertFalse(preview.editor.winfo_manager())

        trainer.check_data()
        self.wait_for(lambda: not trainer.busy and trainer.checked_dataset == str(original))
        self.assertTrue(trainer.data_check_panel.winfo_viewable())
        preview.search_button.invoke()
        open_editor()
        preview.edit_response.replace('1.0', 'end-1c', '本轮最终版本')
        preview.save_button.invoke()
        self.wait_for(lambda: not trainer.busy and '本轮最终版本' in preview.detail.get('1.0', 'end-1c'))
        self.assertIsNone(trainer.checked_dataset)
        self.assertFalse(trainer.data_check_panel.winfo_manager())
        self.assertEqual(read_train(), [{**outside, 'response': '本轮最终版本'}, second])
        self.assertEqual((original / FILES[1]).read_bytes(), before_holdout)

    def test_data_check_reports_all_splits_and_duplicate_locations_before_approval(self):
        import json

        from training_desktop import FILES

        app = self.app
        folder = Path(os.environ['AI_TRAINING_DATA']) / 'audit-fixture'
        folder.mkdir()

        def record(key, question):
            return json.dumps({'id': key, 'prompt': question, 'response': '已核对的参考回答'}, ensure_ascii=False) + '\n'

        (folder / FILES[0]).write_text(record('same', '重复的题') + '{bad\n', encoding='utf-8')
        (folder / FILES[1]).write_text(record('same', '重复的题'), encoding='utf-8')
        (folder / FILES[2]).write_text('\n', encoding='utf-8')
        before = {path.name: path.read_bytes() for path in folder.iterdir()}

        app.open_training()
        trainer = app.trainer
        trainer.dataset.set(str(folder))
        trainer.select_training_data_source('local', animate=False)
        panel = trainer.data_check_panel
        trainer.check_data_button.invoke()
        self.wait_for(lambda: not trainer.busy and panel.summary.cget('text') == '发现 5 项问题')
        self.assertTrue(panel.winfo_viewable())
        self.assertIsNone(trainer.checked_dataset)
        self.assertEqual(panel.split_counts[FILES[0]].cget('text'), '1 道 · 1 项问题')
        self.assertEqual(panel.split_counts[FILES[1]].cget('text'), '1 道 · 2 项问题')
        self.assertEqual(len(panel.tree.get_children()), 5)

        def select_problem(text):
            item = next(row for row in panel.tree.get_children() if text in panel.tree.item(row, 'values')[1])
            panel.tree.selection_set(item)
            self.root.update()

        select_problem('JSON')
        panel.view_line_button.invoke()
        self.wait_for(lambda: not trainer.busy and panel.raw_text.get('1.0', 'end-1c') == '{bad')
        self.assertFalse(panel.edit_actions.winfo_manager())

        select_problem('问题重复')
        details = panel.detail.get('1.0', 'end-1c')
        self.assertIn(f'{FILES[1]} · 第 1 行', details)
        self.assertIn(f'首次出现于 {FILES[0]} · 第 1 行', details)
        panel.view_line_button.invoke()
        self.wait_for(lambda: not trainer.busy and FILES[1] in panel.line_title.cget('text'))
        self.assertIn('重复的题', panel.raw_text.get('1.0', 'end-1c'))
        self.assertFalse(panel.edit_actions.winfo_manager())
        self.assertEqual({path.name: path.read_bytes() for path in folder.iterdir()}, before)

        (folder / FILES[0]).write_text(record('same', '重复的题'), encoding='utf-8')
        panel.view_first_button.invoke()
        self.wait_for(lambda: not trainer.busy and '重新检查' in panel.line_notice.get())
        self.assertFalse(panel.line_panel.winfo_manager())
        trainer.check_data_button.invoke()
        self.wait_for(lambda: not trainer.busy and panel.summary.cget('text') == '发现 4 项问题')
        select_problem('问题重复')
        panel.view_first_button.invoke()
        self.wait_for(lambda: not trainer.busy and bool(panel.edit_actions.winfo_manager()))
        self.assertIn(f'{FILES[0]} · 第 1 行', panel.line_title.cget('text'))

        panel.edit_button.invoke()
        preview = trainer.local_dataset_preview
        self.wait_for(lambda: not trainer.busy and bool(preview.editor.winfo_manager()))
        self.assertEqual(preview.edit_prompt.get('1.0', 'end-1c'), '重复的题')
        preview.edit_prompt.replace('1.0', 'end-1c', '修正练习题中的重复提问')
        panel.edit_button.invoke()
        self.root.update()
        self.assertEqual(preview.edit_prompt.get('1.0', 'end-1c'), '修正练习题中的重复提问')
        preview.save_button.invoke()
        self.wait_for(lambda: not trainer.busy and not panel.winfo_manager() and not preview.editor.winfo_manager())
        self.assertEqual((folder / FILES[1]).read_bytes(), before[FILES[1]])
        self.assertEqual(json.loads((folder / FILES[0]).read_text(encoding='utf-8'))['prompt'], '修正练习题中的重复提问')
        trainer.check_data_button.invoke()
        self.wait_for(lambda: not trainer.busy and panel.summary.cget('text') == '发现 3 项问题')

        for index, filename in enumerate(FILES):
            (folder / filename).write_text(record(str(index), f'修正后的问题 {index}'), encoding='utf-8')
        trainer.check_data_button.invoke()
        self.wait_for(lambda: not trainer.busy and trainer.checked_dataset == str(folder))
        self.assertEqual(panel.summary.cget('text'), '数据检查通过')
        self.assertFalse(panel.problems.winfo_manager())
        self.assertTrue(all(count.cget('text') == '1 道' for count in panel.split_counts.values()))
        trainer.dataset.set(str(folder.parent / 'different-dataset'))
        self.assertFalse(panel.winfo_manager())
        self.assertIsNone(trainer.checked_dataset)

    def test_copy_dataset_saves_an_independent_folder_and_switches_only_on_request(self):
        from training_desktop import FILES

        app = self.app
        root = Path(os.environ['AI_TRAINING_DATA'])
        source, destination = root / '第一轮数据', root / '实验副本'
        source.mkdir()
        destination.mkdir()
        training_bytes = b'\xef\xbb\xbf{"id":"train-1","prompt":"A","response":"B"}\r\n'
        validation_bytes = b'{unfinished\n'
        (source / FILES[0]).write_bytes(training_bytes)
        (source / FILES[1]).write_bytes(validation_bytes)
        (source / 'notes.txt').write_text('个人备注', encoding='utf-8')
        original = {path.name: path.read_bytes() for path in source.iterdir()}

        app.open_training()
        trainer = app.trainer
        trainer.dataset.set(str(source))
        trainer.select_training_data_source('local', animate=False)
        with patch('trainer_app.filedialog.askdirectory', side_effect=['', str(destination)]) as choose:
            trainer.copy_dataset_button.invoke()
            self.root.update()
            self.assertFalse(trainer.busy)
            self.assertFalse(list(destination.iterdir()))
            trainer.copy_dataset_button.invoke()
            self.wait_for(lambda: not trainer.busy and trainer.dataset_copy_panel.winfo_viewable())
            self.assertTrue(choose.call_args.kwargs['mustexist'])

        copy, = destination.iterdir()
        self.assertTrue(copy.is_dir())
        self.assertEqual({path.name: path.read_bytes() for path in copy.iterdir()},
                         {FILES[0]: training_bytes, FILES[1]: validation_bytes})
        self.assertEqual(trainer.dataset.get(), str(source))
        self.assertIn(str(copy), trainer.dataset_copy_label.cget('text'))
        self.assertEqual({path.name: path.read_bytes() for path in source.iterdir()}, original)

        trainer.use_dataset_copy_button.invoke()
        self.root.update()
        self.assertEqual(trainer.dataset.get(), str(copy))
        self.assertFalse(trainer.dataset_copy_panel.winfo_manager())
        self.assertIsNone(trainer.checked_dataset)
        (copy / FILES[0]).write_bytes(b'{"id":"changed","prompt":"C","response":"D"}\n')
        self.assertEqual((source / FILES[0]).read_bytes(), training_bytes)

    def test_qlora_plugin_opens_training_without_installing(self):
        import training_extension as extension
        from ui_kit import FlatButton

        app = self.app
        app.show_plugins('discover')
        center = app.plugins_panel
        center.query.set('QLoRA')
        pending = list(center.area.body.winfo_children())
        actions = []
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            if isinstance(widget, FlatButton):
                actions.append(widget)
        self.assertEqual([button.cget('text') for button in actions], ['打开训练工作台'])
        with patch.object(extension, 'install_qlora') as install:
            actions[0].invoke()
            self.root.update()
            install.assert_not_called()
        trainer = app.trainer
        self.assertEqual(trainer.training_method.get(), 'qlora')
        self.assertEqual(app.sessions.get('trainer_method'), 'qlora')
        self.assertEqual(trainer.tools_button.cget('text'), '安装 QLoRA 组件')
        self.assertFalse(trainer.start_button.winfo_manager())
        trainer.training_method_buttons['lora'].invoke()
        self.assertEqual(trainer.training_method.get(), 'lora')
        self.assertEqual(trainer.tools_button.cget('text'), '准备训练工具')
        self.assertFalse(self.callback_errors, self.callback_errors)

    def test_embedded_training_follows_host_theme_without_rebuilding(self):
        from tkinter import ttk

        from ui_kit import COLORS, apply_theme

        root, app = self.root, self.app
        app.open_training()
        trainer = app.trainer
        trainer.epochs.set('7')
        body = trainer.body
        before = root.winfo_rgb(body.cget('bg'))
        theme = 'dark' if trainer.theme != 'dark' else 'light'
        apply_theme(root, theme)
        root.update()
        self.assertEqual(trainer.theme, theme)
        self.assertIsNone(trainer._theme_watcher)
        self.assertIs(trainer.body, body)
        self.assertEqual(trainer.epochs.get(), '7')
        self.assertNotEqual(root.winfo_rgb(body.cget('bg')), before)
        self.assertEqual(ttk.Style(root).lookup('Studio.TEntry', 'fieldbackground'), COLORS['input'])
        self.assertFalse(self.callback_errors, self.callback_errors)

    def test_training_page_exposes_stop_for_active_client_job(self):
        root, app = self.root, self.app
        self.assertIsNone(app.trainer)
        with self.blocked_job(app.submit, cancellable=True) as client_results:
            app.open_training()
            root.update()
            trainer = app.trainer
            self.assertEqual(app.current_page, 3)
            self.assertTrue(app.busy)
            unexpected_work = Mock()
            trainer.submit('不应启动训练', unexpected_work, Mock(), kind='training', cancellable=True)
            self.assertFalse(trainer.busy)
            unexpected_work.assert_not_called()
            self.assertTrue(trainer.stop_button.winfo_viewable())
            self.assertEqual(trainer.stop_button.cget('state'), 'normal')
            trainer.stop_button.invoke()
            self.assertTrue(app.generation_cancel.is_set())
            self.assertFalse(trainer.cancel_event.is_set())
            self.assertTrue(app.busy)
        self.wait_for(lambda: not app.busy)
        self.assertEqual(client_results, ['fixture complete'])
        self.assertEqual(trainer.stop_button.cget('state'), 'disabled')
        self.assertFalse(self.callback_errors, self.callback_errors)

    def test_training_shares_task_lock_and_close_waits_for_worker(self):
        root, app = self.root, self.app
        app.open_training()
        trainer = app.trainer
        app.input.insert('1.0', '训练期间继续编辑')
        with self.blocked_job(trainer.submit, kind='training', cancellable=True) as training_results:
            self.assertTrue(trainer.busy)
            self.assertTrue(app.busy)
            self.assertEqual(app.settings_panel.permission_buttons['automatic'].cget('state'), 'disabled')
            self.assertEqual(app.project.permissions_button.cget('state'), 'disabled')
            app.return_to_chat()
            root.update()
            app.input.insert('end', '，并保留草稿')
            app.send_chat()
            self.assertEqual(app.input.get('1.0', 'end-1c'), '训练期间继续编辑，并保留草稿')
            self.assertFalse(app.stop_task_button.winfo_viewable())
            self.assertTrue(app.send_button.winfo_viewable())
            self.assertEqual(app.send_button.cget('icon'), 'stop')
            app.send_button.invoke()
            self.assertTrue(trainer.cancel_event.is_set())
            self.assertFalse(app.generation_cancel.is_set())
            self.assertTrue(app.busy)
            self.assertTrue(trainer.busy)
        self.wait_for(lambda: not app.busy and not trainer.busy)
        self.assertEqual(training_results, ['fixture complete'])
        self.assertEqual(app.settings_panel.permission_buttons['automatic'].cget('state'), 'normal')
        self.assertEqual(app.project.permissions_button.cget('state'), 'normal')
        self.assertFalse(app.stop_task_button.winfo_viewable())

        app.open_training()
        with self.blocked_job(trainer.submit, kind='training', cancellable=True) as shortcut_results:
            self.assertFalse(trainer.cancel_event.is_set())
            trainer.nav[0].focus_force()
            root.update()
            trainer.nav[0].event_generate('<Escape>')
            root.update()
            self.assertTrue(trainer.cancel_event.is_set())
            self.assertFalse(app.generation_cancel.is_set())
            self.assertTrue(app.busy)
        self.wait_for(lambda: not app.busy and not trainer.busy)
        self.assertEqual(shortcut_results, ['fixture complete'])

        with self.blocked_job(trainer.submit, kind='training', cancellable=True) as closing_results:
            self.assertFalse(trainer.cancel_event.is_set())
            root.tk.call(root.protocol('WM_DELETE_WINDOW'))
            root.update()
            self.assertFalse(self.destroyed)
            self.assertTrue(trainer.cancel_event.is_set())
            self.assertFalse(app.generation_cancel.is_set())
            self.assertTrue(app.busy)
        self.wait_for(lambda: not app.busy and not trainer.busy)
        self.assertEqual(closing_results, ['fixture complete'])
        self.assertFalse(self.destroyed)
        root.tk.call(root.protocol('WM_DELETE_WINDOW'))
        self.assertTrue(self.destroyed)
        self.assertFalse(self.callback_errors, self.callback_errors)

    def test_client_download_and_training_do_not_overlap(self):
        app = self.app
        self.assertIsNone(app.trainer)
        started, release = threading.Event(), threading.Event()

        def install(identity, *, progress, cancel_event):
            started.set()
            if not release.wait(10):
                raise TimeoutError('The test did not release the simulated download')

        with patch.object(app.manager, 'install', side_effect=install) as download:
            app.start_download('text-default')
            try:
                self.assertTrue(started.wait(2), 'Download worker did not start')
                app.open_training()
                trainer = app.trainer
                self.assertEqual(app.current_page, 3)
                self.assertEqual(app.downloading, 'text-default')
                unexpected_work = Mock()
                trainer.submit('下载期间不应启动训练', unexpected_work, Mock(),
                               kind='training', cancellable=True)
                self.assertFalse(trainer.busy)
                unexpected_work.assert_not_called()
            finally:
                release.set()
            self.wait_for(lambda: app.downloading is None)
            download.assert_called_once()
            download.reset_mock()

            with self.blocked_job(trainer.submit, kind='training', cancellable=True) as training_results:
                app.start_download('text-default')
                self.assertIsNone(app.downloading)
                self.assertTrue(trainer.busy)
                self.assertEqual(app.current_page, 3)
                download.assert_not_called()
            self.wait_for(lambda: not app.busy and not trainer.busy)
            self.assertEqual(training_results, ['fixture complete'])
        self.assertFalse(self.callback_errors, self.callback_errors)

    def test_failed_stop_request_can_retry_and_refresh_cannot_swallow_completion(self):
        app = self.app
        app.open_training()
        trainer = app.trainer
        stop_path = Path(os.environ['AI_TRAINING_DATA']) / 'retry-training-stop.flag'
        with self.blocked_job(trainer.submit, kind='training', cancellable=True) as results:
            trainer.stop_path = stop_path
            with patch.object(Path, 'touch', side_effect=PermissionError('fixture read-only directory')), patch('logging.exception'):
                app.close()
            self.assertFalse(self.destroyed)
            self.assertTrue(app.busy and trainer.busy)
            self.assertFalse(trainer.cancel_event.is_set())
            self.assertFalse(stop_path.exists())
            self.assertIn('停止请求未送达', app.status.get())
            self.assertEqual(trainer.stop_button.cget('state'), 'normal')
            app.close()
            self.assertFalse(self.destroyed)
            self.assertTrue(stop_path.is_file())
            self.assertTrue(trainer.cancel_event.is_set())
        with patch.object(app.manager, 'refresh_trained_models', side_effect=FileNotFoundError('fixture vanished package')), patch('logging.exception'):
            self.wait_for(lambda: not app.busy and not trainer.busy)
        self.assertEqual(results, ['fixture complete'])
        self.assertEqual(app.settings_panel.permission_buttons['automatic'].cget('state'), 'normal')
        self.assertFalse(self.callback_errors, self.callback_errors)


class EmbeddedTrainingTests(unittest.TestCase):
    def test_native_embedded_training(self):
        code = (
            'import sys, unittest; '
            'from development.tests.test_embedded_training import NativeEmbeddedTrainingScenario; '
            'suite=unittest.defaultTestLoader.loadTestsFromTestCase(NativeEmbeddedTrainingScenario); '
            'result=unittest.TextTestRunner(verbosity=2).run(suite); sys.exit(not result.wasSuccessful())'
        )
        bundled = ROOT / 'runtime/python/python.exe'
        executable = str(bundled) if bundled.is_file() else sys.executable
        with tempfile.TemporaryDirectory(prefix='embedded-training-', dir=ROOT / 'development') as scratch:
            result = subprocess.run(
                [executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                text=True, encoding='utf-8', timeout=55,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(EmbeddedTrainingTests)


if __name__ == '__main__':
    unittest.main()
