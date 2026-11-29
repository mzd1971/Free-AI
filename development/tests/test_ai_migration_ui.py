"""Exercise the native migration controls against isolated client storage."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_project_ui import BUNDLED_PYTHON, ROOT


def run_native_scenario(test):
    import tkinter as tk

    from ai_migration_panel import AIMigrationDialog
    from test_ai_identity_ui import NativeAIIdentityScenario
    from ui_kit import FlatButton, set_text_size

    scenario = NativeAIIdentityScenario()
    test.addCleanup(scenario.doCleanups)
    scenario.setUp()
    app, root = scenario.app, scenario.root
    identity = scenario.create_ai('红亭', '一起研究潮位。')
    chat = app.sessions.create(identity)
    app.sessions.append(chat, 'user', '下周去灯塔看潮。')
    app.sessions.append(chat, 'assistant', '在灯塔碰面。')

    workspace = Path(os.environ['AI_TRAINING_DATA'])
    source_a, source_b, target_a, target_b = [workspace / name for name in ('原甲', '原乙', '现甲', '现乙')]
    for folder in (source_a, source_b, target_a, target_b):
        folder.mkdir()
    app.personal_memory.save_user('项目甲', '蓝色图例', agent_id=identity, scope='project', workspace=source_a)
    app.personal_memory.save_user('项目乙', '灰色背景', agent_id=identity, scope='project', workspace=source_b)

    def open_migration():
        identity_panel = scenario.identities()
        identity_panel.migration_button.invoke()
        scenario.update()
        dialog, = (child for child in root.winfo_children() if isinstance(child, AIMigrationDialog))
        test.assertTrue(dialog.winfo_viewable())
        test.assertFalse(identity_panel.opened)
        return dialog

    def texts(widget):
        return ([widget.cget('text')] if isinstance(widget, tk.Label) else []) + [
            value for child in widget.winfo_children() for value in texts(child)]

    bundle_path = workspace / '红亭.freeai.json'
    dialog = open_migration()
    test.assertIn('2 条消息', texts(dialog.body))
    test.assertTrue({'文字对话', '记忆', '共同经历', '修订历史'} <= set(texts(dialog.body)))
    test.assertEqual(dialog.action.cget('state'), 'normal', dialog.notice.get())
    test.assertFalse(bundle_path.exists())
    with patch('ai_migration_panel.filedialog.asksaveasfilename', side_effect=['', str(bundle_path)]) as choose:
        dialog.action.invoke()
        test.assertFalse(bundle_path.exists())
        dialog.action.invoke()
    test.assertEqual(choose.call_args.kwargs['defaultextension'], '.freeai.json')
    test.assertTrue(bundle_path.is_file(), dialog.notice.get())

    dialog.import_mode.invoke()
    test.assertEqual(dialog.action.cget('state'), 'disabled')
    bad_path = workspace / '错误.freeai.json'
    bad_path.write_text('坏文件', encoding='utf-8')
    with patch('ai_migration_panel.filedialog.askopenfilename', side_effect=[str(bundle_path), '', str(bad_path), str(bundle_path)]):
        dialog.import_file.invoke()
        test.assertEqual(len(dialog.project_folders), 2)
        dialog.import_file.invoke()
        test.assertEqual(len(dialog.project_folders), 2)
        dialog.import_file.invoke()
        test.assertIn('无法读取迁移包', dialog.notice.get())
        test.assertFalse(dialog.project_folders)
        test.assertEqual(dialog.action.cget('state'), 'disabled')
        dialog.import_file.invoke()
    test.assertEqual(dialog.action.cget('state'), 'disabled')
    test.assertEqual(len(app.sessions.ai_profiles()), 2)

    set_text_size(root, 'extra_large')
    width, height = dialog.minsize()
    dialog.geometry(f'{width}x{height}')
    scenario.update()
    test.assertLess(dialog.scroll.canvas.yview()[1], 1.0)
    test.assertLessEqual(dialog.action.winfo_rooty() + dialog.action.winfo_height(),
                         dialog.winfo_rooty() + dialog.winfo_height())
    pickers = [button for row in dialog.preview.winfo_children() for button in row.winfo_children()
               if isinstance(button, FlatButton)]
    test.assertEqual(len(pickers), 2)
    pickers[-1].focus_force()
    scenario.update()
    test.assertGreater(dialog.scroll.canvas.yview()[0], 0.0)
    with patch('ai_migration_panel.filedialog.askdirectory', side_effect=[str(target_a), str(target_a), str(target_b)]):
        pickers[0].invoke()
        pickers[1].invoke()
        test.assertIn('已分配', dialog.notice.get())
        test.assertEqual(dialog.action.cget('state'), 'disabled')
        pickers[1].invoke()
    test.assertEqual(dialog.action.cget('state'), 'normal')
    dialog.action.invoke()
    scenario.update()
    test.assertFalse(dialog.winfo_exists())
    imported = app.ai_id
    test.assertNotEqual(imported, identity)
    test.assertEqual(app.ai_profile['name'], '红亭')
    test.assertIn('在灯塔碰面。', app.transcript.get('1.0', 'end-1c'))
    test.assertEqual(len(app.sessions.ai_profiles()), 3)

    dialog = open_migration()
    dialog.import_mode.invoke()
    with patch('ai_migration_panel.filedialog.askopenfilename', return_value=str(bundle_path)):
        dialog.import_file.invoke()
    test.assertFalse(dialog.project_folders)
    test.assertEqual(dialog.action.cget('text'), '打开已导入的 AI')
    dialog.action.invoke()
    scenario.update()
    test.assertEqual(app.ai_id, imported)
    test.assertEqual(len(app.sessions.ai_profiles()), 3)


class AIMigrationUITest(unittest.TestCase):
    def test_native_migration_workflow(self):
        executable = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
        code = ('import sys, unittest; from pathlib import Path; '
                'sys.path.insert(0, str(Path("development/tests").resolve())); '
                'from test_ai_migration_ui import run_native_scenario; '
                'case = unittest.FunctionTestCase(lambda: run_native_scenario(case)); '
                'result = unittest.TextTestRunner(verbosity=2).run(case); '
                'sys.exit(not result.wasSuccessful())')
        with tempfile.TemporaryDirectory(prefix='ui-ai-migration-', dir=ROOT / 'development') as scratch:
            result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code], cwd=ROOT,
                                    env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                                    text=True, encoding='utf-8', timeout=45,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
