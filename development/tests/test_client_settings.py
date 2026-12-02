"""Exercise the native settings page using isolated preferences and API data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
BUNDLED_PYTHON = ROOT / 'runtime' / 'python' / 'python.exe'


class NativeSettingsScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk

        from client_app import ClientApp
        from coding_tools import load_preferences
        from paths import ARTIFACTS
        from ui_kit import FlatButton

        scratch = Path(os.environ['AI_TRAINING_DATA'])
        self.assertEqual(ARTIFACTS, scratch)
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        with patch('ui_popover.Popover.open', side_effect=AssertionError('settings opened another window')):
            app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        callback_errors = []
        root.report_callback_exception = lambda kind, error, traceback: callback_errors.append(error)

        def visible_sections():
            return {category: sum(bool(widget.winfo_manager()) for widget, _ in sections)
                    for category, sections in panel.sections.items() if any(widget.winfo_manager() for widget, _ in sections)}

        def visible_navigation(widgets):
            root.update_idletasks()
            return [key for key, widget in widgets.items() if widget.winfo_viewable()]

        def find_button(parent, title):
            pending = [parent]
            while pending:
                widget = pending.pop()
                if isinstance(widget, FlatButton) and widget.cget('text') == title:
                    return widget
                pending.extend(widget.winfo_children())
            self.fail(f'Missing button: {title}')

        panel = app.settings_panel
        app.select_page(2)
        root.geometry('940x680+2500+1400')
        root.deiconify()
        root.update()
        self.assertEqual(app.current_page, 2)
        self.assertFalse(app.sidebar.winfo_manager())
        self.assertTrue(panel.navigation.winfo_manager())
        app.toggle_sidebar()
        self.assertFalse(panel.navigation.winfo_manager())
        app.toggle_sidebar()
        self.assertTrue(panel.navigation.winfo_manager())
        app.select_page(0)
        root.update_idletasks()
        self.assertTrue(app.sidebar.winfo_manager())
        self.assertFalse(app.ai_button.winfo_viewable())
        self.assertFalse(app.memory_button.winfo_viewable())
        app.select_page(2)
        root.update_idletasks()
        self.assertTrue(app.ai_button.winfo_viewable())
        self.assertTrue(app.memory_button.winfo_viewable())
        self.assertEqual(list(panel.navigation_groups), ['应用', '模型与工具', '本机', '集成'])
        self.assertEqual(list(panel.category_buttons),
                         ['general', 'appearance', 'shortcuts', 'models', 'coding', 'skills', 'storage', 'about', 'plugins'])
        self.assertEqual([button.cget('icon') for button in panel.category_buttons.values()],
                         ['shield', 'sparkle', 'keyboard', 'memory', 'code', 'sparkle', 'folder', 'info', 'grid'])
        self.assertEqual(visible_navigation(panel.navigation_groups), list(panel.navigation_groups))
        self.assertTrue(panel.navigation_area.winfo_viewable())
        self.assertTrue(panel.search_entry.winfo_viewable())
        self.assertFalse(panel.clear_search_button.winfo_viewable())
        self.assertEqual(visible_sections(), {'general': 2 + int(app.task_tray.supported)})
        self.assertEqual(panel.heading.cget('text'), '常规与权限')
        self.assertEqual(app.project.permission_mode.get(), 'standard')
        self.assertEqual(panel.permission_buttons['standard'].cget('icon'), 'check')

        library = panel.skills_library
        panel.query.set('ＡＮＴＨＲＯＰＩＣ 周报')
        self.assertEqual(visible_sections(), {'skills': 1})
        self.assertEqual(library.visible_ids, ('weekly_update',))
        self.assertFalse(library.search_bar.winfo_manager())
        panel.category_buttons['skills'].invoke()
        self.assertTrue(library.search_bar.winfo_manager())
        library.query.set('meeting recap')
        self.assertEqual(library.visible_ids, ('meeting_notes',))
        library.query.set('这条技能不存在')
        self.assertTrue(library.empty.winfo_manager())
        library.query.set('会议纪要')
        library.rows['meeting_notes'][1].invoke()
        self.assertEqual(app.current_page, 0)
        self.assertEqual(app.skill.get(), 'meeting_notes')
        app.select_skill('general')
        app.select_page(2)
        panel.category_buttons['general'].invoke()

        for query in ('长期记忆', '外置上下文', '记忆'):
            panel.query.set(query)
            root.update_idletasks()
            expected_sections = {'general': 1}
            if query != '外置上下文':
                expected_sections['shortcuts'] = 1
            self.assertEqual(visible_sections(), expected_sections)
            self.assertEqual(visible_navigation(panel.category_buttons), list(expected_sections))
            self.assertEqual(visible_navigation(panel.navigation_groups), ['应用'])
            self.assertTrue(panel.clear_search_button.winfo_viewable())
            self.assertTrue(panel.memory_settings_button.winfo_viewable())
        find_button(panel, '打开记忆设置').invoke()
        root.update_idletasks()
        self.assertEqual(app.current_page, 0)
        self.assertTrue(app.memories.settings.winfo_viewable())
        app.memories.options[0].invoke()
        self.assertFalse(app.memories.read_enabled.get())
        app.memories.options[0].invoke()
        self.assertTrue(app.memories.read_enabled.get())
        self.assertTrue(app.memories.opened)
        self.assertTrue(app.memories.frame.winfo_manager())
        app.input.insert('1.0', '还没发送的草稿')
        app.select_page(2)
        app.memory_button.invoke()
        root.update_idletasks()
        self.assertEqual(app.current_page, 0)
        self.assertTrue(app.memories.management.winfo_viewable())
        self.assertEqual(app.input.get('1.0', 'end-1c'), '还没发送的草稿')
        app.open_memory()
        app.select_page(2)

        panel.query.set('api 密钥')
        self.assertEqual(visible_sections(), {'models': 1})
        self.assertEqual(visible_navigation(panel.category_buttons), ['models'])
        self.assertEqual(visible_navigation(panel.navigation_groups), ['模型与工具'])
        api = app.api_panel
        api.model.set('fixture-draft-model')
        panel.search_entry.focus_force()
        root.update()
        panel.search_entry.event_generate('<Down>')
        root.update()
        self.assertIs(root.focus_get(), panel.category_buttons['models'])
        panel.category_buttons['models'].event_generate('<Return>')
        self.assertEqual(panel.category, 'models')
        self.assertEqual(panel.query.get(), '')
        self.assertEqual(visible_sections(), {'models': 2})
        self.assertEqual(api.model.get(), 'fixture-draft-model')

        panel.query.set('powershell')
        self.assertEqual(visible_sections(), {'coding': 1})
        self.assertEqual(visible_navigation(panel.category_buttons), ['coding'])
        panel.query.set('没有这个功能')
        self.assertEqual(visible_sections(), {})
        self.assertEqual(visible_navigation(panel.category_buttons), [])
        self.assertEqual(visible_navigation(panel.navigation_groups), [])
        self.assertTrue(panel.empty_message.winfo_manager())
        self.assertTrue(panel.clear_search_button.winfo_viewable())
        panel.clear_search_button.invoke()
        self.assertEqual(panel.query.get(), '')
        self.assertEqual(visible_sections(), {'models': 2})
        self.assertEqual(visible_navigation(panel.navigation_groups), list(panel.navigation_groups))
        self.assertFalse(panel.clear_search_button.winfo_viewable())
        self.assertEqual(api.model.get(), 'fixture-draft-model')

        panel.query.set('powershell')
        app.show_api_settings()
        root.update()
        self.assertEqual(panel.query.get(), '')
        self.assertEqual(visible_sections(), {'models': 2})
        self.assertIs(app.api_panel, api)
        self.assertEqual(api.model.get(), 'fixture-draft-model')
        self.assertEqual([button.grid_info()['row'] for button in api.connection_buttons], [0, 0, 0, 0])
        for button in api.connection_buttons:
            self.assertLessEqual(button.winfo_x() + button.winfo_width(), button.master.winfo_width())
        # The client no longer reserves a permanent icon rail; deliberately
        # narrow the content enough to exercise the two-row button layout.
        nav_width = panel.navigation.cget('width')
        panel.navigation.configure(width=400)
        root.update()
        self.assertEqual([button.grid_info()['row'] for button in api.connection_buttons], [0, 0, 1, 1])
        panel.navigation.configure(width=nav_width)
        root.geometry('1350x720+45+55')
        root.update()
        self.assertEqual([button.grid_info()['row'] for button in api.connection_buttons], [0, 0, 0, 0])

        first = app.sessions.create()
        second = app.sessions.create()
        app.load_conversation(first)
        panel.category_buttons['general'].invoke()
        panel.permission_buttons['readonly'].invoke()
        self.assertEqual(app.sessions.project_settings(first)['permission_mode'], 'readonly')
        self.assertEqual(panel.permission_buttons['readonly'].cget('icon'), 'check')
        self.assertEqual(panel.permission_buttons['standard'].cget('icon'), 'shield')
        release = threading.Event()
        app.submit('测试进行中', release.wait, lambda result: None)
        try:
            self.assertTrue(app.busy)
            self.assertEqual(panel.permission_buttons['automatic'].cget('state'), 'disabled')
            panel.permission_buttons['automatic'].invoke()
            self.assertEqual(app.project.permission_mode.get(), 'readonly')
        finally:
            release.set()
        deadline = time.monotonic() + 4
        while app.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        self.assertFalse(app.busy)
        self.assertEqual(panel.permission_buttons['automatic'].cget('state'), 'normal')

        app.load_conversation(second)
        self.assertEqual(app.project.permission_mode.get(), 'standard')
        app.load_conversation(first)
        self.assertEqual(panel.permission_buttons['readonly'].cget('icon'), 'check')
        panel.permission_buttons['automatic'].invoke()
        self.assertEqual(app.sessions.project_settings(first)['permission_mode'], 'automatic')
        self.assertEqual(app.sessions.project_settings(second), {})
        app.new_conversation()
        self.assertEqual(app.project.permission_mode.get(), 'standard')

        app.select_page(2)
        panel.category_buttons['coding'].invoke()
        self.assertEqual(visible_sections(), {'coding': 2})
        self.assertFalse(panel.editor_path_row.winfo_manager())
        panel.editor.set('自定义程序')
        panel.shell.set('命令提示符（cmd）')
        panel.coding_changed()
        self.assertTrue(panel.editor_path_row.winfo_manager())
        editor = scratch / '测试 编辑器.exe'
        editor.touch()
        with patch('client_settings.filedialog.askopenfilename', return_value=str(editor)):
            find_button(panel, '浏览…').invoke()
        self.assertEqual(panel.editor_path.get(), str(editor))
        self.assertEqual(load_preferences(app.sessions), {'editor': 'default', 'shell': 'powershell', 'editor_path': ''})
        find_button(panel, '保存偏好').invoke()
        saved = {'editor': 'custom', 'shell': 'cmd', 'editor_path': str(editor)}
        self.assertEqual(load_preferences(app.sessions), saved)

        workspace = scratch / '项目 文件夹'
        workspace.mkdir()
        app.project.workspace.set(str(workspace))
        panel.editor.set('Visual Studio Code')
        panel.coding_changed()
        with patch('coding_tools.launch_editor', return_value={'tool': '测试 编辑器.exe'}) as launch_editor, patch(
                'coding_tools.launch_terminal', return_value={'tool': 'cmd.exe'}) as launch_terminal:
            find_button(panel, '用编辑器打开项目').invoke()
            find_button(panel, '在项目中打开终端').invoke()
        launch_editor.assert_called_once_with(str(workspace), saved)
        launch_terminal.assert_called_once_with(str(workspace), saved)

        panel.category_buttons['appearance'].invoke()
        self.assertEqual(visible_sections(), {'appearance': 2})
        for category in ('storage', 'about'):
            panel.category_buttons[category].invoke()
            self.assertEqual(visible_sections(), {category: 2})
        self.assertFalse(callback_errors, callback_errors)

    def test_live_skin(self):
        import tkinter as tk

        from client_app import ClientApp
        from ui_kit import COLORS

        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        callback_errors = []
        root.report_callback_exception = lambda kind, error, traceback: callback_errors.append(error)
        app.select_page(2)
        panel = app.settings_panel
        panel.category_buttons['appearance'].invoke()
        root.geometry('940x680+2500+1400')
        root.deiconify()
        root.update()

        def choose_skin(name):
            app.skin_choice.set(name)
            app.skin_picker.event_generate('<<ComboboxSelected>>')
            root.update()

        draft, session = app.input, app.session_id
        draft.delete('1.0', 'end')
        draft.insert('1.0', '换色后继续写')
        draft.mark_set('insert', '1.4')
        choose_skin('经典深色')
        self.assertEqual(app.sessions.get('client_theme'), 'dark')
        self.assertEqual(app.theme, 'dark')
        self.assertEqual(root.cget('bg'), COLORS['bg'])
        self.assertEqual(app.sidebar.cget('bg'), COLORS['side'])
        self.assertEqual(app.transcript.tag_cget('assistant', 'foreground'), COLORS['secondary'])

        def rgb(color):
            return tuple(channel >> 8 for channel in root.winfo_rgb(color))

        self.assertEqual(rgb(app.transcript.cget('bg')), rgb('#0d1117'))
        self.assertEqual(rgb(app.transcript.cget('fg')), rgb('#e6edf3'))
        self.assertEqual(rgb(app.composer.color), rgb('#282c31'))
        app.write_user_prompt('测试消息配色')
        self.assertEqual(app.transcript.get(*app.transcript.tag_ranges('prompt_tint')), '测试消息配色')
        self.assertEqual(rgb(app.transcript.tag_cget('prompt_tint', 'background')), rgb('#173e76'))
        self.assertEqual(rgb(app.transcript.tag_cget('md_code', 'background')), rgb('#282c31'))
        default_link = rgb(COLORS['link'])
        self.assertEqual(default_link, rgb('#9dc1fb'))
        app.accent_choice.set('紫色')
        app.accent_picker.event_generate('<<ComboboxSelected>>')
        primary = root.winfo_rgb(COLORS['primary_bg'])
        self.assertEqual(rgb(COLORS['link']), default_link)
        self.assertEqual(rgb(app.transcript.tag_cget('prompt_tint', 'background')), rgb('#173e76'))
        accented_selection = root.winfo_rgb(COLORS['selected_bg'])
        app.neutral_choice.set('冷灰')
        app.neutral_picker.event_generate('<<ComboboxSelected>>')
        root.update_idletasks()
        self.assertEqual(app.sessions.get('client_accent'), 'purple')
        self.assertEqual(app.sessions.get('client_neutral'), 'cool')
        self.assertEqual(root.winfo_rgb(COLORS['primary_bg']), primary)
        self.assertNotEqual(root.winfo_rgb(COLORS['selected_bg']), accented_selection)
        selected = panel.category_buttons['appearance']
        self.assertEqual(selected.itemcget(selected.find_all()[0], 'fill'), COLORS['selected_bg'])
        selected.hovered = True
        selected.draw()
        self.assertEqual(selected.itemcget(selected.find_all()[0], 'fill'), COLORS['selected_hover'])
        selected.hovered = False
        selected.draw()
        choose_skin('边缘行者 · 霓虹')
        self.assertTrue(app._header_circuit.winfo_manager())
        self.assertEqual(app.composer.color, COLORS['input'])

        system = ['light']
        app._system_theme_watcher._read = lambda: system[0]
        with patch('system_theme._POLL_INTERVAL_MS', 10):
            choose_skin('跟随系统')
            self.assertFalse(app._header_circuit.winfo_manager())
            self.assertEqual(app.sessions.get('client_theme'), 'system')
            self.assertEqual(app.theme, 'light')
            system[0] = 'dark'
            deadline = time.monotonic() + 2
            while app.theme != 'dark' and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertEqual(app.theme, 'dark')
            self.assertEqual(app.skin_choice.get(), '跟随系统')
            self.assertEqual(app.skin_notice.get(), '当前为深色')
            choose_skin('白蓝（默认）')
            self.assertIsNone(app._system_theme_watcher._job)
        with patch.object(app.sessions, 'set', side_effect=OSError):
            choose_skin('经典深色')
        self.assertEqual(app.skin_choice.get(), '白蓝（默认）')
        self.assertEqual(app.theme, 'light')
        self.assertEqual(app.neutral_choice.get(), '冷灰')
        self.assertEqual(tuple(channel >> 8 for channel in root.winfo_rgb(COLORS['selected_bg'])), (232, 236, 241))
        app.neutral_choice.set('跟随当前配色')
        app.neutral_picker.event_generate('<<ComboboxSelected>>')
        self.assertEqual(app.sessions.get('client_neutral'), 'default')
        self.assertEqual(app.accent_choice.get(), '紫色')
        self.assertNotIn('selected_hover', COLORS)
        self.assertEqual(app.current_page, 2)
        self.assertEqual(panel.category, 'appearance')
        self.assertEqual(app.session_id, session)
        self.assertIs(app.input, draft)
        self.assertEqual(draft.get('1.0', 'end-1c'), '换色后继续写')
        self.assertEqual(draft.index('insert'), '1.4')
        self.assertFalse(callback_errors, callback_errors)


class ClientSettingsTests(unittest.TestCase):
    def test_native_settings(self):
        self.run_native('runTest')

    def test_native_live_skin(self):
        self.run_native('test_live_skin')

    def run_native(self, test_method):
        with tempfile.TemporaryDirectory(prefix='ui-settings-', dir=ROOT / 'development') as scratch:
            env = dict(os.environ, AI_TRAINING_DATA=scratch)
            executable = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
            code = ('import sys, unittest; from pathlib import Path; '
                    'sys.path.insert(0, str(Path("development/tests").resolve())); '
                    'from test_client_settings import NativeSettingsScenario; '
                    f'result = unittest.TextTestRunner(verbosity=2).run(NativeSettingsScenario({test_method!r})); '
                    'sys.exit(not result.wasSuccessful())')
            result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ClientSettingsTests)


if __name__ == '__main__':
    unittest.main()
