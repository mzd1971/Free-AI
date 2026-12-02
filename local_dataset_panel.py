"""Browse local data and edit saved examples in the training split."""

from pathlib import Path
import tkinter as tk
from tkinter import ttk

from keyboard_shortcuts import is_ime_event
from training_desktop import FILES, read_local_preview, read_training_sample, update_training_sample
from ui_kit import label, ui_font


_PAGE_SIZE = 12


class LocalDatasetPanel(tk.Frame):
    def __init__(self, app, parent, toolbar, split_names):
        super().__init__(parent, bg=app.colors['surface'])
        self.app = app
        self.toggle_button = app.button(toolbar, '预览样本', self.toggle, icon='eye')
        self._splits = tuple(split_names)
        self._rows = ()
        self._offset = 0
        self._has_more = False
        self._request = self._loaded_key = self._loaded_directory = None
        self._editing = None
        self.query = tk.StringVar(self)
        self.notice = tk.StringVar(self)

        self.controls = controls = app.frame(self, app.colors['surface'])
        controls.pack(fill='x')
        label(controls, '数据分区', size=10, color=app.colors['muted']).pack(anchor='w')
        self.split = ttk.Combobox(controls, values=tuple(split_names.values()), state='readonly', width=18,
                                  style='Studio.TCombobox', font=ui_font(self, 10))
        self.split.current(0)
        self.split.pack(fill='x', pady=(3, 8))
        self.split.bind('<<ComboboxSelected>>', lambda _event: self.load())
        label(controls, '按问题、回答或编号查找', size=10, color=app.colors['muted']).pack(anchor='w')
        search = app.frame(controls, app.colors['surface'])
        search.pack(fill='x', pady=(3, 4))
        self.search_button = app.button(search, '搜索', self.load, icon='search')
        self.search_button.pack(side='right', padx=(6, 0))
        self.entry = ttk.Entry(search, textvariable=self.query, style='Studio.TEntry', width=8,
                               font=ui_font(self, 10))
        self.entry.pack(side='left', fill='x', expand=True)
        for key in ('Return', 'KP_Enter'):
            self.entry.bind(f'<{key}>', self._search_key)
        self.notice_label = app.wrap_label(self, textvariable=self.notice, size=10, color=app.colors['muted'])
        self.notice_label.pack(fill='x', pady=(2, 3))

        self.results = app.frame(self, app.colors['surface'])
        self.tree = app.tree(self.results, height=5, show='headings', columns=('question',), selectmode='browse')
        self.tree.heading('question', text='问题')
        self.tree.column('question', minwidth=60, width=240, stretch=True)
        self.tree.bind('<<TreeviewSelect>>', self._show_row)
        self.detail = app.text(self.results, height=7)
        self.row_actions = app.button_row(self.results)
        self.edit_button = app.button(self.row_actions, '编辑练习题', self.edit_selected, icon='edit')
        self.pager = app.button_row(self)
        self.previous = app.button(self.pager, '上一页', lambda: self.load(self._offset - _PAGE_SIZE),
                                   icon='chevron_left')
        self.more = app.button(self.pager, '下一页', lambda: self.load(self._offset + _PAGE_SIZE),
                               icon='chevron_right')

        self.editor = app.frame(self, app.colors['surface'])
        self.edit_source = tk.StringVar(self)
        self.edit_notice = tk.StringVar(self)
        app.wrap_label(self.editor, textvariable=self.edit_source, size=10,
                       color=app.colors['muted']).pack(fill='x', pady=(0, 6))
        label(self.editor, '问题', size=11, bold=True).pack(anchor='w')
        self.edit_prompt = app.text(self.editor, height=3, editable=True)
        label(self.editor, '参考回答', size=11, bold=True).pack(anchor='w')
        self.edit_response = app.text(self.editor, height=6, editable=True)
        edit_actions = app.button_row(self.editor)
        edit_actions.pack(fill='x', pady=(4, 0))
        self.save_button = app.button(edit_actions, '保存修改', self.save_edit, variant='accent', icon='save')
        self.cancel_button = app.button(edit_actions, '取消修改', self.cancel_edit, variant='ghost')
        app.wrap_label(self.editor, textvariable=self.edit_notice, size=10,
                       color=app.colors['muted']).pack(fill='x', pady=(2, 0))

    def toggle(self):
        if self.winfo_manager():
            self.pack_forget()
            self.toggle_button.configure(text='预览样本', icon='eye')
        else:
            self._expand_preview()
            if self._editing is None:
                self.load()

    def _expand_preview(self):
        if not self.winfo_manager():
            self.pack(fill='x', pady=(9, 0))
            self.toggle_button.configure(text='收起预览', icon='chevron_up')
            self.app.train_scroll.bind_wheel(self)

    def _search_key(self, event):
        if is_ime_event(event):
            return None
        self.load()
        return 'break'

    def _key(self):
        return self.app.dataset.get().strip(), self._splits[self.split.current()], self.query.get().strip()

    def folder_changed(self):
        self._request = self._loaded_key = self._loaded_directory = None
        self._show_page((), 0, False, '数据文件夹已变更。点击搜索读取样本。')

    def load(self, offset=0):
        app = self.app
        if self._editing is not None:
            return
        key = self._key()
        directory, filename, query = key
        if not directory:
            self._show_page((), 0, False, '请先选择数据文件夹。')
            return
        if self._request is not None and app.busy:
            return
        if key != self._loaded_key:
            offset = 0
        offset = max(0, offset)
        request = object()

        def work():
            resolved = Path(directory).expanduser().resolve()
            rows, more = read_local_preview(resolved, filename, query, offset=offset, limit=_PAGE_SIZE,
                                            cancel_event=app.cancel_event, include_edit_handles=filename == FILES[0])
            return resolved, rows, more

        def done(result):
            if self._request is not request:
                return
            self._request = None
            if key != self._key():
                return
            self._loaded_key = self._loaded_directory = None
            if app.cancel_event.is_set() or isinstance(result, InterruptedError):
                self._show_page((), 0, False, '已停止读取样本。')
            elif isinstance(result, FileNotFoundError):
                self._show_page((), 0, False, f'此分区缺少 {filename}。')
            elif isinstance(result, (OSError, ValueError)):
                self._show_page((), 0, False, str(result))
            else:
                self._loaded_directory, rows, has_more = result
                self._loaded_key = key
                count = f'第 {offset // _PAGE_SIZE + 1} 页 · {len(rows)} 条'
                self._show_page(rows, offset, has_more, count if rows else '没有找到样本。')

        if self._submit('正在读取本地训练样本', work, done, kind='local-data-preview', cancellable=True):
            self._request = request
            self._show_page((), 0, False, '正在读取样本…')

    def _submit(self, title, work, done, **options):
        def run():
            try:
                return work()
            except (OSError, ValueError) as error:
                return error

        return self.app.submit(title, run, done, **options)

    def _show_page(self, rows, offset, has_more, notice):
        self._rows, self._offset, self._has_more = rows, offset, has_more
        self.notice.set(notice)
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(rows):
            question = ' '.join(row['prompt'][:180].split())
            if len(row['prompt']) > 180:
                question += '…'
            self.tree.insert('', 'end', iid=str(index), values=(question,))
        if rows:
            self.tree.selection_set('0')
            self._show_row()
        else:
            self.app.write(self.detail, '', follow=False)
        self._layout_content()

    def _layout_content(self):
        if self._editing is not None:
            for widget in (self.controls, self.notice_label, self.results, self.pager):
                widget.pack_forget()
            self.editor.pack(fill='x')
        else:
            self.editor.pack_forget()
            if not self.controls.winfo_manager():
                self.controls.pack(fill='x')
                self.notice_label.pack(fill='x', pady=(2, 3))
            if self._rows:
                self.results.pack(fill='x', pady=(2, 4))
            else:
                self.results.pack_forget()
            if self._offset or self._has_more:
                self.pager.pack(fill='x')
            else:
                self.pager.pack_forget()
        self.sync_busy()

    def _show_row(self, _event=None):
        selected = self.tree.selection()
        if selected and self._rows:
            row = self._rows[int(selected[0])]
            text = f"编号  {row['id']}\n\n问题\n{row['prompt']}\n\n参考回答\n{row['response']}"
            self.app.write(self.detail, text, follow=False)
            self.detail.yview_moveto(0)
        self.sync_busy()

    def _editable_row(self):
        selection = self.tree.selection()
        if (not selection or not self._rows or self._loaded_key is None or self._editing is not None
                or self._loaded_key[1] != FILES[0] or self._loaded_key[:2] != self._key()[:2]):
            return None
        row = self._rows[int(selection[0])]
        return row if 'line_number' in row and 'revision' in row else None

    def edit_selected(self):
        row = self._editable_row()
        if row is not None:
            self.open_sample_editor(self._loaded_key[0], self._loaded_directory,
                                    row['line_number'], row['revision'])

    def open_sample_editor(self, source, directory, line, revision):
        """Open a checked training-row handle while preserving any active draft."""
        app = self.app
        if self._editing is not None:
            self._reveal_editor()
            app.status.set('请先保存或取消正在编辑的练习题。')
            return False
        if not source or source != app.dataset.get().strip():
            app.status.set('数据文件夹已变更，请重新检查数据或预览样本。')
            return False

        def work():
            return read_training_sample(directory, line, revision)

        def done(result):
            if source != app.dataset.get().strip() or self._editing is not None:
                return
            if isinstance(result, (OSError, ValueError)):
                self.notice.set(str(result))
                app.status.set(str(result))
                return
            self._editing = (source, directory, line, revision)
            self.edit_source.set(f"编辑练习题 {result['id'][:80]} · {directory}")
            self.edit_notice.set('')
            for widget, value in ((self.edit_prompt, result['prompt']), (self.edit_response, result['response'])):
                self.app.write(widget, value, follow=False)
                widget.edit_reset()
                widget.mark_set('insert', '1.0')
                widget.yview_moveto(0)
            self._layout_content()
            self._reveal_editor()

        return self._submit('正在读取完整练习题', work, done, kind='local-data-edit')

    def _reveal_editor(self):
        self.app.select_training_data_source('local', animate=False)
        self._expand_preview()
        self.after_idle(self._focus_editor)

    def _focus_editor(self):
        if self._editing is not None and self.edit_prompt.winfo_viewable():
            scroll = self.app.train_scroll
            offset = self.editor.winfo_rooty() - scroll.body.winfo_rooty()
            scroll.canvas.yview_moveto(max(0, offset - 10) / max(1, scroll.body.winfo_reqheight()))
            self.edit_prompt.focus_set()

    def save_edit(self):
        if self._editing is None:
            return
        app = self.app
        editing = self._editing
        source, directory, line, revision = editing
        prompt = self.edit_prompt.get('1.0', 'end-1c')
        response = self.edit_response.get('1.0', 'end-1c')
        if not prompt.strip() or not response.strip():
            self.edit_notice.set('请填写问题和参考回答。')
            (self.edit_prompt if not prompt.strip() else self.edit_response).focus_set()
            return

        def done(result):
            if self._editing is not editing:
                return
            if isinstance(result, (OSError, ValueError)):
                self.edit_notice.set(str(result))
                return
            self._editing = None
            self._layout_content()
            if self.tree.winfo_viewable():
                self.tree.focus_set()
            if app.dataset.get().strip() == source:
                app.invalidate_data_check()
                app.data_notice.set('练习题已更新。开始训练前请重新检查数据。')
                app.refresh_studio()
                self.split.current(0)
                self.load(self._offset)
            else:
                app.status.set('已保存原数据集中的练习题。')

        if self._submit('正在保存练习题修改',
                        lambda: update_training_sample(directory, line, revision, prompt, response),
                        done, kind='local-data-edit'):
            self.edit_notice.set('正在保存修改…')

    def cancel_edit(self):
        if self._editing is not None and not (self.app.busy or self.app.host_busy):
            self._editing = None
            self._layout_content()
            if self.tree.winfo_viewable():
                self.tree.focus_set()

    def sync_busy(self):
        busy = self.app.busy or self.app.host_busy
        self.split.configure(state='disabled' if busy else 'readonly')
        self.entry.configure(state='disabled' if busy else 'normal')
        self.search_button.configure(state='disabled' if busy else 'normal')
        self.previous.configure(state='normal' if not busy and self._offset else 'disabled')
        self.more.configure(state='normal' if not busy and self._has_more else 'disabled')
        editable = self._editable_row() is not None
        self.edit_button.configure(state='normal' if editable and not busy else 'disabled')
        if editable:
            self.row_actions.pack(fill='x', pady=(3, 0))
        else:
            self.row_actions.pack_forget()
        editing = self._editing is not None
        for button in (self.save_button, self.cancel_button):
            button.configure(state='normal' if editing and not busy else 'disabled')
        for widget in (self.edit_prompt, self.edit_response):
            widget.configure(state='disabled' if busy else 'normal')
