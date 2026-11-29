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
    app.plugins_button.invoke()
    scenario.update()
    center = app.plugins_panel
    test.assertEqual(app.current_page, 4)
    test.assertEqual(center.active_tab, 'installed')
    test.assertTrue(center.tabs['connectors'].winfo_viewable())
    center.query.set('网页')
    scenario.update()
    test.assertGreater(len(center.area.body.winfo_children()), 0)
    center.query.set('')
    center.tabs['connectors'].invoke()
    scenario.update()
    panel = center.connectors
    panel.add.invoke()
    panel.name.set('本地资料')
    panel.url.set('http://127.0.0.1:9123/mcp')
    panel.save.invoke()
    test.assertFalse(active_connectors(app.sessions))
    with patch('plugin_connectors_panel.probe', return_value={}) as probe:
        panel.row_actions[1].invoke()
        scenario.wait_for(lambda: not app.busy)
        test.assertIn('测试通过', panel.notice.get())
        test.assertEqual(probe.call_args.kwargs['mcp_servers'][0]['url'], 'http://127.0.0.1:9123/mcp')
    with patch('plugin_connectors_panel.messagebox.askyesno', return_value=True):
        panel.row_actions[2].invoke()
    test.assertEqual(len(active_connectors(app.sessions)), 1)
    panel.row_actions[2].invoke()
    test.assertFalse(active_connectors(app.sessions))
    center.tabs['discover'].invoke()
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
    scenario.update()
    test.assertIn(first, search.rows)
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
