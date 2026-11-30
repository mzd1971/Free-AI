"""Graphical action and selection popovers for the conversation composer."""

from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from typing import Callable

from app_skills import skill_catalog
from app_state import CONTEXTS
from model_catalog import chat_models, model_name
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, label, ui_font
from ui_popover import Popover


@dataclass(frozen=True)
class ActionOption:
    key: str
    title: str
    description: str
    icon: str
    command: Callable[[], object]
    status: str = ''
    selected: bool = False
    enabled: bool = True


class ActionRow(RoundedFrame):
    """A single focusable target, including its icon, text and status."""

    def __init__(self, parent, option, activate, px):
        super().__init__(parent, radius=11, padding=(9, 7), border=C['card_border'],
                         takefocus=option.enabled)
        self.option, self._activate = option, activate
        self._hovered = False
        cursor = 'hand2' if option.enabled else 'arrow'
        muted = C['muted'] if option.enabled else C['disabled_fg']

        self.body.columnconfigure(1, weight=1)
        tile = tk.Frame(self.body, bg=C['tint'] if option.enabled else C['disabled_bg'])
        tile.grid(row=0, column=0, padx=(0, px(9)), sticky='n')
        icon = Icon(tile, option.icon, size=18, color=C['accent'] if option.enabled else muted)
        icon.pack(padx=px(7), pady=px(7))

        words = tk.Frame(self.body)
        words.grid(row=0, column=1, sticky='ew')
        title = label(words, option.title, size=11, bold=True, anchor='w', justify='left',
                      color=C['text'] if option.enabled else muted, wraplength=px(250))
        title.pack(fill='x')
        description = label(words, option.description, size=9, color=muted, anchor='w', justify='left',
                            wraplength=px(250))
        description.pack(fill='x', pady=(px(2), 0))
        words.bind('<Configure>', lambda event: self._wrap(event, title, description, px(84)))

        state = tk.Frame(self.body)
        state.grid(row=0, column=2, padx=(px(7), 0), sticky='e')
        self._background_widgets = [self.body, words, title, description, state]
        if option.selected:
            selected = label(state, '当前使用', size=9, bold=True, color=C['selection_fg'], padx=px(5), pady=px(2))
            selected.configure(bg=C['selection_bg'])
            selected.pack(anchor='e')
        if option.status:
            status = label(state, option.status, size=9, color=muted)
            status.pack(anchor='e', pady=(px(3) if option.selected else 0, 0))
            self._background_widgets.append(status)

        if option.enabled:
            self._bind_pointer(self, cursor)
            self.bind('<Return>', self._invoke_event)
            self.bind('<KP_Enter>', self._invoke_event)
            self.bind('<space>', self._invoke_event)
            self.bind('<FocusIn>', self._redraw)
            self.bind('<FocusOut>', self._redraw)
        self._redraw()

    @staticmethod
    def _wrap(event, title, description, minimum):
        width = max(minimum, event.width)
        for widget in (title, description):
            if int(widget.cget('wraplength')) != width:
                widget.configure(wraplength=width)

    def _bind_pointer(self, widget, cursor):
        widget.configure(cursor=cursor)
        widget.bind('<Button-1>', lambda event: self.focus_set())
        widget.bind('<ButtonRelease-1>', self._invoke_event)
        widget.bind('<Enter>', self._update_hover)
        widget.bind('<Leave>', self._update_hover)
        for child in widget.winfo_children():
            self._bind_pointer(child, cursor)

    def _update_hover(self, event):
        hovered = self._contains_pointer(event)
        if self._hovered != hovered:
            self._hovered = hovered
            self._redraw()

    def _contains_pointer(self, event):
        left, top = self.winfo_rootx(), self.winfo_rooty()
        return (left <= event.x_root < left + self.winfo_width()
                and top <= event.y_root < top + self.winfo_height())

    def _redraw(self, event=None):
        focused = self.focus_get() is self
        self.color = (C.get('selected_bg', C['tint']) if self.option.selected else
                      C['hover'] if self._hovered else C['surface'])
        self.border = C['focus'] if focused or self.option.selected else C['card_border']
        for widget in self._background_widgets:
            widget.configure(bg=self.color)
        self.draw()

    def _invoke_event(self, event):
        if event.type != tk.EventType.ButtonRelease or self._contains_pointer(event):
            self.invoke()
        return 'break'

    def invoke(self):
        if self.option.enabled:
            return self._activate(self.option.command)


