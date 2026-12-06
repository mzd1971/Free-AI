"""Embedded batch inference using the same offline llama.cpp runtime as local chat."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import queue
from tempfile import NamedTemporaryFile
import threading
import time
import uuid
import tkinter as tk
from tkinter import filedialog, ttk

from inference_studio_history import BatchHistory
from model_catalog import chat_models
from ui_kit import COLORS, FlatButton, RoundedFrame, ScrollArea, label, ui_font


STATES = {'pending': '待运行', 'running': '生成中', 'done': '已完成',
          'failed': '失败', 'stopped': '已停止'}


@dataclass
class BatchItem:
    prompt: str
    status: str = 'pending'
    answer: str = ''
    error: str = ''


@dataclass
class Batch:
    model: str
    items: list[BatchItem]
    created: str
    context: int
    started: bool = False
    key: str = field(default_factory=lambda: uuid.uuid4().hex)
    elapsed: float = 0.0

    @classmethod
    def from_text(cls, raw, model, context=4096):
        prompts = [line.strip() for line in raw.splitlines() if line.strip()]
        if not prompts:
            raise ValueError('请先输入提示词，每行一条。')
        if not model:
            raise ValueError('请先选择本地模型。')
        return cls(model, [BatchItem(prompt) for prompt in prompts],
                   datetime.now().astimezone().isoformat(timespec='seconds'), context)

    def snapshot(self):
        return {'version': 1, 'backend': 'local', 'model_id': self.model,
                'context': self.context, 'created_at': self.created, 'elapsed_seconds': round(self.elapsed, 3),
                'items': [dict(index=i, prompt=r.prompt, status=r.status,
                               answer=r.answer, error=r.error)
                          for i, r in enumerate(self.items, 1)]}


def save_results(path, snapshot):
    path = Path(path)
    temp = None
    try:
        with NamedTemporaryFile('w', dir=path.parent, prefix='.batch-', suffix='.tmp',
                                encoding='utf-8', delete=False) as stream:
            temp = Path(stream.name)
            json.dump(snapshot, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _local_generate(prompt, **kwargs):
    from qwen_chat import runtime
    return runtime().generate(prompt, **kwargs)


def _run(prompts, model, context, cancel, emit, generate):
    """Run sequentially on the worker. All widget and task state belongs to Tk."""
    try:
        for i, prompt in enumerate(prompts):
            if cancel.is_set():
                break
            emit(('row', i, 'running', ''))
            try:
                answer = generate(prompt, model_id=model, context=context, cancel_event=cancel)
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError('模型没有返回文字。')
            except Exception as exc:
                if cancel.is_set():
                    break
                emit(('row', i, 'failed', str(exc) or type(exc).__name__))
            else:
                if cancel.is_set():
                    break
                emit(('row', i, 'done', answer))
    finally:
        emit(('finish',))


def _run_with_history(prompts, model, context, cancel, emit, generate, key, history, created):
    """Commit each row before publishing it, even if the UI is hidden or closed."""
    start = time.monotonic()
    if history is not None:
        try:
            if created is not None:
                created.result()
            if not history.start(key):
                emit(('history_error', '该任务已经由另一个窗口运行。请重新打开记录查看结果。'))
                emit(('finish', 0.0))
                return
        except Exception as exc:
            emit(('history_error', str(exc)))
            history = None

    def record(event):
        nonlocal history
        elapsed = time.monotonic() - start
        if history is not None:
            try:
                if event[0] == 'row':
                    history.row(key, *event[1:], elapsed)
                else:
                    history.finish(key, elapsed)
            except Exception as exc:
                emit(('history_error', str(exc)))
                history = None
        emit((*event, elapsed))

    _run(prompts, model, context, cancel, record, generate)


class BatchInferencePanel(tk.Frame):
    """Call from Tk. Only a local package manager and a parent widget are required."""

    def __init__(self, parent, *, manager, selected_model=None, can_start=None,
                 on_busy_changed=None, generate=None, history_dir=None):
        super().__init__(parent, bg=COLORS['bg'])
        self.manager = manager
        self._can_start = can_start or (lambda: True)
        self._on_busy_changed = on_busy_changed or (lambda busy: None)
        self._generate = generate or _local_generate
        self.jobs = []
        self.job = None
        self.busy = self._exporting = False
        self._cancel = None
        self._after = None
        self._events = queue.SimpleQueue()
        self.history = BatchHistory(history_dir) if history_dir is not None else None
        self._history_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='batch-history') if self.history else None
        self._saves = {}
        self._pending_create = set()
        self.history_ready = not self.history
        self.models = []
        self.scroll = ScrollArea(self, max_width=1040, scrollbar=True)
        self.scroll.pack(fill='both', expand=True)
        body = self.scroll.body
        body.configure(padx=16, pady=12)

        label(body, '批量推理', size=19, bold=True).pack(anchor='w')
        label(body, '用同一个本地模型逐条回答，每条提示词独立运行。', size=10,
              color=COLORS['muted']).pack(anchor='w', pady=(2, 10))
        compose = RoundedFrame(body, padding=(14, 10), radius=10)
        compose.pack(fill='x')
        form = compose.body
        head = tk.Frame(form, bg=COLORS['surface'])
        head.pack(fill='x')
        label(head, '本地模型', size=11, bold=True).pack(side='left', padx=(0, 8))
        self.model_box = ttk.Combobox(head, state='readonly', width=24, font=ui_font(self, 10))
        self.model_box.pack(side='left', expand=True, fill='x')
        self.refresh_models(selected_model)
        label(form, '提示词 · 每行一条，空行会跳过', size=10, color=COLORS['muted']).pack(anchor='w', pady=(8, 3))
        self.prompts = self._text_box(form, 3)
        bar = tk.Frame(form, bg=COLORS['surface'])
        bar.pack(fill='x', pady=(6, 0))
        self.create_button = FlatButton(bar, '创建任务', self.create, variant='primary', height=32, font_size=10)
        self.create_button.pack(side='left')

        results = RoundedFrame(body, padding=(14, 10), radius=10)
        results.pack(fill='x', pady=(10, 0))
        form = results.body
        head = tk.Frame(form, bg=COLORS['surface'])
        head.pack(fill='x')
        label(head, '任务记录', size=11, bold=True).pack(side='left', padx=(0, 8))
        self.job_box = ttk.Combobox(head, state='readonly', width=16, font=ui_font(self, 10))
        self.job_box.pack(side='left', fill='x', expand=True)
        self.job_box.bind('<<ComboboxSelected>>', self._select_job)
        bar = tk.Frame(form, bg=COLORS['surface'])
        bar.pack(fill='x', pady=(6, 0))
        self.run_button, self.stop_button, self.export_button = [
            FlatButton(bar, name, command, variant=variant, height=32, font_size=10)
            for name, command, variant in [('运行任务', self.start, 'primary'), ('停止', self.stop, 'secondary'),
                                           ('导出 JSON', self.export, 'secondary')]]
        for button in (self.run_button, self.stop_button, self.export_button):
            button.pack(side='left', padx=(0, 6))
        self.notice = tk.StringVar(self, value='尚未创建任务。请先输入提示词。')
        label(form, textvariable=self.notice, size=10, color=COLORS['muted'],
              anchor='w', justify='left').pack(fill='x', pady=(4, 3))

        table = tk.Frame(form, bg=COLORS['surface'])
        table.pack(fill='x')
        self.tree = ttk.Treeview(table, columns=('number', 'input', 'state'), show='headings',
                                 height=3, selectmode='browse')
        for name, caption, width, stretch in [('number', '序号', 52, False), ('input', '提示词', 160, True),
                                              ('state', '状态', 72, False)]:
            self.tree.heading(name, text=caption)
            self.tree.column(name, width=width, minwidth=40, stretch=stretch, anchor='w')
        sb = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.tree.pack(fill='x', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self._detail)
        self.history_note = tk.StringVar(self, value='选择记录查看回答。' +
            ('任务会保存在当前 AI 的本机目录。' if self.history else '需要保留时，请在关闭应用前导出。'))
        note = label(form, textvariable=self.history_note, size=10, color=COLORS['muted'], anchor='w', justify='left')
        note.pack(fill='x', pady=(6, 2))
        note.bind('<Configure>', lambda e: note.configure(wraplength=max(120, e.width-6)))
        self.detail = self._text_box(form, 4)
        self.detail.configure(state='disabled')
        self.scroll.bind_wheel(body)
        self._controls()
        self.bind('<Destroy>', self._destroyed, add='+')
        if self.history is not None:
            self.notice.set('正在读取本机任务记录…')
            self._history_job('history_load', None, self.history.load)
            self._schedule()

    def _text_box(self, parent, height):
        frame = tk.Frame(parent, bg=COLORS['surface'])
        frame.pack(fill='x')
        box = tk.Text(frame, wrap='word', width=1, height=height, font=ui_font(self, 10),
                      bg=COLORS['input'], fg=COLORS['text'], insertbackground=COLORS['text'],
                      highlightthickness=1, highlightbackground=COLORS['line'], highlightcolor=COLORS['focus'],
                      relief='flat', padx=7, pady=4)
        bar = ttk.Scrollbar(frame, orient='vertical', command=box.yview)
        box.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        box.pack(fill='x')
        return box

    def refresh_models(self, selected_model=None):
        idx = self.model_box.current()
        previous = self.models[idx]['id'] if 0 <= idx < len(self.models) else None
        self.models = chat_models(self.manager.catalog)
        self.model_box.configure(values=[s.get('short_name') or s.get('title') or s['id'] for s in self.models])
        ids = [s['id'] for s in self.models]
        if ids:
            preferred = next((x for x in (selected_model, previous, 'text-default') if x in ids), ids[0])
            self.model_box.current(ids.index(preferred))
        else:
            self.model_box.set('')

    def _history_job(self, event, key, fn, *args):
        future = self._history_pool.submit(fn, *args)
        emit = self._events.put
        def done(f):
            try:
                result = f.result()
            except Exception as exc:
                emit((event, key, None, str(exc) or type(exc).__name__))
            else:
                emit((event, key, result, ''))
        future.add_done_callback(done)
        return future

    def create(self):
        if self.busy or not self.history_ready:
            return
        i = self.model_box.current()
        try:
            if i < 0:
                raise ValueError('模型库暂时没有本地文字模型。')
            spec = self.models[i]
            ctx = max((n for n in (2048, 4096) if n <= (spec.get('max_context') or 4096)), default=2048)
            job = Batch.from_text(self.prompts.get('1.0', 'end-1c'), spec['id'], ctx)
        except ValueError as exc:
            self.notice.set(str(exc))
            return
        self.jobs.append(job)
        if self.history is not None:
            self._pending_create.add(job.key)
            self._saves[job.key] = self._history_job('history_create', job.key, self.history.create, job.key,
                job.model, job.created, job.context, tuple(row.prompt for row in job.items))
            self._schedule()
        self._show_latest()

    def _show_latest(self):
        self.job_box.configure(values=[f'任务 {n} · {len(j.items)} 条 · {j.model}' for n, j in enumerate(self.jobs, 1)])
        self.job_box.current(len(self.jobs) - 1)
        self._select_job()

    def _select_job(self, _event=None):
        if self.busy or self.job_box.current() < 0:
            return
        self.job = self.jobs[self.job_box.current()]
        self.tree.delete(*self.tree.get_children())
        for i, row in enumerate(self.job.items):
            self.tree.insert('', 'end', iid=str(i), values=(i + 1, row.prompt[:120], STATES[row.status]))
        self.tree.selection_set('0')
        self.tree.see('0')
        self._detail()
        self._summary()
        self._controls()

    def _detail(self, _event=None):
        selection = self.tree.selection()
        if not self.job or not selection:
            return
        row = self.job.items[int(selection[0])]
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', row.prompt + '\n\n' + (row.answer or row.error or STATES[row.status]))
        self.detail.configure(state='disabled')

    def _summary(self):
        counts = Counter(r.status for r in self.job.items)
        progress = f'已处理 {counts["done"] + counts["failed"]}/{len(self.job.items)} 条'
        parts = [progress, *(f'{STATES[s]} {counts[s]}' for s in STATES if counts[s])]
        if self.job.started:
            parts.append(f'已记录耗时 {self.job.elapsed:.1f} 秒')
        self.notice.set(' · '.join(parts))

    def _controls(self):
        self.create_button.configure(state='disabled' if self.busy or not self.history_ready else 'normal')
        self.job_box.configure(state='disabled' if self.busy else 'readonly')
        self.run_button.configure(state='normal' if self.job and not self.job.started and not self.busy else 'disabled')
        self.stop_button.configure(state='normal' if self.busy and not self._cancel.is_set() else 'disabled')
        self.export_button.configure(state='normal' if self.job and not self.busy and not self._exporting else 'disabled')

    def start(self):
        if self.busy or not self.job or self.job.started:
            return
        if not self._can_start():
            self.notice.set('已有任务正在运行，请等待完成或先停止。')
            return
        self.job.started = self.busy = True
        self._cancel = threading.Event()
        self._controls()
        self._on_busy_changed(True)
        try:
            threading.Thread(target=_run_with_history,
                args=(tuple(r.prompt for r in self.job.items), self.job.model, self.job.context, self._cancel,
                      self._events.put, self._generate, self.job.key, self.history, self._saves.get(self.job.key)),
                daemon=True, name='local-batch-inference').start()
        except RuntimeError as exc:
            self.job.started = self.busy = False
            self._on_busy_changed(False)
            self.notice.set(str(exc))
            self._controls()
            return
        self._schedule()

    def stop(self):
        if self.busy:
            self._cancel.set()
            self.notice.set('正在停止，请稍候…')
            self._controls()

    def _schedule(self):
        if self._after is None:
            self._after = self.after(60, self._poll)

    def _poll(self):
        self._after = None
        changed = detail_changed = False
        selected = self.tree.selection()
        for _ in range(80):
            try:
                kind, *event = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == 'row':
                index, status, message, self.job.elapsed = event
                row = self.job.items[index]
                row.status = status
                if status == 'done':
                    row.answer = message
                elif status == 'failed':
                    row.error = message
                self.tree.set(str(index), 'state', STATES[status])
                detail_changed |= selected == (str(index),)
                changed = True
            elif kind == 'history_load':
                _key, saved, error = event
                self.history_ready = True
                if error:
                    self.history = None
                    self.history_note.set(f'无法读取本机记录，原文件保留。本次请导出结果。{error}')
                if saved:
                    self.jobs.extend(saved)
                    self._show_latest()
                else:
                    self.notice.set('尚未创建任务。请先输入提示词。')
                self._controls()
            elif kind == 'history_create':
                key, _, error = event
                self._pending_create.discard(key)
                if error:
                    self.history_note.set(f'本机记录未保存。请导出结果。{error}')
                else:
                    self._saves.pop(key, None)
            elif kind == 'history_error':
                self.history_note.set(f'本机记录未完整保存。请导出结果。{event[0]}')
            elif kind == 'finish':
                self.job.elapsed = event[0]
                for i, row in enumerate(self.job.items):
                    if row.status in ('pending', 'running'):
                        row.status = 'stopped'
                        detail_changed |= selected == (str(i),)
                        self.tree.set(str(i), 'state', STATES['stopped'])
                self.busy = False
                self._on_busy_changed(False)
                self._controls()
                changed = True
            elif kind == 'export':
                self._exporting = False
                self._controls()
                self.notice.set(event[0])
        if changed:
            if not (self.busy and self._cancel.is_set()):
                self._summary()
        if detail_changed:
            self._detail()
        if self.busy or self._exporting or not self.history_ready or self._pending_create:
            self._schedule()

    def export(self):
        if not self.job or self.busy or self._exporting:
            return
        path = filedialog.asksaveasfilename(parent=self, title='导出批量推理结果', defaultextension='.json',
            initialfile=f'批量推理-{self.job_box.current()+1}.json', filetypes=[('JSON 结果文件', '*.json')])
        if not path:
            return
        data, emit = self.job.snapshot(), self._events.put

        def write():
            try:
                save_results(path, data)
            except (OSError, ValueError, UnicodeError) as exc:
                emit(('export', f'导出失败：{exc}'))
            else:
                emit(('export', f'已导出到 {path}'))

        self._exporting = True
        self._controls()
        threading.Thread(target=write, name='batch-export', daemon=True).start()
        self._schedule()

    def _destroyed(self, event):
        if event.widget is self:
            if self.busy:
                self._cancel.set()
                self.busy = False
                self._on_busy_changed(False)
            if self._history_pool is not None:
                self._history_pool.shutdown(wait=False)
            if self._after is not None:
                self.after_cancel(self._after)
                self._after = None
