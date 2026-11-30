"""Manage optional HTTP tool connectors from the native plugin center."""
from datetime import datetime
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from harness_connectors import load_connectors, remove_connector, save_connector
from mcp_probe import probe_connector
from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, label


_CHECKS = 'harness_connector_checks'


def _description(parent, text='', **options):
    widget = label(parent, text, size=10, color=C['muted'], justify='left', anchor='w', **options)
    widget.bind('<Configure>', lambda event: widget.configure(wraplength=max(100, event.width)))
    return widget


class ConnectorsPanel(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.editing = None
        self.rows = []
        self.row_actions = []
        self.notice = tk.StringVar(self)
        self.name = tk.StringVar(self)
        self.url = tk.StringVar(self)
        self.heading = tk.StringVar(self)
        self.form_error = tk.StringVar(self)

        self.scroll = ScrollArea(self, scrollbar=True)
        self.scroll.pack(fill='both', expand=True)
        area = self.scroll.body
        heading = tk.Frame(area, bg=C['bg'])
        heading.pack(fill='x', pady=(12, 6))
        self.add = FlatButton(heading, '添加连接器', self.begin_edit, icon='plus', variant='primary',
                              font_size=10, height=36, radius=11)
        self.add.pack(side='right', padx=(12, 0))
        label(heading, 'MCP 连接器', size=15, bold=True, anchor='w').pack(side='left')
        _description(area, '给 Harness 项目会话添加外部工具。远程地址使用 HTTPS，本机服务可用 HTTP。').pack(fill='x')
        _description(area, textvariable=self.notice).pack(fill='x', pady=(4, 0))

        self.form = RoundedFrame(area, padding=(14, 12), border=C['line'], radius=14)
        body = self.form.body
        label(body, textvariable=self.heading, size=12, bold=True, anchor='w').pack(fill='x', pady=(0, 8))
        label(body, '显示名称', size=10).pack(anchor='w')
        self.name_input = ttk.Entry(body, textvariable=self.name)
        self.name_input.pack(fill='x', pady=(2, 8))
        label(body, '服务地址', size=10).pack(anchor='w')
        self.url_input = ttk.Entry(body, textvariable=self.url)
        self.url_input.pack(fill='x', pady=(2, 6))
        _description(body, textvariable=self.form_error).pack(fill='x')
        controls = tk.Frame(body, bg=C['surface'])
        controls.pack(fill='x', pady=(4, 0))
        self.save = FlatButton(controls, '保存', self.save_edit, variant='primary', height=32)
        self.save.pack(side='right')
        self.cancel = FlatButton(controls, '取消', self.close_edit, variant='ghost', height=32)
        self.cancel.pack(side='right', padx=6)
        self.remove = FlatButton(controls, '删除连接器', self.remove_active, variant='ghost', icon='trash', height=32)
        self.list_area = tk.Frame(area, bg=C['bg'])
        self.list_area.pack(fill='x', pady=(8, 0))
        self.refresh()

    def sync_busy(self):
        state = 'disabled' if self.app.busy else 'normal'
        for widget in (self.add, self.name_input, self.url_input, self.save, self.remove, *self.row_actions):
            widget.configure(state=state)

    def refresh(self):
        self.rows = load_connectors(self.app.sessions)
        self.checks = self.app.sessions.get(_CHECKS, {})
        if not isinstance(self.checks, dict):
            self.checks = {}
        for child in self.list_area.winfo_children():
            child.destroy()
        self.row_actions.clear()
        if not self.rows:
            label(self.list_area, '还没有连接器', size=11, color=C['muted'], anchor='w').pack(fill='x', pady=12)
        for row in self.rows:
            self._row(row)
        self.scroll.bind_wheel(self.scroll.body)
        self.sync_busy()

    def _row(self, row):
        card = RoundedFrame(self.list_area, padding=(14, 10), border=C['line'], radius=14)
        card.pack(fill='x', pady=(0, 7))
        top = tk.Frame(card.body, bg=C['surface'])
        top.pack(fill='x')
        label(top, row['name'], size=12, bold=True, justify='left', anchor='w').pack(side='left', fill='x', expand=True)
        label(top, '已启用' if row['enabled'] else '已停用', size=10,
              color=C['accent'] if row['enabled'] else C['muted']).pack(side='right')
        _description(card.body, row['url']).pack(fill='x', pady=(4, 5))
        probe = self.checks.get(row['id'], {})
        status = '尚未检查'
        if isinstance(probe, dict) and probe.get('url') == row['url']:
            status = probe.get('message', status)
            try:
                status += ' · ' + datetime.fromisoformat(probe['time']).astimezone().strftime('%m-%d %H:%M')
            except (KeyError, TypeError, ValueError):
                pass
        _description(card.body, status).pack(fill='x', pady=(0, 5))
        actions = tk.Frame(card.body, bg=C['surface'])
        actions.pack(fill='x')
        for title, command in (
            ('编辑', lambda current=row: self.begin_edit(current)),
            ('测试', lambda current=row: self.test(current)),
            ('停用' if row['enabled'] else '启用', lambda current=row: self.toggle(current)),
        ):
            button = FlatButton(actions, title, command, variant='secondary', font_size=10, height=30)
            button.pack(side='left', padx=(0, 5))
            self.row_actions.append(button)

    def begin_edit(self, row=None):
        if self.app.busy:
            return
        self.editing = row
        self.form_error.set('')
        self.heading.set('编辑连接器' if row else '添加连接器')
        self.name.set(row['name'] if row else '')
        self.url.set(row['url'] if row else '')
        if row:
            self.remove.pack(side='left')
        else:
            self.remove.pack_forget()
        self.form.pack(fill='x', pady=(8, 0), before=self.list_area)
        self.scroll.canvas.yview_moveto(0)
        self.scroll.settle(dy=6)
        self.name_input.focus_set()

    def close_edit(self):
        self.form.pack_forget()
        self.editing = None
        self.scroll.settle(dy=-6)

    def save_edit(self):
        if self.app.busy:
            return
        row = self.editing
        try:
            saved = save_connector(self.app.sessions, self.name.get(), self.url.get(),
                identity=row['id'] if row else None,
                enabled=bool(row and row['enabled'] and row['url'] == self.url.get().strip()))
        except (ValueError, OSError, sqlite3.Error) as error:
            self.form_error.set(str(error) if isinstance(error, ValueError) else '保存失败，请检查数据目录。')
            return
        self.close_edit()
        self.notice.set('已保存。' if saved['enabled'] else '已保存。可先测试，再按需启用。')
        self.refresh()

    def remove_active(self):
        if self.app.busy or self.editing is None:
            return
        if messagebox.askyesno('删除连接器', f'删除「{self.editing["name"]}」？', parent=self.app.root):
            try:
                remove_connector(self.app.sessions, self.editing['id'])
            except (OSError, sqlite3.Error):
                self.form_error.set('删除失败，请检查数据目录。')
                return
            self.close_edit()
            self.notice.set('已删除连接器。')
            self.refresh()

    def toggle(self, row):
        if self.app.busy:
            return
        enabled = not row['enabled']
        if enabled and not messagebox.askyesno(
                '启用连接器', f'在 Harness 项目会话中使用「{row["name"]}」？\n工具将连接到 {row["url"]}',
                parent=self.app.root):
            return
        try:
            save_connector(self.app.sessions, row['name'], row['url'], identity=row['id'], enabled=enabled)
        except (OSError, sqlite3.Error, ValueError):
            self.notice.set('状态未能保存，请重试。')
            return
        self.close_edit()
        self.notice.set('已启用。下一轮 Harness 项目任务将连接此服务。' if enabled
                        else '已停用。下一轮 Harness 项目任务将跳过此服务。')
        self.refresh()

    def test(self, row):
        if self.app.busy:
            return
        cancel = self.app.generation_cancel
        self.notice.set('正在检查连接和读取工具列表…')

        def work():
            try:
                result = probe_connector(row, cancel)
                more = '（还有下一页）' if result['more'] else ''
                return (f'连接正常 · 发现 {result["count"]} 项工具{more}', result['checked_at'])
            except Exception as error:
                if cancel.is_set():
                    return ('已停止检查。', '')
                return (str(error) if isinstance(error, ValueError) else '连接测试失败，请检查服务状态。',
                        datetime.now().astimezone().isoformat(timespec='seconds'))

        def done(result):
            message, checked_at = result
            self.notice.set(message)
            if checked_at:
                checks = {item['id']: self.checks[item['id']] for item in self.rows if item['id'] in self.checks}
                checks[row['id']] = {'url': row['url'], 'message': message, 'time': checked_at}
                try:
                    self.app.sessions.set(_CHECKS, checks)
                except (OSError, sqlite3.Error):
                    self.notice.set(message + ' · 检查记录未保存')
                self.refresh()

        self.app.submit('检查连接器', work, done, cancellable=True)
