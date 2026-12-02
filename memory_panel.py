"""Long-term memories managed beside the current conversation."""
import re
import sqlite3
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from memory_retrieval_panel import MemoryRetrievalPanel
from ui_controls import SwitchRow
from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, label, ui_font
from ui_motion import show_page

KINDS = {'偏好': 'preference', '事实': 'fact', '做法': 'procedure', '备忘': 'note', '共同经历': 'experience'}
SCOPES = {'这个助手': 'agent', '所有助手': 'global', '当前项目': 'project'}
IMPORTANCE = {'普通': 0.5, '重要': 0.7}


class MemoryPanel:
    def __init__(self, app):
        self.app, self.opened, self.identity, self.delete_pending = app, False, None, None
        self._view = 'manage'
        self.rows = []
        self._source_evidence = ''
        self._source_session = None
        self._source_mode = None
        self._source_task_reply = None
        self._history_text = ''
        self.read_enabled = tk.BooleanVar(value=app.sessions.get('personal_memory_read', True))
        self.auto_enabled = tk.BooleanVar(value=app.sessions.get('personal_memory_auto', True))
        self.remote_enabled = tk.BooleanVar(value=app.sessions.get('personal_memory_remote', False))
        self.mode_state = tk.StringVar()
        self._option_widgets = []
        self.frame = RoundedFrame(app.pages[0], bg=C['surface'], padding=12, radius=14)
        top = tk.Frame(self.frame.body, bg=C['surface'])
        top.pack(fill='x')
        self.heading = label(top, '长期记忆', size=14, bold=True, color=C.get('brand', C['text']))
        self.heading.pack(side='left', fill='x', expand=True)
        FlatButton(top, '', self.toggle, icon='close', width=28, height=28, variant='ghost').pack(side='right')
        tabs = tk.Frame(self.frame.body, bg=C['surface'])
        tabs.pack(fill='x', pady=(10, 8))
        self.manage_tab = FlatButton(tabs, '记忆', lambda: self._switch_view('manage'), variant='selected',
                                     height=28, font_size=10)
        self.manage_tab.pack(side='left')
        self.experiences_tab = FlatButton(tabs, '共同经历', lambda: self._switch_view('experiences'),
                                         variant='ghost', height=28, font_size=10)
        self.experiences_tab.pack(side='left', padx=(4, 0))
        self.settings_tab = FlatButton(tabs, '记忆设置', lambda: self._switch_view('settings'), variant='ghost',
                                       height=28, font_size=10)
        self.settings_tab.pack(side='left', padx=(4, 0))
        feedback = tk.Frame(self.frame.body, bg=C['surface'])
        feedback.pack(side='bottom', fill='x')
        self.notice = tk.StringVar()
        notice_label = self._wrapped(feedback, textvariable=self.notice)

        def show_notice(*_):
            if self.notice.get():
                notice_label.pack(fill='x', pady=(6, 0))
            else:
                notice_label.pack_forget()

        self.notice.trace_add('write', show_notice)
        views = tk.Frame(self.frame.body, bg=C['surface'])
        views.pack(fill='both', expand=True)
        self.management = tk.Frame(views, bg=C['surface'])
        show_page(self.management)
        self.settings = ScrollArea(views, bg=C['surface'], scrollbar=True)
        settings_host = self.settings.body
        self._wrapped(settings_host, textvariable=self.mode_state).pack(fill='x', pady=(0, 5))
        self.options = self.build_options(settings_host)
        self._wrapped(settings_host, '授权联网读写后，相关记忆可能发给服务商。自动整理可能产生额外调用费用。').pack(
            fill='x', pady=(5, 10))
        self.retrieval_button = FlatButton(settings_host, '检索测试', lambda: self._switch_view('retrieval'), icon='search',
                                           variant='secondary', height=28, font_size=10)
        self.retrieval_button.pack(anchor='w', pady=(0, 10))
        self.retention_note = self._wrapped(settings_host, '未核实的 AI 记忆可能自动归档，暂停检索。原文会保留，可以恢复。你保存、已核实或置顶的记忆不会自动归档。')
        self.retention_note.pack(fill='x', pady=(0, 8))
        self.pin_scope_note = self._wrapped(settings_host, '置顶记忆在适用范围内时优先提供，上下文空间不足时可能省略。')
        self.pin_scope_note.pack(fill='x', pady=(0, 8))
        self.settings.bind_wheel(settings_host)
        retrieval_view = tk.Frame(views, bg=C['surface'])
        self._views = {'settings': self.settings, 'retrieval': retrieval_view}
        FlatButton(retrieval_view, '返回记忆设置', lambda: self._switch_view('settings'), icon='arrow_left',
                   variant='ghost', height=28, font_size=10).pack(anchor='w', pady=(0, 6))
        self.retrieval = MemoryRetrievalPanel(
            retrieval_view, preview=lambda *args, **kwargs: app.personal_memory.preview_call(
                *args, agent_id=app.ai_id, **kwargs),
            workspace=self.workspace, route=self._retrieval_route,
        )
        self.retrieval.pack(fill='both', expand=True)
        self.actions = tk.Frame(self.management, bg=C['surface'])
        self.area = ScrollArea(self.management, bg=C['surface'], scrollbar=True)
        self.area.pack(fill='both', expand=True)
        host = self.area.body
        tools = tk.Frame(host, bg=C['surface'])
        tools.pack(fill='x', pady=(0, 6))
        self.new_button = FlatButton(tools, '新记忆', self.new, icon='plus', variant='secondary', height=30, font_size=10)
        self.new_button.pack(side='left')
        self.status_button = FlatButton(tools, '停用', self.change_status, variant='ghost', height=30, width=66, font_size=10)
        self.list_frame = tk.Frame(host, bg=C['surface'])
        self.list_frame.pack(fill='x')
        self.listbox = tk.Listbox(self.list_frame, height=1, width=1, font=ui_font(self.app.root, 10), bg=C['input'], fg=C['text'],
            selectbackground=C['tint'], selectforeground=C['text'], bd=0, highlightthickness=0, exportselection=False)
        list_scroll = ttk.Scrollbar(self.list_frame, orient='vertical', command=self.listbox.yview)
        list_scroll.pack(side='right', fill='y')
        self.listbox.pack(side='left', fill='x', expand=True)
        self.listbox.configure(yscrollcommand=list_scroll.set)
        self.empty_label = self._wrapped(host, '还没有保存的记忆。')
        self.empty_label.pack(fill='x', pady=(3, 0))
        self.listbox.bind('<<ListboxSelect>>', self.select)
        self.editor = tk.Frame(host, bg=C['surface'])
        self.record_details = tk.Frame(self.editor, bg=C['surface'])
        self.restore_button = FlatButton(self.record_details, '恢复记忆', self.restore, variant='secondary', height=28,
                                         font_size=10, state='disabled')
        self.provenance = self._wrapped(self.record_details)
        self.provenance.pack(fill='x', pady=(0, 4))
        self.source_actions = tk.Frame(self.record_details, bg=C['surface'])
        self.source_actions.pack(fill='x', pady=(0, 5))
        self.verify_button = FlatButton(self.source_actions, '核实这条', self.verify, variant='ghost', height=28,
                                        font_size=10, state='disabled')
        self.source_button = FlatButton(self.source_actions, '查看来源', self.toggle_source, variant='ghost',
                                        height=28, font_size=10, state='disabled')
        self.history_button = FlatButton(self.source_actions, '修改历史', self.toggle_history, variant='ghost',
                                         height=28, font_size=10, state='disabled')
        self.history_button.pack(side='left')
        self.conversation_button = FlatButton(self.record_details, '回到原对话', self.open_source_conversation,
            icon='arrow_left', variant='secondary', height=28, font_size=10)
        self.source_frame = tk.Frame(self.record_details, bg=C['surface'])
        source_view = tk.Frame(self.source_frame, bg=C['input'])
        source_view.pack(fill='x')
        self.source_text = tk.Text(source_view, height=4, width=1, wrap='word', state='disabled',
                                   font=ui_font(self.app.root, 10), bg=C['input'], fg=C['text'], padx=6, pady=4, bd=0)
        source_scroll = ttk.Scrollbar(source_view, orient='vertical', command=self.source_text.yview)
        source_scroll.pack(side='right', fill='y')
        self.source_text.pack(side='left', fill='x', expand=True)
        self.source_text.configure(yscrollcommand=source_scroll.set)
        self.source_copy_button = FlatButton(self.source_frame, '复制来源', self.copy_source, variant='ghost',
                                             height=26, font_size=10)
        self.source_copy_button.pack(anchor='w', pady=(4, 0))
        self.title = tk.StringVar()
        self.title_label = label(self.editor, '记忆名称', size=10)
        self.title_label.pack(anchor='w')
        self.title_input = ttk.Entry(self.editor, textvariable=self.title)
        self.title_input.pack(fill='x', pady=(4, 8))
        self.content = tk.Text(self.editor, height=5, width=1, wrap='word', font=ui_font(self.app.root, 11), bg=C['input'],
                               fg=C['text'], insertbackground=C['text'], bd=0, padx=7, pady=6)
        self.content.pack(fill='x')
        selectors = tk.Frame(self.editor, bg=C['surface'])
        selectors.pack(fill='x', pady=8)
        self.kind, self.scope = tk.StringVar(value='偏好'), tk.StringVar(value='这个助手')
        ttk.Combobox(selectors, values=list(KINDS), textvariable=self.kind, state='readonly', width=6).pack(side='left')
        ttk.Combobox(selectors, values=list(SCOPES), textvariable=self.scope, state='readonly', width=10).pack(side='right')
        importance_row = tk.Frame(self.editor, bg=C['surface'])
        importance_row.pack(fill='x', pady=(0, 3))
        label(importance_row, '重要性', size=10).pack(side='left', padx=(0, 8))
        self.importance = tk.StringVar(value='普通')
        self.importance_input = ttk.Combobox(importance_row, values=list(IMPORTANCE), textvariable=self.importance,
                                            state='readonly', width=6, font=ui_font(self.app.root, 10))
        self.importance_input.pack(side='left')
        self.importance_input.bind('<<ComboboxSelected>>', self.change_importance)
        self.pin_enabled = tk.BooleanVar()
        self.pin_option = self._switch(self.editor, '每次都参考', self.pin_enabled, self.change_pin)
        self.pin_option.pack(fill='x')
        self.save_button = FlatButton(self.actions, '保存记忆', self.save, icon='save', variant='primary', height=32, font_size=10)
        self.save_button.pack(side='left')
        self.delete_button = FlatButton(self.actions, '删除', self.delete, icon='trash', variant='ghost', height=32, width=100, font_size=10)
        self.area.bind_wheel(host)
        self.refresh_mode()

    @staticmethod
    def _wrap(widget):
        widget.bind('<Configure>', lambda event: widget.configure(wraplength=max(60, event.width - 22)))
        return widget

    def _wrapped(self, parent, text='', **options):
        return self._wrap(label(parent, text, size=10, color=C['muted'], anchor='w',
                                wraplength=270, justify='left', **options))

    def _switch(self, parent, text, variable, command):
        return SwitchRow(parent, text, variable, command, font_size=10)

    def build_options(self, parent):
        options = []
        for text, variable in [('使用长期记忆', self.read_enabled), ('允许 AI 自动记忆', self.auto_enabled),
                               ('联网模型也可读写记忆', self.remote_enabled)]:
            check = self._switch(parent, text, variable, self.save_options)
            check.pack(fill='x')
            options.append(check)
        self._option_widgets.extend(options)
        return options

    def workspace(self):
        return self.app.project.workspace.get()

    def snapshot(self, backend):
        allowed = backend != 'api' or self.remote_enabled.get()
        return {'read': bool(allowed and self.read_enabled.get()), 'write': bool(allowed and self.auto_enabled.get())}

    def _retrieval_route(self, query):
        from app_skills import get_skill
        from clock_context import clock_query_kind

        app = self.app
        can_read = self.snapshot(app.backend)['read']
        skill, tool_mode = app.skill.get(), app.tool_mode.get()
        route, budget = '普通聊天', 1400
        if app.project.enabled.get():
            route, budget = '项目助手', 1800
        elif tool_mode or get_skill(skill)['kind'] == 'tool':
            can_read = False
        elif skill == 'general' and not app.image_path:
            if not app.skill_file and clock_query_kind(query):
                can_read = False
            elif app.project.assistant_enabled.get():
                route, budget = '智能助手', 1800
        message = (f'{route} · 检索预算 {budget} 字节' if can_read else '测试仅本地，当前回答不会读取记忆。')
        return {'budget': budget, 'read_enabled': can_read, 'message': message}

    def refresh_mode(self):
        from memory_route_runtime import routing_configured

        app = self.app
        if self._view == 'retrieval':
            self.retrieval.sync_route()
        if app.backend == 'api' and not self.remote_enabled.get():
            self.mode_state.set('联网模式 · 未授权长期记忆，读取和自动保存均关闭。')
            return
        mode = '联网模式' if app.backend == 'api' else '本地模式'
        options = self.snapshot(app.backend)
        classified = options['write'] and routing_configured(getattr(app, 'manager', None))
        reading = '开启' if options['read'] else '关闭'
        if app.project.enabled.get():
            from harness_settings import load_preferences
            if load_preferences(app.sessions)['engine'] == 'harness':
                writing = ('本地记忆分类已启用' if classified else
                           '自动记录共同经历' if options['write'] else '自动保存关闭')
                self.mode_state.set(f'Harness（{mode}）· 读取{reading} · {writing}')
                return
        else:
            from app_skills import get_skill
            if app.tool_mode.get() or get_skill(app.skill.get())['kind'] == 'tool':
                self.mode_state.set('当前工具任务不使用长期记忆。')
                return
        writing = '本地记忆分类已启用' if classified else '自动保存开启' if options['write'] else '自动保存关闭'
        self.mode_state.set(f'{mode} · 读取{reading} · {writing}')

    def save_options(self):
        for name, variable in [('read', self.read_enabled), ('auto', self.auto_enabled), ('remote', self.remote_enabled)]:
            self.app.sessions.set('personal_memory_' + name, variable.get())
        self.refresh_mode()
        self.notice.set('长期记忆设置已保存。')

    def show(self):
        was_open = self.opened
        self.opened = True
        self.app.select_page(0)
        if self.app.pages[0].winfo_width() < 900 and self.app.sidebar.winfo_manager():
            self.app.sidebar.pack_forget()
        self.refresh()
        self.app.layout_chat()
        if not was_open:
            self.app.animate_chat_panel(self.frame)

    def show_management(self):
        self.show()
        self._switch_view('manage')

    def show_settings(self):
        self.show()
        self._switch_view('settings')

    def show_experiences(self, *, memory_id=None):
        self.show()
        self._switch_view('experiences')
        if memory_id is None:
            return
        index = next((index for index, row in enumerate(self.rows) if row['id'] == memory_id), None)
        if index is None:
            self.clear_editor()
            self.notice.set('当前范围内找不到这条共同经历。')
            return
        self.listbox.selection_clear(0, 'end')
        self.listbox.selection_set(index)
        self.listbox.activate(index)
        self.select()
        self.area.canvas.yview_moveto(0)

    def toggle(self):
        if self.opened:
            self.opened = False
            self.retrieval.reset()
            self._switch_view('manage')
            self.app.layout_chat()
            self.app.animate_chat_panel(self.frame)
        else:
            self.show()

    def _switch_view(self, view):
        if self._view == view:
            return
        hidden = self._views.get(self._view, self.management)
        shown = self._views.get(view, self.management)
        self._view = view
        testing = view == 'retrieval'
        if testing:
            self.retrieval.clear_results()
        if view in self._views and self.delete_pending:
            self.delete_pending = None
            self.delete_button.configure(text='删除')
            self.notice.set('')
        if hidden is not shown:
            show_page(shown, hidden, dy=-8 if hidden is self._views['retrieval'] else 8)
        self.manage_tab.configure(variant='selected' if view == 'manage' else 'ghost')
        self.experiences_tab.configure(variant='selected' if view == 'experiences' else 'ghost')
        self.settings_tab.configure(variant='selected' if view in self._views else 'ghost')
        self.sync_busy()
        self.refresh()
        if testing:
            self.retrieval.query_input.focus_set()

    def refresh(self):
        name = self.app.ai_profile['name']
        self.heading.configure(text=(name if len(name) <= 15 else name[:14] + '…') + ' · 长期记忆')
        self.refresh_mode()
        if not self.opened:
            return
        if self._view in self._views:
            self.sync_busy()
            return
        try:
            workspace = self.workspace()
            if not self.app.busy:
                self.app.personal_memory.maintain(agent_id=self.app.ai_id, workspace=workspace)
            self.rows = self.app.personal_memory.list(agent_id=self.app.ai_id, workspace=workspace, include_archived=True)
            if self._view == 'experiences':
                self.rows = [row for row in self.rows if row['kind'] == 'experience']
        except Exception:
            self.rows.clear()
            self.listbox.delete(0, 'end')
            self.clear_editor()
            self.notice.set('暂时无法读取记忆，请检查记录文件夹。')
            return
        self.listbox.delete(0, 'end')
        if self.rows:
            self.empty_label.pack_forget()
        else:
            self.empty_label.configure(text='还没有保存的共同经历。' if self._view == 'experiences' else '还没有保存的记忆。')
            self.empty_label.pack(fill='x', after=self.list_frame, pady=(3, 0))
        for row in self.rows:
            source = '你' if row['source'] == 'user' else 'AI 已核实' if row['verified'] else 'AI 未核实'
            state = '停用 · ' if row['status'] == 'disabled' else '待确认 · ' if row['status'] == 'pending' else ''
            pinned = '置顶 · ' if row['pinned'] else ''
            archived = '已归档 · ' if row['archived'] else ''
            self.listbox.insert('end', f'{archived}{pinned}{state}{source} · {row["title"]}')
        selected = next((index for index, row in enumerate(self.rows) if row['id'] == self.identity), None)
        if selected is not None:
            self.listbox.selection_set(selected)
            self.listbox.see(selected)
            self._show_provenance(self.rows[selected])
        elif self.identity:
            self.clear_editor()
        self._resize_list()
        self.sync_busy()

    def _resize_list(self):
        limit = 4 if self.editor.winfo_manager() else 8
        self.listbox.configure(height=max(1, min(len(self.rows), limit)))

    def sync_busy(self):
        state = 'disabled' if self.app.busy else 'normal'
        for widget in (*self._option_widgets, self.pin_option, self.status_button):
            widget.configure(state=state)
        editor_state = 'disabled' if self._view in self._views else state
        self.save_button.configure(state=editor_state)
        self.delete_button.configure(state=editor_state)
        self.retrieval.sync_busy(self.app.busy)
        self.importance_input.configure(state='disabled' if self.app.busy else 'readonly')
        selected = next((row for row in self.rows if row['id'] == self.identity), None)
        verify = 'normal' if not self.app.busy and selected and not selected['verified'] else 'disabled'
        self.verify_button.configure(state=verify)
        restore = 'normal' if not self.app.busy and selected and selected['archived'] else 'disabled'
        self.restore_button.configure(state=restore)
        self.conversation_button.configure(state=state)

    def new(self):
        self.clear_editor()
        self._show_editor()
        self.title_input.focus_set()

    def clear_editor(self):
        self.identity, self.delete_pending = None, None
        self.title.set('')
        self.content.delete('1.0', 'end')
        self.kind.set('共同经历' if self._view == 'experiences' else '偏好')
        self.scope.set('当前项目' if self.workspace() else '这个助手')
        self.importance.set('普通')
        self.restore_button.pack_forget()
        self.restore_button.configure(state='disabled')
        self.listbox.selection_clear(0, 'end')
        self.record_details.pack_forget()
        self.status_button.pack_forget()
        self.pin_enabled.set(False)
        self.verify_button.configure(text='核实这条', state='disabled')
        self._source_evidence = ''
        self._source_session = None
        self._history_text = ''
        self._source_task_reply = None
        self.conversation_button.pack_forget()
        self.close_source()
        self.source_button.configure(state='disabled')
        self.history_button.configure(state='disabled')
        self.delete_button.configure(text='删除')
        self.delete_button.pack_forget()
        self.editor.pack_forget()
        self.actions.pack_forget()
        self.notice.set('')
        self._resize_list()
        self.area.canvas.yview_moveto(0)

    def _show_editor(self):
        self.editor.pack(fill='x', pady=(8, 0))
        self.actions.pack(side='bottom', fill='x', before=self.area, pady=(8, 0))
        if self.identity:
            self.delete_button.pack(side='right')
            self.status_button.pack(side='right')
        self._resize_list()

    def select(self, event=None):
        selection = self.listbox.curselection()
        if not selection:
            return
        row = self.rows[selection[0]]
        if row['id'] != self.identity:
            self.close_source()
        self.identity, self.delete_pending = row['id'], None
        self.title.set(row['title'])
        self.content.delete('1.0', 'end')
        self.content.insert('1.0', row['content'])
        self.kind.set(next(name for name, value in KINDS.items() if value == row['kind']))
        self.scope.set(next(name for name, value in SCOPES.items() if value == row['scope']))
        self._show_editor()
        self.listbox.see(selection[0])
        self._show_provenance(row)
        self.delete_button.configure(text='删除')
        self.notice.set('')
        self.sync_busy()

    def _show_provenance(self, row):
        from agent_memory import PROJECT_EXPERIENCE_MODE
        from shared_experience import experience_source

        self.record_details.pack(fill='x', before=self.title_label)
        self._source_session = None
        self._source_task_reply = None
        citation = experience_source(row)
        session = citation['session'] if citation else None
        task_source = citation and citation['mode'] == PROJECT_EXPERIENCE_MODE and row['source'] == 'user'
        imported_check = None
        if session and row['agent_id'] == self.app.ai_id:
            try:
                if self.app.sessions.session_agent(session) == self.app.ai_id:
                    self._source_session = session
                    if task_source:
                        self._source_task_reply = int(citation['reply'])
                        imported_check = self.app.sessions.imported_project_check(session, self._source_task_reply, self.app.ai_id)
            except ValueError:
                pass
        if self._source_session:
            self.conversation_button.configure(text='回到原任务' if task_source and not imported_check else '回到原对话')
            self.conversation_button.pack(anchor='w', pady=(0, 5))
        else:
            self.conversation_button.pack_forget()
        source = ('你定义的记忆' if row['source'] == 'user'
                  else 'AI 记下 · 已核实' if row['verified'] else 'AI 记下 · 尚未核实')
        evidence = row['evidence']
        if imported_check:
            evidence += '\n\n导入的历史验收证据 · 退出码 0\n命令 ' + imported_check['command']
            if imported_check['output']:
                evidence += '\n\n输出摘录\n' + imported_check['output']
        self._source_evidence = evidence
        self.source_button.configure(state='normal' if evidence else 'disabled')
        if evidence:
            self.source_button.pack(side='left', before=self.history_button, padx=(0, 5))
        else:
            self.source_button.pack_forget()
        self.history_button.configure(state='normal')
        if self._source_mode == 'source':
            if evidence:
                self._write_source()
            else:
                self.close_source()
        origin = ('导入的历史验收证据' if imported_check else '原项目任务的验收记录' if task_source else
                  '聊天对话' if evidence.startswith(('对话', '用户原话')) else
                  '项目任务' if evidence.startswith('项目运行') else evidence[:60])
        state = '\n已归档，暂不参与自动检索。' if row['archived'] else ''
        self.provenance.configure(text=source + ('\n来源：' + origin if origin else '') + state)
        if row['archived']:
            self.restore_button.pack(anchor='w', after=self.provenance, pady=(0, 5))
        else:
            self.restore_button.pack_forget()
        self.status_button.configure(text='启用' if row['status'] != 'active' else '停用')
        self.pin_enabled.set(row['pinned'])
        self.importance.set('重要' if row['importance'] >= IMPORTANCE['重要'] else '普通')
        self.verify_button.configure(text='已核实' if row['verified'] else '核实这条')
        if row['verified']:
            self.verify_button.pack_forget()
        else:
            before = self.source_button if evidence else self.history_button
            self.verify_button.pack(side='left', before=before, padx=(0, 5))

    def _write_source(self):
        text = self._history_text if self._source_mode == 'history' else self._source_evidence
        self.source_text.configure(state='normal')
        self.source_text.delete('1.0', 'end')
        self.source_text.insert('1.0', text)
        self.source_text.configure(state='disabled')

    def open_source_conversation(self):
        self.open_source_reference(self._source_session, self._source_task_reply, notice=self.notice)

    def open_source_reference(self, source, reply_id=None, *, notice):
        if self.app.busy or not source:
            return
        try:
            if self.app.sessions.session_agent(source) != self.app.ai_id:
                return
            index = self.app.sessions.assistant_message_index(source, reply_id) if reply_id is not None else None
            if reply_id is not None and index is None:
                notice.set('原任务已不在本机，经验仍然保留。')
                return
            self.app.choose_session(source, message_index=index)
            if self.app.session_id == source and index is not None:
                card = next((card for card in self.app.project.cards if card.assistant_index == index), None)
                if card is not None:
                    if not card.expanded:
                        card.toggle()
                    self.app.transcript.see(card.answer_mark)
        except (ValueError, OverflowError, sqlite3.Error, OSError):
            notice.set('原对话已不在本机，记忆摘录仍然保留。')

    def close_source(self):
        self._source_mode = None
        self.source_frame.pack_forget()
        self.source_button.configure(text='查看来源')
        self.history_button.configure(text='修改历史')

    def toggle_source(self):
        if self._source_mode == 'source':
            self.close_source()
            self.area.settle(dy=-6)
        elif self._source_evidence:
            self._show_source_view('source')

    def toggle_history(self):
        if self._source_mode == 'history':
            self.close_source()
            self.area.settle(dy=-6)
        elif self.identity:
            try:
                revisions = self.app.personal_memory.revisions(
                    self.identity, agent_id=self.app.ai_id, workspace=self.workspace())
            except (OSError, sqlite3.Error, ValueError):
                self.notice.set('无法读取这条记忆的修改历史。')
                return
            self._history_text = '\n\n'.join(
                f'{row["title"]}\n{row["content"]}\n替换时间 '
                f'{datetime.fromisoformat(row["replaced_at"]).astimezone():%Y-%m-%d %H:%M}'
                + (f'\n原始来源 {row["evidence"]}' if row['evidence'] else '')
                for row in revisions
            ) or '还没有保存过旧版本。'
            self._show_source_view('history')

    def _show_source_view(self, mode):
        self.close_source()
        self._source_mode = mode
        self._write_source()
        self.source_frame.pack(fill='x', after=self.source_actions, pady=(0, 6))
        self.area.settle(dy=6)
        if mode == 'history':
            self.history_button.configure(text='收起历史')
            self.source_copy_button.configure(text='复制历史')
        else:
            self.source_button.configure(text='收起来源')
            self.source_copy_button.configure(text='复制来源')

    def copy_source(self):
        text = self._history_text if self._source_mode == 'history' else self._source_evidence
        if not text:
            return
        try:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(text)
        except tk.TclError:
            self.notice.set('无法复制，请选中文本后重试。')
        else:
            self.notice.set('修改历史已复制。' if self._source_mode == 'history' else '来源已复制。')

    def change_pin(self):
        if self.app.busy or not self.identity:
            return
        try:
            row = self.app.personal_memory.set_pinned(self.identity, self.pin_enabled.get())
        except Exception:
            self.pin_enabled.set(not self.pin_enabled.get())
            self.notice.set('无法更新置顶设置。')
            return
        self.refresh()
        self.notice.set('已置顶。' if row['pinned'] else '已取消置顶。')

    def change_importance(self, event=None):
        if self.app.busy or not self.identity:
            return
        importance = self.importance.get()
        try:
            self.app.personal_memory.set_importance(self.identity, IMPORTANCE[importance])
        except Exception:
            self.refresh()
            self.notice.set('无法更新记忆重要性。')
            return
        self.refresh()
        self.notice.set(f'记忆已设为{importance}。')

    def restore(self):
        if self.app.busy or not self.identity:
            return
        try:
            row = self.app.personal_memory.restore(self.identity)
        except Exception:
            self.notice.set('无法恢复这条记忆。')
            return
        self.refresh()
        if row['status'] == 'active':
            self.notice.set('记忆已恢复，可在适用范围内参与自动检索。')
        else:
            self.notice.set('已解除归档。启用这条记忆后，它才会参与自动检索。')

    def verify(self):
        if self.app.busy or not self.identity:
            return
        try:
            row = self.app.personal_memory.get(self.identity)
            if (self.title.get() != row['title'] or self.content.get('1.0', 'end-1c') != row['content']
                    or KINDS[self.kind.get()] != row['kind'] or SCOPES[self.scope.get()] != row['scope']):
                self.notice.set('请先保存修改，再核实这条记忆。')
                return
            self.app.personal_memory.verify(self.identity)
        except Exception:
            self.notice.set('无法保存核实状态。')
            return
        self.refresh()
        self.notice.set('已核实并保留 AI 来源，不再被自动覆盖。')

    def save(self):
        if self.app.busy or self._view in self._views:
            return
        try:
            row = self.app.personal_memory.save_user(self.title.get(), self.content.get('1.0', 'end-1c'),
                kind=KINDS[self.kind.get()], scope=SCOPES[self.scope.get()], workspace=self.workspace(),
                agent_id=self.app.ai_id,
                memory_id=self.identity, pinned=self.pin_enabled.get(),
                importance=None if self.identity else IMPORTANCE[self.importance.get()])
            self.identity = row['id']
            self.close_source()
            self.refresh()
            self.select()
            self.notice.set('已保存记忆。')
        except ValueError as error:
            self.notice.set(str(error))
        except Exception:
            self.notice.set('未能保存，请检查记录文件夹和磁盘空间。')

    def change_status(self):
        if self.app.busy or not self.identity:
            return
        try:
            row = self.app.personal_memory.get(self.identity)
            status = 'disabled' if row['status'] == 'active' else 'active'
            row = self.app.personal_memory.set_status(self.identity, status)
            self.refresh()
            self.select()
            if status == 'disabled':
                self.notice.set('已停用，后续不会再检索这条记忆。')
            elif row['archived']:
                self.notice.set('已启用。恢复这条记忆后，它才会参与自动检索。')
            else:
                self.notice.set('已启用。')
        except Exception:
            self.notice.set('未能更新记忆状态。')

    def delete(self):
        if self.app.busy or self._view in self._views or not self.identity:
            return
        if self.delete_pending != self.identity:
            self.delete_pending = self.identity
            self.delete_button.configure(text='确认删除')
            self.notice.set('再点一次确认删除。记忆原文会移除，已有聊天内容不会自动擦除。')
            return
        try:
            self.app.personal_memory.delete(self.identity)
            self.clear_editor()
            self.refresh()
            self.notice.set('记忆已删除，后续不会再检索。')
        except Exception:
            self.notice.set('未能删除这条记忆。')

    @staticmethod
    def read_notice(memory_ids):
        count = len({identity for identity in memory_ids if isinstance(identity, str) and identity})
        return f'\n\n[长期记忆] 本轮向模型提供了 {count} 条记忆作为参考。' if count else ''

    def update_notice(self, updates):
        if not updates:
            return ''
        self.refresh()
        titles = '、'.join(row['title'] for row in updates)
        return '\n\n[长期记忆] AI 已记下：' + titles + '。可在“长期记忆”查看并核实。'

    def chat_notice(self, result, message, *, backend=None):
        saved = self.update_notice(result.get('memory_updates', []))
        parts = [self.read_notice(result.get('memory_ids', [])), saved]
        status = result.get('memory_status')
        warning = result.get('memory_warning')
        if status == 'cancelled':
            parts.append('\n\n[长期记忆] 已停止自动整理。回答和已保存的记录仍保留。')
        if warning:
            parts.append('\n\n[长期记忆] ' + warning + ' 回答已保留，可查看或手工保存记忆。')
        elif status == 'failed':
            parts.append('\n\n[长期记忆] 自动整理失败。回答已保留，可以手工保存。')
        requested = re.search(r'记住|记下|记牢|(?:保存|添加|写入|加入).{0,10}记忆', message)
        if requested and not saved and not warning and status not in ('cancelled', 'failed'):
            if status or result.get('memory_attempted'):
                detail = '本轮没有新增记忆。可查看已有记录，或手工保存。'
            elif backend == 'api' and not self.remote_enabled.get():
                detail = '联网模式尚未获准读写长期记忆。可在“长期记忆”中授权或手工保存。'
            else:
                detail = '本轮未启用自动记忆。可在“长期记忆”中开启或手工保存。'
            parts.append('\n\n[长期记忆] ' + detail)
        return ''.join(parts)
