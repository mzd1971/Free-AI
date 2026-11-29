"""Exercise quiet memory activity through the native chat and memory drawer."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
READ_NOTICE = '[长期记忆] 本轮向模型提供了 1 条记忆作为参考。'
SHARED_NOTICE = '[共同经历] 已记下这次交流，可在“长期记忆”查看、核实或删除。'


class NativeMemoryActivity(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from client_app import ClientApp

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        errors = []
        root.report_callback_exception = lambda kind, error, traceback: errors.append(error)
        app.backend, app.selected_model = 'local', 'text-default'
        app.project.assistant_enabled.set(False)

        def send(user_text, reply, shared_notice=''):
            app.input.delete('1.0', 'end')
            app.input.insert('1.0', user_text)

            def respond(*args, **kwargs):
                kwargs['on_token'](reply['answer'])
                return reply

            with patch.object(app.manager, 'ready', return_value=True), \
                    patch.object(app, 'record_shared_experience', return_value=shared_notice), \
                    patch('qwen_chat.chat', side_effect=respond):
                app.send_chat()
                deadline = time.monotonic() + 10
                while app.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
            self.assertFalse(app.busy)
            self.assertFalse(errors, errors)

        def transcript():
            return app.transcript.get('1.0', 'end-1c')

        answer = '我可以参考长期记忆，也可以继续回答你的问题。'
        send('继续解释', {'answer': answer, 'memory_ids': ['memory-fixture']})
        self.assertIn('回答\n' + answer, transcript())
        self.assertNotIn(READ_NOTICE, transcript())
        self.assertEqual(app.sessions.memory_notices(app.session_id)[1].strip(), READ_NOTICE)
        self.assertEqual(app.memory_button.cget('text'), '长期记忆')

        send('请记住我偏好的语言', {'answer': '好的。', 'memory_updates': [{'title': '回复语言'}]},
             shared_notice='\n\n' + SHARED_NOTICE)
        self.assertEqual(app.last_answer, '好的。')
        self.assertIn('AI 已记下：回复语言', app.sessions.memory_notices(app.session_id)[3])
        self.assertNotIn('AI 已记下', transcript())
        self.assertNotIn(SHARED_NOTICE, transcript())
        self.assertEqual(app.memory_button.cget('text'), '长期记忆 · 有更新')
        app.load_conversation(app.session_id)
        self.assertNotIn('AI 已记下', transcript())
        self.assertNotIn(READ_NOTICE, transcript())
        app.open_memory()
        self.assertIn('AI 已记下：回复语言', app.memories.notice.get())
        self.assertIn(SHARED_NOTICE, app.memories.notice.get())
        self.assertEqual(app.memory_button.cget('text'), '长期记忆')
        app.open_memory()

        send('再解释一下', {'answer': '这是另一段回答。', 'memory_warning': '本次未能读取长期记忆。'})
        self.assertNotIn('本次未能读取', transcript())
        self.assertEqual(app.memory_button.cget('text'), '长期记忆 · 有更新')
        app.open_memory()
        self.assertIn('本次未能读取长期记忆。', app.memories.notice.get())
        app.open_memory()

        legacy = app.sessions.create()
        app.sessions.append(legacy, 'assistant', '模型引用。\n\n' + READ_NOTICE, memory_notice='')
        app.sessions.append(legacy, 'assistant', '原始文本。\n\n[长期记忆] 任意正文')
        app.sessions.append(legacy, 'assistant', '旧版回答。\n\n' + READ_NOTICE)
        app.load_conversation(legacy)
        self.assertEqual(transcript().count(READ_NOTICE), 1)
        self.assertIn('[长期记忆] 任意正文', transcript())
        self.assertEqual(app.last_answer, '旧版回答。')
        self.assertEqual(app.sessions.messages(legacy)[-1]['content'], '旧版回答。\n\n' + READ_NOTICE)
        self.assertEqual(app.memory_button.cget('text'), '长期记忆')
        self.assertFalse(errors, errors)


class MemoryActivityUITest(unittest.TestCase):
    def test_memory_activity_stays_out_of_chat(self):
        with tempfile.TemporaryDirectory(prefix='memory-activity-ui-', dir=ROOT / 'development') as scratch:
            code = ('import sys, unittest; sys.path.insert(0, "development/tests"); '
                    'from test_memory_activity_ui import NativeMemoryActivity; '
                    'result = unittest.TextTestRunner().run(NativeMemoryActivity()); sys.exit(not result.wasSuccessful())')
            result = subprocess.run([str(ROOT / 'runtime/python/python.exe'), '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=scratch),
                                    capture_output=True, text=True, encoding='utf-8', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(MemoryActivityUITest)
