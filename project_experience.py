"""Save a user-reviewed project procedure backed by a recorded check."""
from pathlib import Path
import tkinter as tk
from tkinter import simpledialog, ttk

from agent_memory import _text
from shared_experience import _has_credentials
from ui_kit import COLORS as C, label, ui_font


def passed_check(result):
    result = result or {}
    if not result.get('run_dir') or result.get('capability_mode') == 'assistant':
        return None
    for key in ('acceptance', 'fixed_check'):
        check = result.get(key) or {}
        if (check.get('status') == 'passed' and check.get('current') is True and not check.get('stale')
                and type(check.get('returncode')) is int and check['returncode'] == 0
                and check.get('fingerprint_before') and check['fingerprint_before'] == check.get('fingerprint_after')
                and check.get('argv')):
            return check
    return None


def _trim(value, limit):
    return value if len(value) <= limit else value[:limit - 1] + '…'


def review_draft(source, check):
    task = ' '.join(source['request'].split())
    name = Path(source['workspace']).name
    title = _trim(f'{name} · {task}' if task else name, 100)
    answer = source['result'].get('answer', '')
    for marker in ('\n\n[项目固定检查]', '\n\n[手动项目检查]'):
        answer = answer.split(marker, 1)[0]
    proposal = _trim(answer.strip(), 600) if not _has_credentials(answer) else ''
    if _has_credentials(title):
        title = _trim(name, 100)
    args = [Path(check['argv'][0]).name, *check['argv'][1:]]
    command = ' '.join(args)
    command = '所选项目检查' if _has_credentials(command) or _has_credentials(' '.join(check['argv'])) else _trim(command, 155)
    verified = f'当时验收通过 · 退出码 0 · {command}'
    return title, proposal, verified


def reviewed_text(title, summary):
    title = _text(title, '经验标题', 100)
    summary = _text(summary, '做法摘要', 1200)
    if _has_credentials(title) or _has_credentials(summary):
        raise ValueError('请先从标题和做法中移除密码、密钥等凭据。')
    return title, summary


class ExperienceReview(simpledialog.Dialog):
    def __init__(self, parent, title, proposal, verified):
        self.draft = title, proposal, verified
        super().__init__(parent, title='记为经验')

    def body(self, master):
        master.configure(bg=C['surface'], padx=12, pady=8)
        title, proposal, verified = self.draft
        label(master, '归属当前 AI 和这个项目 · 保留原任务来源', size=11, anchor='w').pack(fill='x', pady=(0, 5))
        label(master, verified, size=10, color=C['muted'], wraplength=400, justify='left', anchor='w').pack(fill='x')
        label(master, '标题', size=10, anchor='w').pack(fill='x', pady=(9, 3))
        self.heading = ttk.Entry(master, width=44)
        self.heading.insert(0, title)
        self.heading.pack(fill='x')
        label(master, '以后可以复用的做法', size=10, anchor='w').pack(fill='x', pady=(9, 3))
        self.summary = tk.Text(master, height=5, width=44, wrap='word', bg=C['input'],
                               fg=C['text'], insertbackground=C['text'], font=ui_font(self.parent, 11))
        self.summary.insert('1.0', proposal)
        self.summary.pack(fill='x')
        self.error = label(master, '', size=10, color=C['muted'], anchor='w', wraplength=400)
        self.error.pack(fill='x')
        return self.summary

    def buttonbox(self):
        from ui_kit import FlatButton

        bar = tk.Frame(self, bg=C['surface'])
        bar.pack(fill='x', padx=15, pady=(0, 10))
        FlatButton(bar, '保存经验', self.ok, variant='primary', height=32).pack(side='right')
        FlatButton(bar, '取消', self.cancel, variant='ghost', height=32).pack(side='right', padx=(0, 8))
        self.bind('<Escape>', self.cancel)

    def validate(self):
        try:
            self.result = reviewed_text(self.heading.get(), self.summary.get('1.0', 'end-1c'))
        except ValueError as error:
            self.error.configure(text=str(error))
            return False
        return True
