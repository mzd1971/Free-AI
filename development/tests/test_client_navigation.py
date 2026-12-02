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


class NativeWorkspaceShellScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk

        from client_app import ClientApp
        from ui_kit import CLIENT_SKINS, RoundedFrame, set_text_size

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        workspace = Path(os.environ['AI_TRAINING_DATA']) / 'workspace'
        workspace.mkdir()
        identity = app.sessions.create()
        app.sessions.set_project_settings(identity, {'enabled': True, 'workspace': str(workspace)})
        app.sessions.append(identity, 'user', '检查当前项目的窗口布局')
        app.sessions.append(identity, 'assistant', '保留原来的工具和草稿。')
        app.choose_session(identity)
        draft = '还没发送的窗口布局意见'
        app.input.insert('1.0', draft)
        transcript = app.transcript.get('1.0', 'end-1c')

        shell, header, rule, host, editor = (app.workspace_shell, app.header, app.workspace_header_rule,
                                              app.host, app.input)
        self.assertIsInstance(shell, RoundedFrame)
        self.assertIs(shell.master, app.main)
        for component in (header, rule, host):
            self.assertIs(component.master, shell.body)
        self.assertFalse(root.overrideredirect())

        def box(widget):
            x, y = widget.winfo_rootx(), widget.winfo_rooty()
            return x, y, x + widget.winfo_width(), y + widget.winfo_height()

        def assert_inside(widget, container):
            self.assertTrue(widget.winfo_viewable())
            left, top, right, bottom = box(widget)
            outer_left, outer_top, outer_right, outer_bottom = box(container)
            self.assertGreaterEqual(left, outer_left)
            self.assertGreaterEqual(top, outer_top)
            self.assertLessEqual(right, outer_right)
            self.assertLessEqual(bottom, outer_bottom)

        sizes = ((app.px(1440), app.px(900), 'normal'), (*root.minsize(), 'extra_large'))
        root.deiconify()
        for width, height, text_size in sizes:
            with self.subTest(width=width, height=height, text_size=text_size):
                set_text_size(root, text_size)
                app.apply_text_layout()
                root.geometry(f'{width}x{height}+9000+9000')
                root.update()
                assert_inside(shell, app.main)
                left, top, right, bottom = box(shell)
                outer_left, outer_top, outer_right, outer_bottom = box(app.main)
                insets = (left - outer_left, top - outer_top, outer_right - right, outer_bottom - bottom)
                self.assertTrue(all(0 < inset <= app.px(24) for inset in insets), insets)
                self.assertLessEqual(header.winfo_height(),
                                     max(app.px(46), app.sidebar_button.winfo_reqheight() + app.px(12)))
                self.assertLessEqual(box(header)[3], box(rule)[1])
                self.assertLessEqual(box(rule)[3], box(host)[1])
                self.assertLessEqual(rule.winfo_height(), app.px(2))
                for button in (app.sidebar_button, app.details_button):
                    assert_inside(button, header)
                assert_inside(editor, host)
                assert_inside(app.send_button, host)

                sidebar_was_open = bool(app.sidebar.winfo_manager())
                app.sidebar_button.invoke()
                root.update()
                self.assertEqual(bool(app.sidebar.winfo_manager()), not sidebar_was_open)
                app.sidebar_button.invoke()
                root.update()
                self.assertEqual(bool(app.sidebar.winfo_manager()), sidebar_was_open)

                if app.project_summary.winfo_manager():
                    app.details_button.invoke()
                    root.update()
                self.assertFalse(app.project_summary.winfo_viewable())
                app.details_button.invoke()
                root.update()
                self.assertTrue(app.project_summary.winfo_viewable())
                if app._project_drawer:
                    self.assertLessEqual(box(app.project_summary)[3], box(app.composer)[1])
                assert_inside(app.send_button, host)

                app.select_page(2)
                root.update()
                assert_inside(app.back_to_chat_button, header)
                app.back_to_chat_button.invoke()
                root.update()
                self.assertEqual(app.current_page, 0)
                self.assertFalse(app.back_to_chat_button.winfo_manager())

        colors = []
        for theme in ('light', 'dark'):
            app.skin_choice.set(next(name for name, key in CLIENT_SKINS.items() if key == theme))
            app.save_skin()
            root.update()
            self.assertEqual(app.theme, theme)
            self.assertEqual((app.workspace_shell, app.header, app.workspace_header_rule, app.host, app.input),
                             (shell, header, rule, host, editor))
            colors.append((shell.color, header.cget('bg'), rule.cget('bg')))
            self.assertEqual(app.session_id, identity)
            self.assertEqual(editor.get('1.0', 'end-1c'), draft)
            self.assertEqual(app.transcript.get('1.0', 'end-1c'), transcript)
            assert_inside(app.send_button, host)
        for light_color, dark_color in zip(*colors):
            self.assertNotEqual(light_color, dark_color)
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

        app.input.insert('end-1c', '，正在编辑')
        app.input.mark_set('insert', '1.2')
        loaded_history = app.history
        with patch.object(app, 'load_conversation', wraps=app.load_conversation) as reload_chat:
            app.sidebar.rows[archived].invoke()
            root.update()
            self.assertIsNotNone(app.transcript.dlineinfo(start))

            next_marker = '后续更新 12'
            search = app.session_search_button.invoke()
            search.query.set(next_marker)
            wait_for(root, lambda: tuple(search.rows) == (archived,))
            search.rows[archived].invoke()
            wait_for(root, lambda: len(hit := app.transcript.tag_ranges('search-hit')) == 2
                     and app.transcript.get(*hit) == next_marker)
            self.assertIsNotNone(app.transcript.dlineinfo(app.transcript.tag_ranges('search-hit')[0]))
            reload_chat.assert_not_called()
        self.assertIs(app.history, loaded_history)
        self.assertEqual(app.input.index('insert'), '1.2')
        self.assertEqual(app.input.get('1.0', 'end-1c'), '归档对话的草稿，正在编辑')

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
        self.assertEqual(set(menu.rows), {'rename', 'pin', 'unread', 'archive'})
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


class NativeConversationHistoryScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk

        from app_state import DEFAULT_AI_ID, Sessions
        from client_app import ClientApp
        from ui_kit import set_text_size

        sessions = Sessions(Path(os.environ['AI_TRAINING_DATA']))
        other_agent = sessions.create_ai('另一位助手')['id']

        def seed(name, owner=DEFAULT_AI_ID):
            identity = sessions.create(owner)
            sessions.append(identity, 'user', f'查看{name}会话')
            sessions.append(identity, 'assistant', f'{name}会话的搜索命中')
            sessions.save_draft(identity, f'{name}草稿', agent_id=owner)
            return identity

        first, second, third, alternate = (seed(name) for name in ('甲', '乙', '丙', '丁'))
        other_first, other_second = (seed(name, other_agent) for name in ('另一甲', '另一乙'))
        sessions.set_many({f'client_ai_session:{DEFAULT_AI_ID}': first,
                           f'client_ai_session:{other_agent}': other_first})

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        app.memory_automation.dispose()
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(error)
        root.geometry(f'{app.px(1080)}x{app.px(720)}+9000+9000')
        root.deiconify()
        root.update()
        back, forward = app.chat_back_button, app.chat_forward_button

        def check_chat(identity, draft=None):
            root.update()
            self.assertEqual(app.current_page, 0)
            self.assertEqual(app.session_id, identity)
            if draft is not None:
                self.assertEqual(app.input.get('1.0', 'end-1c'), draft)

        def check_buttons(can_back, can_forward):
            for button, enabled in ((back, can_back), (forward, can_forward)):
                parent = button.master
                while parent is not None and parent is not app.header:
                    parent = parent.master
                self.assertIs(parent, app.header)
                self.assertTrue(button.winfo_viewable())
                self.assertEqual(button.cget('state'), 'normal' if enabled else 'disabled')

        def press(button, identity, draft=None):
            button.invoke()
            check_chat(identity, draft)

        check_chat(first, '甲草稿')
        self.assertFalse(back.winfo_viewable())
        self.assertFalse(forward.winfo_viewable())
        self.assertFalse(app.navigate_conversation())
        self.assertFalse(app.navigate_conversation(forward=True))

        app.sidebar.rows[second].invoke()
        check_chat(second, '乙草稿')
        check_buttons(True, False)
        app.input.insert('end-1c', '\n还没发送的补充')
        second_draft = '乙草稿\n还没发送的补充'
        app.sidebar.rows[third].invoke()
        check_chat(third, '丙草稿')
        press(back, second, second_draft)
        check_buttons(True, True)
        min_width, min_height = root.minsize()
        root.geometry(f'{min_width}x{min_height}+9000+9000')
        set_text_size(root, 'extra_large')
        root.update()
        self.assertLessEqual(back.winfo_rootx() + back.winfo_width(), forward.winfo_rootx())
        self.assertLessEqual(forward.winfo_rootx() + forward.winfo_width(), app.header_title.winfo_rootx())

        app.choose_session(second, message_index=1, message_query='乙会话的搜索命中')
        wait_for(root, lambda: bool(app.transcript.tag_ranges('search-hit')))
        self.assertEqual(app.transcript.get(*app.transcript.tag_ranges('search-hit')), '乙会话的搜索命中')
        check_chat(second, second_draft)
        check_buttons(True, True)
        self.assertTrue(app.navigate_conversation(forward=True))
        check_chat(third, '丙草稿')
        check_buttons(True, False)

        app.busy = True
        try:
            app._sync_task_controls()
            check_buttons(False, False)
            self.assertFalse(app.navigate_conversation())
            check_chat(third, '丙草稿')
        finally:
            app.busy = False
            app._sync_task_controls()
        with patch.object(app, 'flush_draft', return_value=False):
            self.assertFalse(app.navigate_conversation())
            check_chat(third, '丙草稿')
            check_buttons(True, False)
        press(back, second, second_draft)
        press(back, first, '甲草稿')
        check_buttons(False, True)
        press(forward, second, second_draft)

        app.select_page(2)
        root.update()
        self.assertTrue(app.back_to_chat_button.winfo_viewable())
        app.back_to_chat_button.invoke()
        check_chat(second, second_draft)
        check_buttons(True, True)
        app.choose_session(alternate)
        check_chat(alternate, '丁草稿')
        check_buttons(True, False)
        self.assertFalse(app.navigate_conversation(forward=True))
        press(back, second, second_draft)
        press(forward, alternate, '丁草稿')

        app.new_conversation()
        check_chat(None, '')
        app.input.insert('1.0', '还没提交的新对话草稿')
        press(back, alternate, '丁草稿')
        press(forward, None, '还没提交的新对话草稿')
        press(back, alternate, '丁草稿')

        self.assertTrue(app.select_ai(other_agent))
        check_chat(other_first, '另一甲草稿')
        self.assertFalse(back.winfo_viewable())
        self.assertFalse(forward.winfo_viewable())
        app.choose_session(other_second)
        check_chat(other_second, '另一乙草稿')
        press(back, other_first, '另一甲草稿')
        check_buttons(False, True)
        self.assertTrue(app.select_ai(DEFAULT_AI_ID))
        check_chat(alternate, '丁草稿')
        check_buttons(True, True)
        press(back, second, second_draft)
        self.assertTrue(app.select_ai(other_agent))
        check_chat(other_first, '另一甲草稿')
        press(forward, other_second, '另一乙草稿')
        # A task notification may open a different chat of another AI directly.
        self.assertTrue(app.select_ai(DEFAULT_AI_ID))
        app.choose_session(other_first)
        check_chat(other_first, '另一甲草稿')
        press(back, other_second, '另一乙草稿')
        press(forward, other_first, '另一甲草稿')
        self.assertFalse(errors, errors)


class NativeUnreadChatsScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk

        from app_state import Sessions
        from client_app import ClientApp

        sessions = Sessions(Path(os.environ['AI_TRAINING_DATA']))
        first, second, third = (sessions.create() for _ in range(3))
        for identity, title in ((first, '甲项目'), (second, '乙项目'), (third, '丙项目')):
            sessions.append(identity, 'user', title)
        sessions.set('client_ai_session:freeai', first)

        def open_client():
            root = tk.Tk()
            root.withdraw()
            app = ClientApp(root)
            app.memory_automation.dispose()
            self.addCleanup(lambda: None if app._closing else app.close())
            root.report_callback_exception = lambda kind, error, trace: errors.append(error)
            width, height = root.minsize()
            root.geometry(f'{width}x{height}+45+55')
            root.deiconify()
            root.update()
            root.focus_force()
            return app

        def press(key, state):
            app.input.focus_force()
            app.root.update()
            app.input.event_generate(f'<KeyPress-{key}>', state=state)
            app.root.update()

        def unread_action(identity, caption):
            app.sidebar.show_chat_actions(app.sidebar.rows[identity], identity)
            app.root.update()
            row = app.root._free_ai_popover.rows['unread']
            self.assertEqual(row.option.title, caption)
            row.invoke()
            app.root.update()

        errors = []
        app = open_client()
        row = app.sidebar.rows[first]
        app.input.insert('1.0', '未发送的项目草稿')
        press('U', 0x5)
        self.assertEqual(app._unread_sessions, (first,))
        self.assertIs(app.sidebar.rows[first], row)
        self.assertTrue(row.find_withtag('unread-dot'))
        self.assertFalse(app.open_next_unread_chat())
        app.close()

        app = open_client()
        self.assertEqual(app.session_id, first)
        self.assertEqual(app._unread_sessions, (first,))
        self.assertEqual(app.input.get('1.0', 'end-1c'), '未发送的项目草稿')
        unread_action(second, '标为未读')
        unread_action(third, '标为未读')
        self.assertEqual(app._unread_sessions, (first, second, third))
        app.toggle_activity_view()
        app.root.update()
        for identity in (first, second, third):
            self.assertEqual(app.sidebar._row_groups[identity], ('activity-priority',))
            self.assertTrue(app.sidebar.rows[identity].find_withtag('unread-dot'))

        with patch.object(app, 'flush_draft', return_value=False):
            self.assertFalse(app.open_next_unread_chat())
        self.assertEqual(app.session_id, first)
        self.assertEqual(app._unread_sessions, (first, second, third))

        press('a', 0x20004)
        self.assertEqual(app.session_id, second)
        self.assertEqual(app._unread_sessions, (first, third))
        self.assertFalse(app.sidebar.rows[second].find_withtag('unread-dot'))
        app.show_sidebar_more()
        app.root.update()
        app.root._free_ai_popover.rows['next-unread'].invoke()
        app.root.update()
        self.assertEqual(app.session_id, first)
        self.assertEqual(app._unread_sessions, (third,))
        self.assertEqual(app.input.get('1.0', 'end-1c'), '未发送的项目草稿')

        app.choose_session(third)
        app.root.update()
        self.assertEqual(app._unread_sessions, ())
        self.assertNotIn('activity-priority', app.sidebar.section_headers)

        press('U', 0x5)
        unread_action(third, '标为已读')
        self.assertEqual(app._unread_sessions, ())
        self.assertFalse(errors, errors)


class NavigationTests(unittest.TestCase):
    def test_unread_chats_keep_drafts_and_support_keyboard_review(self):
        self.run_native('NativeUnreadChatsScenario')

    def test_chat_history_back_forward_keeps_drafts_and_identity(self):
        self.run_native('NativeConversationHistoryScenario')

    def test_workspace_shell_keeps_controls_reachable_and_preserves_draft_on_theme_change(self):
        self.run_native('NativeWorkspaceShellScenario')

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
        with tempfile.TemporaryDirectory(prefix='navigation-', dir=ROOT / 'development') as data:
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
