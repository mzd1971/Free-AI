"""Exercise explanation cards through native chat, persistence and cancellation."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


class NativeReasoningChat(unittest.TestCase):
    def runTest(self):
        if not os.environ.get('AI_TRAINING_DATA'):
            self.skipTest('Native scenario must run through its isolated subprocess wrapper')
        import tkinter as tk
        from client_app import ClientApp
        from remote_api import APICancelled
        from ui_kit import set_text_size
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        errors = []
        app = ClientApp(root)
        root.report_callback_exception = lambda kind, error, tb: errors.append(error)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        app.backend, app.selected_model = 'local', 'text-default'
        app.memories.auto_enabled.set(False)
        app.memories.read_enabled.set(False)

        def settle():
            end = time.monotonic() + 10
            while time.monotonic() < end:
                root.update()
                self.assertFalse(errors, errors)
                if not app.busy:
                    return
                time.sleep(.01)
            self.fail('native reasoning task did not finish')

        def send(text):
            app.input.delete('1.0', 'end')
            app.input.insert('1.0', text)
            app.send_chat()
            settle()

        def tagged_text(tag):
            ranges = app.transcript.tag_ranges(tag)
            return ''.join(app.transcript.get(start, end) for start, end in zip(ranges[::2], ranges[1::2]))

        class Model:
            supports_reasoning_callback = True
            def complete_tools(self, messages, tools, **kwargs):
                kwargs['on_reasoning']('先核对提供的数字。')
                kwargs['on_reasoning']('再检查结果。')
                return {'role': 'assistant', 'content': '\n\n正式回答：4',
                        'reasoning_content': '先核对提供的数字。再检查结果。'}

        with patch.object(app.manager, 'ready', return_value=True), patch(
                'local_project_model.LocalProjectModel', return_value=Model()):
            send('回答这个问题')
        identity = app.session_id
        card = app.project.cards[-1]
        self.assertIn('先核对', card.reasoning_panel.text)
        self.assertTrue(card.reasoning_panel.winfo_manager())
        self.assertEqual(app.last_answer.strip(), '正式回答：4')
        self.assertIn('回答\n正式回答：4', app.transcript.get('1.0', 'end-1c'))
        self.assertNotIn('先核对', app.transcript.get('1.0', 'end-1c'))
        self.assertEqual(tagged_text('answer_heading').strip(), '回答')
        stored = app.sessions.project_runs(identity)[-1]['result']['reasoning']
        self.assertEqual(stored, card.reasoning_panel.text)
        self.assertFalse(card.reasoning_panel.expanded)
        self.assertEqual(card.reasoning_panel._header.cget('icon'), 'chevron_down')
        card.reasoning_panel.toggle()
        self.assertTrue(card.reasoning_panel.expanded)
        self.assertEqual(card.reasoning_panel._header.cget('icon'), 'chevron_up')
        app.load_conversation(identity)
        self.assertEqual(app.project.cards[-1].reasoning_panel.text, stored)
        self.assertNotIn('先核对', str(app.history))
        self.assertIn('回答\n正式回答：4', app.transcript.get('1.0', 'end-1c'))

        app.new_conversation()
        app.project.assistant_enabled.set(False)
        def plain_chat(*args, **kwargs):
            kwargs['on_reasoning']('普通回答的独立说明。')
            kwargs['on_token']('正在整理回复。')
            kwargs['on_review_stage']()
            return {'answer': '普通回答。', 'memory_ids': ['memory-fixture'],
                    'answer_review': '已按当前问题复盘回答'}
        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=plain_chat):
            send('解释这个概念')
        identity = app.session_id
        self.assertEqual(app.sessions.reasoning(identity), {1: '普通回答的独立说明。'})
        self.assertEqual(app.sessions.messages(identity)[1]['content'], '普通回答。')
        self.assertEqual(app.last_answer, '普通回答。')
        notice = '[长期记忆] 本轮向模型提供了 1 条记忆作为参考。'
        self.assertIn(notice, app.sessions.memory_notices(identity)[1])
        self.assertNotIn(notice, app.transcript.get('1.0', 'end-1c'))
        self.assertIn('回答\n普通回答。', app.transcript.get('1.0', 'end-1c'))
        self.assertNotIn('正在整理回复', app.transcript.get('1.0', 'end-1c'))
        panel = app._plain_reasoning_current
        self.assertFalse(panel.expanded)
        self.assertEqual(panel._activity_labels['review'].cget('text'), '已按当前问题复盘回答')
        self.assertNotIn('复盘', app.chat_hint.get())
        app.load_conversation(identity)
        self.assertEqual(app._reasoning_views[0][1].text, '普通回答的独立说明。')
        self.assertNotIn(notice, app.transcript.get('1.0', 'end-1c'))
        with patch.object(root, 'clipboard_clear'), patch.object(root, 'clipboard_append') as copy:
            app.copy_answer()
        copy.assert_called_once_with('普通回答。')
        base_font = app.transcript.tag_cget('answer_heading', 'font')
        base_size = int(root.tk.call('font', 'actual', base_font, '-size'))
        set_text_size(root, 'extra_large')
        root.update()
        answer_font = app.transcript.tag_cget('answer_heading', 'font')
        self.assertGreater(int(root.tk.call('font', 'actual', answer_font, '-size')), base_size)

        def interrupted(*args, **kwargs):
            kwargs['on_reasoning']('停止前已返回的说明。')
            kwargs['on_token']('停止前的正文。')
            kwargs['cancel_event'].set()
            raise APICancelled('cancelled')
        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.chat', side_effect=interrupted), patch('logging.exception'):
            send('继续分析')
        self.assertIn('已停止', app.last_answer)
        self.assertIn('回答\n停止前的正文。\n\n[已停止', app.transcript.get('1.0', 'end-1c'))
        self.assertEqual(app.sessions.reasoning(identity)[3], '停止前已返回的说明。')
        app.load_conversation(identity)
        self.assertIn('回答\n停止前的正文。\n\n[已停止', app.transcript.get('1.0', 'end-1c'))

        root.deiconify()
        root.geometry('1220x810')
        root.update()
        archived_wrapper, _ = app._reasoning_views[0]
        with patch.object(archived_wrapper, 'update_idletasks', wraps=archived_wrapper.update_idletasks) as relayout:
            fresh = app._mount_reasoning_view()
            fresh.append('新说明。\n' * 16)
            root.update()
            wrapper = fresh.master
            collapsed_height = wrapper.winfo_reqheight()
            fresh.toggle()
            root.update()
            relayout.assert_not_called()
        self.assertGreater(wrapper.winfo_reqheight(), collapsed_height)
        root.geometry('1080x810')
        root.update()
        self.assertEqual(wrapper.winfo_reqwidth(), max(180, app.transcript.winfo_width() - 28))
        self.assertEqual(archived_wrapper.winfo_reqwidth(), wrapper.winfo_reqwidth())

        legacy = app.sessions.create()
        app.sessions.append(legacy, 'assistant', '旧版回答。\U0001f680\n\n' + notice)
        app.sessions.append(legacy, 'assistant', '模型引用。\n\n' + notice, memory_notice='')
        app.sessions.append(legacy, 'assistant', '原始文本。\n\n[长期记忆] 任意正文')
        app.load_conversation(legacy)
        transcript = app.transcript.get('1.0', 'end-1c')
        self.assertEqual(transcript.count(notice), 1)
        self.assertIn('模型引用。\n\n' + notice, transcript)
        self.assertIn('原始文本。\n\n[长期记忆] 任意正文', transcript)
        app.project.assistant_enabled.set(True)
        with patch.object(app.project, 'send', side_effect=AssertionError('收尾不应启动智能助手')):
            send('别说了')
        self.assertEqual(app.last_answer, '好，我先停在这里。')
        self.assertFalse(errors)


class ReasoningChatUITest(unittest.TestCase):
    def test_native_reasoning_display(self):
        with tempfile.TemporaryDirectory(prefix='reasoning-ui-', dir=ROOT / 'development') as scratch:
            code = ('import sys, unittest; sys.path.insert(0, "development/tests"); '
                    'from test_reasoning_chat_ui import NativeReasoningChat; '
                    'result = unittest.TextTestRunner().run(NativeReasoningChat()); sys.exit(not result.wasSuccessful())')
            result = subprocess.run([str(ROOT / 'runtime/python/python.exe'), '-E', '-s', '-B', '-X', 'utf8', '-c', code],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=scratch),
                                    capture_output=True, text=True, encoding='utf-8', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ReasoningChatUITest)
