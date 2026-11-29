"""Native views for public-web permissions and user-supplied plugin indexes."""

import sqlite3
import tkinter as tk
from tkinter import ttk
import webbrowser

from agent_web import SEARCH_PROVIDER
from harness_settings import load_preferences
from plugin_index import INDEX_KEY, MAX_INDEXES, discover_index, index_url, index_urls
from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, label


def _line(parent, text='', **options):
    item = label(parent, text, justify='left', anchor='w', **options)
    item.bind('<Configure>', lambda event: item.configure(wraplength=max(80, event.width)))
    return item


class NetworkPanel(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.current = tk.StringVar(self)
        card = RoundedFrame(self, padding=(18, 14), radius=14)
        card.pack(fill='x', pady=8)
        _line(card.body, '当前对话的联网工具', size=15, bold=True).pack(fill='x')
        _line(card.body, textvariable=self.current, color=C['muted']).pack(fill='x', pady=8)
        _line(card.body, f'内置搜索由 {SEARCH_PROVIDER} 提供。读取网页时直接连接所选站点。'
                        '任务详情保留来源和网址。', color=C['muted']).pack(fill='x')
        _line(card.body, 'Harness 的外部工具由已启用的 MCP 连接器管理。', color=C['muted']).pack(fill='x', pady=5)
        actions = tk.Frame(card.body, bg=C['surface'])
        actions.pack(fill='x', pady=(6, 0))
        self.toggle = FlatButton(actions, '', self.change, width=138, variant='primary', height=34)
        self.toggle.pack(side='left')
        FlatButton(actions, '管理连接器', lambda: app.show_plugins('connectors'),
                   variant='ghost', height=34).pack(side='left', padx=7)
        self.refresh()

    def change(self):
        project = self.app.project
        project.menu_allow_web.set(not project.allow_web.get())
        project.save_web_permission()
        self.refresh()

    def refresh(self):
        project = self.app.project
        status = '已开启' if project.allow_web.get() else '已关闭'
        preferences = load_preferences(self.app.sessions)
        dsh = project.enabled.get() and preferences['engine'] == 'harness'
        self.current.set('当前项目使用 Harness，可在连接器中管理外部工具。' if dsh
                         else f'本轮内置联网权限 · {status}')
        self.toggle.configure(text='关闭内置联网' if project.allow_web.get() else '开启内置联网',
                              state='disabled' if dsh or self.app.busy else 'normal')

    sync_busy = refresh


class PluginIndexesPanel(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.selected = tk.StringVar(self)
        self.new_url = tk.StringVar(self)
        self.query = tk.StringVar(self)
        self.notice = tk.StringVar(self)
        self.loaded = {}
        controls = RoundedFrame(self, padding=(14, 12), radius=14)
        controls.pack(fill='x', pady=(7, 5))
        _line(controls.body, '自定义插件索引', size=14, bold=True).pack(fill='x')
        _line(controls.body, '添加 DSH format 1 的公开 JSON 地址，浏览第三方插件介绍和版本。'
                             '只有点击读取时才连接索引站点。', color=C['muted']).pack(fill='x', pady=(3, 5))
        new_row = tk.Frame(controls.body, bg=C['surface'])
        new_row.pack(fill='x', pady=4)
        self.editor = ttk.Entry(new_row, textvariable=self.new_url)
        self.editor.pack(side='left', fill='x', expand=True)
        self.add = FlatButton(new_row, '添加索引', self.add_index, height=30)
        self.add.pack(side='left', padx=(5, 0))
        source_row = tk.Frame(controls.body, bg=C['surface'])
        source_row.pack(fill='x', pady=4)
        self.select = ttk.Combobox(source_row, textvariable=self.selected, state='readonly')
        self.select.pack(side='left', fill='x', expand=True)
        self.select.bind('<<ComboboxSelected>>', lambda _event: self.render())
        self.reload = FlatButton(source_row, '读取索引', self.read_index, height=30)
        self.reload.pack(side='left', padx=5)
        self.remove = FlatButton(source_row, '移除', self.remove_index, height=30, variant='ghost')
        self.remove.pack(side='left')
        _line(controls.body, textvariable=self.notice, color=C['muted']).pack(fill='x')
        ttk.Entry(self, textvariable=self.query).pack(fill='x', pady=(4, 4))
        self.area = ScrollArea(self, scrollbar=True)
        self.area.pack(fill='both', expand=True)
        self.query.trace_add('write', lambda *_args: self.render())
        self.refresh()

    def refresh(self):
        self.urls = index_urls(self.app.sessions)
        self.select.configure(values=self.urls)
        if self.selected.get() not in self.urls:
            self.selected.set(self.urls[0] if self.urls else '')
        self.render()

    def sync_busy(self):
        state = 'disabled' if self.app.busy else 'normal'
        for control in (self.editor, self.add):
            control.configure(state=state)
        self.select.configure(state='disabled' if self.app.busy else 'readonly')
        for control in (self.reload, self.remove):
            control.configure(state=state if self.selected.get() else 'disabled')

    def add_index(self):
        if self.app.busy:
            return
        try:
            address = index_url(self.new_url.get())
            if address not in self.urls:
                if len(self.urls) >= MAX_INDEXES:
                    raise ValueError(f'最多添加 {MAX_INDEXES} 个索引。')
                self.app.sessions.set(INDEX_KEY, [*self.urls, address])
            self.selected.set(address)
            self.new_url.set('')
            self.notice.set('索引已保存，可点击读取。')
            self.refresh()
        except ValueError as error:
            self.notice.set(str(error))
        except (OSError, sqlite3.Error):
            self.notice.set('索引地址未能保存。')

    def remove_index(self):
        if self.app.busy:
            return
        address = self.selected.get()
        try:
            self.app.sessions.set(INDEX_KEY, [url for url in self.urls if url != address])
            self.loaded.pop(address, None)
            self.notice.set('已移除索引地址。')
            self.refresh()
        except (OSError, sqlite3.Error):
            self.notice.set('索引地址未能移除。')

    def read_index(self):
        if self.app.busy or not (address := self.selected.get()):
            return
        self.notice.set('正在读取索引…')

        def work():
            try:
                return discover_index(address, self.app.generation_cancel)
            except ValueError as error:
                return str(error)

        def done(value):
            if isinstance(value, str):
                self.notice.set(value)
                return
            self.loaded[address] = value
            self.notice.set(f'{value["title"]} · {len(value["rows"])} 个条目')
            self.render()

        self.app.submit('读取插件索引', work, done, cancellable=True)

    def render(self):
        body = self.area.body
        for child in body.winfo_children():
            child.destroy()
        self.sync_busy()
        index = self.loaded.get(self.selected.get())
        if not index:
            _line(body, '输入索引地址，保存后点击「读取索引」。', color=C['muted']).pack(fill='x', pady=8)
            return
        terms = self.query.get().casefold().split()
        matches = [row for row in index['rows'] if all(term in ' '.join(row.values()).casefold() for term in terms)]
        _line(body, f'已显示 {min(60, len(matches))} / {len(matches)} 项 · 可输入插件名或关键词筛选',
              color=C['muted']).pack(fill='x', pady=6)
        for row in matches[:60]:
            card = RoundedFrame(body, padding=(12, 9), radius=12)
            card.pack(fill='x', pady=4)
            _line(card.body, row['title'], size=12, bold=True).pack(fill='x')
            metadata = [row['name'], row['version'], '声明要求 DSH ' + row['requires'] if row['requires'] else '']
            _line(card.body, ' · '.join(filter(None, metadata)), color=C['muted']).pack(fill='x')
            if row['description']:
                _line(card.body, row['description']).pack(fill='x')
            if row['link']:
                FlatButton(card.body, '打开来源', lambda url=row['link']: webbrowser.open(url),
                           variant='ghost', height=28).pack(anchor='w')
        self.area.bind_wheel(body)
        self.area.canvas.yview_moveto(0)
