"""Search and select the skills available to Free AI chat."""
import tkinter as tk
import webbrowser

from app_skills import search_skills, skill_catalog
from keyboard_shortcuts import is_ime_event
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, label, ui_font


class SkillLibrary(tk.Frame):
    def __init__(self, app, parent, scroll_area):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.scroll_area = scroll_area
        self.catalog = sorted(skill_catalog(), key=lambda item: 'source_url' not in item)
        self.rows = {}
        self.visible_ids = ()
        self.query = tk.StringVar(self)

        px = app.px
        self.search_bar = tk.Frame(self, bg=C['bg'])
        FlatButton(self.search_bar, '浏览在线目录', lambda: webbrowser.open('https://www.skills.sh/'),
                   icon='globe', variant='secondary', height=34, font_size=10).pack(side='right', padx=(px(8), 0))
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
        self.empty = label(self, '没有匹配的技能。', size=11, color=C['muted'])
        self._query_trace = self.query.trace_add('write', self._search_changed)
        self.bind('<Destroy>', self._remove_trace)

    def _remove_trace(self, event):
        if event.widget is self:
            self.query.trace_remove('write', self._query_trace)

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
            self.search_bar.pack(fill='x', pady=(0, self.app.px(12)), before=self.list_frame)
            self._show_rows(self.match(self.query.get()))
        else:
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
        description = label(body, spec['description'], size=10, color=C['muted'], anchor='w', justify='left',
                            wraplength=px(260))
        description.grid(row=1, column=1, sticky='ew', pady=(px(2), 0))
        description.bind('<Configure>', lambda event: description.configure(wraplength=event.width))

        action = FlatButton(body, '使用', lambda: self.app.select_skill(spec['id']),
                            variant='secondary', height=31, font_size=10, radius=8)
        action.grid(row=0, column=2, rowspan=2, sticky='e', padx=(px(8), 0))
        if spec.get('source_url'):
            FlatButton(body, spec['source_name'] + ' 来源', lambda: webbrowser.open(spec['source_url']),
                       variant='ghost', height=25, radius=7, font_size=9, anchor='w').grid(
                row=2, column=1, sticky='w', pady=(px(2), 0))
        elif tool:
            label(body, '本机工具 · 无需模型', size=9, color=C['muted'], anchor='w').grid(
                row=2, column=1, sticky='w', pady=(px(2), 0))
        self.scroll_area.bind_wheel(row)
        return row, action

    def sync_state(self):
        current = self.app.skill.get()
        for identity in self.visible_ids:
            button = self.rows[identity][1]
            selected = identity == current
            caption = '已选用' if selected else '使用'
            state = 'disabled' if selected or self.app.busy else 'normal'
            if button.value != caption or button.button_state != state:
                button.configure(text=caption, state=state)
