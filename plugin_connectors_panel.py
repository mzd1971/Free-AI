"""Manage optional HTTP tool connectors from the native plugin center."""
from bisect import bisect_right
from datetime import datetime
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from harness_connectors import load_connectors, remove_connector, save_connector
from mcp_probe import probe_connector
from ui_controls import SwitchRow
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, ScrollArea, display_scale, label, ui_font


_CHECKS = 'harness_connector_checks'


def _description(parent, text='', **options):
    widget = label(parent, text, size=10, color=C['muted'], justify='left', anchor='w', **options)

    def wrap(event):
        if event.width != getattr(widget, '_wrapped_width', None):
            widget._wrapped_width = event.width
            widget.configure(wraplength=max(100, event.width))

    widget.bind('<Configure>', wrap)
    return widget


def _fit(text, width, font):
    if font.measure(text) <= width:
        return text
    index = bisect_right(range(len(text)), width, key=lambda length: font.measure(text[:length] + '…'))
    return text[:index - 1] + '…' if index else ''


class _ConnectorRow(tk.Frame):
    def __init__(self, panel):
        super().__init__(panel.list_area, bg=C['bg'])
        self.row = {}
        self.status = ''
        scale = display_scale(self)
        gap = round(8 * scale)
        self.columnconfigure(1, weight=1)
        tk.Frame(self, bg=C['card_border'], height=1).grid(row=0, column=0, columnspan=4, sticky='ew')
        Icon(self, 'globe', size=17).grid(row=1, column=0, padx=(gap, gap))

        info = tk.Frame(self, bg=C['bg'])
        info.grid(row=1, column=1, sticky='ew', pady=gap)
        self.title_font = ui_font(self, 11, bold=True)
        self.detail_font = ui_font(self, 9)
        self.title = label(info, size=11, bold=True, anchor='w')
        self.address = label(info, size=9, color=C['muted'], anchor='w')
        self.result = label(info, size=9, color=C['muted'], anchor='w')
        self.title.pack(fill='x')
        self.address.pack(fill='x')
        info.bind('<Configure>', self._fit_labels)
        self.info = info

        actions = tk.Frame(self, bg=C['bg'])
        actions.grid(row=1, column=2, padx=(gap, 0))
        edit = FlatButton(actions, '编辑', lambda: panel.begin_edit(self.row), variant='ghost',
                          width=44, height=30, font_size=9, radius=8)
        test = FlatButton(actions, '测试', lambda: panel.test(self.row), variant='ghost',
                          width=44, height=30, font_size=9, radius=8)
        edit.pack(side='left')
        test.pack(side='left')
        self.enabled = tk.BooleanVar(self)

        def toggle():
            # The shared switch flips before invoking its callback. Reflect the saved state while confirming.
            self.enabled.set(self.row['enabled'])
            panel.toggle(self.row)

        switch = SwitchRow(self, '启用', self.enabled, toggle, font_size=9)
        switch.grid(row=1, column=3)
        self.actions = (edit, test, switch)

    def update_record(self, row, status):
        if row == self.row and status == self.status:
            return
        self.row, self.status = row, status
        if self.enabled.get() != row['enabled']:
            self.enabled.set(row['enabled'])
        if status:
            self.result.pack(fill='x')
        else:
            self.result.pack_forget()
        self._fit_labels()

    def _fit_labels(self, _event=None):
        if not self.row:
            return
        width = self.info.winfo_width()
        for widget, value, font in (
                (self.title, self.row['name'], self.title_font),
                (self.address, self.row['url'], self.detail_font),
                (self.result, self.status, self.detail_font)):
            fitted = _fit(value, width, font)
            if fitted != str(widget.cget('text')):
                widget.configure(text=fitted)


class ConnectorsPanel(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.editing = None
        self._edit_action = None
        self._query = ()
        self._row_widgets = {}
        self.rows = []
        self.visible_rows = []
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
        self.list_area.columnconfigure(0, weight=1)
        self.empty = label(self.list_area, size=11, color=C['muted'], anchor='w')
        self.scroll.bind_wheel(area)
        self.refresh()

    def sync_busy(self):
        state = 'disabled' if self.app.busy else 'normal'
        for widget in (self.add, self.name_input, self.url_input, self.save, self.remove, *self.row_actions):
            if str(widget.cget('state')) != state:
                widget.configure(state=state)

    def set_query(self, query):
        terms = tuple(query.casefold().split())
        if terms != self._query:
            self._query = terms
            self._render_inventory()

    def refresh(self):
        self.rows = load_connectors(self.app.sessions)
        self.checks = self.app.sessions.get(_CHECKS, {})
        if not isinstance(self.checks, dict):
            self.checks = {}
        identities = {row['id'] for row in self.rows}
        focus = self.focus_get()
        for identity in self._row_widgets.keys() - identities:
            removed = self._row_widgets.pop(identity)
            if focus in removed.actions and self.add.winfo_viewable():
                self.add.focus_set()
            removed.destroy()
        self._render_inventory()

    def _check_status(self, row):
        probe = self.checks.get(row['id'], {})
        if not isinstance(probe, dict) or probe.get('url') != row['url']:
            return ''
        message = probe.get('message')
        if not isinstance(message, str) or not message.strip():
            return ''
        status = ' '.join(message.split())
        try:
            status += ' · ' + datetime.fromisoformat(probe['time']).astimezone().strftime('%m-%d %H:%M')
        except (KeyError, TypeError, ValueError):
            pass
        return status

    def _render_inventory(self):
        focus = self.focus_get()
        self.visible_rows.clear()
        self.row_actions.clear()
        for index, row in enumerate(self.rows, 1):
            identity = row['id']
            widget = self._row_widgets.get(identity)
            status = self._check_status(row)
            state = '已启用' if row['enabled'] else '已停用'
            searchable = f'{row["name"]} {row["url"]} {state} {status or "尚未检查"}'.casefold()
            if not all(term in searchable for term in self._query):
                if widget is not None:
                    if focus in widget.actions and self.add.winfo_viewable():
                        self.add.focus_set()
                    widget.grid_remove()
                continue
            if widget is None:
                widget = self._row_widgets[identity] = _ConnectorRow(self)
                self.scroll.bind_wheel(widget)
            widget.update_record(row, status)
            widget.grid(row=index, column=0, sticky='ew')
            self.visible_rows.append(row)
            self.row_actions.extend(widget.actions)
        if self.visible_rows:
            self.empty.grid_remove()
        else:
            self.empty.configure(text='没有匹配的连接器' if self.rows else '还没有连接器')
            self.empty.grid(row=0, column=0, sticky='ew', pady=12)
        self.sync_busy()

    def begin_edit(self, row=None):
        if self.app.busy:
            return
        self.editing = row
        widget = self._row_widgets.get(row['id']) if row else None
        self._edit_action = widget.actions[0] if widget is not None else self.add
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
        if not self.form.winfo_manager():
            return
        focus = self.focus_get()
        self.form.pack_forget()
        self.editing = None
        self.scroll.settle(dy=-6)
        action, self._edit_action = self._edit_action, None
        if focus is not None and str(focus).startswith(str(self.form) + '.'):
            target = action if action is not None and action.winfo_viewable() else self.add
            if target.winfo_viewable():
                target.focus_set()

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
            saved = save_connector(self.app.sessions, row['name'], row['url'], identity=row['id'], enabled=enabled)
        except (OSError, sqlite3.Error, ValueError):
            self.notice.set('状态未能保存，请重试。')
            return
        if self.editing is not None and self.editing['id'] == row['id']:
            self.editing = saved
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
