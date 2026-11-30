"""Compact message queue and editor for the chat composer."""
import tkinter as tk
from tkinter import ttk

from keyboard_shortcuts import is_ime_event
from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, label, ui_font
from ui_popover import Popover


def _preview(text):
    preview = ' '.join(text[:180].split())
    return preview + ('…' if len(text) > 180 else '')


class FollowupQueueView(tk.Frame):
    def __init__(self, parent, *, resume, edit, remove, on_layout):
        super().__init__(parent, bg=parent.cget('bg'))
        self._edit, self._remove, self._on_layout = edit, remove, on_layout
        self._state = None
        self._rows = {}
        self._order = ()
        self._maximum_rows = 3

        card = RoundedFrame(self, bg=C['side'], border=C['card_border'], radius=12, padding=(8, 3))
        card.pack(fill='x')
        header = tk.Frame(card.body, bg=C['side'])
        header.pack(fill='x')
        self._resume = FlatButton(header, '继续发送', resume, icon='play', variant='selected',
                                  height=25, font_size=9)
        self._title = label(header, color=C['muted'], size=9, bold=True, anchor='w')
        self._title.pack(side='left', fill='x', expand=True, padx=6, pady=4)
        self._list = ScrollArea(card.body, bg=C['side'])
        self._list.pack(fill='x')
        self._bar = ttk.Scrollbar(self._list, orient='vertical', command=self._list.canvas.yview)
        self._list.canvas.configure(yscrollcommand=self._bar.set, height=1)
        self._list.body.columnconfigure(0, weight=1)
        self._list.body.bind('<Configure>', self._fit_rows, add='+')

    def refresh(self, entries, *, active, can_resume, maximum_rows=3):
        entries = tuple(entries)
        state = (entries, active, can_resume, maximum_rows)
        if state == self._state:
            return
        self._state = state
        self._maximum_rows = maximum_rows
        title = '排队发送' if active else '发送队列已暂停'
        self._title.configure(text=f'{title} · {len(entries)}')
        if can_resume:
            if not self._resume.winfo_manager():
                self._resume.pack(side='right', before=self._title)
        else:
            self._resume.pack_forget()

        order = tuple(identity for identity, _ in entries)
        for identity in self._rows.keys() - set(order):
            row, _, _ = self._rows.pop(identity)
            row.destroy()
        for index, (identity, text) in enumerate(entries):
            if identity not in self._rows:
                self._rows[identity] = self._build_row(identity, text)
            row, preview, _ = self._rows[identity]
            caption = _preview(text)
            if preview.cget('text') != caption:
                preview.configure(text=caption)
            if order != self._order:
                row.grid(row=index, column=0, sticky='ew')
        self._order = order

        if len(entries) > maximum_rows:
            if not self._bar.winfo_manager():
                self._bar.pack(side='right', fill='y', before=self._list.canvas)
        else:
            self._bar.pack_forget()
            self._list.canvas.yview_moveto(0)
        self._fit_rows()
        self._on_layout()

    def _build_row(self, identity, text):
        row = tk.Frame(self._list.body, bg=C['side'])
        remove = FlatButton(row, '移除', lambda: self._remove(identity), icon='trash',
                            variant='ghost', height=26, font_size=9)
        remove.pack(side='right')
        preview = FlatButton(row, _preview(text), lambda: self._edit(identity), icon='edit',
                             icon_side='right', variant='ghost', anchor='w', width=1,
                             max_width=460, height=26, font_size=10)
        preview.pack(side='left', fill='x', expand=True)
        for button in (preview, remove):
            button.bind('<FocusIn>', lambda event: self._see_row(row), add='+')
        self._list.bind_wheel(row)
        return row, preview, remove

    def _fit_rows(self, _event=None):
        height = 0
        for identity in self._order[:self._maximum_rows]:
            _, preview, remove = self._rows[identity]
            height += max(preview.winfo_reqheight(), remove.winfo_reqheight())
        height = max(1, height)
        if int(self._list.canvas.cget('height')) != height:
            self._list.canvas.configure(height=height)
            self._on_layout()

    def _see_row(self, row):
        canvas = self._list.canvas
        height = self._list.body.winfo_reqheight()
        viewport = canvas.winfo_height()
        if height <= viewport:
            return
        top, bottom = row.winfo_y(), row.winfo_y() + row.winfo_height()
        start = canvas.canvasy(0)
        if top < start:
            canvas.yview_moveto(top / height)
        elif bottom > start + viewport:
            canvas.yview_moveto((bottom - viewport) / height)


class _FollowupEditor(Popover):
    def __init__(self, owner, text, save):
        super().__init__(owner, '编辑待发消息', width=480, compact=True)
        self._save_text = save
        self.editor = tk.Text(self.body, wrap='char', width=1, height=5, undo=True,
                              bg=C['side'], fg=C['text'], insertbackground=C['accent'],
                              font=ui_font(self, 11), padx=self.px(8), pady=self.px(7),
                              highlightthickness=1, highlightbackground=C['line'],
                              highlightcolor=C['focus'], bd=0)
        self.editor.pack(fill='x', pady=(0, self.px(8)))
        self.editor.insert('1.0', text)
        self.editor.mark_set('insert', 'end-1c')
        self.editor.edit_reset()
        self.editor.bind('<Control-Return>', self._save)
        self.editor.bind('<Control-KP_Enter>', self._save)
        # Keep edits when the user briefly switches to another window.
        self.unbind('<FocusOut>')
        self._error = label(self.body, size=9, color=C['muted'], anchor='w', justify='left')
        self.save_button = FlatButton(self.body, '保存', self._save, icon='check', variant='primary',
                                      height=28, font_size=10)
        self.save_button.pack(anchor='e')
        self.finish()

    def open(self, anchor):
        super().open(anchor)
        if self.opened:
            self.editor.focus_set()
            self.editor.see('insert')

    def dismiss(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        return super().dismiss(event)

    def _save(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        if not self.opened:
            return 'break'
        text = self.editor.get('1.0', 'end-1c')
        if not text.strip():
            error = '请输入消息内容。'
        elif self._save_text(text):
            return self.dismiss()
        else:
            error = '未能保存待发消息，请重试。'
        self._error.configure(text=error, wraplength=max(80, self.winfo_width() - self.px(30)))
        self._error.pack(fill='x', before=self.save_button, pady=(0, self.px(6)))
        self.editor.focus_set()
        return 'break'


def edit_followup(parent, text, save, *, anchor=None):
    """Open a queue item without changing the chat draft."""
    owner = parent.winfo_toplevel()
    previous = getattr(owner, '_free_ai_followup_editor', None)
    if previous is not None:
        previous.destroy()
    editor = owner._free_ai_followup_editor = _FollowupEditor(owner, text, save)
    editor.open(anchor if anchor is not None else parent)
    return editor
