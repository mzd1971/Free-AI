"""Graphical action and selection popovers for the conversation composer."""

from dataclasses import dataclass
import logging
from pathlib import Path
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

from app_skills import skill_catalog
from app_state import CONTEXTS, CONVERSATION_QUERY_LIMIT
from keyboard_shortcuts import is_ime_event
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

    def __init__(self, parent, option, activate, px, *, compact=False):
        super().__init__(parent, radius=8 if compact else 11,
                         padding=(8, 5) if compact else (9, 7),
                         border=C['surface'] if compact else C['card_border'],
                         takefocus=option.enabled)
        self.option, self._activate, self._compact = option, activate, compact
        self._hovered = False
        cursor = 'hand2' if option.enabled else 'arrow'
        muted = C['muted'] if option.enabled else C['disabled_fg']

        self.body.columnconfigure(1, weight=1)
        tile = tk.Frame(self.body, bg=C['tint'] if option.enabled else C['disabled_bg'])
        tile.grid(row=0, column=0, padx=(0, px(9)), sticky='n')
        icon = Icon(tile, option.icon, size=18, color=C['accent'] if option.enabled else muted)
        icon.pack(padx=px(0 if compact else 7), pady=px(3 if compact else 7))

        words = tk.Frame(self.body)
        words.grid(row=0, column=1, sticky='ew')
        title = label(words, option.title, size=11, bold=True, anchor='w', justify='left',
                      color=C['text'] if option.enabled else muted, wraplength=px(250))
        title.pack(fill='x')
        description = label(words, option.description, size=9, color=muted, anchor='w', justify='left',
                            wraplength=px(250))
        if option.description:
            description.pack(fill='x', pady=(px(2), 0))
        words.bind('<Configure>', lambda event: self._wrap(event, title, description, px(84)))

        state = tk.Frame(self.body)
        state.grid(row=0, column=2, padx=(px(7), 0), sticky='e')
        self._background_widgets = [self.body, words, title, description, state]
        if compact:
            self._background_widgets.extend((tile, icon))
            self.body.columnconfigure(2, minsize=px(21))
            if option.selected:
                check = Icon(state, 'check', size=15, color=C['accent'])
                check.pack(anchor='e')
                self._background_widgets.append(check)
        elif option.selected:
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
        self.border = (C['focus'] if focused or (self.option.selected and not self._compact)
                       else self.color if self._compact else C['card_border'])
        for widget in self._background_widgets:
            widget.configure(bg=self.color)
        self.draw()

    def _invoke_event(self, event):
        if event.type == tk.EventType.KeyPress and is_ime_event(event):
            return None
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
    def __init__(self, owner, title, sections, *, subtitle='', icon='grid', search='', width=480,
                 empty_message='没有匹配的选项', footer_actions=(), compact=False, confirm_first=False,
                 placement='auto', query_sections=None):
        super().__init__(owner, title, subtitle=subtitle, icon=icon, width=width, compact=compact, placement=placement)
        self.compact = compact
        self.sections = sections
        self.empty_message = empty_message
        self.confirm_first = confirm_first
        self._query_sections = query_sections
        self.query = self.search_entry = None
        if search:
            self._build_search(search)
        self.results = tk.Frame(self.body, bg=C['surface'])
        self.results.pack(fill='x')
        self.rows = {}
        self.footer_buttons = {}
        if footer_actions:
            footer = tk.Frame(self.shell.body, bg=C['surface'])
            footer.pack(side='bottom', fill='x', before=self.scroll, pady=(self.px(8), 0))
            ttk.Separator(footer).pack(fill='x', pady=(0, self.px(6)))
            for key, title, icon, command, enabled in footer_actions:
                button = FlatButton(footer, title, lambda action=command: self._run_footer(action),
                                    icon=icon, height=33, font_size=10, variant='secondary',
                                    state='normal' if enabled else 'disabled')
                button.pack(side='left', padx=(0, self.px(5)))
                self.footer_buttons[key] = button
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
        self.search_entry.bind('<KP_Enter>', self._invoke_first_option)
        FlatButton(search_bar, '', self._clear_query, icon='close', variant='ghost',
                   width=28, height=28, font_size=9).pack(side='right', padx=self.px(3))

    def _clear_query(self):
        self.query.set('')
        self.search_entry.focus_set()

    def _focus_first_option(self, event):
        if is_ime_event(event):
            return None
        row = next((row for row in self.rows.values() if row.option.enabled), None)
        if row is not None:
            row.focus_set()
        return 'break'

    def _invoke_first_option(self, event):
        if is_ime_event(event):
            return None
        if self.confirm_first or self.query.get().strip():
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
        query = self.query.get() if self.query is not None else ''
        resolved = self._query_sections(query) if query and self._query_sections is not None else None
        sections, terms = (self.sections, query.casefold().split()) if resolved is None else (resolved, ())
        for heading, options in sections:
            matches = [option for option in options if self._matches(option, terms)]
            if not matches:
                continue
            if heading:
                label(self.results, heading, size=9, color=C['muted'], bold=True).pack(
                    anchor='w', padx=self.px(2), pady=(self.px(8) if self.rows else 0, self.px(4)))
            for option in matches:
                row = ActionRow(self.results, option, self._run, self.px, compact=self.compact)
                row.pack(fill='x', pady=(0, self.px(4)))
                row.bind('<FocusIn>', self._reveal_row, add='+')
                self.rows[option.key] = row
        if not self.rows:
            label(self.results, self.empty_message, size=10, color=C['muted']).pack(pady=self.px(18))
        if self.search_entry is not None:
            enabled = [row for row in self.rows.values() if row.option.enabled]
            for index, row in enumerate(enabled):
                previous = enabled[index - 1] if index else self.search_entry
                following = enabled[min(index + 1, len(enabled) - 1)]
                row.bind('<Up>', lambda event, target=previous: self._focus_search_target(event, target))
                row.bind('<Down>', lambda event, target=following: self._focus_search_target(event, target))

    @staticmethod
    def _focus_search_target(event, target):
        if is_ime_event(event):
            return None
        target.focus_set()
        return 'break'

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

    def _run_footer(self, command):
        query = self.query.get().strip() if self.query is not None else ''
        return self._run(lambda: command(query))

    def _run(self, command):
        if self.opened:
            self.close(restore_focus=True)
            return command()


