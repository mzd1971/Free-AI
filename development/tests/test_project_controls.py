"""Native interaction and window-bound placement of the graphical permissions panel."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_client_settings import BUNDLED_PYTHON, ROOT


class NativeControlsScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from unittest.mock import patch
        from client_app import ClientApp
        from ui_preferences import save_text_size

        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, traceback: errors.append(error)
        root.geometry('1100x780+20+20')
        root.deiconify()
        root.focus_force()
        root.update()
        project, panel = app.project, app.project.controls
        identity = app.sessions.create()
        app.choose_session(identity)
        app.input.insert('1.0', '这个草稿不能被浮层改掉')

        def settle():
            # Process mapping, text wrapping, placement and focus callbacks.
            for _ in range(5):
                root.update()
            self.assertFalse(errors, errors)

        def open_panel():
            app.input.focus_force()
            settle()
            project.permissions_button.invoke()
            settle()
            self.assertTrue(panel.opened)
            self.assertTrue(panel.winfo_viewable())
            self.assertFalse(root.tk.call('grab', 'current', root._w))

        def bounds():
            self.assertGreaterEqual(panel.winfo_rootx(), root.winfo_rootx())
            self.assertGreaterEqual(panel.winfo_rooty(), root.winfo_rooty())
            self.assertLessEqual(panel.winfo_rootx() + panel.winfo_width(), root.winfo_rootx() + root.winfo_width())
            self.assertLessEqual(panel.winfo_rooty() + panel.winfo_height(), root.winfo_rooty() + root.winfo_height())

        open_panel()
        bounds()
        self.assertEqual(panel.title_label.cget('text'), '聊天工具')
        self.assertFalse(panel.modes.winfo_viewable())
        self.assertFalse(panel.details_button.winfo_viewable())
        self.assertTrue(panel.switches['web'].winfo_viewable())
        self.assertFalse(panel.switches['write'].winfo_viewable())
        self.assertFalse(panel.mode_buttons['automatic'].option.enabled)
        self.assertEqual(panel.switches['write'].cget('state'), 'disabled')
        self.assertEqual(panel.switches['assistant'].cget('state'), 'normal')
        self.assertTrue(project.allow_web.get())
        panel.switches['web'].invoke()
        self.assertFalse(project.allow_web.get())
        self.assertFalse(app.sessions.project_settings(identity)['allow_web'])
        panel.switches['web'].invoke()
        self.assertTrue(project.allow_web.get())
        self.assertTrue(app.sessions.project_settings(identity)['allow_web'])
        self.assertTrue(panel.opened)
        panel.close_button.event_generate('<Escape>')
        settle()
        self.assertFalse(panel.opened)
        self.assertIs(root.focus_get(), app.input)

        open_panel()
        project.permissions_button.invoke()
        settle()
        self.assertFalse(panel.opened)
        open_panel()
        project.permissions_button.event_generate('<ButtonPress-1>', x=10, y=10)
        settle()
        self.assertTrue(panel.opened)
        project.permissions_button.event_generate('<ButtonRelease-1>', x=10, y=10)
        settle()
        self.assertFalse(panel.opened)
        open_panel()
        app.input.event_generate('<ButtonPress-1>', x=10, y=10)
        settle()
        self.assertFalse(panel.opened)
        open_panel()
        app.select_page(2)
        settle()
        self.assertFalse(panel.opened)
        app.return_to_chat()

        project.workspace.set(str(ROOT))
        project.enabled.set(True)
        project.refresh()
        open_panel()
        self.assertEqual(panel.title_label.cget('text'), '项目权限')
        self.assertTrue(panel.mode_buttons['standard'].option.selected)
        self.assertFalse(panel.details.winfo_viewable())
        panel.mode_buttons['readonly'].invoke()
        settle()
        self.assertFalse(panel.opened)
        self.assertFalse(project.allow_write.get())
        self.assertEqual(panel.switches['write'].cget('state'), 'disabled')
        open_panel()
        self.assertTrue(panel.mode_buttons['readonly'].option.selected)
        panel.mode_buttons['standard'].invoke()
        settle()
        self.assertFalse(panel.opened)
        open_panel()
        self.assertEqual(panel.switches['write'].cget('state'), 'normal')
        self.assertEqual(panel.switches['assistant'].cget('state'), 'disabled')
        with patch.object(project, 'save_settings', side_effect=OSError('fixture storage unavailable')), patch('logging.exception'):
            panel.mode_buttons['automatic'].invoke()
        self.assertEqual(project.permission_mode.get(), 'standard')
        self.assertTrue(panel.mode_buttons['standard'].option.selected)
        self.assertTrue(panel.opened)
        app.busy = True
        project.sync_busy()
        settle()
        self.assertFalse(panel.opened)
        self.assertTrue(all(control.cget('state') == 'disabled' for control in panel.switches.values()))
        app.busy = False
        project.sync_busy()

        root.geometry('1500x1100+20+20')
        settle()
        open_panel()
        bounds()
        self.assertEqual(panel.scroll.canvas.yview(), (0.0, 1.0))
        self.assertLess(panel.winfo_height(), panel.px(255))
        self.assertFalse(panel.project_actions.winfo_viewable())
        panel.close_button.invoke()
        root.geometry('1100x780+20+20')
        settle()

        for size in ('normal', 'extra_large'):
            save_text_size(size)
            app.apply_text_layout()
            settle()
            open_panel()
            bounds()
            panel.details_button.invoke()
            settle()
            panel.scroll.canvas.yview_moveto(1)
            settle()
            self.assertTrue(panel.project_actions.winfo_viewable())
            self.assertLessEqual(panel.actions['terminal'].winfo_rooty() + panel.actions['terminal'].winfo_height(),
                                 panel.winfo_rooty() + panel.winfo_height())
            self.assertGreater(panel.actions['terminal'].winfo_rooty(), panel.winfo_rooty())
            panel.close_button.invoke()
            settle()

        open_panel()
        root.geometry('1200x820+20+20')
        settle()
        self.assertFalse(panel.opened)
        self.assertEqual(app.input.get('1.0', 'end-1c'), '这个草稿不能被浮层改掉')
        self.assertEqual(app.session_id, identity)
        self.assertFalse(panel._bindings)
        self.assertIsNone(panel._focus_job)
        self.assertIsNone(panel._placement_job)
        self.assertFalse(errors, errors)


class ProjectControlsTests(unittest.TestCase):
    def test_native_graphical_controls(self):
        with tempfile.TemporaryDirectory(prefix='ui-project-controls-', dir=ROOT / 'development') as scratch:
            code = ('import sys, unittest; from pathlib import Path; '
                    'sys.path.insert(0, str(Path("development/tests").resolve())); '
                    'from test_project_controls import NativeControlsScenario; '
                    'result = unittest.TextTestRunner(verbosity=2).run(NativeControlsScenario()); '
                    'sys.exit(not result.wasSuccessful())')
            result = subprocess.run([str(BUNDLED_PYTHON), '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=scratch),
                                    capture_output=True, text=True, encoding='utf-8', timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ProjectControlsTests)


if __name__ == '__main__':
    unittest.main()
