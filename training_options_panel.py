"""Advanced configuration for the native training workbench."""

import json
from queue import Empty, Queue
import sqlite3
import subprocess
from threading import Thread
import tkinter as tk
from tkinter import simpledialog, ttk

from capability_manager import PackageError
from paths import ROOT
import training_extension as extension
from training_options import (DEFAULT_OPTIONS, load_active_training_options, load_training_presets,
                              normalize_training_options, parse_response_schema,
                              save_active_training_options, save_training_preset)
from ui_controls import SwitchRow
from ui_kit import FlatButton, label


CURRENT_PRESET = '当前配置'
DEFAULT_PRESET = '默认配置'


class TrainingOptionsPanel(tk.Frame):
    def __init__(self, app, parent):
        self.app = app
        self.colors = app.colors
        super().__init__(parent, bg=self.colors['surface'])
        self._busy = False
        self._count_job = self._count_result = None
        self._count_requested = None
        self._cached_count = None
        self._values, self._toggles, self._inputs = {}, {}, []
        self._saved_form = None
        self._expand = FlatButton(self, '高级配置', self.toggle, icon='chevron_down', icon_side='right',
                                  variant='ghost', font_size=11, height=32, radius=7)
        self._expand.pack(anchor='w')
        self.body = tk.Frame(self, bg=self.colors['surface'])

        self._section('训练预设')
        self._preset = tk.StringVar(self, CURRENT_PRESET)
        self._preset_picker = ttk.Combobox(self.body, textvariable=self._preset, state='readonly',
                                          style='Studio.TCombobox')
        self._preset_picker.pack(fill='x', pady=(3, 5))
        self._preset_picker.bind('<<ComboboxSelected>>', self._select_preset)
        buttons = app.button_row(self.body)
        buttons.pack(fill='x')
        self._save_button = FlatButton(buttons, '另存为预设', self._save_preset, icon='plus',
                                       variant='secondary', font_size=10, height=32)
        self._discard_button = FlatButton(buttons, '放弃未保存修改', self._discard, icon='refresh',
                                          variant='ghost', font_size=10, height=32)
        buttons.reflow()

        tabs = app.button_row(self.body)
        tabs.pack(fill='x', pady=(6, 0))
        self._tabs, self._groups = {}, {}
        self._visible_group = None
        for key, title in (('prompt', '提示词'), ('sampling', '生成参数'), ('output', '输出与笔记')):
            self._tabs[key] = FlatButton(tabs, title, lambda name=key: self._show_group(name),
                                         variant='ghost', font_size=10, height=30, radius=7)
            self._groups[key] = tk.Frame(self.body, bg=self.colors['surface'])
        tabs.reflow()

        prompt = self._groups['prompt']
        self._section('系统提示词', prompt)
        self._prompt = app.text(prompt, height=3, editable=True)
        self._count_text = tk.StringVar(self)
        app.wrap_label(prompt, textvariable=self._count_text, size=9,
                       color=self.colors['muted']).pack(fill='x')
        sampling = self._groups['sampling']
        self._section('验收回答设置', sampling)
        app.wrap_label(sampling, '这些参数同时用于训练前和训练后的回答。', size=9,
                       color=self.colors['muted']).pack(fill='x', pady=(0, 3))
        self._number(sampling, 'temperature', '温度（0 为固定选择）', 0, 2, .05)
        self._number(sampling, 'max_new_tokens', '自定义回答上限（默认 192）', 1, 2048, 16, optional=True, fallback=192)
        self._number(sampling, 'top_k', '候选数量 Top K（0 关闭）', 0, 200, 1)
        self._number(sampling, 'repetition_penalty', '重复惩罚', .1, 2, .05, optional=True, fallback=1.1)
        self._number(sampling, 'top_p', 'Top P 采样', .0001, 1, .01, optional=True, fallback=.95)
        self._number(sampling, 'min_p', '最小概率 Min P', 0, 1, .01, optional=True, fallback=.05)

        output = self._groups['output']
        self._section('结构化输出', output)
        self._structured = tk.BooleanVar(self)
        self._schema_switch = SwitchRow(output, '按 JSON Schema 输出', self._structured,
                                       command=self._schema_changed, bg=self.colors['surface'])
        self._schema_switch.pack(fill='x')
        self._schema_box = tk.Frame(output, bg=self.colors['surface'])
        self._schema = app.text(self._schema_box, height=5, editable=True)
        self._schema.insert('1.0', '{"type":"object","properties":{"answer":{"type":"string"}},'
                                  '"required":["answer"],"additionalProperties":false}')
        app.wrap_label(self._schema_box, '启用后，验收题的参考答案也应符合这份结构。', size=9,
                       color=self.colors['muted']).pack(fill='x')
        self._sections_end = self._section('实验笔记', output)
        self._notes = app.text(output, height=3, editable=True)
        self._show_group('prompt')

        self._defaults = {**DEFAULT_OPTIONS}
        self._refresh_presets()
        self._load(load_active_training_options(app.settings))
        for editor in (self._prompt, self._schema, self._notes):
            editor.bind('<<Modified>>', self._text_changed)
        for value in self._values.values():
            app.trace_write(value, self._update_discard)
        self.bind('<Destroy>', self._destroyed, add='+')

    def _section(self, caption, parent=None):
        title = label(self.body if parent is None else parent, caption, size=11, bold=True, anchor='w')
        title.pack(fill='x', pady=(10, 3))
        return title

    def _number(self, parent, key, caption, minimum, maximum, increment, *, optional=False, fallback=None):
        row = tk.Frame(parent, bg=self.colors['surface'])
        row.pack(fill='x', pady=2)
        value = self._values[key] = tk.StringVar(self)
        field = ttk.Spinbox(row, from_=minimum, to=maximum, increment=increment, width=7,
                            style='Studio.TSpinbox', textvariable=value)
        field.pack(side='right', padx=(6, 0))
        switch = None
        if optional:
            enabled = tk.BooleanVar(self)
            switch = SwitchRow(row, caption, enabled, command=self._settings_changed, bg=self.colors['surface'])
            switch.pack(side='left', fill='x', expand=True)
            self._toggles[key] = enabled, fallback
        else:
            self.app.wrap_label(row, caption, size=10).pack(side='left', fill='x', expand=True)
        self._inputs.append((key, field, switch))

    def _show_group(self, name):
        current = self._visible_group
        if name == current:
            return
        if current is not None:
            self._groups[current].pack_forget()
            self._tabs[current].configure(variant='ghost')
        self._visible_group = name
        self._groups[name].pack(fill='x')
        self._tabs[name].configure(variant='selected')
        if name == 'prompt' and self.body.winfo_manager():
            self._request_count()
        else:
            self._cancel_count()

    def toggle(self):
        if self.body.winfo_manager():
            self.body.pack_forget()
            self._expand.configure(icon='chevron_down')
            self._cancel_count()
        else:
            self.body.pack(fill='x')
            self._expand.configure(icon='chevron_up')
            self._request_count()

    @staticmethod
    def _text(editor):
        return editor.get('1.0', 'end-1c')

    @staticmethod
    def _set_text(editor, text):
        before = editor.cget('state')
        editor.configure(state='normal')
        editor.delete('1.0', 'end')
        editor.insert('1.0', text)
        editor.edit_reset()
        editor.edit_modified(False)
        editor.configure(state=before)

    def snapshot(self):
        raw = {key: field.get() for key, field in self._values.items()}
        for key, (enabled, _) in self._toggles.items():
            if not enabled.get():
                raw[key] = None
        numbers = {'temperature': '温度', 'max_new_tokens': '回答长度', 'top_k': 'Top K',
                   'top_p': 'Top P', 'min_p': 'Min P', 'repetition_penalty': '重复惩罚'}
        for key, caption in numbers.items():
            if raw[key] is not None:
                try:
                    raw[key] = (int if key in {'max_new_tokens', 'top_k'} else float)(raw[key])
                except ValueError as error:
                    raise ValueError(f'{caption}需要填写数字。') from error
        raw.update(system_prompt=self._text(self._prompt), notes=self._text(self._notes),
                   response_schema=parse_response_schema(self._text(self._schema)) if self._structured.get() else None)
        return normalize_training_options(raw)

    def structured_enabled(self):
        return self._structured.get()

    def _fingerprint(self):
        numbers = tuple(field.get() if key not in self._toggles or self._toggles[key][0].get() else None
                        for key, field in self._values.items())
        return numbers + (self._text(self._prompt), self._text(self._notes),
                          self._text(self._schema) if self.structured_enabled() else None)

    def mark_saved(self, options):
        # The host saves the same immutable snapshot immediately before launching training.
        self._saved_form = self._fingerprint()
        self._update_discard()

    def _update_discard(self, *_):
        has_changes = not self._busy and self._saved_form != self._fingerprint()
        state = 'normal' if has_changes else 'disabled'
        if self._discard_button.cget('state') != state:
            self._discard_button.configure(state=state)

    def _load(self, value):
        self._set_text(self._prompt, value['system_prompt'])
        self._set_text(self._notes, value['notes'])
        for key, field in self._values.items():
            if key in self._toggles:
                variable, fallback = self._toggles[key]
                variable.set(value[key] is not None)
                field.set(str(fallback if value[key] is None else value[key]))
            else:
                field.set(str(value[key]))
        schema = value['response_schema']
        self._structured.set(schema is not None)
        if schema is not None:
            self._set_text(self._schema, json.dumps(schema, ensure_ascii=False, indent=2))
        self._show_schema()
        self._refresh_fields()
        self.mark_saved(value)
        self._request_count()
        if hasattr(self.app, 'start_button'):
            self.app.refresh_setup()

    def _show_schema(self):
        if self._structured.get():
            self._schema_box.pack(fill='x', before=self._sections_end)
        else:
            self._schema_box.pack_forget()

    def _schema_changed(self):
        self._show_schema()
        self._update_discard()
        self.app.refresh_setup()

    def _settings_changed(self):
        self._refresh_fields()
        self._update_discard()

    def _refresh_fields(self):
        for key, field, switch in self._inputs:
            enabled = not self._busy and (switch is None or self._toggles[key][0].get())
            field.configure(state='normal' if enabled else 'disabled')
            if switch is not None:
                switch.configure(state='disabled' if self._busy else 'normal')

    def sync_busy(self, locked):
        self._busy = bool(locked)
        state = 'disabled' if self._busy else 'normal'
        self._refresh_fields()
        for control in (self._schema_switch, self._prompt, self._schema, self._notes, self._save_button):
            control.configure(state=state)
        self._preset_picker.configure(state='disabled' if self._busy else 'readonly')
        self._update_discard()

    def _refresh_presets(self):
        self._presets = load_training_presets(self.app.settings)
        self._preset_picker.configure(values=(CURRENT_PRESET, DEFAULT_PRESET, *self._presets))

    def _select_preset(self, _event=None):
        name = self._preset.get()
        try:
            if name == CURRENT_PRESET:
                value = load_active_training_options(self.app.settings)
            else:
                preset = self._defaults if name == DEFAULT_PRESET else self._presets[name]
                value = save_active_training_options(self.app.settings, {**preset, 'notes': self._text(self._notes)})
            self._load(value)
        except (KeyError, OSError, sqlite3.Error, ValueError) as error:
            self.app.status.set('无法加载训练预设。' + str(error))

    def _save_preset(self):
        try:
            value = self.snapshot()
        except ValueError as error:
            self.app.status.set(str(error))
            return
        name = simpledialog.askstring('另存为预设', '给这组训练设置起个名字', parent=self.app.root)
        if name is None:
            return
        if name.strip() in (CURRENT_PRESET, DEFAULT_PRESET):
            self.app.status.set('这个名字已用于内置配置，请换一个。')
            return
        try:
            name = save_training_preset(self.app.settings, name, value)
            saved = save_active_training_options(self.app.settings, value)
            self._refresh_presets()
            self._preset.set(name)
            self.mark_saved(saved)
            self.app.status.set('已保存训练预设「' + name + '」。')
        except (OSError, sqlite3.Error, ValueError) as error:
            self.app.status.set('无法保存训练预设。' + str(error))

    def _discard(self):
        try:
            self._load(load_active_training_options(self.app.settings))
        except (OSError, sqlite3.Error, ValueError) as error:
            self.app.status.set('无法恢复已保存的训练配置。' + str(error))

    def _text_changed(self, event):
        if event.widget.edit_modified():
            event.widget.edit_modified(False)
            self._update_discard()
            if event.widget is self._prompt:
                self._request_count()

    def _request_count(self):
        prompt = self._text(self._prompt)
        self._count_text.set(f'{len(prompt)} 字符 · 训练记录含实际 Token 数')
        if not self.body.winfo_manager() or self._visible_group != 'prompt':
            return
        if self._count_job is not None:
            self.after_cancel(self._count_job)
        self._count_job = self.after(220, self._start_count)

    def _start_count(self):
        self._count_job = None
        prompt = self._text(self._prompt)
        if not prompt:
            self._count_text.set('0 Token')
            return
        if len(prompt) > 8000:
            return
        if self._cached_count is not None and self._cached_count[0] == prompt:
            self._count_text.set(f'{self._cached_count[1]} Token')
            return
        if self._count_requested is not None:
            return
        python = extension.training_python()
        if python is None:
            return
        manager = self.app.manager
        results = self._count_requested = Queue(maxsize=1)

        def work():
            code = ('import sys; from tokenizers import Tokenizer; '
                    'print(len(Tokenizer.from_file(sys.argv[1]).encode(sys.stdin.buffer.read().decode("utf-8"), '
                    'add_special_tokens=False).ids))')
            try:
                tokenizer = ROOT / 'models' / 'Qwen3-0.6B' / 'tokenizer.json'
                if not tokenizer.is_file():
                    tokenizer = manager.asset_path('legacy-training-model').parent / 'tokenizer.json'
                if not tokenizer.is_file():
                    results.put(None)
                    return
                process = subprocess.run([str(python), '-E', '-s', '-B', '-X', 'utf8', '-c', code, str(tokenizer)],
                                         input=prompt.encode('utf-8'), capture_output=True, timeout=5,
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True)
                results.put(int(process.stdout.strip()))
            except (OSError, PackageError, subprocess.SubprocessError, ValueError):
                results.put(None)

        Thread(target=work, daemon=True).start()
        self._count_result = self.after(50, self._read_count, prompt, results)

    def _read_count(self, prompt, results):
        self._count_result = None
        try:
            count = results.get_nowait()
        except Empty:
            self._count_result = self.after(50, self._read_count, prompt, results)
            return
        self._count_requested = None
        if count is not None:
            self._cached_count = prompt, count
        if self._text(self._prompt) != prompt:
            self._request_count()
        elif count is not None and self.body.winfo_manager():
            self._count_text.set(f'{count} Token')

    def _cancel_count(self):
        if self._count_job is not None:
            self.after_cancel(self._count_job)
            self._count_job = None

    def _destroyed(self, event):
        if event.widget is self:
            self._cancel_count()
            if self._count_result is not None:
                self.after_cancel(self._count_result)
                self._count_result = None