class _AsyncSearchPopover(ActionPopover):
    def __init__(self, owner, title, *, lookup, build_results, pending, unavailable,
                 empty_message, initial_sections=None, **kwargs):
        self._lookup, self._build_results = lookup, build_results
        self._initial_sections = initial_sections
        self._pending_message, self._unavailable_message = pending, unavailable
        self._missing_message = empty_message
        self._search_job = self._result_job = self._search_cancel = None
        super().__init__(owner, title, initial_sections or (), empty_message=empty_message, **kwargs)

    def open(self, anchor):
        super().open(anchor)
        if self.opened:
            self._filter()

    def close(self, restore_focus=False, *, fade=False):
        self._cancel_search()
        return super().close(restore_focus, fade=fade)

    def dismiss(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        return super().dismiss(event)

    def _cancel_search(self):
        for name in ('_search_job', '_result_job'):
            job = getattr(self, name)
            if job is not None:
                self.after_cancel(job)
                setattr(self, name, None)
        if self._search_cancel is not None:
            self._search_cancel.set()
            self._search_cancel = None

    def _filter(self, *_):
        if not self.opened:
            return
        self._cancel_search()
        query = self.query.get().strip()
        if not query and self._initial_sections is not None:
            self.sections, self.empty_message = self._initial_sections, self._missing_message
            super()._filter()
            return
        if self.sections or self.empty_message != self._pending_message:
            self.sections, self.empty_message = (), self._pending_message
            super()._filter()
        self._search_job = self.after(120, self._search, query)

    def _search(self, query):
        self._search_job = None
        result = queue.Queue(maxsize=1)
        cancelled = self._search_cancel = threading.Event()
        lookup = self._lookup

        def scan():
            try:
                items = lookup(query, cancelled)
            except Exception:
                logging.exception('Could not finish the local search')
                items = None
            result.put(items)

        threading.Thread(target=scan, daemon=True).start()
        self._result_job = self.after(24, self._receive, result, query)

    def _receive(self, result, query):
        self._result_job = None
        try:
            items = result.get_nowait()
        except queue.Empty:
            self._result_job = self.after(24, self._receive, result, query)
            return
        self._search_cancel = None
        self.empty_message = self._unavailable_message if items is None else self._missing_message
        self.sections = self._build_results(items, query) if items is not None else ()
        super()._filter()

    @staticmethod
    def _matches(option, terms):
        return True


class ProjectFilePopover(_AsyncSearchPopover):
    def __init__(self, owner, workspace, choose):
        def lookup(query, cancelled):
            from project_file_picker import find_project_files

            return find_project_files(workspace, query, limit=18, cancel_event=cancelled)

        def options(paths, _query):
            return (('', [ActionOption(path, Path(path).name, path if '/' in path else '', 'file',
                                       lambda chosen=path: choose(chosen)) for path in paths]),)

        super().__init__(owner, '引用项目文件', lookup=lookup, build_results=options, icon='file',
                         search='文件名或路径', subtitle='插入路径。发送后，助手按当前项目权限读取文件。',
                         pending='正在找文件…', unavailable='无法读取这个项目文件夹',
                         empty_message='没有找到匹配的项目文件', confirm_first=True)


class ConversationSearchPopover(_AsyncSearchPopover):
    def __init__(self, app):
        agent, sessions = app.ai_id, app.sessions

        def lookup(query, cancelled):
            return sessions.search_conversations(agent, query, cancel_event=cancelled)

        def option(identity, title, workspace, *, message_index=None, excerpt='', role='', query='', archived=False):
            def choose():
                if app.ai_id == agent:
                    return app.choose_session(identity, message_index=message_index, message_query=query)

            description = workspace
            if excerpt:
                who = '你' if role == 'user' else 'AI'
                excerpt = re.sub(r'\*\*(.+?)\*\*|`([^`]+)`', lambda match: match[1] or match[2], excerpt)
                description = '\n'.join(filter(None, (workspace, f'{who} · {excerpt}')))
            icon = 'archive' if archived else 'folder' if workspace else 'file'
            return ActionOption(identity, title, description, icon, choose, status='已归档' if archived else '',
                                enabled=not app.busy, selected=identity == app.session_id)

        recent = [option(identity, title, workspace) for identity, title, workspace, _ in app._sidebar_rows[:10]]

        def options(rows, query):
            return (('', [option(row['session_id'], row['title'], row['workspace'],
                                 message_index=row['message_index'], excerpt=row['excerpt'], role=row['role'],
                                 query=query, archived=row['archived']) for row in rows]),)

        super().__init__(app.root, '查找对话', lookup=lookup, build_results=options,
                         initial_sections=(('最近对话', recent),), width=520, compact=True, icon='search',
                         search='标题、项目或内容', pending='正在查找…', unavailable='暂时无法读取本机对话',
                         empty_message='没有找到匹配的对话', confirm_first=True)
        self.search_entry.configure(validate='key', validatecommand=(self.register(
            lambda value: len(value) <= CONVERSATION_QUERY_LIMIT), '%P'))

def model_options(app):
    app.manager.refresh_trained_models()
    models = []
    for spec in chat_models(app.manager.catalog):
        identity = spec['id']
        if not app.manager.ready(identity):
            continue
        models.append(ActionOption(
            identity, model_name(app.manager.catalog, identity),
            spec.get('description', ''), 'grid', lambda model=identity: app.enable_model(model),
            selected=app.backend == 'local' and identity == app.selected_model, enabled=not app.busy,
        ))
    return (('已下载', models),)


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
    return (('模型技能', prompts), ('本机工具', tools))


def attachment_options(app):
    idle = not app.busy
    add = (
        ActionOption('file', '添加文件', '预览图片、PDF、Office、表格和文字资料。', 'file',
                     app.choose_attachment, enabled=idle),
        ActionOption('csv', '选择 CSV 文件做统计', '在本机查看空白项、数值范围等统计结果。', 'grid',
                     app.choose_skill_file, status='无需模型', enabled=idle),
        ActionOption('assistant-csv', '让助手分析 CSV', '选择表格并输入分析要求，由助手解读统计结果。', 'sparkle',
                     lambda: app.choose_skill_file(assistant=True), enabled=idle),
    )
    if app.project.enabled.get() and app.project.workspace.get().strip():
        add = (ActionOption('project-file', '引用项目文件', '按文件名或路径查找。也可以在输入框键入 @。',
                            'folder', app.open_project_files), *add)
    media = (
        ActionOption('audio', '录音转成文字', '选择 WAV 文件，将识别出的文字加入草稿。', 'microphone',
                     app.attach_audio, status='可选扩展', enabled=idle),
        ActionOption('generate-image', '生成图片', '用本机模型从描述生成图片，也可配置 ComfyUI 工作流。', 'image',
                     app.draw_image, status='/图片', enabled=idle),
        ActionOption('generate-video', '生成视频', '用本机 ComfyUI 从文字生成短 MP4。', 'play',
                     app.generate_video, status='/视频', enabled=idle),
    )
    files = [(key, title, Path(path).name) for key, title, path in
             (('image_path', '图片', app.image_path), ('skill_file', 'CSV', app.skill_file)) if path]
    remove = [ActionOption('remove-' + key, '仅移除' + title, name, 'trash',
                           lambda key=key: app._remove_draft_attachment(key), enabled=idle)
              for key, title, name in files] if len(files) > 1 else []
    preview = (ActionOption('sidebar-files', '在侧栏预览文件', '查看本机文件和照片。', 'file',
                            lambda: app.add_sidebar_files()),)
    return (('添加到草稿', add), ('侧栏', preview), ('媒体', media), ('已选文件', remove))


def workspace_mode_options(app):
    project_mode = app.project.enabled.get()
    return (('', (
        ActionOption('chat', 'Free AI', '聊天、写作和查资料', 'sparkle', lambda: app.project.set_mode(False),
                     selected=not project_mode),
        ActionOption('project', 'freeagents', '打开项目、修改文件和运行测试', 'code', app.open_project_assistant,
                     selected=project_mode),
    )),)


def project_workspace_options(app, folders):
    current = app.project.workspace.get()
    return (('', [ActionOption(folder, Path(folder).name or folder, folder, 'folder',
                              lambda path=folder: app.project.select_workspace(path),
                              selected=folder == current)
                  for folder in folders]),)


def quick_action_options(app, draft_marker):
    def option(key, title, description, icon, command):
        return ActionOption(key, title, description, icon, lambda: app.run_quick_action(command, draft_marker))

    chat, project = [], []
    if app.busy:
        if app.cancellable:
            chat.append(option('stop', '停止当前任务', '保留正在编辑的下一条消息。', 'stop', app.stop_generation))
    else:
        chat.extend((
            option('new', '新对话', '单独开始一段对话，保存当前草稿。', 'plus', app.new_conversation),
            option('search', '查找对话', '按标题或项目文件夹搜索已有对话。', 'search',
                   lambda: app.search_sessions(anchor=app.input)),
            option('model', '选择模型', '选择本机模型或配置 API。', 'grid', app.model_menu),
        ))
        if not app.project.enabled.get():
            chat.append(option('skill', '选择技能', '选择写作、翻译或本机工具。', 'sparkle', app.skill_menu))
        project.extend((
            option('project', '选择项目', '从最近项目或本机文件夹中选择。', 'folder', app.show_workspace_picker),
            option('permissions', '工具权限', '查看当前对话允许的操作。', 'shield', app.project.show_permissions),
        ))
        if app.project.enabled.get() and app.project.workspace.get().strip():
            project.insert(1, option('files', '引用项目文件', '搜索文件名并插入到草稿。', 'file',
                                     app.open_project_files))
    if app.project.enabled.get():
        project.append(option('overview', '项目概览', '查看当前任务的进度、检查结果和改动。', 'panel',
                              app.toggle_project_details))
    app_actions = (
        option('memory', '长期记忆', '查看当前 AI 的记忆和共同经历。', 'memory', app.open_memory),
        option('plugins', '工具与插件', '管理工具、训练工作台和可选扩展。', 'grid', app.show_plugins),
        option('settings', '打开设置', '调整外观、快捷键和应用偏好。', 'settings', lambda: app.select_page(2)),
    )
    return (('对话', chat), ('项目与工具', project), ('应用', app_actions))


def answer_options(app):
    from answer_review import notes_directory
    from deliverables_panel import open_recent
    from paths import ARTIFACTS

    idle = not app.busy
    selection = [ActionOption('quick-actions', '快捷操作', '搜索模型、项目文件、对话和应用操作。', 'search',
                              app.open_quick_actions, status=app.shortcut_keys.get('quick_actions', '')),
                 ActionOption('context', '对话长度', '选择对话与资料可以使用的上下文长度。', 'book',
                              app.context_menu, status=app.context.get().split(' · ')[0],
                              enabled=idle)]
    if app._session_context_usage.get(app.session_id) is not None:
        selection.append(ActionOption('usage', '上下文用量', '查看当前对话最近一次请求使用的容量。', 'book',
                                      app.show_context_usage))
    selection.append(ActionOption('deliverables', '交付文件', '查看文件、验证记录和来源对话。', 'file',
                                  lambda: open_recent(app), enabled=idle))
    if not app.project.enabled.get():
        selection.append(ActionOption('skill', '选择技能', '切换任务用途或本机小工具。', 'sparkle',
                                      app.skill_menu, enabled=idle))
    answer = [ActionOption(key, title, description, icon, command, enabled=idle)
              for key, title, description, icon, command in (
        ('copy', '复制回答', '复制最近一次回答到剪贴板。', 'copy', app.copy_answer),
        ('save', '保存回答', '将最近一次回答保存为 Markdown 或文本。', 'save', app.export_answer),
        ('export-office', '导出为 Office 文件', '把回答另存为 Word、Excel 或 PowerPoint。', 'file', app.export_office),
        ('read', '读给我听', '用系统语音朗读最近一次回答。', 'volume', app.read_aloud),
    )] if app.last_answer else []
    if app.last_answer and app.last_episode:
        answer.append(ActionOption('correct', '纠正这次回答', '为最近一次回答提交本机反馈。',
                                   'edit', app.open_epistemology, enabled=idle))
    if not app.project.enabled.get():
        if app._model_available and app.can_review_answer() and (
                app.input.get('1.0', 'end-1c').strip() or any(row['role'] == 'user' for row in app.history)):
            answer.append(ActionOption('review-answer', '复盘后再答', '重新分析当前输入或上一问。',
                                       'sparkle', app.review_current_answer))
        answer.append(ActionOption('review-method', '编辑思考.md', '设置当前 AI 的本地复盘方法。',
                                   'edit', app.open_review_file))
        if (notes_directory(ARTIFACTS, app.ai_id) / '思考过程.md').is_file():
            answer.append(ActionOption('review-log', '查看思考过程.md', '查看复盘原因和结果。',
                                       'file', lambda: app.open_review_file(log=True)))
    if app.last_tool_result:
        answer.append(ActionOption('execution', '查看实际执行记录', '查看工具完成的操作和结果。', 'checklist',
                                   lambda: app.show_details('实际执行记录', app.last_tool_result)))
    return (('对话选项', selection), ('回答操作', answer))


def sidebar_task_options(app):
    tasks = []
    for index, card in enumerate(reversed(app.project.cards[-8:])):
        previous = app.history[:card.assistant_index]
        prompt = next((row['content'] for row in reversed(previous) if row['role'] == 'user'), '')
        # The first line identifies the task without displaying the whole prompt.
        title = ' '.join(prompt.split())[:70] or (Path(card.workspace).name if card.workspace else '助手任务')
        tasks.append(ActionOption(f'task-{index}', title, card.status.get(), 'checklist',
                                  lambda current=card: app._jump_to_project_card(current)))
    return (('当前对话', tasks), ('', (
        ActionOption('activity', '对话活动', '查看正在处理和最近更新的对话。', 'activity', app.show_task_activity),
        ActionOption('training', '训练工作台', '查看本地训练任务。', 'sparkle', app.open_training,
                     status='进行中' if app._training_active else ''),
    )))


def sidebar_more_options(app):
    navigation = ('应用', (
        ActionOption('settings', '设置', '', 'settings', app.show_general_settings),
        ActionOption('models', '模型与扩展', '', 'grid', app.show_capabilities),
        ActionOption('memory', '长期记忆', '', 'memory', app.memories.show_management),
    ))
    return (navigation, *answer_options(app)) if app.current_page == 0 else (navigation,)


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
