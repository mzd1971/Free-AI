"""Exercise conversation navigation with native Tk."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def wait_for(root, ready):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        root.update()
        if ready():
            return
        time.sleep(0.01)
    raise AssertionError('异步对话搜索未返回预期结果')


class NativeNavigationScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from client_app import ClientApp
        from ui_kit import FlatButton, set_text_size

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(str(error))
        root.geometry('1080x760+9000+9000')
        root.deiconify()
        root.update()
        identity = app.sessions.create()
        app.load_conversation(identity)
        app.input.insert('1.0', '还没发送的项目要求')
        app.api_panel.model.set('尚未保存的设置')
        transcript = app.transcript.get('1.0', 'end-1c')

        for collapsed in (False, True):
            if bool(app.sidebar.winfo_manager()) == collapsed:
                app.toggle_sidebar()
            for page in (2, 1):
                app.select_page(page)
                if page == 2 and app.settings_panel.navigation.winfo_manager():
                    app.toggle_sidebar()
                set_text_size(root, 'extra_large')
                root.update()
                visible_back = [widget for widget in app.header.winfo_children()
                                if isinstance(widget, FlatButton) and widget.winfo_viewable()
                                and widget.cget('text') == '返回对话']
                self.assertEqual(len(visible_back), 1,
                                 '设置/模型页缺少可见的返回对话入口，折叠菜单后不能直接返回。')
                back = visible_back[0]
                self.assertLessEqual(back.winfo_rootx() + back.winfo_width(),
                                     root.winfo_rootx() + root.winfo_width())
                app.busy = True
                back.invoke()
                root.update()
                self.assertEqual(app.current_page, 0)
                self.assertEqual(app.session_id, identity)
                self.assertEqual(app.input.get('1.0', 'end-1c'), '还没发送的项目要求')
                self.assertEqual(app.transcript.get('1.0', 'end-1c'), transcript)
                self.assertEqual(app.api_panel.model.get(), '尚未保存的设置')
                self.assertTrue(app.busy)
                self.assertFalse(app.generation_cancel.is_set())
                self.assertEqual(bool(app.sidebar.winfo_manager()), not collapsed)
                self.assertFalse(back.winfo_manager())
                app.busy = False
        self.assertFalse(errors, errors)


class NativeRailScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from client_app import ClientApp
        from memory_cache_usage import read_memory_cache
        from ui_kit import FlatButton

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        self.enterContext(patch('ui_popover._monitor_work_area', return_value=(8000, 8000, 15000, 15000)))
        cache = self.enterContext(patch('client_app.read_memory_cache', return_value={
            'used': 4_000_000_000, 'limit': 16_000_000_000, 'available': 8_000_000_000,
        }))
        root.geometry(f'{app.px(940)}x{app.px(710)}+9000+9000')
        root.deiconify()
        root.update()
        rail = app.sidebar_rail
        self.assertEqual(list(rail.buttons), ['home', 'files', 'tasks', 'plugins', 'more'])
        self.assertEqual(rail.buttons['home'].variant, 'selected')
        for button in rail.buttons.values():
            self.assertTrue(button.winfo_viewable())

        app.input.insert('1.0', '保留这条草稿')
        rail.buttons['files'].invoke()
        root.update()
        self.assertTrue(app.project_summary.winfo_viewable())
        self.assertTrue(app._detail_sections.winfo_ismapped())
        app.details_button.invoke()
        self.assertFalse(app.project_summary.winfo_manager())

        rail.buttons['plugins'].invoke()
        root.update()
        self.assertEqual(app.settings_panel.category, 'plugins')
        self.assertEqual(rail.buttons['plugins'].variant, 'selected')
        rail.buttons['more'].invoke()
        root._free_ai_popover.rows['settings'].invoke()
        self.assertEqual(app.settings_panel.category, 'general')
        rail.buttons['home'].invoke()
        self.assertEqual(app.current_page, 0)
        self.assertEqual(app.input.get('1.0', 'end-1c'), '保留这条草稿')
        app.toggle_sidebar()
        self.assertFalse(app.sidebar.winfo_manager())
        self.assertTrue(rail.winfo_viewable())

        identity = app.sessions.create()
        app.sessions.append(identity, 'user', '为项目补一条测试')
        app.sessions.append_project_reply(identity, {'answer': '已验证。'}, str(ROOT), '')
        app.load_conversation(identity)
        with patch.object(app.chat_scroll, 'scroll', wraps=app.chat_scroll.scroll) as scroll:
            rail.buttons['tasks'].invoke()
            task = root._free_ai_popover.rows['task-0']
            self.assertEqual(task.option.title, '为项目补一条测试')
            task.invoke()
            scroll.assert_called_with(str(app.project.cards[-1].frame))

        memory = rail.usage_button.invoke()
        self.assertTrue(memory.opened)
        self.assertEqual(rail.usage_button.itemcget('usage-caption', 'text'), '25%')
        self.assertIn('4.00 GB / 16.00 GB', memory.amount.cget('text'))
        cache.return_value = {'used': 8_000_000_000, 'limit': 16_000_000_000, 'available': 4_000_000_000}
        app._sample_memory_cache()
        self.assertEqual(rail.usage_button.itemcget('usage-caption', 'text'), '50%')
        self.assertIn('50.0%', memory.amount.cget('text'))
        app.set_context_usage(identity, dict(used=1024, limit=4096, unit='tokens', source='测试'))
        context = next(button for button in memory.body.winfo_children() if isinstance(button, FlatButton)).invoke()
        self.assertTrue(context.opened)
        self.assertIn('tokens', context.amount.cget('text'))
        context.close()
        cache.return_value = None
        app._sample_memory_cache()
        self.assertEqual(rail.usage_button.itemcget('usage-caption', 'text'), '—')

        for width in (940, 1440):
            root.geometry(f'{app.px(width)}x{app.px(710)}+9000+9000')
            root.update()
            self.assertEqual(rail.winfo_rootx(), root.winfo_rootx())
            self.assertGreaterEqual(rail.usage_button.winfo_rooty(), rail.buttons['more'].winfo_rooty() + app.px(40))
        if sys.platform == 'win32':
            usage = read_memory_cache()
            self.assertGreater(usage['limit'], 0)
            self.assertLessEqual(usage['used'], usage['limit'])
        self.assertFalse(errors, errors)


class NativeSidebarScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from app_state import Sessions
        from client_app import ClientApp
        from ui_kit import set_text_size

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        # Make the offscreen test window eligible for popovers without moving it on screen.
        self.enterContext(patch('ui_popover._monitor_work_area', return_value=(8000, 8000, 15000, 15000)))
        root.geometry(f'{app.px(940)}x{app.px(700)}+9000+9000')
        root.deiconify()

        workspace = Path(os.environ['AI_TRAINING_DATA']) / '边界测试工程'
        workspace.mkdir()
        project, recent = app.sessions.create(), app.sessions.create()
        app.sessions.set_project_settings(project, {'workspace': str(workspace)})
        app.sessions.append(project, 'user', '这是很长的项目对话标题用于验证窄窗口文字截断')
        app.sessions.append(recent, 'user', '日常对话')
        app.refresh_recent()
        set_text_size(root, 'extra_large')
        root.update()

        sidebar = app.sidebar
        project_row, recent_row = sidebar.rows[project], sidebar.rows[recent]
        header = sidebar.project_headers[str(workspace)]
        project_row.invoke()
        root.update()
        self.assertEqual(app.session_id, project)
        self.assertIs(sidebar.rows[project], project_row)
        self.assertIs(sidebar.rows[recent], recent_row)
        self.assertEqual(project_row.variant, 'selected')
        self.assertTrue(project_row.winfo_viewable())

        header.invoke()
        root.update()
        self.assertFalse(project_row.winfo_viewable())
        self.assertEqual(app.session_id, project)
        header.invoke()
        root.update()
        self.assertTrue(project_row.winfo_viewable())

        app.session_search_button.invoke()
        search = root._free_ai_popover
        search.query.set('日常')
        wait_for(root, lambda: tuple(search.rows) == (recent,))
        self.assertEqual(tuple(search.rows), (recent,))
        search.rows[recent].invoke()
        root.update()
        self.assertEqual(app.session_id, recent)
        self.assertIs(sidebar.rows[recent], recent_row)
        self.assertEqual(recent_row.variant, 'selected')
        self.assertEqual(project_row.variant, 'ghost')

        sidebar.show_chat_actions(recent_row, recent)
        root._free_ai_popover.rows['pin'].invoke()
        root.update()
        self.assertIn('pinned', sidebar.section_headers)
        stored = Sessions(app.sessions.path.parent)
        self.assertTrue(next(row[3] for row in stored.sidebar_rows(app.ai_id) if row[0] == recent))

        sidebar.section_headers['pinned'].invoke()
        root.update()
        self.assertFalse(sidebar.rows[recent].winfo_viewable())
        sidebar.show_chat_actions(sidebar.rows[project], project)
        root._free_ai_popover.rows['pin'].invoke()
        root.update()
        self.assertTrue(sidebar.rows[project].winfo_viewable())
        self.assertTrue(sidebar.rows[recent].winfo_viewable())
        self.assertEqual(app.session_id, recent)
        sidebar.show_chat_actions(sidebar.rows[project], project)
        root._free_ai_popover.rows['pin'].invoke()
        root.update()

        sidebar.show_chat_actions(sidebar.rows[recent], recent)
        root._free_ai_popover.rows['pin'].invoke()
        root.update()
        self.assertNotIn('pinned', sidebar.section_headers)
        self.assertFalse(next(row[3] for row in stored.sidebar_rows(app.ai_id) if row[0] == recent))

        for width in (940, 1440):
            root.geometry(f'{app.px(width)}x{app.px(700)}+9000+9000')
            root.update()
            row = sidebar.rows[project]
            texts = [item for item in row.find_all() if row.type(item) == 'text']
            self.assertTrue(texts)
            left = sidebar.winfo_rootx()
            self.assertGreaterEqual(row.winfo_rootx(), left)
            self.assertLessEqual(row.winfo_rootx() + row.winfo_width(), left + sidebar.winfo_width())
            for item in texts:
                self.assertLessEqual(row.bbox(item)[2], row.winfo_width())

        app.plugins_button.invoke()
        self.assertEqual(app.current_page, 2)
        self.assertEqual(app.settings_panel.category, 'plugins')
        app.back_to_chat_button.invoke()
        app.new_chat_button.invoke()
        self.assertEqual(app.current_page, 0)
        self.assertIsNone(app.session_id)

        app.sessions.set_session_pinned(recent, True, agent_id=app.ai_id)
        newer = [app.sessions.create() for _ in range(50)]
        app.refresh_recent()
        root.update()
        history_canvas = sidebar.history.canvas
        sidebar.rows[recent].event_generate('<MouseWheel>', delta=-360)
        root.update()
        scroll_position = history_canvas.yview()
        self.assertGreater(scroll_position[0], 0)
        target = sidebar.rows[newer[-6]]
        target.invoke()
        root.update()
        self.assertEqual(app.session_id, newer[-6])
        self.assertIs(sidebar.rows[newer[-6]], target)
        self.assertEqual(history_canvas.yview(), scroll_position)

        history_canvas.yview_moveto(0)
        root.update()
        sidebar.show_chat_actions(sidebar.rows[recent], recent)
        root._free_ai_popover.rows['pin'].invoke()
        root.update()
        self.assertNotIn(recent, sidebar.rows)
        self.assertFalse(errors, errors)


class NativeChatSearchScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from client_app import ClientApp

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        self.enterContext(patch('ui_popover._monitor_work_area', return_value=(8000, 8000, 15000, 15000)))
        root.geometry('1080x700+9000+9000')
        root.deiconify()

        source_folder = Path(os.environ['AI_TRAINING_DATA']) / '历史工程'
        source_folder.mkdir()
        archived = app.sessions.create()
        app.sessions.set_project_settings(archived, {'workspace': str(source_folder)})
        app.sessions.append(archived, 'user', '上月的连接排查')
        marker = 'ECONN-甲-812'
        app.sessions.append(archived, 'assistant', f'这次测试确认了唯一的故障标记 {marker}。')
        for index in range(22):
            app.sessions.append(archived, 'user', f'后续更新 {index + 1}\n补充另一条排查线索。\n继续核对配置。')
            app.sessions.append(archived, 'assistant', '记录了这次排查的结果。\n下次可以继续查看。')
        app.sessions.save_draft(archived, '归档对话的草稿')
        active = [app.sessions.create() for _ in range(51)][-1]
        other_ai = app.sessions.create_ai('另一位助手')['id']
        private = app.sessions.create(agent_id=other_ai)
        app.sessions.append(private, 'user', f'另一个 AI 中也记录了 {marker}。')

        self.assertTrue(app.load_conversation(active))
        app.input.insert('1.0', '切换前还没发出去')
        attachment = str(source_folder / 'fixture.png')
        app.image_path = attachment
        app._refresh_draft_attachments()
        root.update()
        self.assertNotIn(archived, dict(app.recent_rows))

        search = app.session_search_button.invoke()
        self.assertTrue(search.opened)
        search.query.set('历史工程')
        wait_for(root, lambda: tuple(search.rows) == (archived,))
        folder_result = search.rows[archived]
        search.query.set(marker.casefold())
        wait_for(root, lambda: tuple(search.rows) == (archived,) and search.rows[archived] is not folder_result)
        search.rows[archived].invoke()
        wait_for(root, lambda: bool(app.transcript.tag_ranges('search-hit')))

        self.assertFalse(search.opened)
        self.assertEqual(app.session_id, archived)
        self.assertEqual(app.input.get('1.0', 'end-1c'), '归档对话的草稿')
        self.assertEqual(app.sessions.draft(active)[:2], ('切换前还没发出去', attachment))
        start, end = app.transcript.tag_ranges('search-hit')[:2]
        self.assertIn(marker, app.transcript.get(start, end))
        self.assertIsNotNone(app.transcript.dlineinfo(start))
        self.assertLess(app.transcript.yview()[1], 1.0)

        app.choose_session(active)
        root.update()
        self.assertFalse(app.transcript.tag_ranges('search-hit'))
        self.assertEqual(app.input.get('1.0', 'end-1c'), '切换前还没发出去')
        self.assertEqual(app.image_path, attachment)
        self.assertFalse(errors, errors)


class NativeChatOrganizationScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from client_app import ClientApp

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        root.geometry('1080x700+45+55')
        root.deiconify()
        root.update()
        root.focus_force()

        identity, other = app.sessions.create(), app.sessions.create()
        original_title = '旧标题'
        new_title = '接口恢复与验证'
        phrase = '连接重试标记'
        draft = '下一步还没有发送'
        app.sessions.append(identity, 'user', original_title)
        app.sessions.append(identity, 'assistant', f'正文保存了{phrase}。')
        messages = app.sessions.messages(identity)
        app.sessions.set_session_pinned(identity, True, agent_id=app.ai_id)
        app.choose_session(identity)
        app.input.insert('1.0', draft)
        root.update()

        sidebar = app.sidebar
        menu = sidebar.show_chat_actions(sidebar.rows[identity], identity)
        self.assertEqual(set(menu.rows), {'rename', 'pin', 'archive'})
        menu.rows['rename'].invoke()
        root.update()
        rename = root._free_ai_popover
        self.assertEqual(rename.title_label.cget('text'), '重命名对话')
        self.assertEqual(rename.title_var.get(), original_title)
        rename.title_var.set('  ')
        rename.save_button.invoke()
        root.update()
        self.assertTrue(rename.opened)
        self.assertEqual(app.page_title.get(), original_title)
        rename.title_var.set(new_title)
        rename.save_button.invoke()
        root.update()
        self.assertFalse(rename.opened)
        self.assertEqual(app.page_title.get(), new_title)
        self.assertEqual(sidebar.rows[identity].cget('text'), new_title)

        menu = sidebar.show_chat_actions(sidebar.rows[identity], identity)
        menu.rows['archive'].invoke()
        root.update()
        self.assertIn('archived', sidebar.section_headers)
        self.assertNotIn('pinned', sidebar.section_headers)
        self.assertNotIn(identity, sidebar.rows)
        self.assertNotIn(identity, dict(app.recent_rows))
        self.assertEqual(app.session_id, identity)
        self.assertEqual(app.page_title.get(), new_title)
        self.assertTrue(app._archive_badge.winfo_viewable())
        self.assertEqual(app.input.get('1.0', 'end-1c'), draft)
        self.assertEqual(app.sessions.messages(identity), messages)

        app.choose_session(other)
        root.update()
        search = app.session_search_button.invoke()
        self.assertTrue(search.opened)
        search.query.set(phrase)
        wait_for(root, lambda: tuple(search.rows) == (identity,))
        self.assertIn('已归档', search.rows[identity].option.status)
        search.rows[identity].invoke()
        wait_for(root, lambda: bool(app.transcript.tag_ranges('search-hit')))
        self.assertEqual(app.session_id, identity)
        self.assertEqual(app.page_title.get(), new_title)
        self.assertEqual(app.input.get('1.0', 'end-1c'), draft)

        if identity not in sidebar.rows:
            sidebar.section_headers['archived'].invoke()
            root.update()
        self.assertTrue(sidebar.rows[identity].winfo_viewable())
        menu = sidebar.show_chat_actions(sidebar.rows[identity], identity)
        self.assertEqual(set(menu.rows), {'rename', 'restore'})
        menu.rows['restore'].invoke()
        root.update()
        self.assertNotIn('archived', sidebar.section_headers)
        self.assertIn('pinned', sidebar.section_headers)
        self.assertFalse(app._archive_badge.winfo_viewable())
        self.assertTrue(sidebar.rows[identity].winfo_viewable())
        self.assertEqual(dict(app.recent_rows)[identity], new_title)
        self.assertEqual(app.input.get('1.0', 'end-1c'), draft)
        self.assertEqual(app.sessions.messages(identity), messages)
        self.assertFalse(errors, errors)


class NativeActivityViewScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from datetime import datetime, timedelta, timezone
        from threading import Event

        from client_app import ClientApp
        from conversation_sidebar import ACTIVITY_VIEW_KEY

        root = tk.Tk()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        app.memory_automation.dispose()
        sidebar = app.sidebar
        root.geometry('940x680+45+55')
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        recent, previous, priority, archived = (app.sessions.create() for _ in range(4))
        for identity, title in ((recent, '核对今天的报告'), (previous, '整理昨天的记录'),
                                (priority, '工作区计划'), (archived, '已归档草稿')):
            app.sessions.append(identity, 'user', title)
        app.sessions.append(priority, 'assistant', '先保存报告，再逐项验证。')
        app.sessions.set_project_settings(priority, {'workspace': str(ROOT / 'development')})
        app.sessions.set_session_pinned(priority, True)
        app.sessions.set_session_archived(archived, True)
        other_ai = app.sessions.create_ai('另一个助手')['id']
        other = app.sessions.create(other_ai)
        app.sessions.append(other, 'user', '独立身份的对话')
        now = datetime.now(timezone.utc)
        yesterday = (now - timedelta(days=1)).isoformat()
        with app.sessions.connect() as db:
            db.execute('UPDATE sessions SET updated=? WHERE id=?', (yesterday, previous))

        app.choose_session(recent)
        app.input.insert('1.0', '还没有发送的消息')
        root.update()
        self.assertFalse(sidebar.activity_view)
        sidebar.activity_button.invoke()
        root.update()
        self.assertTrue(sidebar.activity_view)
        self.assertIs(app.sessions.get(ACTIVITY_VIEW_KEY), True)
        self.assertEqual(set(sidebar.rows), {recent, previous, priority})
        self.assertNotIn(other, sidebar.rows)
        self.assertEqual([item.cget('text') for item in sidebar.section_headers.values()], ['优先事项', '今天', '昨天'])
        self.assertEqual(sidebar.rows[priority].workspace, 'development')
        self.assertEqual(sidebar.rows[priority].excerpt, '先保存报告，再逐项验证。')
        self.assertEqual(sidebar.rows[recent].variant, 'selected')
        self.assertEqual(app.input.get('1.0', 'end-1c'), '还没有发送的消息')

        app.input.focus_force()
        root.update()
        app.input.event_generate('<KeyPress-u>', state=0x20004)
        root.update()
        self.assertFalse(sidebar.activity_view)
        self.assertIs(app.sessions.get(ACTIVITY_VIEW_KEY), False)
        self.assertIn('pinned', sidebar.section_headers)
        self.assertEqual(app.input.get('1.0', 'end-1c'), '还没有发送的消息')

        sidebar.activity_button.invoke()
        app.project.assistant_enabled.set(False)
        app.backend, app.selected_model = 'local', 'text-default'
        release = Event()

        def reply(*args, **kwargs):
            release.wait(5)
            return {'answer': '报告已经核对。'}

        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=reply):
            try:
                self.assertTrue(app.send_chat())
                root.update()
                self.assertTrue(app.busy)
                self.assertTrue(sidebar.rows[recent].running)
                self.assertEqual(sidebar._row_groups[recent], ('activity-priority',))
                self.assertEqual(list(sidebar.rows)[:2], [recent, priority])
            finally:
                release.set()
            wait_for(root, lambda: not app.busy)
        self.assertFalse(sidebar.rows[recent].running)
        self.assertEqual(sidebar.rows[recent].excerpt, '报告已经核对。')
        self.assertNotEqual(sidebar._row_groups[recent], ('activity-priority',))
        self.assertEqual(app.session_id, recent)
        self.assertFalse(errors, errors)


class NavigationTests(unittest.TestCase):
    def test_rail_opens_current_content_and_updates_memory_cache(self):
        self.run_native('NativeRailScenario')

    def test_return_from_settings_keeps_conversation_and_draft(self):
        self.run_native('NativeNavigationScenario')

    def test_sidebar_groups_pin_search_and_resize(self):
        self.run_native('NativeSidebarScenario')

    def test_search_jumps_to_a_message_outside_recent_history_and_keeps_drafts(self):
        self.run_native('NativeChatSearchScenario')

    def test_rename_archive_and_restore_keep_chat_state(self):
        self.run_native('NativeChatOrganizationScenario')

    def test_activity_view_dates_preview_keyboard_and_running_state(self):
        self.run_native('NativeActivityViewScenario')

    def run_native(self, scenario):
        with tempfile.TemporaryDirectory(prefix='navigation-', dir=ROOT / 'development/tmp') as data:
            executable = ROOT / 'runtime/python/python.exe'
            code = ('import sys, unittest; sys.path.insert(0,"development/tests"); '
                    f'from test_client_navigation import {scenario}; '
                    f'r=unittest.TextTestRunner(verbosity=2).run({scenario}()); '
                    'sys.exit(not r.wasSuccessful())')
            result = subprocess.run([str(executable), '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=data),
                capture_output=True, text=True, encoding='utf-8', timeout=35)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(NavigationTests)


if __name__ == '__main__':
    unittest.main()
