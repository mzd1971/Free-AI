"""Plugin window for drawing and running local ComfyUI media workflows."""

import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import tkinter as tk
from tkinter import filedialog, ttk
import webbrowser

from comfy_media import (
    ComfyMedia, DEFAULT_ADDRESS, MediaError, VIDEO_DURATIONS, VIDEO_GUIDE, VIDEO_SIZES,
    local_address, read_workflow, workflow_fields,
)
from desktop_app import size_text
from paths import ARTIFACTS
from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, label, ui_font
from ui_motion import dismiss_dialog, show_dialog, show_page


_SETTING = 'comfy_media_preferences'
_IMAGE_MODEL = 'image-model'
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
        self.geometry('760x660')
        self.minsize(440, 430)
        self.bind('<Escape>', self.dismiss)
        saved = app.sessions.get(_SETTING, {})
        self.address = tk.StringVar(self, saved.get('address', DEFAULT_ADDRESS) if isinstance(saved, dict)
                                    else DEFAULT_ADDRESS)
        self.notice = tk.StringVar(self)
        self.workflow_label = tk.StringVar(self, '尚未选择工作流')
        self.reference_label = tk.StringVar(self, '沿用工作流内的图片设置')
        self.text_item = tk.StringVar(self)
        self.image_item = tk.StringVar(self)
        self.graph, self.reference = None, None
        self.text_fields, self.image_fields = {}, {}
        self.video_size = tk.StringVar(self, next(iter(VIDEO_SIZES)))
        self.video_seconds = tk.StringVar(self, str(VIDEO_DURATIONS[0]))

        self._active_tab = None
        self._local_result_side_by_side = None
        header = tk.Frame(self, bg=C['bg'])
        header.pack(fill='x', padx=18, pady=(14, 8))
        heading = label(header, '图像与视频', size=18, bold=True, anchor='w')
        heading.grid(row=0, column=0, sticky='w')
        header.columnconfigure(0, weight=1)
        tabs = tk.Frame(header, bg=C['bg'])
        tabs.grid(row=0, column=1, sticky='e')
        header.bind('<Configure>', lambda event: self._place_tabs(event.width, heading, tabs), add='+')
        self.tab_buttons = {}
        for key, caption, icon in (('local', '本机图片', 'image'), ('workflow', '视频与工作流', 'play')):
            button = FlatButton(tabs, caption, lambda key=key: self.select_tab(key), icon=icon,
                                variant='ghost', height=33, font_size=10)
            button.pack(side='left', padx=(3, 0))
            self.tab_buttons[key] = button
        host = tk.Frame(self, bg=C['bg'])
        host.pack(fill='both', expand=True, padx=18, pady=(4, 12))
        self.tab_pages = {key: ScrollArea(host, scrollbar=True) for key in self.tab_buttons}
        self.build_local_image(self.tab_pages['local'].body)
        self.build_workflow(self.tab_pages['workflow'].body)
        for page in self.tab_pages.values():
            page.bind_wheel(page.body)
        self._work_buttons = (self.local_start, self.start, self.check, self.pick_workflow, self.pick_image,
                              self.video_tab, self.workflow_tab)
        self._active_notice = None
        self._downloading_local = app.downloading == _IMAGE_MODEL
        self._download_trace = app.download_status.trace_add('write', self._download_changed)
        self.bind('<Destroy>', self._remove_download_trace, add='+')
        self._download_changed()
        self.set_mode('video')
        self.select_tab('local')
        self.protocol('WM_DELETE_WINDOW', self.dismiss)
        show_dialog(self)

    @staticmethod
    def _place_tabs(width, heading, tabs):
        stacked = heading.winfo_reqwidth() + tabs.winfo_reqwidth() + 12 > width
        row = 1 if stacked else 0
        if tabs.grid_info()['row'] != row:
            tabs.grid_configure(row=row, column=0 if stacked else 1, columnspan=2 if stacked else 1,
                                sticky='w' if stacked else 'e', pady=(6, 0) if stacked else 0)

    def select_tab(self, key):
        if key == self._active_tab:
            return
        previous = self.tab_pages.get(self._active_tab)
        self._active_tab = key
        for name, button in self.tab_buttons.items():
            button.configure(variant='selected' if name == key else 'ghost')
        show_page(self.tab_pages[key], previous, dy=5)

    def build_workflow(self, body):
        card = RoundedFrame(body, radius=14, padding=(14, 12))
        card.pack(fill='x', pady=(0, 8))
        fields = card.body
        _wrap(fields, 'ComfyUI', size=13, bold=True).pack(fill='x')
        _wrap(fields, '本机服务地址', size=10, color=C['muted']).pack(fill='x', pady=(8, 0))
        connection = tk.Frame(fields, bg=C['surface'])
        connection.pack(fill='x', pady=(4, 5))
        ttk.Entry(connection, textvariable=self.address).pack(side='left', fill='x', expand=True, ipady=5)
        self.check = FlatButton(connection, '检查连接', self.probe, height=30)
        self.check.pack(side='left', padx=(5, 0))
        modes = tk.Frame(fields, bg=C['surface'])
        modes.pack(fill='x', pady=(0, 4))
        self.video_tab = FlatButton(modes, '文生视频', lambda: self.set_mode('video'), height=31)
        self.workflow_tab = FlatButton(modes, '自定义工作流', lambda: self.set_mode('workflow'), height=31)
        self.video_tab.pack(side='left')
        self.workflow_tab.pack(side='left', padx=(5, 0))

        video = self.video_fields = tk.Frame(fields, bg=C['surface'])
        _wrap(video, 'Wan2.1 1.3B · 无声 MP4 · 模型文件约 9.8 GB', color=C['muted'], size=10).pack(fill='x')
        self._combo(video, '画面比例', self.video_size).configure(values=tuple(VIDEO_SIZES))
        self._combo(video, '时长（秒，约）', self.video_seconds).configure(values=VIDEO_DURATIONS)
        links = tk.Frame(video, bg=C['surface'])
        links.pack(fill='x')
        for title, url in (('安装 ComfyUI', 'https://docs.comfy.org/installation/comfyui_portable_windows'),
                           ('视频模型安装', VIDEO_GUIDE)):
            FlatButton(links, title, lambda url=url: webbrowser.open(url),
                       variant='ghost', height=28, font_size=10).pack(side='left')

        workflow = self.workflow_fields_frame = tk.Frame(fields, bg=C['surface'])
        workflow_links = tk.Frame(workflow, bg=C['surface'])
        workflow_links.pack(fill='x')
        for title, url in (
            ('安装 ComfyUI', 'https://docs.comfy.org/installation/comfyui_portable_windows'),
            ('H3 图像指南', 'https://docs.comfy.org/tutorials/image/minimax/minimax-h3-image'),
            ('H3 视频指南', 'https://docs.comfy.org/tutorials/video/minimax/minimax-h3-native'),
        ):
            FlatButton(workflow_links, title, lambda url=url: webbrowser.open(url),
                       variant='ghost', height=28, font_size=10).pack(side='left')
        self.pick_workflow = FlatButton(workflow, '选择工作流 JSON', self.choose_workflow, height=30)
        self.pick_workflow.pack(anchor='w', pady=(3, 0))
        _wrap(workflow, textvariable=self.workflow_label, color=C['muted']).pack(fill='x')
        self.text_combo = self._combo(workflow, '提示词输入项', self.text_item)
        self.image_combo = self._combo(workflow, '参考图输入项（可选）', self.image_item)
        reference = tk.Frame(workflow, bg=C['surface'])
        reference.pack(fill='x', pady=3)
        self.pick_image = FlatButton(reference, '换参考图', self.choose_reference, height=29)
        self.pick_image.pack(side='left')
        FlatButton(reference, '清除', self.clear_reference, variant='ghost', height=29).pack(side='left', padx=4)
        _wrap(workflow, textvariable=self.reference_label, color=C['muted']).pack(fill='x')
        self.prompt_label = _wrap(fields, '画面描述', size=10, bold=True)
        self.prompt_label.pack(fill='x')
        self.prompt = tk.Text(fields, height=4, width=1, wrap='word', padx=9, pady=7,
                              font=ui_font(fields, 11), bg=C['input'], fg=C['text'],
                              insertbackground=C['text'], bd=0, highlightthickness=1,
                              highlightbackground=C['card_border'], highlightcolor=C['focus'])
        self.prompt.pack(fill='x', pady=(3, 6))
        actions = tk.Frame(fields, bg=C['surface'])
        actions.pack(fill='x', pady=(7, 0))
        self.start = FlatButton(actions, '开始生成', self.generate, variant='primary', height=34)
        self.start.pack(side='left')
        self.stop = FlatButton(actions, '停止等待', self.stop_waiting, state='disabled', height=34)
        self.stop.pack(side='left', padx=6)
        _wrap(fields, textvariable=self.notice, color=C['muted']).pack(fill='x', pady=(6, 0))
        self.results = tk.Frame(body, bg=C['bg'])
        self.results.pack(fill='x', pady=(0, 6))

    def dismiss(self, event=None):
        return dismiss_dialog(self, self.destroy)

    @staticmethod
    def _combo(parent, caption, variable):
        label(parent, caption, anchor='w', size=10).pack(fill='x', pady=(6, 2))
        widget = ttk.Combobox(parent, textvariable=variable, state='readonly')
        widget.pack(fill='x')
        return widget

    def build_local_image(self, parent):
        grid = self._local_grid = tk.Frame(parent, bg=C['bg'])
        grid.pack(fill='x')
        grid.columnconfigure(0, weight=1)
        self._local_form = RoundedFrame(grid, radius=14, padding=(14, 12))
        self._local_form.grid(row=0, column=0, sticky='ew')
        body = self._local_form.body
        _wrap(body, '图片描述', size=13, bold=True).pack(fill='x')
        _wrap(body, '描述主体、场景和风格。简短英文描述通常更准确。', color=C['muted'], size=10).pack(
            fill='x', pady=(5, 6))
        self.local_prompt = tk.Text(body, height=5, width=1, wrap='word', padx=10, pady=9,
                                    font=ui_font(body, 11), bg=C['input'], fg=C['text'],
                                    insertbackground=C['text'], bd=0, highlightthickness=1,
                                    highlightbackground=C['card_border'], highlightcolor=C['focus'])
        self.local_prompt.pack(fill='x')
        _wrap(body, '512 × 512 PNG · Stable Diffusion 1.5 · CPU', color=C['muted'], size=9).pack(
            fill='x', pady=(8, 6))
        actions = tk.Frame(body, bg=C['surface'])
        actions.pack(fill='x', pady=(4, 0))
        self.local_start = FlatButton(actions, '生成图片', self.basic_image, icon='image',
                                      variant='primary', height=34)
        self.local_start.pack(side='left')
        self.local_stop = FlatButton(actions, '停止生成', self.stop_local, icon='stop', height=34)
        self.local_notice = tk.StringVar(self)
        _wrap(body, textvariable=self.local_notice, color=C['muted'], size=10).pack(fill='x', pady=(5, 0))
        self._result_card = RoundedFrame(grid, radius=14, padding=(14, 12))
        result = self._result_card.body
        _wrap(result, '生成结果', size=13, bold=True).pack(fill='x', pady=(0, 8))
        self.local_results = tk.Frame(result, bg=C['surface'])
        self.local_results.pack(fill='x')
        grid.bind('<Configure>', self._place_local_result, add='+')

    def _place_local_result(self, _event=None):
        if not self.local_results.winfo_children():
            return
        side_by_side = self._local_grid.winfo_width() >= self.app.px(660)
        if side_by_side == self._local_result_side_by_side:
            return
        self._local_result_side_by_side = side_by_side
        self._local_form.grid_configure(sticky='new' if side_by_side else 'ew')
        self._result_card.grid(row=0 if side_by_side else 1, column=int(side_by_side), sticky='new',
                               padx=(12, 0) if side_by_side else 0, pady=0 if side_by_side else (12, 0))

    def _reveal_local_result(self):
        if self._active_tab == 'local' and not self._local_result_side_by_side:
            scroll = self.tab_pages['local']
            offset = self._result_card.winfo_y()
            if offset + self._result_card.winfo_height() > scroll.canvas.winfo_height():
                scroll.canvas.yview_moveto(offset / max(1, scroll.body.winfo_reqheight()))

    def set_mode(self, mode):
        if self.app.busy or getattr(self, 'mode', None) == mode:
            return
        self.mode = mode
        video = mode == 'video'
        active, hidden = ((self.video_fields, self.workflow_fields_frame) if video
                          else (self.workflow_fields_frame, self.video_fields))
        hidden.pack_forget()
        active.pack(fill='x', before=self.prompt_label, pady=(2, 5))
        self.video_tab.configure(variant='selected' if video else 'ghost')
        self.workflow_tab.configure(variant='ghost' if video else 'selected')
        self.check.configure(text='检查环境' if video else '检查连接')
        self.start.configure(text='生成视频' if video else '开始生成')
        self.prompt_label.configure(text='画面描述' if video else '提示词')
        self.notice.set('' if video else '请选择 ComfyUI 导出的 API 格式工作流。')

    def copy_chat_prompt(self, prompt, *, video=False, replace=False):
        tab = 'workflow' if video else 'local'
        self.select_tab(tab)
        if video:
            self.set_mode('video')
        editor = self.prompt if video else self.local_prompt
        if prompt and (replace or not editor.get('1.0', 'end-1c').strip()):
            if replace:
                editor.delete('1.0', 'end')
            editor.insert('1.0', prompt)
        self.tab_pages[tab].canvas.yview_moveto(0)
        editor.focus_set()

    def run_text_request(self, request):
        if self.app.busy:
            return
        video = request.kind == 'video'
        self.copy_chat_prompt(request.prompt, video=video, replace=True)
        if video and request.seconds is not None:
            if request.seconds not in VIDEO_DURATIONS:
                durations = '、'.join(str(seconds) for seconds in VIDEO_DURATIONS)
                self.notice.set(f'当前视频模板可选 {durations} 秒。请调整时长后再生成。')
                return
            self.video_seconds.set(str(request.seconds))
        if not request.prompt:
            return
        if video:
            self.generate()
        elif self.app.manager.ready(_IMAGE_MODEL):
            self.basic_image()
        elif self.app.downloading == _IMAGE_MODEL:
            self.local_notice.set('画图模型正在下载，完成后可以生成。')
        else:
            self.local_notice.set('请先点击「下载画图模型」，准备好后即可生成。')

    def _sync_local_controls(self):
        app = self.app
        downloading = app.downloading == _IMAGE_MODEL
        if downloading:
            caption, icon = '正在下载模型', 'download'
        elif app.manager.ready(_IMAGE_MODEL):
            caption, icon = '生成图片', 'image'
        else:
            size = size_text(app.manager.download_size(_IMAGE_MODEL))
            caption, icon = f'下载画图模型 · {size}', 'download'
        self.local_start.configure(text=caption, icon=icon,
                                   state='disabled' if downloading or self._active_notice is not None else 'normal')
        if downloading or self._active_notice is self.local_notice:
            stopping = app.download_cancel.is_set() if downloading else app.generation_cancel.is_set()
            self.local_stop.configure(text='暂停下载' if downloading else '停止生成',
                                      state='disabled' if stopping else 'normal')
            if not self.local_stop.winfo_manager():
                self.local_stop.pack(side='left', padx=6)
        else:
            self.local_stop.pack_forget()

    def _download_changed(self, *_args):
        downloading = self.app.downloading == _IMAGE_MODEL
        if downloading or self._downloading_local:
            self.local_notice.set(self.app.download_status.get())
        self._downloading_local = downloading
        self._sync_local_controls()

    def _remove_download_trace(self, event):
        if event.widget is self:
            self.app.download_status.trace_remove('write', self._download_trace)

    def basic_image(self):
        app = self.app
        if app.busy:
            self.local_notice.set('等当前任务结束后再生成图片。')
            return
        if not app.manager.ready(_IMAGE_MODEL):
            if app.downloading:
                self.local_notice.set('请先暂停或完成当前下载。')
            else:
                app.start_download(_IMAGE_MODEL, show_progress=False)
            return
        prompt = self.local_prompt.get('1.0', 'end-1c').strip()
        if not prompt:
            self.local_notice.set('先描述你想生成的图片。')
            self.local_prompt.focus_set()
            return
        if len(prompt) > 2000 or '\0' in prompt:
            self.local_notice.set('图片描述最多 2000 字，请移除特殊控制字符。')
            return

        def generate():
            from qwen_chat import runtime

            return runtime().generate_image(prompt, cancel_event=app.generation_cancel)

        self.local_stop.configure(text='停止生成')
        self._run('正在生成图片', generate, self.show_local_image, notice=self.local_notice,
                  stop=self.local_stop, stopped='已停止生成图片。')

    def stop_local(self):
        if self.app.downloading == _IMAGE_MODEL:
            self.app.download_cancel.set()
            self.local_notice.set('正在暂停下载…')
        else:
            self.app.generation_cancel.set()
            self.local_notice.set('正在停止生成…')
        self.local_stop.configure(state='disabled')

    def show_local_image(self, path):
        path = Path(path)
        message = f'图片已保存 · {path.name}'
        self.app.status.set(f'图片已保存 · {path}')
        if not self.winfo_exists():
            return
        self.local_notice.set(message)
        panel = self.local_results
        for child in panel.winfo_children():
            child.destroy()
        try:
            photo = tk.PhotoImage(master=panel, file=str(path)).subsample(2)
        except tk.TclError:
            _wrap(panel, '预览暂不可用。可打开原图查看。', size=10, color=C['muted']).pack(fill='x')
        else:
            preview = tk.Label(panel, image=photo, bg=C['surface'], borderwidth=0)
            preview.photo = photo
            preview.pack(pady=(0, 10))
        actions = tk.Frame(panel, bg=C['surface'])
        actions.pack(fill='x')
        FlatButton(actions, '另存为', lambda: self.save_local_image(path), icon='save',
                   variant='secondary', height=31, font_size=10).pack(side='left')
        FlatButton(actions, '打开原图', lambda: self.open_result(path, self.local_notice), icon='external_link',
                   variant='ghost', height=31, font_size=10).pack(side='left', padx=(6, 0))
        self._place_local_result()
        self.tab_pages['local'].bind_wheel(panel)
        if self._active_tab == 'local':
            self.update_idletasks()
            self._reveal_local_result()

    def save_local_image(self, path):
        chosen = filedialog.asksaveasfilename(parent=self, title='另存为 PNG', initialfile=path.name,
                                               defaultextension='.png', filetypes=[('PNG 图片', '*.png')])
        if not chosen:
            return
        target = Path(chosen)
        if target.suffix.lower() != '.png':
            self.local_notice.set('请选择 PNG 文件名。')
            return
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.freeai-image-', delete=False) as file:
                temporary = Path(file.name)
                with path.open('rb') as source:
                    shutil.copyfileobj(source, file)
            temporary.replace(target)
        except OSError:
            self.local_notice.set('无法保存图片，请检查保存位置和访问权限。')
        else:
            self.local_notice.set(f'图片已另存为 {target.name}')
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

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
        self.set_mode('workflow')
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

    def _run(self, title, work, done, *, notice, stop=None, stopped=''):
        self._active_notice = notice
        notice.set(title + '…')
        for button in self._work_buttons:
            button.configure(state='disabled')
        if stop is not None:
            stop.configure(state='normal')
            if stop is self.local_stop and not stop.winfo_manager():
                stop.pack(side='left', padx=6)

        def attempt():
            try:
                return work(), ''
            except (OSError, ValueError, RuntimeError) as error:
                message = str(error).strip() if isinstance(error, (ValueError, RuntimeError)) else ''
                return None, (message or '操作失败，请检查本机文件和可用空间。')

        def finish(result):
            value, error = result
            self._active_notice = None
            if self.winfo_exists():
                for button in self._work_buttons:
                    button.configure(state='normal')
                if stop is not None:
                    stop.configure(state='disabled')
                self._sync_local_controls()
            if error:
                message = stopped if stopped and self.app.generation_cancel.is_set() else error
                self.app.status.set(message)
                if self.winfo_exists():
                    notice.set(message)
            else:
                done(value)

        self.app.submit(title, attempt, finish, cancellable=stop is not None)

    def probe(self):
        if self.app.busy:
            return
        try:
            client = self._client()
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.set(str(error))
            return
        video = self.mode == 'video'
        message = 'ComfyUI 和视频模型已就绪。' if video else '已连接到本机 ComfyUI。'
        self._run('正在检查本机 ComfyUI', client.probe_video if video else client.probe,
                  lambda _value: self.notice.set(message) if self.winfo_exists() else None, notice=self.notice)

    def generate(self):
        if self.app.busy:
            return
        target = self.text_fields.get(self.text_item.get())
        prompt = self.prompt.get('1.0', 'end-1c').strip()
        video = self.mode == 'video'
        if not prompt or (not video and not target):
            self.notice.set('请填写画面描述。' if video else '请选择工作流的提示词输入项，并填写要生成的内容。')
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

        cancel = self.app.generation_cancel
        if video:
            size, seconds = self.video_size.get(), int(self.video_seconds.get())

            def work():
                return client.generate_video(prompt, _FOLDER, size=size, seconds=seconds, cancel=cancel, queued=queued)
        else:
            def work():
                return client.generate(graph, target, prompt, _FOLDER, cancel=cancel,
                                       reference=reference, image_slot=image, queued=queued)
        self._run('正在准备视频任务' if video else '正在提交媒体工作流', work, self.show_results,
                  notice=self.notice, stop=self.stop, stopped='已停止等待。若任务正在渲染，可在 ComfyUI 停止。')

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
            action = '播放视频' if path.suffix in ('.mp4', '.webm', '.mov') else '打开文件'
            FlatButton(self.results, f'{action} {index} · {path.suffix.upper()[1:]}',
                       lambda path=path: self.open_result(path), height=30).pack(anchor='w', pady=2)
        FlatButton(self.results, '打开保存文件夹', lambda: self.open_result(_FOLDER),
                   variant='ghost', height=29).pack(anchor='w')

    def open_result(self, path, notice=None):
        try:
            os.startfile(path)
        except OSError:
            (self.notice if notice is None else notice).set('系统无法打开文件，请检查默认应用。')


def show_media(app, *, prompt=None, video=False):
    panel = getattr(app, '_image_plugin_panel', None)
    if panel is not None and panel.winfo_exists():
        if panel._motion_closing:
            show_dialog(panel)
        panel.lift()
    elif not app.busy:
        panel = app._image_plugin_panel = MediaPanel(app)
    else:
        return
    if video or prompt is not None:
        panel.copy_chat_prompt(prompt, video=video)
    return panel
