"""Plugin window for drawing and running local ComfyUI media workflows."""

import os
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, ttk
import webbrowser

from comfy_media import ComfyMedia, DEFAULT_ADDRESS, MediaError, local_address, read_workflow, workflow_fields
from paths import ARTIFACTS
from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, label, ui_font
from ui_motion import dismiss_dialog, show_dialog


_SETTING = 'comfy_media_preferences'
_FOLDER = ARTIFACTS / 'media' / 'comfyui'


def _wrap(parent, text='', **options):
    display = label(parent, text, anchor='w', justify='left', **options)
    display.bind('<Configure>', lambda event: display.configure(wraplength=max(1, event.width)))
    return display


class MediaPanel(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root, bg=C['bg'])
        self.withdraw()
        self.app = app
        self.title('图像与视频 · Free AI')
        self.transient(app.root)
        self.geometry('680x690')
        self.minsize(440, 430)
        self.bind('<Escape>', self.dismiss)
        saved = app.sessions.get(_SETTING, {})
        self.address = tk.StringVar(self, saved.get('address', DEFAULT_ADDRESS) if isinstance(saved, dict)
                                    else DEFAULT_ADDRESS)
        self.notice = tk.StringVar(self, '从 ComfyUI 导出 API 格式的工作流，再选择要替换的提示词。')
        self.workflow_label = tk.StringVar(self, '尚未选择工作流')
        self.reference_label = tk.StringVar(self, '沿用工作流内的图片设置')
        self.text_item = tk.StringVar(self)
        self.image_item = tk.StringVar(self)
        self.graph, self.reference = None, None
        self.text_fields, self.image_fields = {}, {}

        scroll = ScrollArea(self, scrollbar=True)
        scroll.pack(fill='both', expand=True, padx=14, pady=8)
        body = scroll.body
        _wrap(body, '图像与视频', size=20, bold=True).pack(fill='x', pady=(4, 8))
        local = RoundedFrame(body, radius=12, padding=(12, 9))
        local.pack(fill='x', pady=(0, 8))
        _wrap(local.body, '本机画图 · Stable Diffusion 1.5', size=12, bold=True).pack(fill='x')
        button = FlatButton(local.body, '开始画图' if app.manager.ready('image-model') else '准备画图组件',
                            self.basic_image, height=31)
        button.pack(anchor='w', pady=(5, 0))

        card = RoundedFrame(body, radius=12, padding=(12, 9))
        card.pack(fill='x')
        fields = card.body
        _wrap(fields, 'ComfyUI · 工作流生成', size=13, bold=True).pack(fill='x')
        connection = tk.Frame(fields, bg=C['surface'])
        connection.pack(fill='x', pady=5)
        ttk.Entry(connection, textvariable=self.address).pack(side='left', fill='x', expand=True)
        self.check = FlatButton(connection, '检查连接', self.probe, height=30)
        self.check.pack(side='left', padx=(5, 0))
        links = tk.Frame(fields, bg=C['surface'])
        links.pack(fill='x', pady=(0, 4))
        for title, url in (
            ('安装 ComfyUI', 'https://docs.comfy.org/installation/comfyui_portable_windows'),
            ('H3 图像指南', 'https://docs.comfy.org/tutorials/image/minimax/minimax-h3-image'),
            ('H3 视频指南', 'https://docs.comfy.org/tutorials/video/minimax/minimax-h3-native'),
        ):
            FlatButton(links, title, lambda url=url: webbrowser.open(url), variant='ghost', height=27).pack(side='left')

        self.pick_workflow = FlatButton(fields, '选择工作流 JSON', self.choose_workflow, height=30)
        self.pick_workflow.pack(anchor='w', pady=(3, 0))
        _wrap(fields, textvariable=self.workflow_label, color=C['muted']).pack(fill='x')
        self.text_combo = self._combo(fields, '提示词输入项', self.text_item)
        self.prompt = tk.Text(fields, height=4, wrap='word', padx=7, pady=5,
                              font=ui_font(fields, 11), bg=C['input'], fg=C['text'])
        self.prompt.pack(fill='x', pady=(3, 6))
        self.image_combo = self._combo(fields, '参考图输入项（可选）', self.image_item)
        reference = tk.Frame(fields, bg=C['surface'])
        reference.pack(fill='x', pady=3)
        self.pick_image = FlatButton(reference, '换参考图', self.choose_reference, height=29)
        self.pick_image.pack(side='left')
        FlatButton(reference, '清除', self.clear_reference, variant='ghost', height=29).pack(side='left', padx=4)
        _wrap(fields, textvariable=self.reference_label, color=C['muted']).pack(fill='x')
        actions = tk.Frame(fields, bg=C['surface'])
        actions.pack(fill='x', pady=(7, 0))
        self.start = FlatButton(actions, '开始生成', self.generate, variant='primary', height=34)
        self.start.pack(side='left')
        self.stop = FlatButton(actions, '停止等待', self.stop_waiting, state='disabled', height=34)
        self.stop.pack(side='left', padx=6)
        _wrap(fields, textvariable=self.notice, color=C['muted']).pack(fill='x', pady=(6, 0))
        self.results = tk.Frame(body, bg=C['bg'])
        self.results.pack(fill='x', pady=6)
        scroll.bind_wheel(body)
        self.protocol('WM_DELETE_WINDOW', self.dismiss)
        show_dialog(self)

    def dismiss(self, event=None):
        return dismiss_dialog(self, self.destroy)

    @staticmethod
    def _combo(parent, caption, variable):
        label(parent, caption, anchor='w', size=10).pack(fill='x', pady=(6, 2))
        widget = ttk.Combobox(parent, textvariable=variable, state='readonly')
        widget.pack(fill='x')
        return widget

    def basic_image(self):
        if self.app.busy:
            return
        self.destroy()
        self.app.draw_image()

    def _client(self):
        address = local_address(self.address.get())
        self.app.sessions.set(_SETTING, {'address': address})
        self.address.set(address)
        return ComfyMedia(address)

    def choose_workflow(self):
        if self.app.busy:
            return
        path = filedialog.askopenfilename(parent=self, title='选择 ComfyUI API 格式工作流', filetypes=[('JSON', '*.json')])
        if not path:
            return
        try:
            graph = read_workflow(path)
            texts, images = workflow_fields(graph)
            if not texts:
                raise MediaError('工作流里没有可从插件填写的文字输入项。')
        except (MediaError, OSError) as error:
            self.notice.set(str(error))
            return
        self.graph, self.text_fields, self.image_fields = graph, texts, images
        self.workflow_label.set(Path(path).name)
        self.text_combo.configure(values=list(texts))
        self.image_combo.configure(values=list(images))
        self.text_item.set(next(iter(texts)) if len(texts) == 1 else '')
        self.image_item.set(next(iter(images)) if len(images) == 1 else '')
        self.clear_reference()
        self.notice.set('设置好输入项后可开始生成。尺寸、步数和音频由工作流设置。')

    def choose_reference(self):
        if not self.app.busy and self.image_item.get() in self.image_fields:
            path = filedialog.askopenfilename(parent=self, title='选择参考图', filetypes=[('图片', '*.png *.jpg *.jpeg *.webp')])
            if path:
                self.reference = Path(path)
                self.reference_label.set(self.reference.name)
        else:
            self.notice.set('先选一个工作流中的参考图输入项。')

    def clear_reference(self):
        if not self.app.busy:
            self.reference = None
            self.reference_label.set('沿用工作流内的图片设置')

    def _run(self, title, work, done, *, can_stop=False):
        self.notice.set(title + '…')
        for button in (self.start, self.check, self.pick_workflow, self.pick_image):
            button.configure(state='disabled')
        self.stop.configure(state='normal' if can_stop else 'disabled')

        def attempt():
            try:
                return work(), ''
            except (OSError, ValueError, RecursionError) as error:
                message = str(error) if isinstance(error, MediaError) else '操作失败，请检查本机文件或 ComfyUI 工作流。'
                return None, message

        def finish(result):
            value, error = result
            if self.winfo_exists():
                for button in (self.start, self.check, self.pick_workflow, self.pick_image):
                    button.configure(state='normal')
                self.stop.configure(state='disabled')
            if error:
                message = ('已停止等待。若任务正在渲染，可在 ComfyUI 停止。'
                           if self.app.generation_cancel.is_set() else error)
                self.app.status.set(message)
                if self.winfo_exists():
                    self.notice.set(message)
            else:
                done(value)

        self.app.submit(title, attempt, finish, cancellable=can_stop)

    def probe(self):
        if self.app.busy:
            return
        try:
            client = self._client()
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.set(str(error))
            return
        self._run('正在检查本机 ComfyUI', client.probe,
                  lambda _value: self.notice.set('已连接到本机 ComfyUI。') if self.winfo_exists() else None)

    def generate(self):
        if self.app.busy:
            return
        target = self.text_fields.get(self.text_item.get())
        prompt = self.prompt.get('1.0', 'end-1c').strip()
        if not target or not prompt:
            self.notice.set('请选择工作流的提示词输入项，并填写要生成的内容。')
            return
        try:
            client = self._client()
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.set(str(error))
            return
        graph, reference = self.graph, self.reference
        image = self.image_fields.get(self.image_item.get())

        def queued(identity):
            def show(value):
                if self.winfo_exists():
                    self.notice.set('已提交 ComfyUI，等待生成 · ' + value)
            self.app.events.put(('update', show, identity))

        self._run('正在提交媒体工作流', lambda: client.generate(
            graph, target, prompt, _FOLDER, cancel=self.app.generation_cancel,
            reference=reference, image_slot=image, queued=queued), self.show_results, can_stop=True)

    def stop_waiting(self):
        self.app.generation_cancel.set()
        self.stop.configure(state='disabled')
        self.notice.set('正在停止等待…')

    def show_results(self, files):
        self.app.status.set(f'已保存 {len(files)} 个媒体文件 · {_FOLDER}')
        if not self.winfo_exists():
            return
        self.notice.set(f'已保存 {len(files)} 个媒体文件。')
        for child in self.results.winfo_children():
            child.destroy()
        for index, path in enumerate(files, 1):
            FlatButton(self.results, f'打开文件 {index} · {path.suffix.upper()[1:]}',
                       lambda path=path: self.open_result(path), height=30).pack(anchor='w', pady=2)
        FlatButton(self.results, '打开保存文件夹', lambda: self.open_result(_FOLDER),
                   variant='ghost', height=29).pack(anchor='w')

    def open_result(self, path):
        try:
            os.startfile(path)
        except OSError:
            self.notice.set('系统无法打开文件，请检查默认应用。')


def show_media(app):
    panel = getattr(app, '_image_plugin_panel', None)
    if panel is not None and panel.winfo_exists():
        if panel._motion_closing:
            show_dialog(panel)
        panel.lift()
        return panel
    if not app.busy:
        app._image_plugin_panel = MediaPanel(app)
        return app._image_plugin_panel
