"""Local model replies that a person can turn into supervised examples."""

import tkinter as tk
from tkinter import messagebox, ttk

from model_catalog import RECOMMENDED_CHAT_MODEL_ID, chat_models, model_name
from training_desktop import add_training_sample
from ui_kit import FlatButton, label, ui_font


class TrainingChatPanel:
    def __init__(self, app, parent):
        self.app = app
        self.manager = app.manager
        self.models = []
        self.preview_locked = False
        self._saved_example = ('', '')
        self.toggle_button = FlatButton(parent, '对话式微调', self.toggle, icon='chevron_down',
                                        icon_side='right', variant='ghost', height=34, radius=8)
        self.toggle_button.pack(anchor='w', pady=(8, 0))
        self.body = app.frame(parent, app.colors['surface'])
        label(self.body, '试聊模型', size=10, color=app.colors['muted']).pack(anchor='w', pady=(0, 4))
        self.picker = ttk.Combobox(self.body, state='readonly', width=24,
                                   font=ui_font(self.body), style='Studio.TCombobox')
        self.picker.pack(fill='x', pady=(0, 10))
        self.review_source = tk.StringVar(app.root)
        self._review_source_label = app.wrap_label(self.body, textvariable=self.review_source,
                                                   size=10, color=app.colors['muted'])
        self._prompt_label = label(self.body, '问题', size=11, bold=True)
        self._prompt_label.pack(anchor='w')
        self.prompt = app.text(self.body, height=3, editable=True)
        label(self.body, '参考回答', size=11, bold=True).pack(anchor='w', pady=(4, 0))
        self.answer = app.text(self.body, height=5, editable=True)
        self.actions = app.button_row(self.body)
        self.actions.pack(fill='x')
        self.generate_button = app.button(self.actions, '生成初稿', self.generate, icon='sparkle')
        self.download_button = app.button(self.actions, '下载推荐模型', self.download, icon='download')
        app.button(self.actions, '保存为练习题', self.save, variant='accent', icon='check')
        self.notice = tk.StringVar(app.root)
        app.wrap_label(self.body, textvariable=self.notice, size=10, color=app.colors['muted']).pack(fill='x')

    def _editor_values(self):
        return self.prompt.get('1.0', 'end-1c'), self.answer.get('1.0', 'end-1c')

    def review_conversation_sample(self, prompt, answer, *, source_label) -> bool:
        """Load a chat pair for review, leaving the dataset untouched until Save."""
        app = self.app
        if not app._task_available():
            return False
        if any(not isinstance(value, str) or not value.strip() for value in (prompt, answer)):
            app.status.set('需要一条完整的问题和参考回答。')
            return False

        incoming = (prompt, answer)
        current = self._editor_values()
        if current != incoming and any(current) and current != self._saved_example:
            if not messagebox.askyesno('替换未保存的练习题', '用选中的对话替换当前未保存的问题和参考回答吗？',
                                       default=messagebox.NO, parent=app.root):
                return False
            if not app._task_available():
                return False
            if self._editor_values() != current:
                app.status.set('练习题内容刚刚更新，请再次确认。')
                return False

        app.select_page(0)
        app.select_training_data_source('local', animate=False)
        if not self.body.winfo_manager():
            self.toggle()
        if current != incoming:
            for editor, value in zip((self.prompt, self.answer), incoming):
                editor.delete('1.0', 'end')
                editor.insert('1.0', value)
                editor.edit_reset()
                editor.mark_set('insert', '1.0')
                editor.see('1.0')
        source = ' '.join(source_label.split()) if isinstance(source_label, str) else ''
        self.review_source.set(f'初稿来自「{source or "当前对话"}」')
        if not self._review_source_label.winfo_manager():
            self._review_source_label.pack(fill='x', pady=(0, 4), before=self._prompt_label)
        self.notice.set('核对问题和参考回答后，点“保存为练习题”写入所选的本地数据文件夹。')
        app.root.after_idle(self._show_review_editor)
        return True

    def _show_review_editor(self):
        if not self.prompt.winfo_exists():
            return
        scroll = self.app.train_scroll
        scroll.canvas.update_idletasks()
        if self.prompt.winfo_viewable():
            offset = self._review_source_label.winfo_rooty() - scroll.body.winfo_rooty()
            scroll.canvas.yview_moveto(max(0, offset - 12) / max(1, scroll.body.winfo_reqheight()))
            self.prompt.focus_set()

    def toggle(self):
        if self.body.winfo_manager():
            self.body.pack_forget()
            self.toggle_button.configure(icon='chevron_down')
        else:
            self.refresh_models()
            self.body.pack(fill='x', pady=(6, 0), after=self.toggle_button)
            self.toggle_button.configure(icon='chevron_up')
            self.app.train_scroll.bind_wheel(self.body)

    def refresh_models(self, *, use_recommended=False):
        previous = self.picker.current()
        selected = self.models[previous] if previous >= 0 else None
        self.manager.refresh_trained_models()
        self.models = [item['id'] for item in chat_models(self.manager.catalog)
                       if self.manager.ready(item['id'])]
        names = [model_name(self.manager.catalog, model) for model in self.models]
        self.picker.configure(values=[f'{name} · {model}' if names.count(name) > 1 else name
                                      for model, name in zip(self.models, names)])
        if self.models:
            if use_recommended or selected not in self.models:
                selected = (RECOMMENDED_CHAT_MODEL_ID if RECOMMENDED_CHAT_MODEL_ID in self.models
                            else self.models[0])
            self.picker.current(self.models.index(selected))
        else:
            self.picker.set('暂无本机试聊模型')
        self.actions.hide_controls(*(button for hidden, button in (
            (not self.models, self.generate_button),
            (RECOMMENDED_CHAT_MODEL_ID in self.models, self.download_button)) if hidden))
        recommendation = model_name(self.manager.catalog, RECOMMENDED_CHAT_MODEL_ID)
        self.notice.set('确认参考回答后，手动保存到当前数据文件夹。' if RECOMMENDED_CHAT_MODEL_ID in self.models
                        else f'推荐 {recommendation}。也可以直接填写问题和参考回答。')

    def sync_busy(self):
        locked = self.app.current_job == 'training-chat'
        if locked == self.preview_locked:
            return
        self.preview_locked = locked
        for editor in (self.prompt, self.answer):
            editor.configure(state='disabled' if locked else 'normal')
        self.picker.configure(state='disabled' if locked else 'readonly')

    def generate(self):
        app = self.app
        if not app._task_available():
            return
        prompt = self.prompt.get('1.0', 'end-1c').strip()
        current = self.picker.current()
        if not prompt:
            self.prompt.focus_set()
            app.status.set('先填写一个问题。')
            return
        if current < 0:
            app.status.set('请选择已下载的试聊模型。')
            return
        model = self.models[current]

        def work():
            import qwen_chat
            from memory_algorithm_runtime import compute_busy_reason

            reason = compute_busy_reason()
            if reason:
                raise RuntimeError(reason)
            runtime = qwen_chat.runtime()
            saved = (runtime.last_reasoning, runtime.last_usage, runtime.last_context_notice, runtime.last_engine_notice)
            try:
                result = runtime.generate(prompt, history=[], context=4096, model_id=model,
                                          cancel_event=app.cancel_event)
            finally:
                (runtime.last_reasoning, runtime.last_usage,
                 runtime.last_context_notice, runtime.last_engine_notice) = saved
                if not app.embedded:
                    qwen_chat.shutdown()
            if not result.strip():
                raise ValueError('模型没有返回可用的回答，可以换个问题或模型重试。')
            return result

        def done(result):
            if app.cancel_event.is_set():
                return
            self.answer.delete('1.0', 'end')
            self.answer.insert('1.0', result)
            self.answer.edit_reset()
            self.answer.focus_set()
            self.notice.set('初稿已生成，可以修改参考回答后保存。')

        app.submit('正在生成初稿', work, done, kind='training-chat', cancellable=True)

    def download(self):
        app = self.app
        model = RECOMMENDED_CHAT_MODEL_ID
        name = model_name(self.manager.catalog, model)

        def progress(event):
            total = event.get('total', 0)
            downloaded = event.get('downloaded', 0)
            caption = (f'正在下载 {name} · {downloaded / 1e6:.0f} / {total / 1e6:.0f} MB'
                       if total else event.get('message', f'正在准备 {name}'))
            app.events.put(('update', app.status.set, caption))

        def done(_):
            self.refresh_models(use_recommended=True)
            app.status.set(f'{name} 已就绪。')

        app.submit(f'正在准备 {name}',
                   lambda: self.manager.install(model, progress=progress, cancel_event=app.cancel_event),
                   done, cancellable=True)

    def save(self):
        app = self.app
        if not app._task_available():
            return
        sample = self._editor_values()
        prompt, answer = (value.strip() for value in sample)
        directory = app.dataset.get().strip()
        if not prompt or not answer:
            (self.prompt if not prompt else self.answer).focus_set()
            app.status.set('请填写问题和参考回答。')
            return

        def done(path):
            self._saved_example = sample
            if app.dataset.get().strip() == directory:
                app.invalidate_data_check()
                app.data_notice.set('已保存练习题。开始训练前请重新检查数据。')
                app.refresh_studio()
            self.notice.set(f'已保存到 {path.name}。')
            app.status.set('已保存一条练习题。')

        app.submit('正在保存练习题', lambda: add_training_sample(directory, prompt, answer), done)
