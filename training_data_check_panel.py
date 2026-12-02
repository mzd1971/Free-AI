"""Display per-split training-data counts and actionable validation errors."""

import tkinter as tk

from training_desktop import FILES, read_training_data_line
from ui_kit import FlatButton, RoundedFrame, label


class TrainingDataCheckPanel(RoundedFrame):
    def __init__(self, app, parent, anchor, split_names):
        super().__init__(parent, bg=app.colors['surface'], border=app.colors['line'], radius=10, padding=(10, 8))
        self.app, self.anchor, self.split_names = app, anchor, split_names
        self._issues = ()
        self._source = self._directory = None
        self._stamps = {}
        self._selected = self._line_request = self._edit_target = None
        header = app.frame(self.body, app.colors['surface'])
        header.pack(fill='x')
        self.summary = label(header, size=11, bold=True, anchor='w')
        self.summary.pack(side='left', fill='x', expand=True)
        FlatButton(header, '', self.clear, icon='close', variant='ghost', width=28, height=28).pack(side='right')

        self.split_counts = {}
        for filename, name in split_names.items():
            row = app.frame(self.body, app.colors['surface'])
            row.pack(fill='x', pady=2)
            label(row, name, size=10, anchor='w').pack(side='left')
            count = label(row, size=10, color=app.colors['muted'])
            count.pack(side='right')
            self.split_counts[filename] = count

        self.problems = app.frame(self.body, app.colors['surface'])
        self.limit_notice = tk.StringVar(self)
        self.limit_label = app.wrap_label(self.problems, textvariable=self.limit_notice,
                                          size=9, color=app.colors['muted'])
        self.tree = app.tree(self.problems, height=5, show='headings', columns=('location', 'problem'), selectmode='browse')
        for field, caption, width in (('location', '位置', 150), ('problem', '问题', 260)):
            self.tree.heading(field, text=caption)
            self.tree.column(field, width=width, minwidth=84, stretch=True)
        self.tree.bind('<<TreeviewSelect>>', self._show_issue)
        self.detail = app.text(self.problems, height=4)
        self.issue_actions = app.button_row(self.problems)
        self.view_line_button = app.button(self.issue_actions, '查看此行', lambda: self._load_line(), icon='eye')
        self.view_first_button = app.button(self.issue_actions, '查看首次出现', lambda: self._load_line(first=True),
                                            icon='eye')
        self.line_notice = tk.StringVar(self)
        self.line_notice_label = app.wrap_label(self.problems, textvariable=self.line_notice,
                                                size=10, color=app.colors['muted'])
        self.line_panel = app.frame(self.problems, app.colors['surface'])
        self.line_title = app.wrap_label(self.line_panel, size=10, color=app.colors['muted'])
        self.line_title.pack(fill='x')
        self.raw_text = app.text(self.line_panel, height=6)
        self.edit_actions = app.button_row(self.line_panel)
        self.edit_button = app.button(self.edit_actions, '编辑练习题', self._edit_line, icon='edit')

    def clear(self):
        self.pack_forget()
        self._issues = ()
        self._source = self._directory = self._selected = None
        self._stamps = {}
        self._reset_line()
        self.tree.delete(*self.tree.get_children())
        self.app.write(self.detail, '', follow=False)
        self.sync_busy()

    def show(self, report, *, source, directory):
        self.clear()
        self._source, self._directory = source, directory
        self._stamps = report['stamps']
        total = report['issue_count']
        self.summary.configure(text=f'发现 {total} 项问题' if total else '数据检查通过',
                               fg=self.app.colors['text' if total else 'success'])
        for filename, info in report['splits'].items():
            count = f"{info['rows']} 道"
            if info['issue_count']:
                count += f" · {info['issue_count']} 项问题"
            self.split_counts[filename].configure(text=count)
        self._issues = report['issues']
        if self._issues:
            self.problems.pack(fill='x', pady=(5, 0))
            if total > len(self._issues):
                self.limit_notice.set(f'显示前 {len(self._issues)} 项问题。')
                self.limit_label.pack(fill='x', before=self.tree.master)
            else:
                self.limit_label.pack_forget()
            for index, issue in enumerate(self._issues):
                name = self.split_names.get(issue['filename'], issue['filename'])
                location = self._location(name, issue['line'])
                self.tree.insert('', 'end', iid=str(index), values=(location, issue['message']))
            self.tree.selection_set('0')
            self._show_issue()
        else:
            self.problems.pack_forget()
        self.pack(fill='x', pady=(8, 4), after=self.anchor)
        self.app.train_scroll.bind_wheel(self)

    @staticmethod
    def _location(filename, line):
        return f'{filename} · 第 {line} 行' if line is not None else filename

    def _show_issue(self, _event=None):
        selection = self.tree.selection()
        current = selection[0] if selection else None
        if self._selected != current:
            self._selected = current
            self._reset_line()
        if not selection or not self._issues:
            self.sync_busy()
            return
        issue = self._issues[int(selection[0])]
        detail = self._location(issue['filename'], issue['line']) + '\n' + issue['message']
        if 'other_filename' in issue:
            detail += '\n首次出现于 ' + self._location(issue['other_filename'], issue['other_line'])
        self.app.write(self.detail, detail, follow=False)
        self.detail.yview_moveto(0)
        self.sync_busy()

    def _line_targets(self):
        if self._selected is None or not self._issues:
            return None, None
        issue = self._issues[int(self._selected)]
        here = (issue['filename'], issue['line'])
        first = (issue.get('other_filename'), issue.get('other_line'))

        def available(target):
            filename, line = target
            return target if line is not None and self._stamps.get(filename) is not None else None

        return available(here), available(first) if first != here else None

    def _set_line_notice(self, message):
        self.line_notice.set(message)
        if message:
            self.line_notice_label.pack(fill='x', pady=(3, 0))
        else:
            self.line_notice_label.pack_forget()

    def _reset_line(self):
        self._line_request = self._edit_target = None
        self.line_panel.pack_forget()
        self.edit_actions.pack_forget()
        self._set_line_notice('')
        self.app.write(self.raw_text, '', follow=False)

    def _load_line(self, *, first=False):
        target = self._line_targets()[int(first)]
        if not target or self.app.busy or self.app.host_busy:
            return
        filename, line = target
        directory, stamp = self._directory, self._stamps[filename]
        request = object()

        def work():
            try:
                return read_training_data_line(directory, filename, line, stamp, cancel_event=self.app.cancel_event)
            except (OSError, ValueError) as error:
                return error

        def done(result):
            if self._line_request is not request:
                return
            self._line_request = None
            if self.app.cancel_event.is_set() or isinstance(result, InterruptedError):
                self._set_line_notice('已停止读取原行。')
                return
            if isinstance(result, (OSError, ValueError)):
                self._set_line_notice(str(result))
                return
            title = self._location(filename, line)
            if result['truncated']:
                title += ' · 显示开头'
            self.line_title.configure(text=title)
            self.app.write(self.raw_text, result['text'], follow=False)
            self.raw_text.yview_moveto(0)
            self._set_line_notice('')
            self.line_panel.pack(fill='x', pady=(6, 0))
            if filename == FILES[0] and result['revision'] is not None:
                self._edit_target = (self._source, directory, line, result['revision'])
                self.edit_actions.pack(fill='x')
            self.sync_busy()
            self.after_idle(self._focus_line)

        if self.app.submit('正在读取数据原行', work, done, kind='data-audit-line', cancellable=True):
            self._reset_line()
            self._line_request = request
            self._set_line_notice('正在读取原行…')

    def _focus_line(self):
        if self.raw_text.winfo_viewable():
            scroll = self.app.train_scroll
            offset = self.line_title.winfo_rooty() - scroll.body.winfo_rooty()
            scroll.canvas.yview_moveto(max(0, offset - 10) / max(1, scroll.body.winfo_reqheight()))
            self.raw_text.focus_set()

    def _edit_line(self):
        if self._edit_target is not None:
            self.app.local_dataset_preview.open_sample_editor(*self._edit_target)

    def sync_busy(self):
        busy = self.app.busy or self.app.host_busy
        here, first = self._line_targets()
        actions = ((self.view_line_button, here), (self.view_first_button, first))
        for button, target in actions:
            button.configure(state='normal' if target and not busy else 'disabled')
        self.issue_actions.hide_controls(*(button for button, target in actions if not target))
        if here or first:
            self.issue_actions.pack(fill='x', pady=(3, 0), after=self.detail.master)
        else:
            self.issue_actions.pack_forget()
        self.edit_button.configure(state='normal' if self._edit_target is not None and not busy else 'disabled')
