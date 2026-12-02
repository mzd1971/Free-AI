"""Exercise voice dictation against an isolated draft without a physical microphone."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]


def exercise():
    from test_ai_identity_ui import NativeAIIdentityScenario

    scenario = NativeAIIdentityScenario()
    scenario.setUp()
    try:
        app = scenario.app
        scenario.put(app.input, '已有草稿')
        touched = []

        def capture(path, stop, cancel):
            touched.append(path)
            while not cancel.is_set():
                if stop.wait(.02):
                    path.write_bytes(b'fixture')
                    return True
            return False

        recognizer = Mock()
        recognizer.transcribe.side_effect = lambda path, **_: path.read_bytes().decode('ascii')
        with patch('microphone_capture.record_wav', side_effect=capture) as recorder, patch('qwen_chat.runtime', return_value=recognizer):
            with patch.object(app.manager, 'ready', return_value=False):
                picker = app.add_button.invoke()
                picker.rows['dictation'].invoke()
                scenario.assertEqual(app.current_page, 1)
                recorder.assert_not_called()
                scenario.assertEqual(scenario.draft(), '已有草稿')
            with patch.object(app.manager, 'ready', return_value=True):
                app.open_plugin_action('dictation')
                scenario.wait_for(lambda: app.dictation.frame.winfo_viewable() and touched)
                app.dictation.finish_button.invoke()
                scenario.wait_for(lambda: not app.busy)
                scenario.assertEqual(scenario.draft(), '已有草稿\n\nfixture')
                scenario.assertFalse(app.history)
                scenario.assertFalse(app.dictation.frame.winfo_manager())
                scenario.assertFalse(touched[0].exists())

                app.dictation.start()
                scenario.wait_for(lambda: len(touched) == 2)
                app.stop_generation()
                scenario.wait_for(lambda: not app.busy)
                scenario.assertEqual(scenario.draft(), '已有草稿\n\nfixture')
                scenario.assertIn('已取消', app.chat_hint.get())
                scenario.assertFalse(touched[1].parent.exists())
                recognizer.transcribe.assert_called_once()
    finally:
        scenario.doCleanups()


class VoiceInputUITests(unittest.TestCase):
    def test_native_capture_draft_and_cancel(self):
        code = ('import sys; sys.path.insert(0, "development/tests"); '
                'from test_voice_input_ui import exercise; exercise()')
        with tempfile.TemporaryDirectory(prefix='voice-input-ui-', dir=ROOT / 'development') as directory:
            call = subprocess.run([sys.executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code], cwd=ROOT,
                                  env=dict(os.environ, AI_TRAINING_DATA=directory), capture_output=True,
                                  text=True, encoding='utf-8', timeout=30,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(call.returncode, 0, call.stdout + call.stderr)