class ContextUsagePopover(Popover):
    def __init__(self, owner):
        super().__init__(owner, '上下文用量', subtitle='当前对话 · 最近用量', icon='book', width=300)
        metrics = tk.Frame(self.body, bg=C['surface'])
        metrics.pack(fill='x')
        self.amount = label(metrics, size=10, color=C['muted'], anchor='w')
        self.amount.pack(side='left')
        self.percent = label(metrics, size=13, bold=True, anchor='e')
        self.percent.pack(side='right')
        self.progress = ttk.Progressbar(self.body, maximum=100)
        self.source = label(self.body, size=9, color=C['muted'], justify='left', anchor='w',
                            wraplength=self.px(250))
        self.source.pack(fill='x', pady=(self.px(7), 0))
        self.finish()

    def update_usage(self, usage):
        self.progress.pack_forget()
        self.percent.configure(text='')
        if usage is None:
            self.amount.configure(text='暂无用量数据')
            self.source.configure(text='模型请求提供用量后会在这里显示。')
            return
        used, limit = usage['used'], usage['limit']
        unit = '字节' if usage['unit'] == 'bytes' else 'tokens'
        self.source.configure(text=usage['source'])
        if limit is None:
            self.amount.configure(text=f'已用 {used:,} {unit}')
            self.source.configure(text=usage['source'] + ' · 容量未知')
            return
        self.amount.configure(text=f'{used:,} / {limit:,} {unit}')
        if limit == 0:
            self.percent.configure(text='容量不足')
            return
        percent = used * 100 / limit
        self.percent.configure(text=f'{percent:.1f}%')
        self.progress.configure(value=min(percent, 100))
        self.progress.pack(fill='x', before=self.source, pady=(self.px(8), 0))


class ActionPopover(Popover):
    def __init__(self, owner, title, sections, *, subtitle='', icon='grid', search='', width=480):
        super().__init__(owner, title, subtitle=subtitle, icon=icon, width=width)
        self.sections = sections
        self.query = self.search_entry = None
        if search:
            self._build_search(search)
        self.results = tk.Frame(self.body, bg=C['surface'])
        self.results.pack(fill='x')
        self.rows = {}
        self._render_options()
        self.finish()
        self._query_trace = self.query.trace_add('write', self._filter) if self.query is not None else None

    def open(self, anchor):
        super().open(anchor)
        if self.opened and self.search_entry is not None:
            self.search_entry.focus_set()

    def destroy(self):
        if self._query_trace is not None:
            self.query.trace_remove('write', self._query_trace)
            self._query_trace = None
        super().destroy()

    def _build_search(self, caption):
        self.query = tk.StringVar(self)
        search_shell = RoundedFrame(self.scroll.master, radius=10, padding=(4, 2),
                                    bg=C['side'], border=C['line'])
        search_shell.pack(fill='x', before=self.scroll, pady=(self.px(10), 0))
        search_bar = search_shell.body
        Icon(search_bar, 'search', size=16, color=C['muted']).pack(side='left', padx=self.px(8))
        label(search_bar, caption, size=9, color=C['muted']).pack(side='left', padx=(0, self.px(7)))
        self.search_entry = tk.Entry(search_bar, textvariable=self.query, font=ui_font(self, 10),
                                     bg=C['side'], fg=C['text'], insertbackground=C['accent'],
                                     selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                                     relief='flat', bd=0, highlightthickness=0)
        self.search_entry.pack(side='left', fill='x', expand=True, ipady=self.px(5))
        self.search_entry.bind('<Down>', self._focus_first_option)
        self.search_entry.bind('<Return>', self._invoke_first_option)
        FlatButton(search_bar, '', self._clear_query, icon='close', variant='ghost',
                   width=28, height=28, font_size=9).pack(side='right', padx=self.px(3))

    def _clear_query(self):
        self.query.set('')
        self.search_entry.focus_set()

    def _focus_first_option(self, event):
        row = next((row for row in self.rows.values() if row.option.enabled), None)
        if row is not None:
            row.focus_set()
        return 'break'

    def _invoke_first_option(self, event):
        if self.query.get().strip():
            row = next((row for row in self.rows.values() if row.option.enabled), None)
            if row is not None:
                row.invoke()
        return 'break'

    def _filter(self, *_):
        self._render_options()
        for child in self.results.winfo_children():
            self.scroll.bind_wheel(child)
        self.scroll.canvas.yview_moveto(0)

    def _render_options(self):
        for child in self.results.winfo_children():
            child.destroy()
        self.rows.clear()
        terms = self.query.get().casefold().split() if self.query is not None else ()
        for heading, options in self.sections:
            matches = [option for option in options if self._matches(option, terms)]
            if not matches:
                continue
            if heading:
                label(self.results, heading, size=9, color=C['muted'], bold=True).pack(
                    anchor='w', padx=self.px(2), pady=(self.px(8) if self.rows else 0, self.px(4)))
            for option in matches:
                row = ActionRow(self.results, option, self._run, self.px)
                row.pack(fill='x', pady=(0, self.px(4)))
                row.bind('<FocusIn>', self._reveal_row, add='+')
                self.rows[option.key] = row
        if not self.rows:
            label(self.results, '没有匹配的选项', size=10, color=C['muted']).pack(pady=self.px(18))

    @staticmethod
    def _matches(option, terms):
        fields = (option.key, option.title, option.description, option.status,
                  '当前使用' if option.selected else '')
        haystack = ' '.join(fields).casefold()
        return all(term in haystack for term in terms)

    def _reveal_row(self, event):
        row, canvas = event.widget, self.scroll.canvas
        top = row.winfo_y()
        viewport_top = canvas.canvasy(0)
        viewport_height = canvas.winfo_height()
        bottom = top + row.winfo_height()
        if top < viewport_top:
            canvas.yview_moveto(top / max(1, self.body.winfo_reqheight()))
        elif bottom > viewport_top + viewport_height:
            canvas.yview_moveto((bottom - viewport_height) / max(1, self.body.winfo_reqheight()))

    def _run(self, command):
        if self.opened:
            self.close(restore_focus=True)
            return command()


