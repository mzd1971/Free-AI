"""Exercise scrolling through the native client, including real Tk layout changes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]


class NativeChatScroll(unittest.TestCase):
    def runTest(self):
        import tkinter as tk
        from client_app import ClientApp
        root = tk.Tk()
        app = ClientApp(root)
        app.memory_automation.dispose()
        self.addCleanup(app.close)
        errors = []
        root.report_callback_exception = lambda kind, error, tb: errors.append(str(error))
        root.geometry('1600x1000+10+10')
        identity = app.sessions.create()
        app.sessions.append(identity, 'user', '查看长回答')
        app.sessions.append(identity, 'assistant', '\n'.join(f'正文第 {i} 行，供阅读和滚动检查。' for i in range(120)))
        app.load_conversation(identity)
        root.update()
        text = app.transcript
        self.assertGreaterEqual(text.yview()[1], .999)
        # Invoke the actual scrollbar command, just as dragging its thumb does.
        def scroll(*args):
            text.tk.call(app.transcript_scroll.cget('command'), *args)
            root.update()
        scroll('moveto', .2)
        anchor = text.index('@0,0')
        app.write(text, '\n新的流式文字。', True)
        root.update()
        self.assertEqual(text.index('@0,0'), anchor, 'New tokens must not pull a reader away from older content')
        self.assertFalse(app.chat_scroll.following)
        self.assertTrue(app.chat_scroll.button.winfo_ismapped())
        self.assertIn('有新内容', app.chat_scroll.button.cget('text'))
        app.input.insert('1.0', '尚未发送的草稿')
        app.input.focus_force()
        root.update()
        app.chat_scroll.button.invoke()
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)
        self.assertTrue(app.chat_scroll.following)
        self.assertFalse(app.chat_scroll.button.winfo_manager())
        self.assertIs(root.focus_get(), app.input)
        self.assertEqual(app.input.get('1.0', 'end-1c'), '尚未发送的草稿')

        # New tokens, a final answer, and composer growth keep the tail visible.
        for index in range(8):
            app.write(text, f'\n实时片段 {index}', True)
            root.update()
            self.assertGreaterEqual(text.yview()[1], .9999)
        app.start_answer()
        app.finish_answer('最终答案\n' * 10)
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)
        app.input.insert('end', '\n正在编写下一条需求。' * 7)
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)

        # Wheel gestures and native keyboard navigation pause tail-follow too.
        text.event_generate('<MouseWheel>', delta=120)
        root.update()
        self.assertFalse(app.chat_scroll.following)
        anchor = text.index('@0,0')
        app.start_answer()
        app.finish_answer('后台完成时也不要抢走正在阅读的位置。')
        root.update()
        self.assertEqual(text.index('@0,0'), anchor)
        root.geometry('1450x880+10+10')
        root.update()
        self.assertIsNotNone(text.dlineinfo(anchor), 'The text being read must remain visible after resize')
        text.focus_force()
        text.event_generate('<Control-End>')
        root.update()
        self.assertTrue(app.chat_scroll.following)
        self.assertGreaterEqual(text.yview()[1], .9999)
        text.event_generate('<Control-Home>')
        root.update()
        self.assertFalse(app.chat_scroll.following)
        self.assertLess(text.yview()[0], .001)

        # Scrolling back to the live edge without the button resumes following.
        scroll('moveto', 1)
        self.assertTrue(app.chat_scroll.following)
        app.write(text, '\n回到底部后自动跟随。', True)
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)
        root.geometry('1350x820+10+10')
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)

        # New conversations clear stale new-content indicators; opening history
        # starts at the actual bottom after embedded widgets have been laid out.
        scroll('moveto', .2)
        app.write(text, '\n待阅读片段', True)
        root.update()
        app.new_conversation()
        root.update()
        self.assertFalse(app.chat_scroll.button.winfo_manager())
        self.assertFalse(app.chat_scroll.unread)
        app.load_conversation(identity)
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)

        # Embedded task cards and thinking panels change height without adding
        # plain transcript text. They must obey the same follow/read behavior.
        from project_chat import ActivityCard
        app.append_heading('Free AI', 'assistant')
        card = ActivityCard(app.project, '', assistant=True)
        app.project.cards.append(card)
        card.reasoning_panel.set_text('模型提供的说明。\n' * 30)
        card.reasoning_panel.pack(fill='x')
        card.reasoning_panel.finish()
        card.resize()
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)
        card.reasoning_panel.toggle()
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)
        scroll('moveto', .2)
        anchor = text.index('@0,0')
        card.reasoning_panel.toggle()
        card.reasoning_panel.append('\n后续模型思考。')
        card.resize()
        app.chat_scroll.changed(content=True)
        root.update()
        self.assertEqual(text.index('@0,0'), anchor)
        self.assertTrue(app.chat_scroll.unread)
        app.chat_scroll.jump_to_latest()
        root.update()
        self.assertGreaterEqual(text.yview()[1], .9999)
        app.new_conversation()
        root.update()
        self.assertFalse(app.chat_scroll.button.winfo_manager())
        self.assertFalse(app.chat_scroll.unread)
        self.assertFalse(errors, errors)
        self.exercise_outline(app, root)
        self.assertFalse(errors, errors)

    def exercise_outline(self, app, root):
        identity = app.sessions.create()
        for index in range(72):
            prompt = '两次都用了同一句提问。' if index < 2 else f'第 {index + 1} 条提问。'
            app.sessions.append(identity, 'user', prompt)
            app.sessions.append(identity, 'assistant', (f'第 {index + 1} 条回答正文。\n' * 12).strip())
        width, height = root.minsize()
        root.geometry(f'{width}x{height}+10+10')
        self.assertTrue(app.load_conversation(identity))
        root.update()
        outline, text = app.chat_outline, app.transcript
        canvas = outline.canvas
        self.assertTrue(canvas.winfo_viewable())
        self.assertEqual(len(outline.marks), 72)
        self.assertGreaterEqual(text.yview()[1], .9999)

        # The first prompt stays reachable when the number of turns exceeds the rail height.
        canvas.focus_force()
        root.update()
        canvas.event_generate('<Home>')
        canvas.event_generate('<Return>')
        root.update()
        self.assertIsNotNone(text.dlineinfo(outline.marks[0]))
        self.assertFalse(app.chat_scroll.following)

        app.input.insert('1.0', '还没发送的草稿')
        app.input.focus_force()
        root.update()
        ticks = canvas.find_withtag('outline-tick')
        self.assertGreater(len(ticks), 2)
        self.assertLess(len(ticks), len(outline.marks))
        x1, y1, x2, y2 = canvas.bbox(ticks[1])
        pointer = {'x': (x1 + x2) // 2, 'y': (y1 + y2) // 2}
        canvas.event_generate('<Enter>', **pointer)
        canvas.event_generate('<Motion>', **pointer)
        deadline = time.monotonic() + 2
        while not outline.preview.winfo_viewable() and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        self.assertTrue(outline.preview.winfo_viewable())
        self.assertIn('两次都用了同一句提问。', outline.preview_text.cget('text'))

        app.busy = True
        try:
            canvas.event_generate('<ButtonPress-1>', **pointer)
            canvas.event_generate('<ButtonRelease-1>', **pointer)
            root.update()
            # The same text appears twice. Clicking the second tick must select its own anchor.
            self.assertIsNotNone(text.dlineinfo(outline.marks[1]))
            self.assertIsNone(text.dlineinfo(outline.marks[0]))
            anchor = text.index('@0,0')
            app.write(text, '\n新到的流式片段。', True)
            root.update()
            self.assertEqual(text.index('@0,0'), anchor)
            self.assertIs(root.focus_get(), app.input)
            self.assertEqual(app.input.get('1.0', 'end-1c'), '还没发送的草稿')
            canvas.event_generate('<MouseWheel>', delta=-120, **pointer)
            root.update()
            self.assertGreater(outline._visible.start, 0)
            self.assertEqual(text.index('@0,0'), anchor)
        finally:
            app.busy = False

        prior_marks = set(outline.marks)
        app.new_conversation()
        root.update()
        self.assertFalse(outline.marks)
        self.assertFalse(prior_marks.intersection(text.mark_names()))
        self.assertFalse(canvas.winfo_viewable())
        self.assertFalse(outline.preview.winfo_viewable())
        self.assertTrue(app.load_conversation(identity))
        root.update()
        self.assertEqual(len(outline.marks), 72)
        self.assertEqual(app.input.get('1.0', 'end-1c'), '还没发送的草稿')


class ChatScrollUITests(unittest.TestCase):
    def test_native_chat_scroll(self):
        with tempfile.TemporaryDirectory(prefix='chat-scroll-', dir=ROOT/'development') as scratch:
            code = ('import sys,unittest;sys.path.insert(0,"development/tests");'
                    'from test_chat_scroll import NativeChatScroll;'
                    'r=unittest.TextTestRunner().run(NativeChatScroll());sys.exit(not r.wasSuccessful())')
            result = subprocess.run([str(ROOT/'runtime/python/python.exe'), '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=scratch),
                capture_output=True, text=True, encoding='utf-8', timeout=45,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ChatScrollUITests)
