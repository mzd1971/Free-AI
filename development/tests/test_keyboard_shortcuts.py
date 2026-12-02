"""Exercise main-window shortcuts and native input bindings in isolated storage."""
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from test_client_settings import BUNDLED_PYTHON, ROOT


class NativeShortcutScenario(unittest.TestCase):
    def open_app(self):
        import tkinter as tk
        from client_app import ClientApp

        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        root.report_callback_exception = lambda kind, error, traceback: self.callback_errors.append(error)
        root.geometry('1080x720+2500+1400')
        root.deiconify()
        root.update()
        return app, root

    def runTest(self):
        import tkinter as tk
        from tkinter import ttk

        from keyboard_shortcuts import DEFAULT_SHORTCUTS, SETTINGS_KEY, SHORTCUTS, install_shortcuts
        from ui_kit import FlatButton

        self.callback_errors = []
        app, root = self.open_app()

        def press(widget, sequence):
            widget.focus_force()
            root.update()
            widget.event_generate(sequence)
            root.update()
            self.assertFalse(self.callback_errors, self.callback_errors)

        def draft():
            return app.input.get('1.0', 'end-1c')

        app.input.insert('1.0', '先保留草稿')
        self.assertTrue(app.chat_hint.get().startswith('Enter 发送'))
        with patch.object(app, 'send_chat') as send_chat:
            press(app.input, '<Return>')
            send_chat.assert_called_once_with()
            press(app.input, '<Control-Return>')
            press(app.input, '<Shift-Return>')
            send_chat.assert_called_once_with()
        self.assertEqual(draft(), '先保留草稿\n')

        press(app.input, '<Control-b>')
        self.assertFalse(app.sidebar.winfo_manager())
        press(app.input, '<Control-b>')
        self.assertTrue(app.sidebar.winfo_manager())
        press(app.input, '<Control-comma>')
        self.assertEqual(app.current_page, 2)
        panel = app.settings_panel
        panel.query.set('输入额外文字')
        press(root, '<F1>')
        self.assertEqual(panel.category, 'shortcuts')
        self.assertEqual(panel.query.get(), '')
        self.assertEqual(panel.heading.cget('text'), '快捷键')
        panel.query.set('Ctrl+Shift+O')
        self.assertEqual(sum(bool(card.winfo_manager()) for card, _ in panel.sections['shortcuts']), 1)

        app.busy = app.cancellable = True
        search = panel.search_entry
        press(search, '<Escape>')
        self.assertEqual(panel.query.get(), '')
        self.assertFalse(app.generation_cancel.is_set())
        press(search, '<Control-l>')
        self.assertEqual(app.current_page, 0)
        self.assertIs(root.focus_get(), app.input)

        with patch('project_chat.filedialog.askdirectory', return_value='') as picker:
            press(app.input, '<Control-Shift-O>')
            picker.assert_not_called()
            self.assertEqual(draft(), '先保留草稿\n')
            press(app.input, '<Control-n>')
            self.assertIn('先停止', app.status.get())

            dialog = tk.Toplevel(root)
            entry = ttk.Entry(dialog)
            entry.pack()
            root.update()
            press(entry, '<Escape>')
            press(entry, '<Control-comma>')
            self.assertFalse(app.generation_cancel.is_set())
            self.assertEqual(app.current_page, 0)
            dialog.destroy()

            app.cancellable = False
            press(app.input, '<Escape>')
            self.assertFalse(app.generation_cancel.is_set())
            app.cancellable = True
            press(app.input, '<Escape>')
            self.assertTrue(app.generation_cancel.is_set())
            app.busy = app.cancellable = False
            press(app.input, '<Control-Shift-O>')
            picker.assert_called_once()
            self.assertEqual(draft(), '先保留草稿\n')

        with patch.object(app, 'copy_answer') as copy_answer:
            press(app.input, '<Control-c>')
            copy_answer.assert_not_called()
            press(app.input, '<Control-Shift-C>')
            copy_answer.assert_called_once_with()
        press(app.input, '<Control-Shift-M>')
        self.assertTrue(app.memories.opened)
        press(app.input, '<Control-Shift-M>')
        self.assertFalse(app.memories.opened)
        with patch.object(app, 'search_sessions') as search:
            press(app.input, '<Control-Shift-F>')
            search.assert_called_once_with()
        self.assertEqual(draft(), '先保留草稿\n')

        with patch.object(app, 'navigate_conversation', return_value=True) as navigate:
            press(app.input, '<Control-KeyPress-bracketleft>')
            press(app.input, '<Control-KeyPress-bracketright>')
            self.assertEqual(navigate.call_args_list, [call(forward=False), call(forward=True)])
            self.assertEqual(draft(), '先保留草稿\n')

        identity = app.sessions.create()
        app.choose_session(identity)
        app.input.insert('1.0', '上一段对话的草稿')
        press(app.input, '<Control-n>')
        self.assertIsNone(app.session_id)
        self.assertEqual(draft(), '先保留草稿\n')
        app.choose_session(identity)
        self.assertEqual(draft(), '上一段对话的草稿')

        # Reconfigure both shortcut types through the settings page.
        press(app.input, '<F1>')
        self.assertEqual(set(panel.shortcut_entries), set(DEFAULT_SHORTCUTS))
        bindings = root.bind('<KeyPress>')
        install_shortcuts(app)
        for mode in (1, 0, 1):
            panel.send_key_control.current(mode)
            panel.send_key_control.event_generate('<<ComboboxSelected>>')
        self.assertTrue(app.chat_hint.get().startswith('Ctrl + Enter 发送'))
        self.assertIn('Shift + Enter 换行', app.chat_hint.get())
        self.assertEqual(root.bind('<KeyPress>'), bindings)

        panel.query.set('侧栏')
        sidebar, notice, _ = panel.shortcut_entries['sidebar']
        for invalid, message in [('Ctrl+N', '已用于'), ('Ctrl+C', '文本编辑'), ('A', '例如')]:
            sidebar.delete(0, 'end')
            sidebar.insert(0, invalid)
            press(sidebar, '<Return>')
            self.assertIn(message, notice.get())
            self.assertEqual(app.shortcut_keys['sidebar'], 'Ctrl+B')
        sidebar.delete(0, 'end')
        sidebar.insert(0, ' f2 ')
        save_button = next(widget for widget in sidebar.master.winfo_children() if isinstance(widget, FlatButton))
        save_button.invoke()
        self.assertEqual(sidebar.get(), 'F2')
        self.assertIn('已保存', notice.get())
        panel.query.set('F2')
        self.assertEqual(sum(bool(card.winfo_manager()) for card, _ in panel.sections['shortcuts']), 1)
        app.select_page(0)
        if not app.sidebar.winfo_manager():
            app.toggle_sidebar()
        press(app.input, '<Control-b>')
        self.assertTrue(app.sidebar.winfo_manager())
        press(app.input, '<Shift-F2>')
        self.assertTrue(app.sidebar.winfo_manager())
        press(app.input, '<F2>')
        self.assertFalse(app.sidebar.winfo_manager())
        press(app.input, '<F2>')
        self.assertTrue(app.sidebar.winfo_manager())

        with patch.object(app, 'send_chat') as send_chat:
            press(app.input, '<Return>')
            press(app.input, '<Shift-Return>')
            self.assertEqual(draft(), '上一段对话的草稿\n\n')
            send_chat.assert_not_called()
            press(app.input, '<Control-Return>')
            send_chat.assert_called_once_with()
            with patch('keyboard_shortcuts.is_ime_event', return_value=True):
                press(app.input, '<Control-Return>')
                press(app.input, '<F2>')
            self.assertTrue(app.sidebar.winfo_manager())
            dialog = tk.Toplevel(root)
            root.update()
            dialog.grab_set()
            press(app.input, '<Control-Return>')
            press(app.input, '<F2>')
            self.assertTrue(app.sidebar.winfo_manager())
            send_chat.assert_called_once_with()
            dialog.destroy()

        app.flush_draft()
        self.doCleanups()
        app, root = self.open_app()
        panel = app.settings_panel
        self.assertEqual(app.send_key, 'Ctrl+Enter')
        self.assertEqual(panel.send_key_control.get(), 'Ctrl+Enter 发送')
        self.assertEqual(app.shortcut_keys['sidebar'], 'F2')
        self.assertEqual(panel.shortcut_entries['sidebar'][0].get(), 'F2')
        press(app.input, '<F2>')
        self.assertFalse(app.sidebar.winfo_manager())
        press(app.input, '<F2>')
        self.assertTrue(app.sidebar.winfo_manager())
        press(app.input, '<F1>')
        reset = next(widget for widget in panel.send_key_control.master.winfo_children()
                     if isinstance(widget, FlatButton))
        reset.invoke()
        self.assertEqual(app.sessions.get(SETTINGS_KEY), {'send_key': 'Enter', 'keys': DEFAULT_SHORTCUTS})
        self.assertEqual(panel.send_key_control.get(), 'Enter 发送')
        for shortcut in SHORTCUTS:
            self.assertEqual(panel.shortcut_entries[shortcut.name][0].get(), shortcut.keys)
        app.select_page(0)
        with patch.object(app, 'send_chat') as send_chat:
            press(app.input, '<Return>')
            send_chat.assert_called_once_with()

        app.input.delete('1.0', 'end')
        app.input.edit_reset()
        press(app.input, '<KeyPress-a>')
        self.assertEqual(draft(), 'a')
        press(app.input, '<Control-a>')
        self.assertEqual(app.input.get('sel.first', 'sel.last'), 'a\n')
        press(app.input, '<Control-z>')
        self.assertEqual(draft(), '')

        other_agent = app.sessions.create_ai('测试另一位助手')['id']
        other_chat = app.sessions.create(other_agent)
        archived = app.sessions.create()
        app.sessions.set_session_archived(archived, True)
        second = app.sessions.create()
        app.sessions.append(second, 'user', '最近对话快捷键')
        app.refresh_recent()
        recent = [chat for chat, _, _, _ in app._sidebar_rows]
        self.assertEqual(set(recent), {identity, second})
        self.assertEqual(len(recent), 2)
        self.assertFalse(app.open_recent_chat(5))
        app.input.insert('1.0', '当前对话草稿')
        destination = next(chat for chat in recent if chat != app.session_id)
        index = recent.index(destination)
        shortcut_sequence = f'<Control-Alt-KeyPress-{index + 1}>'
        app.busy = True
        press(app.input, shortcut_sequence)
        self.assertEqual(app.session_id, identity)
        self.assertEqual(draft(), '当前对话草稿')
        app.busy = False
        press(app.input, shortcut_sequence)
        self.assertEqual(app.session_id, destination)
        self.assertEqual(draft(), '')
        app.input.insert('1.0', '另一条草稿')
        with patch('ui_popover._monitor_work_area', return_value=(0, 0, 5000, 5000)):
            chooser = app.search_sessions(anchor=app.input)
            root.update()
        self.assertTrue(chooser.opened)
        self.assertEqual([row.option.status for row in chooser.rows.values()], ['Ctrl+Alt+1', 'Ctrl+Alt+2'])
        press(chooser.search_entry, f'<Control-Alt-KeyPress-{recent.index(identity) + 1}>')
        self.assertFalse(chooser.opened)
        self.assertEqual(app.session_id, identity)
        self.assertEqual(draft(), '当前对话草稿')
        self.assertEqual(app.sessions.draft(destination)[0], '另一条草稿')
        self.assertTrue(app.select_ai(other_agent))
        self.assertTrue(app.open_recent_chat(0))
        self.assertEqual(app.session_id, other_chat)
        self.assertFalse(app.open_recent_chat(1))