def model_options(app):
    app.manager.refresh_trained_models()
    profile = app.api_settings.public()
    idle = not app.busy
    api = ActionOption('api', '联网 API', '服务商模型 · ' + profile['model'], 'globe', app.enable_api,
                       status='已配置' if profile.get('key_available') else '待配置',
                       selected=app.backend == 'api', enabled=idle)
    configure = ActionOption('api-settings', '配置 API 连接', '设置服务商、模型名和密钥。',
                             'settings', app.show_api_settings)
    models = []
    for spec in chat_models(app.manager.catalog):
        identity = spec['id']
        ready = app.manager.ready(identity)
        status = '已下载' if ready else '文件待检查' if spec.get('local_training') else '未下载'
        command = (lambda i=identity: app.enable_model(i)) if ready else lambda: app.show_capabilities('models')
        models.append(ActionOption(identity, model_name(app.manager.catalog, identity),
                                   spec.get('description') or '通过本机模型处理对话。',
                                   'grid' if ready else 'download', command, status=status,
                                   selected=app.backend == 'local' and identity == app.selected_model,
                                   enabled=idle or not ready))
    catalog = ActionOption('model-catalog', '查看全部模型与下载大小', '在能力中心比较模型并管理下载。',
                           'folder', lambda: app.show_capabilities('models'))
    return (('联网服务', (api, configure)), ('本机模型', models), ('', (catalog,)))


def skill_options(app):
    icons = {'general': 'sparkle', 'writing': 'edit', 'translate': 'globe', 'summarize': 'file',
             'code_review': 'code', 'study': 'book', 'plan': 'checklist',
             'office_word': 'file', 'office_excel': 'grid', 'office_ppt': 'image',
             'calculator': 'terminal', 'json_check': 'code', 'csv_summary': 'grid'}
    prompts, tools = [], []
    for spec in skill_catalog():
        identity = spec['id']
        uses_model = spec['requires_model']
        option = ActionOption(identity, spec['title'], spec['description'].removesuffix('，无需模型。').rstrip('。') + '。',
                              icons.get(identity, 'sparkle'), lambda i=identity: app.select_skill(i),
                              status='需要模型' if uses_model else '无需模型',
                              selected=app.skill.get() == identity, enabled=not app.busy)
        (prompts if uses_model else tools).append(option)
    details = ActionOption('skill-details', '查看技能说明', '浏览技能的用途和输入要求。', 'book',
                           lambda: app.show_capabilities('skills'))
    return (('模型技能', prompts), ('本机工具', tools), ('', (details,)))


def toolbox_options(app):
    training = getattr(app, 'trainer', None)
    return (('', (
        ActionOption('models', '模型与扩展', '查找、下载和管理模型。', 'grid', app.show_capabilities),
        ActionOption('training', '训练工作台', '训练模型、查看训练记录和经验。', 'sparkle', app.open_training,
                     status='训练中' if training is not None and training.busy else ''),
    )),)


