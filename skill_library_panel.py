"""Search and select the skills available to Free AI chat."""
import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from app_skills import search_skills, skill_catalog
from keyboard_shortcuts import is_ime_event
from skill_import import get_imported_skill, import_skill, is_imported_skill, read_skill, remove_imported_skill
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, label, ui_font
from ui_popover import Popover


class _SkillPreview(Popover):
    def __init__(self, library):
        super().__init__(library.app.root, '技能预览', icon='file', width=530)
        self.library = library
        self.skill = None
        self.pending = False
        self.notice = tk.StringVar(self)
        explanation = '选用后会把 Markdown 正文提供给当前模型。工具权限沿用对话设置。'
        label(self.body, explanation, size=9, color=C['muted'], justify='left', anchor='w',
              wraplength=self.px(385)).pack(fill='x', pady=(0, self.px(10)))
        viewer = tk.Frame(self.body, bg=C['input'], highlightthickness=1, highlightbackground=C['line'])
        viewer.pack(fill='both', expand=True)
        bar = ttk.Scrollbar(viewer)
        bar.pack(side='right', fill='y')
        self.document = tk.Text(viewer, width=1, height=13, wrap='word', font=ui_font(self, 10),
                                bd=0, highlightthickness=0, padx=self.px(10), pady=self.px(8),
                                yscrollcommand=bar.set)
        self.document.pack(side='left', fill='both', expand=True)
        bar.configure(command=self.document.yview)
        self.document.tag_configure('title', font=ui_font(self, 12, bold=True))
        controls = tk.Frame(self.body, bg=C['surface'])
        controls.pack(fill='x', pady=(self.px(10), 0))
        self.commit_button = FlatButton(controls, '', self._commit, variant='primary', height=32, font_size=10)
        self.commit_button.pack(side='right')
        label(controls, textvariable=self.notice, size=9, color=C['muted'], anchor='w', justify='left',
              wraplength=self.px(270)).pack(side='left', fill='x', expand=True)
        self.finish()

    def show_skill(self, anchor, skill, *, pending):
        if self.opened:
            self.close()
        self.skill, self.pending = skill, pending
        self.notice.set('')
        self.document.configure(state='normal')
        self.document.delete('1.0', 'end')
        self.document.insert('end', skill.name + '\n', 'title')
        self.document.insert('end', skill.description + '\n')
        if skill.license:
            self.document.insert('end', f'许可 · {skill.license}\n')
        if skill.compatibility:
            self.document.insert('end', f'兼容性 · {skill.compatibility}\n')
        self.document.insert('end', '\n' + skill.body)
        self.document.configure(state='disabled')
        self.document.yview_moveto(0)
        self.commit_button.configure(text='导入技能' if pending else '移除技能',
                                     variant='primary' if pending else 'ghost',
                                     icon='download' if pending else 'trash')
        self.sync_busy()
        self.open(anchor)

    def sync_busy(self):
        state = 'disabled' if self.library.app.busy else 'normal'
        if self.commit_button.button_state != state:
            self.commit_button.configure(state=state)

    def _commit(self):
        if self.skill is not None and not self.library.app.busy:
            self.library.commit_preview(self.skill, importing=self.pending)


