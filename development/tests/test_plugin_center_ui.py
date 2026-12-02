"""Drive the native plugin and workspace navigation with disposable app data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_project_ui import BUNDLED_PYTHON, ROOT


def exercise(test):
    from harness_connectors import active_connectors
    from harness_settings import load_preferences
    from test_ai_identity_ui import NativeAIIdentityScenario
    from ui_kit import set_text_size

    scenario = NativeAIIdentityScenario()
    test.addCleanup(scenario.doCleanups)
    scenario.setUp()
    app, root = scenario.app, scenario.root
    width, height = root.minsize()
    root.geometry(f'{width}x{height}+0+0')
    set_text_size(root, 'extra_large')
    first = app.sessions.create(app.ai_id)
    app.sessions.append(first, 'user', '原先的工作区任务')
    app.choose_session(first)
    scenario.put(app.input, '这段草稿还没发出')
    with patch('socket.create_connection', side_effect=AssertionError('Opening plugins must stay offline')) as connection:
        app.plugins_button.invoke()
        scenario.update()
        connection.assert_not_called()
    scenario.update()
    center = app.plugins_panel
    settings = app.settings_panel
    test.assertEqual(app.current_page, 2)
    test.assertEqual(settings.category, 'plugins')
    test.assertTrue(settings.navigation.winfo_viewable())
    test.assertTrue(center.winfo_viewable())
    test.assertEqual(center.active_tab, 'installed')
    group, common = center._installed[0]
    test.assertEqual(group, '常用')
    test.assertEqual(tuple(plugin.key for plugin in common), ('models', 'web', 'skills', 'office-authoring'))
    test.assertTrue(app.project.assistant_enabled.get())
    test.assertTrue(app.project.allow_web.get())
    test.assertTrue(center.tabs['connectors'].winfo_viewable())
    test.assertGreater(center.search_entry.winfo_width(), 50)
    test.assertTrue(center.tabs['discover'].winfo_viewable())
    center.query.set('Ollama')
    scenario.update()
    with patch('socket.create_connection', side_effect=AssertionError('Selecting a preset must stay offline')) as connection:
        panel = app.open_plugin_action('local-model-services', anchor=center.search_entry)
        test.assertEqual(tuple(panel.rows), ('lmstudio', 'ollama', 'jan'))
        panel.rows['ollama'].invoke()
        connection.assert_not_called()
    test.assertEqual(settings.category, 'models')
    test.assertEqual(app.api_panel.base_url.get(), 'http://127.0.0.1:11434/v1')
    test.assertEqual(app.api_panel.model.get(), '')
    test.assertNotEqual(app.api_settings.public()['base_url'], app.api_panel.base_url.get())
    app.open_plugin_action('skills')
    test.assertEqual(settings.category, 'skills')
    library = settings.skills_library
    test.assertTrue(library.import_button.winfo_manager())
    folder = app.sessions.path.parent / 'summarize-notes'
    folder.mkdir()
    skill_path = folder / 'SKILL.md'
    skill_path.write_text('---\nname: summarize-notes\ndescription: 整理项目笔记\n---\n先提取结论，再给出行动项。\n',
                          encoding='utf-8')
    with patch('skill_library_panel.filedialog.askopenfilename', return_value=str(skill_path)):
        library.import_button.invoke()
    scenario.update()
    test.assertTrue(library.preview.opened)
    test.assertIn('先提取结论', library.preview.document.get('1.0', 'end-1c'))
    identity = 'imported:summarize-notes'
    test.assertNotIn(identity, library.visible_ids)
    library.preview.commit_button.invoke()
    library.query.set('整理项目笔记')
    scenario.update()
    test.assertIn(identity, library.visible_ids)
    library.rows[identity][1].invoke()
    scenario.update()
    test.assertEqual(app.skill.get(), identity)
    test.assertEqual(app.current_page, 0)
    app.open_plugin_action('skills')
    library.preview_skill(identity, library.rows[identity][0])
    with patch('skill_library_panel.messagebox.askyesno', return_value=True):
        library.preview.commit_button.invoke()
    test.assertNotIn(identity, library.visible_ids)
    test.assertEqual(app.skill.get(), 'general')
    app.show_plugins('installed')
    center.query.set('网页')
    scenario.update()
    test.assertGreater(len(center.area.body.winfo_children()), 0)
    center.tabs['connectors'].invoke()
    scenario.update()
    test.assertEqual(center.query.get(), '')
    panel = center.connectors
    panel.add.invoke()
    panel.name.set('本地资料')
    panel.url.set('http://127.0.0.1:9123/mcp')
    panel.save.invoke()
    test.assertFalse(active_connectors(app.sessions))
    center.query.set('没有此连接器')
    test.assertEqual(panel.visible_rows, [])
    center.query.set('本地资料')
    test.assertEqual([row['name'] for row in panel.visible_rows], ['本地资料'])
    scenario.update()
    for action in panel.row_actions:
        test.assertTrue(action.winfo_viewable())
        test.assertLessEqual(action.winfo_rootx() + action.winfo_width(),
                             center.surface.winfo_rootx() + center.surface.winfo_width())
    center.tabs['installed'].invoke()
    test.assertEqual(center.query.get(), '网页')
    center.tabs['connectors'].invoke()
    test.assertEqual(center.query.get(), '本地资料')
    with patch('plugin_connectors_panel.messagebox.askyesno', return_value=False) as confirm:
        panel.row_actions[2].invoke()
        test.assertIn('http://127.0.0.1:9123/mcp', confirm.call_args.args[1])
    test.assertFalse(active_connectors(app.sessions))
    with patch('plugin_connectors_panel.probe_connector', return_value={
            'count': 2, 'more': False, 'checked_at': '2026-11-30T00:00:00+00:00'}) as probe:
        panel.row_actions[1].invoke()
        scenario.wait_for(lambda: not app.busy)
        test.assertIn('发现 2 项工具', panel.notice.get())
        test.assertEqual(probe.call_args.args[0]['url'], 'http://127.0.0.1:9123/mcp')
        test.assertEqual(len(panel.checks), 1)
    with patch('plugin_connectors_panel.messagebox.askyesno', return_value=True):
        panel.row_actions[2].invoke()
    test.assertEqual(len(active_connectors(app.sessions)), 1)
    panel.row_actions[2].invoke()
    test.assertFalse(active_connectors(app.sessions))
    app.open_plugin_action('web')
    test.assertEqual(center.active_tab, 'network')
    test.assertIn('已开启', center.network.current.get())
    center.network.toggle.invoke()
    test.assertIn('已关闭', center.network.current.get())
    test.assertIs(app.sessions.project_settings(first)['allow_web'], False)
    center.network.toggle.invoke()
    test.assertIn('已开启', center.network.current.get())
    test.assertTrue(app.sessions.project_settings(first)['allow_web'])
    center.tabs['discover'].invoke()
    scenario.update()
    test.assertTrue(center.tabs['indexes'].winfo_viewable())
    center.tabs['indexes'].invoke()
    indexes = center.indexes
    indexes.new_url.set('https://example.org/market.json')
    indexes.add.invoke()
    test.assertEqual(indexes.selected.get(), 'https://example.org/market.json')
    with patch('plugin_tools_panel.discover_index', return_value={
        'title': '示例索引', 'rows': [{'name': 'fixture', 'title': '资料', 'description': '', 'version': '1.0.0',
                                    'requires': '*', 'link': ''}],
    }):
        indexes.reload.invoke()
        scenario.wait_for(lambda: not app.busy)
    test.assertIn('示例索引', indexes.notice.get())
    indexes.query.set('没有的条目')
    scenario.update()
    test.assertEqual(len(indexes.area.body.winfo_children()), 1)
    center.tabs['discover'].invoke()
    test.assertEqual(center.active_tab, 'discover')
    settings.query.set('mcp')
    scenario.update()
    test.assertTrue(settings.category_buttons['plugins'].winfo_viewable())
    test.assertFalse(center.winfo_viewable())
    settings.category_buttons['plugins'].invoke()
    scenario.update()
    test.assertIs(app.plugins_panel, center)
    test.assertTrue(center.winfo_viewable())
    test.assertEqual(center.active_tab, 'installed')
    test.assertEqual(center.query.get(), '')
    app.open_plugin_action('harness')
    test.assertEqual(app.current_page, 2)
    test.assertEqual(app.settings_panel.category, 'coding')
    test.assertEqual(load_preferences(app.sessions)['engine'], 'builtin')
    app.back_to_chat_button.invoke()
    scenario.update()
    test.assertEqual(app.current_page, 0)
    test.assertEqual(scenario.draft(), '这段草稿还没发出')
    search = app.session_search_button.invoke()
    test.assertIsNotNone(search)
    search.query.set('原先')
    scenario.wait_for(lambda: first in search.rows)
    search.close()


class PluginCenterUITest(unittest.TestCase):
    def test_native_dsh_navigation_and_connector_controls(self):
        executable = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
        code = ('import sys, unittest; from pathlib import Path; '
                'sys.path.insert(0, str(Path("development/tests").resolve())); '
                'from test_plugin_center_ui import exercise; '
                'test = unittest.FunctionTestCase(lambda: exercise(test)); '
                'sys.exit(not unittest.TextTestRunner(verbosity=2).run(test).wasSuccessful())')
        with tempfile.TemporaryDirectory(prefix='ui-plugin-center-', dir=ROOT / 'development') as scratch:
            result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code], cwd=ROOT,
                                    env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                                    text=True, encoding='utf-8', timeout=50,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
