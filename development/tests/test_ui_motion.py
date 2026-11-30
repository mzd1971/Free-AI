"""Native transitions settle after rapid navigation and respect reduced motion."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def run_native():
    import tkinter as tk
    from client_app import ClientApp
    from media_panel import show_media
    from ui_controls import SwitchRow
    from ui_motion import ActivityPulse
    from ui_popover import Popover

    root = tk.Tk()
    root.withdraw()
    app = ClientApp(root)
    errors = []
    root.report_callback_exception = lambda kind, error, traceback: errors.append(error)

    def wait_for(condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        assert condition(), 'Tk transition failed to settle'
        root.update()

    def position(widget, axis):
        return int(widget.place_info()[axis])

    try:
        root.geometry('1050x740+25+25')
        root.deiconify()
        root.update()
        app.input.insert('1.0', '未发送的测试草稿')
        expected = app.input.get('1.0', 'end-1c')
        with patch('ui_motion.motion_enabled', return_value=True), patch('ui_popover.motion_enabled', return_value=True):
            for size in ('zoomed', 'normal'):
                root.state(size)
                if size == 'normal':
                    root.geometry('880x660+25+25')
                root.update()
                app.select_page(2)
                assert position(app.pages[2], 'y') > 0
                app.settings_panel.select_category('coding')
                app.show_capabilities('models')
                app.show_capabilities('skills')
                app.show_plugins('installed')
                app.plugins_panel.show_tab('network')
                app.plugins_panel.show_tab('discover')
                app.open_training()
                root.update()
                app.trainer.select_page(1)
                app.trainer.select_page(2)
                wait_for(lambda: position(app.trainer.pages[2], 'y') == 0)
                assert app.trainer.pages[2].winfo_viewable()
                assert not app.trainer.pages[1].winfo_viewable()
                app.trainer.select_page(0)
                root.update_idletasks()
                app.trainer.toggle_parameters()
                wait_for(lambda: position(app.trainer.pages[0], 'y') == 0)

                app.return_to_chat()
                assert position(app.pages[0], 'y') < 0
                wait_for(lambda: position(app.pages[0], 'y') == 0)
                assert app.input.get('1.0', 'end-1c') == expected
                assert [index for index, page in enumerate(app.pages) if page.winfo_viewable()] == [0]
                app.toggle_sidebar()
                app.toggle_sidebar()
                wait_for(lambda: position(app.pages[0], 'x') == 0)
                app.open_memory()
                root.update()
                assert app.memories.frame.winfo_viewable()
                app.open_memory()
                wait_for(lambda: position(app.pages[0], 'x') == 0)
                assert not app.memories.frame.winfo_viewable()

            panel = Popover(root, '动效联调')
            app.input.focus_force()
            root.update()
            panel.open(app.model_button)
            wait_for(lambda: not panel._fade_on_fit)
            wait_for(lambda: float(panel.attributes('-alpha')) == 1.0)
            panel.dismiss()
            assert not panel.opened and panel.winfo_viewable()
            panel.open(app.model_button)
            wait_for(lambda: not panel._fade_on_fit and float(panel.attributes('-alpha')) == 1.0)
            assert panel.opened and panel.winfo_viewable()
            panel.dismiss()
            wait_for(lambda: not panel.winfo_viewable())
            assert root.focus_get() is app.input

            media = show_media(app)
            wait_for(lambda: float(media.attributes('-alpha')) == 1.0)
            media.dismiss()
            wait_for(lambda: media.winfo_exists() and float(media.attributes('-alpha')) < .95)
            assert show_media(app) is media
            wait_for(lambda: float(media.attributes('-alpha')) == 1.0)
            assert not media._motion_closing
            media.dismiss()
            wait_for(lambda: not media.winfo_exists())

            variable = tk.BooleanVar(root, False)
            switch = SwitchRow(panel.body, '测试开关', variable)
            switch.pack(fill='x')
            panel.open(app.model_button)
            wait_for(switch.winfo_viewable)
            switch.invoke()
            assert variable.get() and switch._thumb == 15
            switch.invoke()
            wait_for(lambda: switch._thumb is None)
            assert not variable.get()
            panel.close()

            pulse = ActivityPulse(app.input_frame, bg='white', color='blue', muted='gray')
            pulse.pack(side='right')
            pulse.start()
            root.update()
            size = pulse.winfo_width(), pulse.winfo_height()
            wait_for(lambda: pulse.itemcget(pulse._dots[1], 'image') == str(pulse._on))
            assert size == (pulse.winfo_width(), pulse.winfo_height())
            pulse.pack_forget()
            root.update()
            assert pulse._pulse_job is None
            pulse.pack(side='right')
            wait_for(lambda: pulse._pulse_job is not None)
            pulse.stop()
            assert pulse._pulse_job is None
            pulse.destroy()

        with patch('ui_motion.motion_enabled', return_value=False), patch('ui_popover.motion_enabled', return_value=False):
            app.select_page(2)
            assert position(app.pages[2], 'y') == 0
            app.return_to_chat()
            root.update()
            panel.open(app.model_button)
            root.update()
            assert float(panel.attributes('-alpha')) == 1.0
            panel.dismiss()
            assert not panel.winfo_viewable()
            pulse = ActivityPulse(app.input_frame, bg='white', color='blue', muted='gray')
            pulse.pack(side='right')
            pulse.start()
            root.update()
            assert pulse.winfo_viewable() and pulse._pulse_job is None
            pulse.destroy()

        with patch('ui_motion.motion_enabled', return_value=True):
            app.select_page(2)
            # Root-wide cancellation is also used when stopping UI tests during a transition.
            for job in root.tk.splitlist(root.tk.call('after', 'info')):
                root.after_cancel(job)
        assert not errors, errors
    finally:
        root.destroy()


class NativeMotionTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Uses the Windows Tk runtime')
    def test_native_page_drawer_and_popover_transitions(self):
        with tempfile.TemporaryDirectory(prefix='motion-', dir=ROOT / 'development/tmp') as data:
            code = ('import sys; sys.path.insert(0, "development/tests"); '
                    'from test_ui_motion import run_native; run_native()')
            result = subprocess.run([str(ROOT / 'runtime/python/python.exe'), '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=data),
                                    capture_output=True, text=True, encoding='utf-8', timeout=50)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