class SkillLibrary(tk.Frame):
    def __init__(self, app, parent, scroll_area):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.scroll_area = scroll_area
        self.catalog = self._snapshot()
        self.rows = {}
        self.visible_ids = ()
        self.query = tk.StringVar(self)
        self.notice = tk.StringVar(self)
        self.preview = None

        px = app.px
        self.toolbar = tk.Frame(self, bg=C['bg'])
        self.import_button = FlatButton(self.toolbar, '导入 SKILL.md', self.choose_import,
                                        icon='download', variant='secondary', height=34, font_size=10)
        self.import_button.pack(side='left', padx=(0, px(6)))
        FlatButton(self.toolbar, '浏览在线目录', lambda: webbrowser.open('https://www.skills.sh/'),
                   icon='globe', variant='ghost', height=34, font_size=10).pack(side='left')
        self.search_bar = tk.Frame(self, bg=C['bg'])
        field = RoundedFrame(self.search_bar, bg=C['input'], radius=10, padding=(8, 2), border=C['line'])
        field.pack(side='left', fill='x', expand=True)
        icon = Icon(field.body, 'search', size=16, color=C['muted'])
        icon.pack(side='left', padx=(0, px(6)))
        self.entry = tk.Entry(field.body, textvariable=self.query, width=1, font=ui_font(self, 11),
                              bg=C['input'], fg=C['text'], insertbackground=C['text'], bd=0,
                              selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                              highlightthickness=0, relief='flat')
        self.entry.pack(side='left', fill='both', expand=True, ipady=px(6))
        self.placeholder = label(field.body, '搜索技能', size=11, color=C['muted'])
        for target in (icon, self.placeholder):
            target.bind('<Button-1>', lambda event: self.entry.focus_set())
        self.clear_button = FlatButton(field.body, '', self.clear_search, icon='close', variant='ghost',
                                       width=28, height=28, font_size=9, radius=8)
        self.entry.bind('<Escape>', self.clear_search)
        self.entry.bind('<FocusIn>', lambda event: self._search_focus(field, True))
        self.entry.bind('<FocusOut>', lambda event: self._search_focus(field, False))
        self._update_placeholder(False)

        self.list_frame = tk.Frame(self, bg=C['bg'])
        self.list_frame.pack(fill='x')
        self.list_frame.columnconfigure(0, weight=1)
        self.notice_label = label(self, textvariable=self.notice, size=10, color=C['muted'], anchor='w',
                                  justify='left', wraplength=px(300))
        self.notice_label.bind('<Configure>', lambda event: self.notice_label.configure(wraplength=event.width))
        self.empty = label(self, '没有匹配的技能。', size=11, color=C['muted'])
        self._query_trace = self.query.trace_add('write', self._search_changed)
        self.bind('<Destroy>', self._remove_trace)

    def _remove_trace(self, event):
        if event.widget is self:
            self.query.trace_remove('write', self._query_trace)

    @staticmethod
    def _snapshot():
        return sorted(skill_catalog(), key=lambda item: (not is_imported_skill(item['id']), 'source_url' not in item))

    def refresh_catalog(self):
        self.catalog = self._snapshot()
        current = set(self.visible_ids)
        matches = (self.match(self.query.get()) if self.search_bar.winfo_manager() else
                   [item for item in self.catalog if item['id'] in current])
        self._show_rows(matches)
        remaining = {item['id'] for item in self.catalog}
        for identity in self.rows.keys() - remaining:
            self.rows.pop(identity)[0].destroy()

    def _inform(self, text):
        self.notice.set(text)
        self.notice_label.pack(fill='x', before=self.list_frame, pady=(0, self.app.px(8)))

    def choose_import(self):
        if self.app.busy:
            return
        path = filedialog.askopenfilename(parent=self.app.root, title='选择本机 SKILL.md',
                                          filetypes=[('Agent Skills', 'SKILL.md')])
        if path:
            try:
                skill = read_skill(path)
            except (ValueError, OSError) as error:
                self._inform(str(error) if isinstance(error, ValueError) else '无法读取所选 SKILL.md。')
                return
            self._show_preview(self.import_button, skill, pending=True)

    def preview_skill(self, identity, anchor):
        try:
            skill = get_imported_skill(identity)
        except (OSError, sqlite3.Error):
            self._inform('无法读取这条导入的技能。')
            return
        if skill is None:
            self._inform('这条技能已移除。')
            self.refresh_catalog()
            return
        self._show_preview(anchor, skill, pending=False)

    def _show_preview(self, anchor, skill, *, pending):
        if self.preview is None:
            self.preview = _SkillPreview(self)
        self.preview.show_skill(anchor, skill, pending=pending)

    def commit_preview(self, skill, *, importing):
        if self.app.busy:
            return
        if not importing and not messagebox.askyesno('移除技能', f'从 Free AI 移除「{skill.name}」？',
                                                      parent=self.preview):
            return
        try:
            if importing:
                import_skill(skill)
            else:
                remove_imported_skill(skill.identity)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.preview.notice.set(str(error) if isinstance(error, ValueError) else '无法保存，请检查数据目录。')
            return
        self.preview.dismiss()
        self.refresh_catalog()
        changed = getattr(self.app, 'on_skill_library_changed', None)
        if changed is not None:
            changed(None if importing else skill.identity)
        elif not importing and self.app.skill.get() == skill.identity:
            self.app.select_skill('general')
        self._inform('已导入技能。' if importing else '已移除技能。')

    def clear_search(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        self.entry.focus_set()
        self.query.set('')
        return 'break'

    def _search_focus(self, field, focused):
        field.border = C['focus'] if focused else C['line']
        field.draw()
        self._update_placeholder(focused)

    def _update_placeholder(self, focused):
        if focused or self.query.get():
            self.placeholder.place_forget()
        else:
            self.placeholder.place(in_=self.entry, rely=0.5, anchor='w')

    def match(self, query):
        return search_skills(query, self.catalog)

    def _search_changed(self, *_):
        self._update_placeholder(self.focus_get() is self.entry)
        if self.query.get():
            self.clear_button.pack(side='right', before=self.entry)
        else:
            self.clear_button.pack_forget()
        if self.search_bar.winfo_manager():
            self._show_rows(self.match(self.query.get()))

    def show(self, global_matches=None):
        if global_matches is None:
            self.toolbar.pack(fill='x', pady=(0, self.app.px(7)), before=self.list_frame)
            self.search_bar.pack(fill='x', pady=(0, self.app.px(12)), before=self.list_frame)
            self._show_rows(self.match(self.query.get()))
        else:
            self.toolbar.pack_forget()
            self.search_bar.pack_forget()
            self._show_rows(global_matches)

    def _show_rows(self, matches):
        identities = tuple(spec['id'] for spec in matches)
        if identities != self.visible_ids:
            for identity in self.visible_ids:
                self.rows[identity][0].grid_remove()
            for index, spec in enumerate(matches):
                identity = spec['id']
                if identity not in self.rows:
                    self.rows[identity] = self._make_row(spec)
                self.rows[identity][0].grid(row=index, column=0, sticky='ew', pady=(0, self.app.px(6)))
            self.visible_ids = identities
        if identities:
            self.empty.pack_forget()
        else:
            self.empty.pack(anchor='w', pady=self.app.px(10))
        self.sync_state()

    def _make_row(self, spec):
        px = self.app.px
        row = RoundedFrame(self.list_frame, padding=(13, 8), radius=12)
        body = row.body
        body.columnconfigure(1, weight=1)
        tool = spec['kind'] == 'tool'
        Icon(body, 'terminal' if tool else 'sparkle', size=18, color=C['accent']).grid(
            row=0, column=0, sticky='n', padx=(0, px(9)), pady=(px(3), 0))
        label(body, spec['title'], size=11, bold=True, anchor='w').grid(row=0, column=1, sticky='ew')
        summary = ' '.join(spec['description'].split())
        if len(summary) > 160:
            summary = summary[:159] + '…'
        description = label(body, summary, size=10, color=C['muted'], anchor='w', justify='left',
                            wraplength=px(260))
        description.grid(row=1, column=1, sticky='ew', pady=(px(2), 0))
        description.bind('<Configure>', lambda event: description.configure(wraplength=event.width))

        action = FlatButton(body, '使用', lambda: self.app.select_skill(spec['id']),
                            variant='secondary', height=31, font_size=10, radius=8)
        action.grid(row=0, column=2, rowspan=2, sticky='e', padx=(px(8), 0))
        if is_imported_skill(spec['id']):
            preview = FlatButton(body, '本机导入 · 预览', variant='ghost', icon='file', height=26, radius=7, font_size=9)
            preview.configure(command=lambda: self.preview_skill(spec['id'], preview))
            preview.grid(row=2, column=1, sticky='w', pady=(px(2), 0))
        elif spec.get('source_url'):
            FlatButton(body, spec['source_name'] + ' 来源', lambda: webbrowser.open(spec['source_url']),
                       variant='ghost', height=25, radius=7, font_size=9, anchor='w').grid(
                row=2, column=1, sticky='w', pady=(px(2), 0))
        elif tool:
            label(body, '本机工具 · 无需模型', size=9, color=C['muted'], anchor='w').grid(
                row=2, column=1, sticky='w', pady=(px(2), 0))
        self.scroll_area.bind_wheel(row)
        return row, action

    def sync_state(self):
        state = 'disabled' if self.app.busy else 'normal'
        if self.import_button.button_state != state:
            self.import_button.configure(state=state)
        if self.preview is not None and self.preview.opened:
            self.preview.sync_busy()
        current = self.app.skill.get()
        for identity in self.visible_ids:
            button = self.rows[identity][1]
            selected = identity == current
            caption = '已选用' if selected else '使用'
            state = 'disabled' if selected or self.app.busy else 'normal'
            if button.value != caption or button.button_state != state:
                button.configure(text=caption, state=state)