class KeyboardShortcutTests(unittest.TestCase):
    def test_new_bindings_preserve_existing_custom_keys(self):
        from keyboard_shortcuts import DEFAULT_SHORTCUTS, load_shortcut_preferences

        old_keys = {key: value for key, value in DEFAULT_SHORTCUTS.items()
                    if key not in ('quick_actions', 'find_chat', 'find_project_file', 'activity_view', 'chat_back', 'chat_forward',
                                   'mark_unread', 'next_unread')}
        old_keys['sidebar'] = 'Ctrl+Shift+P'
        old_keys['memory'] = 'F5'
        old_keys['workspace'] = 'Ctrl+Shift+F'
        sessions = Mock()
        sessions.get.return_value = {'send_key': 'Ctrl+Enter', 'keys': old_keys}
        send_key, bindings = load_shortcut_preferences(sessions)
        self.assertEqual(send_key, 'Ctrl+Enter')
        self.assertEqual(bindings, {**old_keys, 'quick_actions': 'Ctrl+Shift+K', 'find_chat': 'Ctrl+Shift+G',
                                    'find_project_file': 'Ctrl+P',
                                    'activity_view': 'Ctrl+Alt+U', 'chat_back': 'Ctrl+[', 'chat_forward': 'Ctrl+]',
                                    'mark_unread': 'Ctrl+Shift+U', 'next_unread': 'Ctrl+Alt+A'})

        old_keys['activity_view'] = 'Ctrl+Shift+U'
        _, bindings = load_shortcut_preferences(sessions)
        self.assertEqual(bindings['activity_view'], 'Ctrl+Shift+U')
        self.assertEqual(bindings['mark_unread'], 'Ctrl+Shift+J')
        self.assertEqual(bindings['memory'], 'F5')

        old_keys.pop('recent_chat_1')
        old_keys['memory'] = 'Ctrl+Alt+1'
        _, bindings = load_shortcut_preferences(sessions)
        self.assertEqual(bindings['memory'], 'Ctrl+Alt+1')
        self.assertNotEqual(bindings['recent_chat_1'], 'Ctrl+Alt+1')

    def test_chat_navigation_keys_are_configurable_and_respect_input_guards(self):
        from keyboard_shortcuts import CONTROL, DEFAULT_SHORTCUTS, install_shortcuts, validate_shortcut_keys

        root = Mock()
        root.tk.call.return_value = ''
        app = SimpleNamespace(root=root, shortcut_keys=DEFAULT_SHORTCUTS.copy(), navigate_conversation=Mock())
        widget = Mock()
        widget.winfo_toplevel.return_value = root
        install_shortcuts(app)
        handle = root.bind.call_args.args[1]

        with patch('keyboard_shortcuts.is_ime_event', return_value=False) as ime:
            back = SimpleNamespace(widget=widget, keysym='bracketleft', state=CONTROL)
            forward = SimpleNamespace(widget=widget, keysym='bracketright', state=CONTROL)
            self.assertEqual(handle(back), 'break')
            self.assertEqual(handle(forward), 'break')
            ime.return_value = True
            self.assertIsNone(handle(back))
            ime.return_value = False
            root.tk.call.return_value = '.modal'
            self.assertIsNone(handle(forward))
            root.tk.call.return_value = ''
            widget.winfo_toplevel.return_value = Mock()
            self.assertIsNone(handle(back))
            self.assertEqual(app.navigate_conversation.call_args_list, [call(forward=False), call(forward=True)])

            widget.winfo_toplevel.return_value = root
            app.shortcut_keys = validate_shortcut_keys({'chat_back': ' f2 ', 'chat_forward': ' ctrl + ] '})
            self.assertIsNone(handle(back))
            self.assertEqual(handle(SimpleNamespace(widget=widget, keysym='F2', state=0)), 'break')
            app.navigate_conversation.assert_called_with(forward=False)

    def test_activity_view_uses_windows_alt_and_leaves_composition_alone(self):
        from keyboard_shortcuts import DEFAULT_SHORTCUTS, install_shortcuts

        root = Mock()
        root.tk.call.return_value = ''
        app = SimpleNamespace(root=root, shortcut_keys=DEFAULT_SHORTCUTS, toggle_activity_view=Mock())
        widget = Mock()
        widget.winfo_toplevel.return_value = root
        install_shortcuts(app)
        handler = root.bind.call_args.args[1]
        event = SimpleNamespace(widget=widget, keysym='u', keycode=0x55)
        with (patch('keyboard_shortcuts.sys.platform', 'win32'),
              patch('keyboard_shortcuts._windows_right_alt_down', return_value=False) as right_alt,
              patch('keyboard_shortcuts.is_ime_event', return_value=False) as ime):
            for state in (0x20004, 0x14, 0x2003E):
                event.state = state
                self.assertEqual(handler(event), 'break')
            self.assertEqual(app.toggle_activity_view.call_count, 3)
            for state in (0x2E, 0x20005):
                event.state = state
                self.assertIsNone(handler(event))
            event.state = 0x20004
            right_alt.return_value = True
            self.assertIsNone(handler(event))
            right_alt.return_value = False
            ime.return_value = True
            self.assertIsNone(handler(event))
            self.assertEqual(app.toggle_activity_view.call_count, 3)

    def test_ime_process_key_and_windows_composition(self):
        from keyboard_shortcuts import is_ime_event

        with patch('keyboard_shortcuts._ime_api') as load_api:
            self.assertTrue(is_ime_event(SimpleNamespace(keycode=229)))
            load_api.assert_not_called()

        event = SimpleNamespace(keycode=13, widget=Mock())
        event.widget.winfo_id.return_value = 100
        imm = Mock()
        imm.ImmGetContext.return_value = 101
        imm.ImmGetCompositionStringW.side_effect = [2, 0, -1]
        with patch('keyboard_shortcuts.sys.platform', 'win32'), patch('keyboard_shortcuts._ime_api', return_value=imm):
            self.assertTrue(is_ime_event(event))
            self.assertFalse(is_ime_event(event))
            self.assertFalse(is_ime_event(event))
            imm.ImmGetCompositionStringW.assert_called_with(101, 8, None, 0)
            imm.ImmReleaseContext.assert_called_with(100, 101)
            self.assertEqual(imm.ImmReleaseContext.call_count, 3)
            imm.ImmGetContext.return_value = None
            self.assertFalse(is_ime_event(event))
            self.assertEqual(imm.ImmReleaseContext.call_count, 3)

    def test_native_shortcuts(self):
        with tempfile.TemporaryDirectory(prefix='ui-shortcuts-', dir=ROOT / 'development') as scratch:
            executable = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
            code = ('import sys, unittest; from pathlib import Path; '
                    'sys.path.insert(0, str(Path("development/tests").resolve())); '
                    'from test_keyboard_shortcuts import NativeShortcutScenario; '
                    'result = unittest.TextTestRunner(verbosity=2).run(NativeShortcutScenario()); '
                    'sys.exit(not result.wasSuccessful())')
            result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code], cwd=ROOT,
                                    env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                                    text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(KeyboardShortcutTests)


if __name__ == '__main__':
    unittest.main()
