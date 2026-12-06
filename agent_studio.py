"""Local Agent Studio overview and navigation for the desktop client."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from queue import Empty, Queue
import sqlite3
import threading
import tkinter as tk
from tkinter import ttk

from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, label


PERIODS = {'近 7 天': 7, '近 30 天': 30, '全部时间': None}
NAV = (
    ('', (('overview', '概览', 'grid'),)),
    ('模型', (('training', '模型训练', 'checklist'), ('batch', '批量推理', 'play'))),
    ('智能体上下文', (('knowledge', '知识库', 'book'), ('memory', '记忆库', 'memory'))),
    ('工具与连接', (('connectors', 'MCP 连接器', 'branch'), ('skills', '技能库', 'sparkle'))),
)


def studio_snapshot(sessions, agent_id, days, now=None):
    """Read counts for this identity. Messages have no timestamps, only chats do."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).astimezone(timezone.utc).isoformat() if days is not None else ''
    with sessions.connect() as db:
        db.execute('BEGIN')
        chats, prompts = db.execute("""
            SELECT count(DISTINCT m.session_id), count(*) FROM messages m
            JOIN session_identity i ON i.session_id=m.session_id
            WHERE i.agent_id=? AND m.role='user'""", (agent_id,)).fetchone()
        runs = reports = tokens = 0
        for (value,) in db.execute("""
            SELECT CASE WHEN json_valid(r.result_json) THEN
                json_extract(r.result_json, '$.model_usage.tokens.total_tokens') END
            FROM session_project_runs r JOIN session_identity i ON i.session_id=r.session_id
            WHERE i.agent_id=?""", (agent_id,)):
            runs += 1
            if type(value) is int and value >= 0:
                reports += 1
                tokens += value
        recent = db.execute("""
            SELECT s.id, s.title, s.updated FROM session_identity i
            JOIN sessions s ON s.id=i.session_id
            WHERE i.agent_id=? AND s.updated>=?
              AND NOT EXISTS (SELECT 1 FROM session_archives a WHERE a.session_id=s.id)
              AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id=s.id AND m.role='user')
            ORDER BY s.updated DESC, s.id LIMIT 6""", (agent_id, cutoff)).fetchall()
    return (chats, prompts, runs, tokens if reports else None), recent


