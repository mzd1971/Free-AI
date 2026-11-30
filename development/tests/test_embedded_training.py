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