def attachment_options(app):
    idle = not app.busy
    add = (
        ActionOption('text', '添加文字资料', '将 TXT、Markdown 等文字资料加入草稿。', 'file',
                     app.attach_text, enabled=idle),
        ActionOption('office', '添加 Office 文件', '读取 Word、Excel、PowerPoint 文件中的文字或表格。',
                     'file', app.attach_office, enabled=idle),
        ActionOption('image', '添加图片', '选择 PNG、JPG 等图片，再输入想问的问题。', 'image',
                     app.attach_image, status='可选扩展', enabled=idle),
        ActionOption('csv', '选择 CSV 文件做统计', '在本机查看空白项、数值范围等统计结果。', 'grid',
                     app.choose_skill_file, status='无需模型', enabled=idle),
        ActionOption('assistant-csv', '让助手分析 CSV', '选择表格并输入分析要求，由助手解读统计结果。', 'sparkle',
                     lambda: app.choose_skill_file(assistant=True), enabled=idle),
    )
    media = (
        ActionOption('audio', '录音转成文字', '选择 WAV 文件，将识别出的文字加入草稿。', 'microphone',
                     app.attach_audio, status='可选扩展', enabled=idle),
        ActionOption('generate-image', '生成图像或视频', '使用本机画图或 ComfyUI 工作流。', 'image',
                     lambda: app.open_plugin_action('comfy-media'), status='可选扩展', enabled=idle),
    )
    files = [(key, title, Path(path).name) for key, title, path in
             (('image_path', '图片', app.image_path), ('skill_file', 'CSV', app.skill_file)) if path]
    remove = [ActionOption('clear', '移除已选文件', '、'.join(name for _, _, name in files),
                           'trash', app.clear_attachments, enabled=idle)] if files else []
    if len(files) > 1:
        remove.extend(ActionOption('remove-' + key, '仅移除' + title, name, 'trash',
                                   lambda key=key: app._remove_draft_attachment(key), enabled=idle)
                      for key, title, name in files)
    return (('添加到草稿', add), ('音频与图片', media), ('已选文件', remove))


def answer_options(app):
    from deliverables_panel import open_recent

    idle = not app.busy
    selection = [ActionOption('context', '对话长度', '选择对话与资料可以使用的上下文长度。', 'book',
                              lambda: app.context_menu(app.more_button), status=app.context.get().split(' · ')[0],
                              enabled=idle),
                 ActionOption('deliverables', '交付文件', '查看文件、验证记录和来源对话。', 'file',
                              lambda: open_recent(app), enabled=idle)]
    if not app.project.enabled.get():
        selection.append(ActionOption('skill', '选择技能', '切换任务用途或本机小工具。', 'sparkle',
                                      lambda: app.skill_menu(app.more_button), enabled=idle))
    answer = [ActionOption(key, title, description, icon, command, enabled=idle)
              for key, title, description, icon, command in (
        ('copy', '复制回答', '复制最近一次回答到剪贴板。', 'copy', app.copy_answer),
        ('save', '保存回答', '将最近一次回答保存为 Markdown 或文本。', 'save', app.export_answer),
        ('export-office', '导出为 Office 文件', '把回答另存为 Word、Excel 或 PowerPoint。', 'file', app.export_office),
        ('read', '读给我听', '用系统语音朗读最近一次回答。', 'volume', app.read_aloud),
        ('correct', '纠正这次回答', '为最近一次回答提交本机反馈。', 'edit', app.open_epistemology),
    )] if app.last_answer else []
    if not app.project.enabled.get():
        answer.extend((
            ActionOption('review-answer', '复盘后再答', '重新分析当前输入或上一问，重点回应这次的要求。',
                         'sparkle', app.review_current_answer, enabled=idle),
            ActionOption('review-method', '编辑思考.md', '设置当前 AI 的本地复盘方法。',
                         'edit', app.open_review_file),
            ActionOption('review-log', '查看思考过程.md', '查看当前 AI 的复盘原因和结果。',
                         'file', lambda: app.open_review_file(log=True)),
        ))
    if app.last_tool_result:
        answer.append(ActionOption('execution', '查看实际执行记录', '查看工具完成的操作和结果。', 'checklist',
                                   lambda: app.show_details('实际执行记录', app.last_tool_result)))
    return (('对话选项', selection), ('回答操作', answer))


def context_options(app):
    descriptions = {
        4096: '适合日常问答与短资料。',
        16384: '适合阅读和总结长资料。',
        32768: '为长文或多轮讨论保留更多上下文。',
    }

    def select_context(value):
        app.context.set(value)
        app.change_context()

    options = []
    for value, tokens in CONTEXTS.items():
        title, _, size = value.partition(' · ')
        description = descriptions.get(tokens, '调整对话和资料可用的上下文。')
        options.append(ActionOption(value, title, description, 'book', lambda v=value: select_context(v),
                                    status=size, selected=app.context.get() == value, enabled=not app.busy))
    return (('', options),)


def capability_options(app, identity):
    def verify():
        return app.submit('正在检查文件', lambda: app.manager.verify(identity),
                          lambda value: app.status.set('完整性检查：' + str(value)))

    return (('', (
        ActionOption('verify', '检查完整性', '核对已下载文件是否完整。', 'checklist', verify,
                     enabled=not app.busy and not app.downloading),
        ActionOption('source', '来源与许可', '查看模型来源、固定版本与许可说明。', 'info',
                     lambda: app.package_details(identity)),
        ActionOption('remove', '移除这项能力', '移除下载的文件，保留聊天和经验；操作前会确认。', 'trash',
                     lambda: app.remove_capability(identity), enabled=not app.busy and not app.downloading),
    )),)