class StudioOverview(ScrollArea):
    def __init__(self, parent, studio):
        super().__init__(parent, scrollbar=True, max_width=studio.app.px(1220), bg=C['bg'])
        self.studio, self.app = studio, studio.app
        px = self.app.px
        self.body.configure(padx=px(21), pady=px(16))
        header = tk.Frame(self.body, bg=C['bg'])
        header.pack(fill='x')
        label(header, '概览', size=22, bold=True).pack(side='left')
        FlatButton(header, '刷新', self.refresh, icon='refresh', variant='ghost',
                   height=32, font_size=10).pack(side='right')
        self.caption = label(self.body, '', size=10, color=C['muted'], anchor='w')
        self.caption.pack(fill='x', pady=(0, px(16)))
        self.metric_grid = tk.Frame(self.body, bg=C['bg'])
        self.metric_grid.pack(fill='x')
        self.cards, self.values = [], []
        for title, hint in (('对话', '含用户消息'), ('用户消息', '已发送'), ('项目运行', '已保存记录'),
                            ('Token 用量', '仅含项目回执')):
            card = RoundedFrame(self.metric_grid, padding=(14, 10), radius=13,
                                bg=C['tint'] if title == 'Token 用量' else C['surface'])
            label(card.body, title, size=11, bold=True, anchor='w').pack(fill='x')
            value = label(card.body, '—', size=20, bold=True, anchor='w')
            value.pack(fill='x', pady=px(2))
            label(card.body, hint, size=9, color=C['muted'], anchor='w').pack(fill='x')
            self.cards.append(card)
            self.values.append(value)
        self.columns = 0
        self.metric_grid.bind('<Configure>', self._layout_metrics)
        shortcuts = RoundedFrame(self.body, padding=(16, 10))
        shortcuts.pack(fill='x', pady=(px(14), px(12)))
        label(shortcuts.body, '常用操作', size=13, bold=True, anchor='w').pack(fill='x', pady=(0, px(6)))
        tiles = tk.Frame(shortcuts.body, bg=C['surface'])
        tiles.pack(fill='x')
        for n, (key, title, icon) in enumerate((('data', '管理数据集', 'folder'),
                                                 ('knowledge', '查阅知识资料', 'book'),
                                                 ('batch', '运行批量推理', 'play'),
                                                 ('memory', '查看我的记忆', 'memory'))):
            col = n % 2
            tiles.columnconfigure(col, weight=1, uniform='tiles')
            FlatButton(tiles, title, lambda k=key: studio.show(k), icon=icon, anchor='w',
                       variant='secondary', height=35, font_size=10).grid(row=n//2, column=col, sticky='ew',
                                                                          padx=px(3), pady=px(3))
        recent_card = RoundedFrame(self.body, padding=(16, 11))
        recent_card.pack(fill='x')
        row = tk.Frame(recent_card.body, bg=C['surface'])
        row.pack(fill='x')
        label(row, '最近活跃的对话', size=13, bold=True).pack(side='left')
        self.period = tk.StringVar(self, next(iter(PERIODS)))
        period = ttk.Combobox(row, textvariable=self.period, values=tuple(PERIODS), state='readonly', width=9)
        period.pack(side='right')
        period.bind('<<ComboboxSelected>>', lambda _e: self.refresh())
        self.recent = tk.Frame(recent_card.body, bg=C['surface'])
        self.recent.pack(fill='x', pady=(px(6), 0))
        self._job, self._stamp = None, 0
        self._results = Queue()
        self.bind_wheel(self.body)
        self.bind('<Destroy>', self._dispose, add='+')

    def _layout_metrics(self, event):
        columns = 4 if event.width >= self.app.px(715) else 2
        if self.columns == columns:
            return
        self.columns = columns
        for col in range(4):
            self.metric_grid.columnconfigure(col, weight=int(col < columns), uniform='stats' if col < columns else '')
        for n, card in enumerate(self.cards):
            card.grid(row=n//columns, column=n%columns, sticky='nsew', padx=self.app.px(3), pady=self.app.px(3))

    def refresh(self):
        self._stamp += 1
        stamp, owner, sessions = self._stamp, self.app.ai_id, self.app.sessions
        days = PERIODS[self.period.get()]
        self.caption.configure(text=f'{self.app.ai_profile["name"]}  ·  本机累计记录')
        for child in self.recent.winfo_children():
            child.destroy()
        for item in self.values:
            item.configure(text='—')
        label(self.recent, '正在读取本机记录…', size=10, color=C['muted']).pack(anchor='w', pady=8)
        results = self._results
        def load():
            try:
                result = studio_snapshot(sessions, owner, days)
            except (OSError, ValueError, sqlite3.Error) as err:
                result = str(err)
            results.put((stamp, owner, result))
        threading.Thread(target=load, daemon=True).start()
        if self._job is None:
            self._job = self.after(35, self._poll)

    def _dispose(self, event):
        if event.widget is self and self._job is not None:
            self.after_cancel(self._job)
            self._job = None

    def _poll(self):
        self._job = None
        while True:
            try:
                stamp, owner, result = self._results.get_nowait()
            except Empty:
                self._job = self.after(60, self._poll)
                return
            if stamp == self._stamp:
                break
        if self.app.ai_id != owner:
            return
        for child in self.recent.winfo_children():
            child.destroy()
        if isinstance(result, str):
            label(self.recent, '读取失败，可点击刷新重试。' + result, color=C['danger'],
                  size=10, wraplength=self.app.px(480)).pack(anchor='w')
            return
        counts, rows = result
        for widget, count in zip(self.values, counts):
            widget.configure(text='—' if count is None else f'{count:,}')
        if not rows:
            label(self.recent, '这段时间还没有对话记录。', color=C['muted'], size=10).pack(anchor='w', pady=8)
        for identity, title, updated in rows:
            line = tk.Frame(self.recent, bg=C['surface'])
            line.pack(fill='x')
            try:
                date = datetime.fromisoformat(updated).astimezone().strftime('%m-%d %H:%M')
            except (TypeError, ValueError):
                date = ''
            label(line, date, size=9, color=C['muted']).pack(side='right')
            FlatButton(line, title or '未命名对话', lambda i=identity: self.app.choose_session(i),
                       variant='ghost', icon='file', anchor='w', font_size=10,
                       height=30).pack(side='left', fill='x', expand=True)
            self.bind_wheel(line)


class AgentStudio(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.owner, self.current, self.batch = app.ai_id, 'overview', None
        self.panels, self.buttons = {}, {}
        self.nav = ScrollArea(self, bg=C['side'], width=app.px(166))
        self.nav.pack(side='left', fill='y')
        self.nav.pack_propagate(False)
        self.nav.body.configure(padx=app.px(8), pady=app.px(12))
        label(self.nav.body, 'Agent Studio', size=14, bold=True, anchor='w').pack(fill='x', padx=app.px(8))
        for group, entries in NAV:
            if group:
                label(self.nav.body, group, color=C['muted'], size=9, anchor='w').pack(fill='x',
                      padx=app.px(8), pady=(app.px(11), app.px(2)))
            for key, name, icon in entries:
                button = FlatButton(self.nav.body, name, lambda k=key: self.show(k), variant='ghost',
                                    anchor='w', icon=icon, font_size=10, height=33)
                button.pack(fill='x', pady=app.px(1))
                self.buttons[key] = button
        self.content = tk.Frame(self, bg=C['bg'])
        self.content.pack(side='left', fill='both', expand=True)
        self.nav.bind_wheel(self.nav.body)

    def toggle_navigation(self):
        if self.nav.winfo_manager():
            self.nav.pack_forget()
        else:
            self.nav.pack(side='left', fill='y', before=self.content)

    def on_show(self):
        if self.owner != self.app.ai_id:
            for panel in self.panels.values():
                panel.destroy()
            self.panels.clear()
            self.owner, self.current, self.batch = self.app.ai_id, 'overview', None
        self.show(self.current)

    def show(self, key):
        if key in ('training', 'data'):
            self.app.open_training()
            self.app.trainer.select_page(3 if key == 'data' else 0)
            return
        if key == 'connectors':
            self.app.show_plugins('connectors')
            return
        if key == 'skills':
            self.app.open_plugin_action('skills')
            return
        panel = self.panels.get(key)
        existing = panel is not None
        if panel is None:
            if key == 'overview':
                panel = StudioOverview(self.content, self)
            elif key == 'batch':
                from inference_studio import BatchInferencePanel
                panel = self.batch = BatchInferencePanel(self.content, manager=self.app.manager,
                    selected_model=self.app.selected_model, can_start=lambda: not (
                        self.app.busy or self.app.downloading or self.app._closing),
                    history_dir=self.app.sessions.path.parent / 'batch_inference' / sha256(self.owner.encode()).hexdigest(),
                    on_busy_changed=self.app.studio_batch_changed)
            else:
                from knowledge_studio import KnowledgeStudio, MemoryStudio
                panel = {'knowledge': KnowledgeStudio, 'memory': MemoryStudio}[key](self.content, self.app)
            self.panels[key] = panel
        for other_key, other in self.panels.items():
            if other_key != key:
                other.pack_forget()
        self.current = key
        self.app.page_title.set({'overview': '智能体工作台', 'batch': '模型推理',
                                 'knowledge': '知识库', 'memory': '记忆库'}[key])
        panel.pack(fill='both', expand=True)
        for tab, button in self.buttons.items():
            button.configure(variant='selected' if tab == key else 'ghost')
        if key == 'batch':
            if existing and not panel.busy:
                panel.refresh_models()
        elif key == 'overview' or (key == 'memory' and existing):
            panel.refresh()
