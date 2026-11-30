import sys
import unittest
from tkinter import TclError
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from system_theme import SystemThemeWatcher, system_theme


class SystemThemeTests(unittest.TestCase):
    def test_reads_the_current_users_application_preference(self):
        registry = MagicMock(HKEY_CURRENT_USER=123, REG_DWORD=4, REG_SZ=1)
        with patch.dict(sys.modules, winreg=registry):
            for value, kind, expected in ((0, 4, 'dark'), (1, 4, 'light'), ('0', 1, 'light'), (2, 4, 'light')):
                with self.subTest(value=value, kind=kind):
                    registry.QueryValueEx.return_value = value, kind
                    self.assertEqual(system_theme(), expected)
        registry.OpenKey.assert_called_with(123, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize')
        registry.QueryValueEx.assert_called_with(registry.OpenKey.return_value.__enter__.return_value, 'AppsUseLightTheme')

    def test_falls_back_when_the_preference_cannot_be_read(self):
        with patch.dict(sys.modules, winreg=None):
            self.assertEqual(system_theme(), 'light')
        registry = MagicMock()
        registry.OpenKey.side_effect = PermissionError
        with patch.dict(sys.modules, winreg=registry):
            self.assertEqual(system_theme(), 'light')
            registry.OpenKey.side_effect = None
            registry.QueryValueEx.side_effect = FileNotFoundError
            self.assertEqual(system_theme(), 'light')

    def test_changes_only_while_watching_and_stops_with_the_root(self):
        root = Mock()
        root.after.side_effect = ('first', 'second', 'third', 'fourth')
        read, callback = Mock(side_effect=('light', 'light', 'dark', 'dark')), Mock()
        watcher = SystemThemeWatcher(root, callback, reader=read)
        read.assert_not_called()
        root.after.assert_not_called()
        self.assertEqual(watcher.start(), 'light')
        self.assertEqual(watcher.start(), 'light')
        read.assert_called_once_with()
        root.after.assert_called_once()
        poll = root.after.call_args.args[1]
        poll()
        callback.assert_not_called()
        poll()
        poll()
        callback.assert_called_once_with('dark')

        destroyed = root.bind.call_args.args[1]
        destroyed(SimpleNamespace(widget=object()))
        root.after_cancel.assert_not_called()
        root.after_cancel.side_effect = TclError('root closed')
        destroyed(SimpleNamespace(widget=root))
        watcher.stop()
        watcher.start()
        root.after_cancel.assert_called_once_with('fourth')
        self.assertEqual(root.after.call_count, 4)

    def test_restarting_reads_a_fresh_baseline_and_callback_can_stop(self):
        root = Mock()
        root.after.side_effect = ('first', 'second', 'third')
        read, callback = Mock(side_effect=('light', 'dark', 'light')), Mock()
        watcher = SystemThemeWatcher(root, callback, reader=read)
        self.assertEqual(watcher.start(), 'light')
        watcher.stop()
        root.after_cancel.assert_called_once_with('first')
        self.assertEqual(watcher.start(), 'dark')
        callback.assert_not_called()
        callback.side_effect = lambda theme: watcher.stop()
        root.after.call_args.args[1]()
        callback.assert_called_once_with('light')
        root.after_cancel.assert_called_with('third')
        self.assertEqual(root.after.call_count, 3)
