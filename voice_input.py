"""Record a short dictation and insert the locally recognized text into the draft."""
import logging
import tempfile
import threading
import tkinter as tk
from pathlib import Path

from ui_kit import COLORS as C, FlatButton, label


class ComposerDictation:
    def __init__(self, app):
        self.app = app
        self.stop = None
        self.frame = tk.Frame(app.composer.body, bg=C['input'])
        self.caption = label(self.frame, size=10, color=C['muted'], anchor='w')
        self.caption.pack(side='left', fill='x', expand=True)
        self.finish_button = FlatButton(self.frame, '结束录音', self.finish_recording, icon='stop',
                                        variant='selected', height=30, font_size=10)
        self.finish_button.pack(side='right')

    def start(self):
        app = self.app
        if app.busy:
            return
        if not app.manager.ready('speech-model'):
            app.show_capabilities('extensions')
            app.status.set('请先下载「听懂录音」组件，再使用麦克风输入。')
            return
        from microphone_capture import record_wav
        from qwen_chat import runtime

        app.select_page(0)
        stop = self.stop = threading.Event()
        cancel = app.generation_cancel
        owner = (app.ai_id, app.session_id)
        self.caption.configure(text='正在录音 · 最长 60 秒')
        self.finish_button.configure(state='normal')
        self.frame.pack(fill='x', before=app.input_frame, pady=(0, app.px(4)))

        def work():
            try:
                with tempfile.TemporaryDirectory(prefix='freeai-dictation-') as directory:
                    path = Path(directory) / 'dictation.wav'
                    if not record_wav(path, stop, cancel) or cancel.is_set():
                        return '', ''
                    app.events.put(('update', self._recognizing, None))
                    return runtime().transcribe(path, cancel_event=cancel), ''
            except (ValueError, OSError, RuntimeError) as error:
                return '', str(error)
            except Exception:
                logging.exception('Unable to complete microphone dictation')
                return '', '语音输入失败，请重新录音。'

        def done(result):
            self.stop = None
            self.frame.pack_forget()
            app._schedule_composer_size()
            text, error = result
            if cancel.is_set():
                app.chat_hint.set('已取消语音输入。')
            elif error:
                app.chat_hint.set(error)
            elif text and owner == (app.ai_id, app.session_id):
                app.fill_prompt(text)
                app.chat_hint.set('已加入草稿。')

        app.submit('正在录音', work, done, cancellable=True)
        app.status.set('')
        app._schedule_composer_size()

    def finish_recording(self):
        if self.stop is not None:
            self.stop.set()
            self._recognizing()

    def _recognizing(self, _value=None):
        self.caption.configure(text='正在本机识别录音…')
        self.finish_button.configure(state='disabled')
