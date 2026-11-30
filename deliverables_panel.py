"""Native file cards and source navigation in Free AI."""

import os
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import messagebox

from project_deliverables import (DIRECT_OPEN_FORMATS, MAX_FILES, TEXT_PREVIEW_LIMIT, delivered_text,
                                  inspect_file, office_records, recent_deliverables, task_check)
from project_agent import _path_parts, _workspace
from ui_kit import COLORS as C, FlatButton, label, display_scale
from ui_popover import Popover


_ORIGINS = {'file_tool': '文件工具写入', 'workspace': '任务期间的工作区改动', 'office': 'Office 文件'}
_STRUCTURE = {'valid': '文件结构已检查', 'invalid': '文件格式异常', 'unverified': '已记录文件版本'}
_PROJECT_CHECKS = {'passed': '通过', 'failed': '未通过', 'blocked': '未运行',
                   'stopped': '已停止', 'timeout': '超时', 'error': '未能执行', 'stale': '需重跑'}


def _details(app, record, action):
    if app.busy:
        return
    workspace = record.get('workspace')

    def work():
        try:
            return inspect_file(record['path'], workspace=workspace)
        except (OSError, ValueError, RuntimeError):
            return None

    def done(current):
        unchanged = current is not None and current['sha256'] == record['sha256']
        status = ('当前版本与交付时一致。' if unchanged else
                  '文件已变更。' if current is not None else '找不到原文件，或当前目录不可读取。')
        if action == 'open':
            if not unchanged or current['structure'] == 'invalid':
                app.status.set(status if not unchanged else '交付文件的格式异常，请从文件夹检查。')
                return
            try:
                path = (Path(workspace).joinpath(*_path_parts(record['path'])) if workspace
                        else Path(record['path']))
                if path.suffix.lower() not in DIRECT_OPEN_FORMATS:
                    app.status.set('这个格式请在文件夹中用你熟悉的编辑器打开。')
                    return
                os.startfile(path)
            except (OSError, ValueError):
                app.status.set('无法打开交付文件，请检查系统的打开方式。')
            return
        lines = [record['name'], status, _STRUCTURE.get(record.get('structure'), '已记录文件版本'),
                 '交付时 SHA-256', record['sha256']]
        check = record.get('project_result') or {}
        if check:
            check_status = '需重跑' if check.get('stale') else _PROJECT_CHECKS.get(check.get('status'), '未确认')
            lines.extend(['', '该任务记录的项目检查 · ' + check_status])
            if type(check.get('returncode')) is int:
                lines.append('退出码 ' + str(check['returncode']))
        messagebox.showinfo('交付文件验证', '\n'.join(lines), parent=app.root)

    app.submit('正在核对交付文件', work, done)


def _open_folder(app, record):
    if app.busy:
        return
    try:
        parent = (_workspace(record['workspace']).joinpath(*_path_parts(record['path'])[:-1])
                  if record.get('workspace') else Path(record['path']).parent)
        os.startfile(_workspace(parent))
    except (OSError, ValueError, RuntimeError):
        app.status.set('找不到交付文件所在的目录。')


def _view_text(app, record):
    if app.busy:
        return

    def work():
        try:
            return delivered_text(record)
        except (OSError, ValueError, RuntimeError):
            return None

    def done(text):
        if text is None:
            app.status.set('无法查看交付时的文字内容，请核对文件版本。')
        else:
            app.show_details(record['name'], text)

    app.submit('正在读取交付文件', work, done)


def _jump(app, record):
    session = record.get('session_id')
    if app.busy or not session:
        return
    try:
        if app.sessions.session_agent(session) != app.ai_id:
            raise ValueError('交付文件属于另一段会话。')
        app._close_active_popover()
        if app.session_id != session:
            app.choose_session(session)
        if app.session_id != session or (index := record.get('assistant_index')) is None:
            return
        if app._project_drawer:
            app.toggle_project_details()
        project = next((card for card in app.project.cards if card.assistant_index == index), None)
        mark = str(project.frame) if project is not None else f'office-delivery-{index}'
        if project is not None or mark in app.transcript.mark_names():
            app.chat_scroll.scroll(mark)
    except (OSError, sqlite3.Error, tk.TclError, ValueError):
        app.status.set('找不到该交付文件的原对话。')


