"""Compact, read-only view of one task's recorded file changes."""
import tkinter as tk
from tkinter import ttk

from ui_kit import COLORS as C, FlatButton, RoundedFrame, label, ui_font


class ProjectChangeReceipt(tk.Frame):
    _PREVIEW_FILES = 3

    def __init__(self, parent, review_all, review_file, on_layout):
        super().__init__(parent, bg=parent.cget('bg'))
        self._review_file = review_file
        self._on_layout = on_layout
        self._state = None
        self._files = ()
        self._expanded = False
        self._full_list = None
        self.file_buttons = {}

        card = RoundedFrame(self, radius=11, padding=(9, 5), border=C['card_border'])
        card.pack(fill='x')
        heading = tk.Frame(card.body, bg=C['surface'])
        heading.pack(fill='x')
        self.review_button = FlatButton(heading, '查看差异', review_all, variant='selected',
                                        height=26, font_size=9)
        self.review_button.pack(side='right', padx=(5, 0))
        self._title = label(heading, size=10, bold=True, anchor='w', justify='left')
        self._title.pack(side='left', expand=True, fill='x')

        self._totals = tk.Frame(card.body, bg=C['surface'])
        self._added_total = label(self._totals, size=9, color=C['success'])
        self._added_total.pack(side='left', padx=(0, 5))
        self._removed_total = label(self._totals, size=9, color=C['danger'])
        self._removed_total.pack(side='left')
        self._scope_notice = label(card.body, '仅列出已核实的改动', size=9, color=C['muted'], anchor='w')
        self._rows = tk.Frame(card.body, bg=C['surface'])
        self._rows.pack(fill='x', pady=(3, 0))
        self._preview = tk.Frame(self._rows, bg=C['surface'])
        self._preview.pack(fill='x')
        self.list_button = FlatButton(card.body, '展开文件列表', self._toggle_list, variant='ghost',
                                      icon='chevron_down', icon_side='right', height=26, font_size=9)

    def refresh(self, snapshot):
        counts = snapshot.get('line_counts')
        counts = counts if isinstance(counts, list) else []
        files = []
        for index, path in enumerate(snapshot.get('files', ())):
            count = counts[index] if index < len(counts) else None
            valid = (isinstance(count, list) and len(count) == 2
                     and all(type(value) is int and value >= 0 for value in count))
            files.append((path, tuple(count) if valid else None))
        files = tuple(files)
        partial = snapshot.get('status') == 'partial'
        state = (files, partial)
        if state == self._state:
            return
        self._state, self._files = state, files
        self._title.configure(text=f'文件改动 · {len(files)}')
        if partial:
            self._scope_notice.pack(fill='x', before=self._rows)
        else:
            self._scope_notice.pack_forget()
        if files and not partial and all(count is not None for _, count in files):
            self._added_total.configure(text=f'+{sum(count[0] for _, count in files)}')
            self._removed_total.configure(text=f'-{sum(count[1] for _, count in files)}')
            self._totals.pack(fill='x', before=self._rows)
        else:
            self._totals.pack_forget()

        for row in self._preview.winfo_children():
            row.destroy()
        self.file_buttons.clear()
        for path, count in files[:self._PREVIEW_FILES]:
            self._add_preview_row(path, count)
        if len(files) > self._PREVIEW_FILES:
            self.list_button.pack(anchor='w')
        else:
            self.list_button.pack_forget()
            self._expanded = False
        if self._full_list is not None:
            self._populate_list()
        self._show_rows()

    def set_review_open(self, value):
        text = '关闭差异' if value else '查看差异'
        if self.review_button.cget('text') != text:
            self.review_button.configure(text=text)

    def _add_preview_row(self, path, count):
        row = tk.Frame(self._preview, bg=C['surface'])
        row.pack(fill='x')
        if count is not None:
            added, removed = count
            label(row, f'-{removed}', size=9, color=C['danger']).pack(side='right', padx=(3, 0))
            label(row, f'+{added}', size=9, color=C['success']).pack(side='right', padx=(3, 0))
        button = FlatButton(row, path, lambda: self._review_file(path), variant='ghost', icon='file',
                            anchor='w', width=24, max_width=255, height=28, font_size=9)
        button.pack(side='left', fill='x', expand=True)
        self.file_buttons[path] = button

    def _toggle_list(self):
        self._expanded = not self._expanded
        self._show_rows()

    def _show_rows(self):
        if self._expanded:
            if self._full_list is None:
                self._build_list()
                self._populate_list()
            self._preview.pack_forget()
            self._full_list.pack(fill='x')
        else:
            if self._full_list is not None:
                self._full_list.pack_forget()
            self._preview.pack(fill='x')
        self.list_button.configure(text='收起文件列表' if self._expanded else '展开文件列表',
                                   icon='chevron_up' if self._expanded else 'chevron_down')
        self._on_layout()

    def _build_list(self):
        self._full_list = tk.Frame(self._rows, bg=C['surface'])
        self._full_list.columnconfigure(0, weight=1)
        self._list = tk.Listbox(self._full_list, width=1, height=7, bd=0, highlightthickness=1,
                               highlightcolor=C['focus'], highlightbackground=C['line'],
                               font=ui_font(self, 9), bg=C['surface'], fg=C['text'],
                               selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                               activestyle='none', exportselection=False, cursor='hand2')
        self._list.grid(row=0, column=0, sticky='ew')
        vertical = ttk.Scrollbar(self._full_list, orient='vertical', command=self._list.yview)
        horizontal = ttk.Scrollbar(self._full_list, orient='horizontal', command=self._list.xview)
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        self._list.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        for key in ('<Return>', '<KP_Enter>'):
            self._list.bind(key, self._open_selection)
        self._list.bind('<ButtonRelease-1>', self._open_clicked)

    def _populate_list(self):
        self._list.delete(0, 'end')
        self._list.insert('end', *(path if count is None else f'{path}   +{count[0]}  -{count[1]}'
                                  for path, count in self._files))
        self._list.configure(height=min(len(self._files), 7) or 1)

    def _open_clicked(self, event):
        position = self._list.nearest(event.y)
        bounds = self._list.bbox(position)
        if bounds is not None and bounds[1] <= event.y < bounds[1] + bounds[3]:
            self._review_file(self._files[position][0])
        return 'break'

    def _open_selection(self, _event):
        if selection := self._list.curselection():
            self._review_file(self._files[selection[0]][0])
        return 'break'
