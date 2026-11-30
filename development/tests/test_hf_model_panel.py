"""Exercise the Hugging Face chooser without network or changes to local models."""
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from capability_manager import PackageError
from hf_model_panel import HuggingFacePanel
from ui_kit import setup_theme


REPOSITORY = {
    'repo_id': 'example/chat-GGUF',
    'url': 'https://huggingface.co/example/chat-GGUF',
    'downloads': 12_345,
    'pipeline_tag': 'text-generation',
    'license': 'apache-2.0',
}
OTHER_REPOSITORY = dict(REPOSITORY, repo_id='example/other-GGUF',
                        url='https://huggingface.co/example/other-GGUF')
AVAILABLE = {
    'repo_id': REPOSITORY['repo_id'],
    'revision': 'a' * 40,
    'filename': 'variants/model-Q4_K_M.gguf',
    'size': 2_123_456_789,
    'sha256': 'b' * 64,
    'available': True,
    'reason': '',
    'license': 'apache-2.0',
}
BLOCKED = dict(AVAILABLE, filename='model-00001-of-00002.gguf', size=None, available=False,
               sha256=None, reason='这个文件属于分卷，当前无法下载。')


class AppFixture:
    def __init__(self):
        self.manager = Mock()
        self.manager.ready.return_value = False
        self.busy = False
        self.downloading = None
        self.tasks = []
        self.start_download = Mock()

    def submit(self, title, work, done):
        if self.busy:
            raise AssertionError('panel submitted while the app was already working')
        self.busy = True
        self.tasks.append((work, done))

    def complete_task(self):
        work, done = self.tasks.pop(0)
        result = work()
        self.busy = False
        done(result)


class HuggingFacePanelTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Tk unavailable: {exc}')
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        setup_theme(self.root, 'Free AI test')
        self.app = AppFixture()
        search = patch('hf_model_panel.hf_models.search_models', return_value=[REPOSITORY])
        files = patch('hf_model_panel.hf_models.model_files', return_value=[AVAILABLE, BLOCKED])
        add = patch('hf_model_panel.hf_models.add_model', return_value='hf-example')
        self.search_models = search.start()
        self.model_files = files.start()
        self.add_model = add.start()
        for mock in (search, files, add):
            self.addCleanup(mock.stop)
        self.callback_errors = []
        self.root.report_callback_exception = lambda kind, error, traceback: self.callback_errors.append(error)
        self.panel = HuggingFacePanel(self.app, self.root)
        self.panel.pack(fill='x')
        self.read_workers = []
        run_read = patch.object(self.panel, '_start_read_worker', side_effect=self.read_workers.append)
        run_read.start()
        self.addCleanup(run_read.stop)
        self.root.update()
        self.addCleanup(lambda: self.assertFalse(self.callback_errors, self.callback_errors))

    def complete_read(self, index=0):
        self.read_workers.pop(index)()
        if self.panel._read_poll is not None:
            self.panel.after_cancel(self.panel._read_poll)
            self.panel._read_poll = None
        self.panel._poll_reads()
        self.root.update()

    def choose_repository(self):
        self.panel.query.set('chat')
        self.panel.search_button.invoke()
        self.complete_read()
        self.panel.result_buttons[REPOSITORY['repo_id']].invoke()
        self.root.update()

    def choose_file(self, row):
        self.panel.file_tree.selection_set(row)
        self.root.update()

    def test_search_select_file_and_start_download_only_after_explicit_click(self):
        self.search_models.assert_not_called()
        self.model_files.assert_not_called()
        self.add_model.assert_not_called()
        self.assertFalse(self.app.tasks)
        self.assertFalse(self.read_workers)
        self.assertEqual(self.panel.search_button.cget('state'), 'disabled')

        self.choose_repository()
        self.search_models.assert_called_once_with('chat')
        self.model_files.assert_not_called()
        rows = self.panel.results.pack_slaves()
        row = self.panel._result_cards[REPOSITORY['repo_id']]
        self.assertIs(rows[rows.index(row) + 1], self.panel._file_shell)
        self.assertFalse(self.app.busy)
        self.complete_read()
        self.model_files.assert_called_once_with(REPOSITORY['repo_id'])
        with patch('hf_model_panel.webbrowser.open') as open_page:
            self.panel.open_button.invoke()
            open_page.assert_called_once_with(REPOSITORY['url'])
        self.assertEqual(self.panel.file_tree.item('0', 'values'),
                         (AVAILABLE['filename'], '2.12 GB', '可下载'))
        self.assertEqual(self.panel.file_tree.item('1', 'values'),
                         (BLOCKED['filename'], '未知', '不可下载'))

        self.choose_file('1')
        self.assertIn('分卷', self.panel.file_detail.get())
        self.assertEqual(self.panel.download_button.cget('state'), 'disabled')
        self.panel.download_button.invoke()
        self.assertFalse(self.app.tasks)

        self.choose_file('0')
        self.assertIn('apache-2.0', self.panel.file_detail.get())
        self.assertEqual(self.panel.download_button.cget('state'), 'normal')
        self.add_model.assert_not_called()
        self.app.start_download.assert_not_called()
        self.panel.download_button.invoke()
        self.panel.download_button.invoke()
        self.assertEqual(len(self.app.tasks), 1)
        self.add_model.assert_not_called()
        self.app.complete_task()
        self.add_model.assert_called_once_with(self.app.manager, AVAILABLE)
        self.app.start_download.assert_called_once_with('hf-example')
        self.assertIn('本机模型', self.panel.download_message.get())

    def test_new_query_replaces_an_in_flight_search_without_using_the_app_lock(self):
        self.search_models.side_effect = [[REPOSITORY], [OTHER_REPOSITORY]]
        self.app.busy = True
        self.panel.sync_busy()
        self.panel.query.set('older')
        self.panel.search_button.invoke()
        self.panel.query.set('newer')
        self.assertEqual(self.panel.search_button.cget('state'), 'normal')
        self.panel.search_button.invoke()
        self.assertEqual(len(self.read_workers), 1)
        self.complete_read()
        self.assertNotIn(REPOSITORY['repo_id'], self.panel.result_buttons)
        self.complete_read()
        self.search_models.assert_called_with('newer')
        self.assertEqual(list(self.panel.result_buttons), [OTHER_REPOSITORY['repo_id']])
        self.assertFalse(self.app.tasks)
        self.assertTrue(self.app.busy)

    def test_search_error_allows_retry(self):
        self.panel.query.set('chat')
        self.search_models.side_effect = PackageError('无法连接 Hugging Face。')
        self.panel.search_button.invoke()
        self.complete_read()
        self.assertIn('无法连接', self.panel.search_message.get())
        self.assertEqual(self.panel.search_button.cget('state'), 'normal')
        self.search_models.side_effect = None
        self.panel.search_button.invoke()
        self.complete_read()
        self.assertIn(REPOSITORY['repo_id'], self.panel.result_buttons)

    def test_clearing_a_pending_search_does_not_restore_old_results(self):
        self.panel.query.set('chat')
        self.panel.search_button.invoke()
        self.panel.clear_button.invoke()
        self.complete_read()
        self.assertEqual(self.panel.query.get(), '')
        self.assertFalse(self.panel.result_buttons)
        self.assertTrue(self.panel.examples.winfo_manager())
        self.assertFalse(self.panel.toolbar.winfo_manager())
        self.assertIn('粘贴', self.panel.search_message.get())

    def test_late_file_preview_does_not_replace_results_for_the_next_query(self):
        self.search_models.side_effect = [[REPOSITORY], [OTHER_REPOSITORY]]
        self.choose_repository()
        self.panel.query.set('another')
        self.panel.search_button.invoke()
        self.assertEqual(len(self.read_workers), 2)
        self.complete_read(index=1)
        self.complete_read()
        self.assertEqual(list(self.panel.result_buttons), [OTHER_REPOSITORY['repo_id']])
        self.assertFalse(self.panel._file_shell.winfo_manager())
        self.assertEqual(self.panel.file_tree.get_children(), ())

    def test_enter_shows_cards_and_can_expand_more_and_change_sort_order(self):
        rows = [dict(REPOSITORY, repo_id=f'example/chat-{index}-GGUF',
                     url=f'https://huggingface.co/example/chat-{index}-GGUF') for index in range(11)]
        self.search_models.side_effect = [rows, list(reversed(rows))]
        self.root.deiconify()
        self.root.update()
        self.panel.entry.focus_force()
        self.root.update()
        self.panel.query.set('chat')
        self.search_models.assert_not_called()
        self.assertFalse(self.read_workers)
        with patch('hf_model_panel.is_ime_event', return_value=True):
            self.panel.entry.event_generate('<Return>')
            self.root.update()
        self.assertFalse(self.read_workers)
        self.panel.entry.event_generate('<Return>')
        self.root.update()
        self.complete_read()
        self.assertEqual(list(self.panel.result_buttons), [repo['repo_id'] for repo in rows[:8]])
        self.assertTrue(self.panel.more_results_button.winfo_manager())
        self.panel.more_results_button.invoke()
        self.assertEqual(list(self.panel.result_buttons), [repo['repo_id'] for repo in rows])
        self.assertFalse(self.panel.more_results_button.winfo_manager())
        self.search_models.assert_called_once_with('chat')
        self.panel.sort_buttons['downloads'].invoke()
        self.complete_read()
        self.search_models.assert_called_with('chat', order='downloads')
        self.assertEqual(list(self.panel.result_buttons), [repo['repo_id'] for repo in rows[-1:-9:-1]])
        self.model_files.assert_not_called()

    def test_already_downloaded_file_can_be_used_from_existing_model_list(self):
        self.choose_repository()
        self.complete_read()
        self.choose_file('0')
        self.app.manager.ready.return_value = True
        self.panel.download_button.invoke()
        self.app.complete_task()
        self.app.start_download.assert_not_called()
        self.assertIn('文件已下载', self.panel.download_message.get())

    def test_file_listing_failure_can_be_retried(self):
        self.model_files.side_effect = PackageError('文件列表读取超时。')
        self.choose_repository()
        self.complete_read()
        self.assertIn('超时', self.panel.files_message.get())
        self.model_files.side_effect = None
        self.panel.reload_button.invoke()
        self.complete_read()
        self.assertEqual(self.panel.file_tree.get_children(), ('0', '1'))

    def test_mapped_results_and_file_preview_fit_a_narrow_window(self):
        self.root.minsize(1, 1)
        self.root.geometry('640x540+9000+9000')
        self.root.deiconify()
        self.root.update()
        self.choose_repository()
        self.complete_read()
        self.root.update()
        title = self.panel.result_buttons[REPOSITORY['repo_id']]
        self.assertTrue(title.winfo_viewable())
        self.assertTrue(self.panel.file_tree.winfo_viewable())
        self.assertLessEqual(title.winfo_width(), self.panel.winfo_width())
        self.assertLessEqual(self.panel.file_tree.winfo_width(), self.panel.winfo_width())


if __name__ == '__main__':
    unittest.main()
