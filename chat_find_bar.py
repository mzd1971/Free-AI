"""Find visible text in the current conversation without changing the draft."""

from bisect import bisect_left
import tkinter as tk

from app_state import CONVERSATION_QUERY_LIMIT
from keyboard_shortcuts import is_ime_event
from transcript_search import TranscriptSearch
from ui_kit import COLORS as C, FlatButton, RoundedFrame, label, ui_font


_ACTIVE_HIT = 'transcript-find-active'


def _position(index):
    return tuple(map(int, str(index).split('.')))


class ChatFindBar(RoundedFrame):
    def __init__(self, parent, text, scroll, dismiss):
        super().__init__(parent, bg=C['surface'], border=C['line'], radius=10, padding=(7, 3))
        self.text, self.scroll = text, scroll
        self.query = tk.StringVar(self)
        self.caption = tk.StringVar(self)
        self._search = TranscriptSearch(text)
        self._query_job = self._refresh_job = None
        self._matches = ()
        self._selected = -1
        self._jump_on_result = False
        self.opened = False

        self.body.columnconfigure(1, weight=1)
        label(self.body, '查找', size=9, color=C['muted']).grid(row=0, column=0, padx=(3, 7))
        self.entry = tk.Entry(self.body, width=19, textvariable=self.query, font=ui_font(self, 10),
                              bg=C['surface'], fg=C['text'], insertbackground=C['accent'],
                              selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                              bd=0, highlightthickness=0, validate='key',
                              validatecommand=(self.register(lambda value: len(value) <= CONVERSATION_QUERY_LIMIT), '%P'))
        self.entry.grid(row=0, column=1, sticky='ew')
        label(self.body, textvariable=self.caption, size=9, color=C['muted']).grid(row=0, column=2, padx=7)
        self.previous_button = FlatButton(self.body, '', lambda: self._step(-1), icon='chevron_up',
                                          variant='ghost', width=27, height=27, state='disabled')
        self.next_button = FlatButton(self.body, '', lambda: self._step(1), icon='chevron_down',
                                      variant='ghost', width=27, height=27, state='disabled')
        self.previous_button.grid(row=0, column=3)
        self.next_button.grid(row=0, column=4)
        FlatButton(self.body, '', dismiss, icon='close', variant='ghost', width=27, height=27).grid(row=0, column=5)

        for key in ('Return', 'KP_Enter'):
            self.entry.bind(f'<{key}>', lambda event: self._handle_step(event, 1))
            self.entry.bind(f'<Shift-{key}>', lambda event: self._handle_step(event, -1))
        self.query.trace_add('write', self._query_changed)
        self._text_binding = text.bind('<<Modified>>', self._text_changed, add='+')
        text.tag_configure(_ACTIVE_HIT, background=C['selection_bg'], foreground=C['selection_fg'])
        text.tag_raise('sel')
        self.bind('<Destroy>', self._destroyed, add='+')

    def show(self, before):
        if not self.opened:
            self.text.edit_modified(False)
            self.opened = True
            self.pack(anchor='e', before=before, padx=(19, 5), pady=(0, 3))
        self.entry.focus_set()
        self.entry.select_range(0, 'end')

    def close(self):
        if not self.opened:
            return False
        self.opened = False
        self._jump_on_result = False
        self._cancel_pending()
        self._clear_matches()
        self.query.set('')
        self.caption.set('')
        self.pack_forget()
        return True

    def _cancel_job(self, name):
        job = getattr(self, name)
        if job is not None:
            self.after_cancel(job)
            setattr(self, name, None)

    def _cancel_pending(self):
        self._cancel_job('_query_job')
        self._cancel_job('_refresh_job')
        self._search.cancel()

    def _destroyed(self, event):
        if event.widget is self:
            self._cancel_pending()
            if self.text.winfo_exists():
                self.text.unbind('<<Modified>>', self._text_binding)

    def _clear_matches(self):
        self._matches = ()
        self._selected = -1
        self.text.tag_remove(_ACTIVE_HIT, '1.0', 'end')
        for button in (self.previous_button, self.next_button):
            button.configure(state='disabled')

    def _query_changed(self, *_):
        if not self.opened:
            return
        self._cancel_pending()
        self._clear_matches()
        self.caption.set('')
        self._jump_on_result = bool(self.query.get().strip())
        if self._jump_on_result:
            self._query_job = self.after(90, self._run, False)

    def _text_changed(self, _event):
        if self.opened and self.text.edit_modified():
            self.text.edit_modified(False)
            if self.query.get().strip() and self._query_job is None:
                self._cancel_job('_refresh_job')
                self._refresh_job = self.after(350, self._run, True)

    def _run(self, refresh):
        if refresh:
            self._refresh_job = None
        else:
            self._query_job = None
            self.caption.set('查找中…')
        self._search.start(self.query.get(), self._received)

    def _received(self, matches):
        if not self.opened:
            return
        move, self._jump_on_result = self._jump_on_result, False
        if not matches:
            self._clear_matches()
            self.caption.set('无结果')
            return
        highlighted = self.text.tag_ranges(_ACTIVE_HIT)
        anchor = highlighted[0] if highlighted else self.text.index('@0,0')
        index = bisect_left(matches, _position(anchor), key=lambda match: _position(match[0])) % len(matches)
        self._matches = matches
        for button in (self.previous_button, self.next_button):
            button.configure(state='normal' if len(matches) > 1 else 'disabled')
        self._show_match(index, move=move)

    def _show_match(self, index, *, move=True):
        start, end = self._matches[index]
        self._selected = index
        self.text.tag_remove(_ACTIVE_HIT, '1.0', 'end')
        self.text.tag_add(_ACTIVE_HIT, start, end)
        self.caption.set(f'{index + 1} / {len(self._matches)}')
        if move:
            self.scroll(start)

    def _step(self, direction):
        if self._matches:
            self._show_match((self._selected + direction) % len(self._matches))

    def _handle_step(self, event, direction):
        if is_ime_event(event):
            return None
        self._step(direction)
        return 'break'