def _file_card(parent, app, data, *, source_link=True, sidebar_preview=False):
    row = tk.Frame(parent, bg=C['surface'], padx=8, pady=5)
    row.pack(fill='x', pady=(0, 4))
    title = data['name']
    label(row, title if len(title) <= 44 else title[:23] + '…' + title[-17:],
          size=11, bold=True, anchor='w').pack(fill='x')
    size = f'{max(1, round(data["size"] / 1024)):,} KiB'
    meta = ' · '.join((_ORIGINS.get(data.get('origin'), '已记录'), size,
                       _STRUCTURE.get(data.get('structure'), '已记录版本')))
    label(row, meta, size=9, color=C['muted'], anchor='w').pack(fill='x', pady=(1, 2))
    if source := data.get('source'):
        label(row, source[:38] + ('…' if len(source) > 38 else ''), size=9,
              color=C['muted'], anchor='w').pack(fill='x', pady=(0, 4))
    actions = tk.Frame(row, bg=C['surface'])
    actions.pack(fill='x')

    def button(title, icon, command):
        FlatButton(actions, title, command, icon=icon, variant='ghost', height=26,
                   font_size=9).pack(side='left', padx=(0, 3))

    if sidebar_preview:
        button('侧栏预览', 'panel', lambda: app.show_sidebar_preview(data['path'], data['name'], receipt=data))
    if Path(data['path']).suffix.lower() in DIRECT_OPEN_FORMATS and data.get('structure') != 'invalid':
        button('打开', 'file', lambda: _details(app, data, 'open'))
    elif data.get('workspace') and data['structure'] == 'unverified' and data['size'] <= TEXT_PREVIEW_LIMIT:
        button('查看文本', 'file', lambda: _view_text(app, data))
    button('查看验证', 'checklist', lambda: _details(app, data, 'verify'))
    button('目录', 'folder', lambda: _open_folder(app, data))
    if source_link and data.get('session_id'):
        button('回到来源', 'arrow_left', lambda: _jump(app, data))
    return row


def _display(parent, app, records, *, source_link=True, remaining=False):
    for item in records:
        _file_card(parent, app, item, source_link=source_link)
    if remaining:
        FlatButton(parent, '查看更多交付文件', lambda: open_recent(app), icon='file', variant='ghost',
                   font_size=9, height=27).pack(anchor='w')


def render_task_delivery(card):
    result = card.result or {}
    records = result.get('deliverables') or []
    state = (records, task_check(result))
    if state == getattr(card, '_delivery_state', None):
        return
    card._delivery_state = state
    frame = getattr(card, '_delivery_frame', None)
    if frame is not None:
        frame.destroy()
        card._delivery_frame = None
    if not records:
        return
    frame = card._delivery_frame = tk.Frame(card.inner, bg=C['side'])
    frame.pack(fill='x', pady=(7, 0))
    label(frame, '交付文件', size=10, bold=True).pack(anchor='w', pady=(0, 4))
    _display(frame, card.app, [dict(record, workspace=card.workspace, project_result=state[1])
                               for record in records[:3]], source_link=False, remaining=len(records) > 3)
    card.resize()


def office_by_answer(app, agent_id, session_id):
    grouped = {}
    if session_id:
        for delivery in office_records(app.sessions, agent_id, session_id=session_id):
            index = delivery.get('assistant_index')
            if index is not None:
                grouped.setdefault(index, []).append(delivery)
    return grouped


def render_office_deliveries(app, index, records):
    if not records:
        return
    text = app.transcript
    frame = tk.Frame(text, bg=C['bg'], padx=4, pady=4)
    _display(frame, app, records[:3], source_link=False, remaining=len(records) > 3)
    text.configure(state='normal')
    text.mark_set(f'office-delivery-{index}', 'end-1c')
    text.mark_gravity(f'office-delivery-{index}', 'left')
    text.window_create('end', window=frame)
    text.insert('end', '\n')
    text.configure(state='disabled')
    app.chat_scroll.changed(content=True)


def open_receipt(app, record, anchor, *, sidebar_preview=False):
    if app.busy or not app.session_id or record.get('session_id') != app.session_id:
        return
    previous = getattr(app, '_selected_delivery_panel', None)
    if previous is not None:
        previous.destroy()
    panel = app._selected_delivery_panel = Popover(app.root, '交付文件', icon='file', width=420, compact=True)
    _file_card(panel.body, app, record, sidebar_preview=sidebar_preview)
    panel.finish()
    panel.open(anchor)
    return panel


def open_recent(app):
    if app.busy:
        return
    try:
        records = recent_deliverables(app.sessions, app.ai_id)
    except (OSError, sqlite3.Error, ValueError):
        app.status.set('暂时无法读取交付文件记录。')
        return
    panel = getattr(app, '_delivery_panel', None)
    if panel is None:
        panel = app._delivery_panel = Popover(app.root, '交付文件',
            '当前 AI 最近保存的 Office 文件和项目产物', 'file', width=500, placement='right')
    if panel.opened:
        panel.close()
    for widget in panel.body.winfo_children():
        widget.destroy()
    if records:
        _display(panel.body, app, records[:2 * MAX_FILES])
    else:
        label(panel.body, 'Office 导出和项目交付会出现在这里。',
              size=10, color=C['muted']).pack(anchor='w', pady=round(12 * display_scale(panel)))
    panel.finish()
    panel.open(app.more_button if app.more_button.winfo_viewable() else app.header_title)
