"""Native controls and read-only results for local experience evaluation."""

import logging
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from experience_judge import JudgeStore
import memory_algorithm_runtime as runtime
from ui_controls import SwitchRow
from ui_kit import FlatButton, RoundedFrame, display_scale, label, text_scale, ui_font


MODEL_SETTING = 'memory_judge_model'
AUTO_SETTING = 'memory_judge_auto'
_RECOMMENDATIONS = {'retain': '建议保留', 'review': '待核实', 'reject': '建议不采用'}
_DIMENSIONS = (('rationality', '合理性'), ('correctness', '正确性'), ('objectivity', '客观性'))


def _score(value):
    return '待核实' if value is None else f'{value:g}'


def _recommendation(review):
    if not review:
        return '待评价'
    if not review['current']:
        return '评分已过期'
    if review['status'] == 'error':
        return '评价失败'
    return _RECOMMENDATIONS[review['recommendation']]


class MemoryAlgorithmPanel:
    def __init__(self, app, parent):
        self.app = app
        self.frame = app.frame(parent, padx=8, pady=10)
        self.store = None
        self.model_id = app.settings.get(MODEL_SETTING) or runtime.DEFAULT_MODEL_ID
        self.model_name = tk.StringVar(self.frame)
        self.auto = tk.BooleanVar(self.frame, value=app.settings.get(AUTO_SETTING, '1') != '0')
        self.progress = tk.StringVar(self.frame)
        self.busy_notice = tk.StringVar(self.frame)
        self.summary = {}
        self.models = {}
        self.rows = {}
        self._locked = False
        self._loaded_models = False
        self._disposed = False

        app.wrap_label(self.frame, '记忆算法', size=19, bold=True).pack(fill='x')
        app.wrap_label(self.frame, '本地 AI 用 0–100 分评价合理性、正确性和客观性。正确性按现有证据评估，证据不足时标为待核实。'
                       'AI 评分仅供参考，原始记录会保留。', color=app.colors['muted'], size=11).pack(
            fill='x', pady=(4, 12))
        self._build_controls()
        self._build_overview()
        self._build_results()
        self.sync_busy()

    def _build_controls(self):
        app = self.app
        box = app.card(self.frame, '评分模型', icon='memory')
        self.model_picker = ttk.Combobox(box, textvariable=self.model_name, state='disabled',
                                         width=1, style='Studio.TCombobox', font=ui_font(box, 12))
        self.model_picker.pack(fill='x', pady=(0, 6))
        self.model_picker.bind('<<ComboboxSelected>>', self._select_model)
        self.model_actions = app.button_row(box)
        self.model_actions.pack(fill='x')
        self.download_button = app.button(self.model_actions, '下载所选模型', self._download, icon='download')
        self.auto_switch = SwitchRow(box, '自动评价', self.auto, self._save_auto, font_size=12,
                                     description='模型就绪后，在空闲时评价新经验。')
        self.auto_switch.pack(fill='x', pady=(4, 8))
        self.actions = app.button_row(box)
        self.actions.pack(fill='x')
        self.evaluate_button = app.button(self.actions, '评价未评分经验', self._evaluate, 'primary', icon='play')
        self.recheck_button = app.button(self.actions, '全部重新评价', lambda: self._evaluate(force=True),
                                         icon='refresh')
        self.stop_button = FlatButton(self.actions, '停止', self._stop, icon='stop', variant='ghost',
                                      height=38, state='disabled')
        self.actions.reflow()
        self.progress_label = app.wrap_label(box, textvariable=self.progress, color=app.colors['muted'], size=11)
        self.progress_label.pack(fill='x', pady=(4, 0))

    def _build_overview(self):
        colors = self.app.colors
        strip = RoundedFrame(self.frame, bg=colors['tint'], radius=13, padding=(12, 10))
        strip.pack(fill='x', pady=(0, 14))
        self.metrics = {}
        for index, (key, title) in enumerate((('total', '总记录'), ('scored', '已评价'),
                                             ('needs_review', '待核实'))):
            variable = self.metrics[key] = tk.StringVar(self.frame, value='—')
            column = self.app.frame(strip.body, colors['tint'])
            strip.body.columnconfigure(index, weight=1, uniform='metrics')
            column.grid(row=0, column=index, sticky='nsew')
            label(column, textvariable=variable, size=20, bold=True, color=colors['accent']).pack()
            label(column, title, size=11, color=colors['muted']).pack()

    def _build_results(self):
        app = self.app
        box = app.card(self.frame, '评价记录', icon='checklist')
        self.results_body = app.frame(box, app.colors['surface'])
        self.results_body.pack(fill='x')
        self.results_body.bind('<Configure>', self._arrange_results)
        self.list_body = app.frame(self.results_body, app.colors['surface'])
        self.tree = app.tree(self.list_body, columns=('task', 'recommendation', 'scores'), show='headings',
                             height=6, selectmode='browse', style='Knowledge.Treeview')
        scale = display_scale(self.frame)
        for key, caption, width, minimum in (
            ('task', '经验题目', 240, 118),
            ('recommendation', 'AI 建议', 102, 90),
            ('scores', '合理性 / 正确性 / 客观性', 218, 190),
        ):
            self.tree.heading(key, text=caption, anchor='w')
            self.tree.column(key, width=round(width * scale), minwidth=round(minimum * scale), anchor='w')
        self.tree.bind('<<TreeviewSelect>>', self._show_selection)

        self.detail_body = app.frame(self.results_body, app.colors['surface'])
        self.detail_title = tk.StringVar(self.frame, value='选择一条经验查看评价。')
        self.detail_scores = tk.StringVar(self.frame)
        self.detail_origin = tk.StringVar(self.frame)
        app.wrap_label(self.detail_body, textvariable=self.detail_title, size=12, bold=True).pack(fill='x')
        self.detail = app.frame(self.detail_body, app.colors['surface'])
        app.wrap_label(self.detail, textvariable=self.detail_scores, size=11,
                       color=app.colors['accent']).pack(fill='x', pady=(5, 2))
        app.wrap_label(self.detail, textvariable=self.detail_origin, size=10,
                       color=app.colors['muted']).pack(fill='x', pady=(0, 4))
        self.detail_notes = app.text(self.detail, height=5)
        self._arrange_results()

    def _arrange_results(self, event=None):
        # Keep room for three score columns at the current UI text size.
        width = self.results_body.winfo_width()
        wide = width >= round(930 * max(display_scale(self.frame), text_scale(self.frame)))
        self.results_body.columnconfigure(0, weight=3 if wide else 1)
        self.results_body.columnconfigure(1, weight=2 if wide else 0)
        self.list_body.grid(row=0, column=0, sticky='nsew', padx=(0, 14 if wide else 0))
        self.detail_body.grid(row=0 if wide else 1, column=int(wide), sticky='nsew',
                              pady=(0 if wide else 9, 0))

    def _load_models(self):
        self.models = {model['id']: model for model in runtime.available_models(self.app)}
        labels = []
        counts = {}
        for model in self.models.values():
            title = model['title']
            counts[title] = counts.get(title, 0) + 1
        for model_id, model in self.models.items():
            title = model['title']
            if counts[title] > 1:
                title = f'{title}（{model_id}）'
            labels.append(f"{title} · {'已下载' if model['ready'] else '未下载'}")
        self.model_picker.configure(values=labels)
        if self.model_id in self.models:
            self.model_picker.current(tuple(self.models).index(self.model_id))
        else:
            self.model_name.set(f'{self.model_id} · 不可用')
        self._loaded_models = True

    def _select_model(self, event=None):
        index = self.model_picker.current()
        if self._locked or index < 0:
            return
        model_id = tuple(self.models)[index]
        if model_id == self.model_id:
            return
        try:
            self.app.settings.set(MODEL_SETTING, model_id)
        except Exception:
            logging.exception('Unable to save experience evaluation model')
            self._load_models()
            self._set_status('评分模型设置未能保存。')
            return
        self.model_id = model_id
        self.progress.set('')
        self.refresh()

    def _save_auto(self):
        enabled = self.auto.get()
        try:
            self.app.settings.set(AUTO_SETTING, '1' if enabled else '0')
        except Exception:
            logging.exception('Unable to save automatic experience evaluation setting')
            self.auto.set(not enabled)
            self._set_status('自动评价设置未能保存。')

    def _download(self):
        model = self.models.get(self.model_id)
        if self._locked or not model or model['ready']:
            return
        runtime.request_model_download(self.app, self.model_id)
        self.sync_busy()

    def _own_job(self):
        return self.app.busy and self.app.current_job == 'memory-judge'

    def _automatic_host(self):
        host = self.app.client or self.app
        automation = getattr(host, 'memory_automation', None)
        return host if host.busy and getattr(automation, 'running', False) else None

    def sync_busy(self):
        if self._disposed:
            return
        was_locked, self._locked = self._locked, self.app.busy or self.app.host_busy
        if was_locked and not self._locked and self._loaded_models:
            try:
                self._load_models()
            except Exception:
                logging.exception('Unable to refresh available experience evaluation models')
        model = self.models.get(self.model_id)
        ready = bool(model and model['ready'])
        if ready:
            self.model_actions.pack_forget()
        elif not self.model_actions.winfo_manager():
            self.model_actions.pack(fill='x', before=self.auto_switch)
        self.model_picker.configure(state='readonly' if self.models and not self._locked else 'disabled')
        self.download_button.configure(state='normal' if model and not ready and not self._locked else 'disabled')
        self.evaluate_button.configure(state='normal' if ready and self.summary.get('pending') and
                                       not self._locked else 'disabled')
        self.recheck_button.configure(state='normal' if ready and self.summary.get('total') and
                                      not self._locked else 'disabled')
        automatic_host = self._automatic_host()
        can_stop = self._own_job() and self.app.cancellable and not self.app.cancel_event.is_set()
        status = self.progress
        if automatic_host:
            auto_cancel = (automatic_host.generation_cancel if automatic_host is self.app.client
                           else self.app.cancel_event)
            can_stop = automatic_host.cancellable and not auto_cancel.is_set()
            self.busy_notice.set('正在停止自动评价，已完成的评分会保留。' if auto_cancel.is_set()
                                 else '正在自动评价新经验…')
            status = self.busy_notice
        elif self._locked and not self._own_job():
            self.busy_notice.set('等待当前任务结束…')
            status = self.busy_notice
        self.stop_button.configure(state='normal' if can_stop else 'disabled')
        self.progress_label.configure(textvariable=status)

    def on_show(self):
        self.refresh()

    def refresh(self):
        if self._disposed:
            return
        try:
            self._load_models()
            if self.store is None:
                self.store = JudgeStore(self.app.knowledge)
            self.summary = self.store.summary(self.model_id)
            results = self.store.list_results(self.model_id)
        except Exception:
            logging.exception('Unable to read experience evaluation records')
            self.summary = {}
            self._set_status('暂时无法读取评价记录，请重新打开这个页面。')
            self.sync_busy()
            return
        for key, variable in self.metrics.items():
            variable.set(self.summary[key])
        self._fill_results(results)
        self.sync_busy()

    @staticmethod
    def _title(target):
        return target.get('task') or target.get('scope') or '未命名经验'

    def _fill_results(self, results):
        selection = self.tree.selection()
        scroll = self.tree.yview()[0]
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for result in results:
            target, review = result['target'], result['judgment']
            identity = f"{target['kind']}:{target['id']}"
            self.rows[identity] = target, review
            subject = ' '.join(self._title(target).split())
            scores = '—'
            if review and review['status'] == 'scored':
                scores = ' / '.join(_score(review[key]) for key, _ in _DIMENSIONS)
            self.tree.insert('', 'end', iid=identity, values=(subject, _recommendation(review), scores))
        if selection and selection[0] in self.rows:
            self.tree.selection_set(selection[0])
            self.tree.focus(selection[0])
        self.tree.yview_moveto(scroll)
        self._show_selection()

    def _show_selection(self, event=None):
        selected = self.tree.selection()
        row = self.rows.get(selected[0]) if selected else None
        if row is None:
            self.detail_title.set('选择一条经验查看评价。' if self.rows else '经验库还没有可评价的记录。')
            self.detail.pack_forget()
            return
        target, review = row
        self.detail_title.set(self._title(target))
        self.detail_scores.set(_recommendation(review))
        self.detail_origin.set('')
        self.detail.pack(fill='x')
        notes = '这条经验尚未由所选模型评价。'
        if review:
            model_id = review['model_id']
            title = self.models.get(model_id, {}).get('title', model_id)
            time = datetime.fromisoformat(review['created']).astimezone().strftime('%Y-%m-%d %H:%M')
            self.detail_origin.set(f'{title} · {time}')
            if review['status'] == 'error':
                notes = review['error'] or '请使用“全部重新评价”重试。'
            else:
                recommendation = _RECOMMENDATIONS[review['recommendation']]
                if not review['current']:
                    recommendation = f'评分已过期 · 原建议为{recommendation}'
                scores = ' · '.join(f'{title} {_score(review[key])}' for key, title in _DIMENSIONS)
                self.detail_scores.set(f"{recommendation}\n{scores} · 模型自评把握 {_score(review['confidence'])}/100")
                notes = '\n\n'.join(f"{title}\n" + '\n'.join(f'• {item}' for item in review[key])
                                    for key, title in (('reasons', '评分理由'), ('evidence_gaps', '证据缺口'))
                                    if review[key]) or '模型未提供补充说明。'
        self.app.write(self.detail_notes, notes)
        self.detail_notes.see('1.0')

    def _set_status(self, message):
        self.progress.set(message)
        self.app.status.set(message)

    def _evaluate(self, *, force=False):
        count = self.summary.get('total' if force else 'pending', 0)
        if self._locked or not count or not self.models.get(self.model_id, {}).get('ready'):
            return
        app, model_id = self.app, self.model_id

        def on_progress(result):
            app.events.put(('update', self._show_progress, result))

        def work():
            try:
                return runtime.evaluate(app, model_id, cancel_event=app.cancel_event, on_progress=on_progress,
                                        force=force)
            except Exception as exc:
                logging.exception('Experience evaluation batch failed')
                return {'error': str(exc) or '请查看运行日志。'}

        title = '正在重新评价经验' if force else '正在评价未评分经验'
        if app.submit(title, work, self._finish_evaluation, kind='memory-judge', cancellable=True):
            self.progress.set(title + '…')
        self.sync_busy()

    def _show_progress(self, result):
        if self._disposed or self.app.cancel_event.is_set():
            return
        message = result.get('message')
        if not message:
            message = (f"评价中 · 完成 {result['reviewed']} 条 · 失败 {result['failed']} 条"
                       f" · 剩余 {result['remaining']} 条")
        self._set_status(message)

    def _finish_evaluation(self, result):
        if self._disposed:
            return
        if result.get('error'):
            self._set_status(f"评价未完成 · {result['error']}")
            self.refresh()
            return
        prefix = '评价已停止' if result['cancelled'] else '本次评价结束'
        self._set_status(f"{prefix} · 完成 {result['reviewed']} 条 · 失败 {result['failed']} 条"
                         f" · 剩余 {result['remaining']} 条")
        self.refresh()

    def _stop(self):
        automatic_host = self._automatic_host()
        if automatic_host is not None and automatic_host is self.app.client:
            if not automatic_host.generation_cancel.is_set():
                automatic_host.stop_generation()
        elif self._own_job() and not self.app.cancel_event.is_set():
            self.app.stop_training()
            if not automatic_host:
                self._set_status('正在停止评价，已完成的评分会保留。')
        self.sync_busy()

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        for button in (self.download_button, self.evaluate_button, self.recheck_button):
            self.app.buttons.remove(button)
        for row in (self.model_actions, self.actions):
            self.app.control_rows.remove(row)
        self.frame.destroy()
