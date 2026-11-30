"""Display the optional text returned by a model alongside its answer."""

import tkinter as tk
from tkinter import ttk

from app_state import REASONING_LIMIT
from ui_kit import COLORS as C, FlatButton, Icon, background, display_scale, label, ui_font
from ui_motion import ActivityPulse, settle_packed


class ReasoningPanel(tk.Frame):
    def __init__(self, parent, *, on_resize=None, compact=False):
        color = background(parent)
        super().__init__(parent, bg=color, bd=0, highlightthickness=0)
        self._on_resize = on_resize
        self._compact = compact
        self._text = ''
        self._has_content = False
        self._drawn_length = 0
        self._replace_display = False
        self._finished = False
        self._pending = None
        self._following = True
        self._appended = False
        self.expanded = not compact

        self._activity = tk.Frame(self, bg=color)
        self._activity_labels = {}

        self._header_row = tk.Frame(self, bg=color)
        self._header = FlatButton(self._header_row, '', self.toggle, variant='ghost', height=26, font_size=10,
                                  anchor='w', icon='chevron_up', icon_side='right')
        self._header.pack(side='left')
        self._pulse = None
        self._body = tk.Frame(self, bg=color, padx=8, pady=4)
        viewport = tk.Frame(self._body, bg=color)
        viewport.pack(fill='x')
        viewport.columnconfigure(1, weight=1)
        tk.Frame(viewport, bg=C['line'], width=2).grid(row=0, column=0, sticky='ns')
        self._display = tk.Text(viewport, height=3, width=1, wrap='word', state='disabled', takefocus=True,
                                bg=color, fg=C['text'], bd=0, padx=8, pady=2, spacing3=2,
                                font=ui_font(self, 10), exportselection=False,
                                selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                                highlightthickness=1, highlightbackground=color, highlightcolor=C['focus'])
        self._scrollbar = ttk.Scrollbar(viewport, orient='vertical', command=self._display.yview)
        viewport.columnconfigure(2, minsize=self._scrollbar.winfo_reqwidth())
        self._display.configure(yscrollcommand=self._update_scrollbar)
        self._display.grid(row=0, column=1, sticky='nsew')
        self._display.bind('<Map>', self._restore_mapped_view, add='+')
        self._display.bind('<Unmap>', self._save_unmapped_view, add='+')
        self._hint = label(self._body, '', size=9, color=C['muted'], anchor='w', justify='left', wraplength=210)
        self._hint.pack(fill='x', padx=(10, 0), pady=(2, 0))
        self._body.bind('<Configure>', self._wrap_hint, add='+')
        self.bind('<Destroy>', self._cancel_flush, add='+')

    @property
    def text(self):
        return self._text if self._has_content else ''

    def set_activity(self, key, text, icon, *, notify=True):
        entry = self._activity_labels.get(key)
        if entry is None:
            if not self._activity.winfo_manager():
                if self._header_row.winfo_manager():
                    self._activity.pack(fill='x', before=self._header_row)
                else:
                    self._activity.pack(fill='x')
            color = background(self._activity)
            row = tk.Frame(self._activity, bg=color)
            row.pack(fill='x', pady=(1, 2))
            Icon(row, icon, size=14, color=C['muted'], bg=color).pack(side='left', padx=(0, 6))
            entry = label(row, text, size=10, color=C['muted'], anchor='w', justify='left', wraplength=220)
            entry.pack(side='left', fill='x', expand=True)
            entry.bind('<Configure>', lambda event: entry.configure(wraplength=max(1, event.width)))
            self._activity_labels[key] = entry
        else:
            if entry.cget('text') == text:
                return
            entry.configure(text=text)
        if notify and self._on_resize is not None:
            self._on_resize()

    def append(self, text):
        incoming = text[:REASONING_LIMIT - len(self._text)]
        if incoming:
            self._text += incoming
            self._appended = True
            self._has_content = self._has_content or bool(incoming.strip())
            self._finished = False
            if self._has_content and self._pending is None:
                self._pending = self.after_idle(self._flush)

    def set_text(self, text):
        text = text[:REASONING_LIMIT]
        if text != self._text:
            self._replace_display = self._replace_display or not text.startswith(self._text)
            self._text = text
            self._has_content = bool(text.strip())
        self._finished = False
        if self._pending is None:
            self._pending = self.after_idle(self._flush)

    def finish(self):
        self._finished = True
        self._cancel_flush()
        self._flush()

    def toggle(self):
        self.expanded = not self.expanded
        self._cancel_flush()
        self._flush()
        if self._has_content:
            settle_packed(self._body if self.expanded else self._header_row)

    def _cancel_flush(self, _event=None):
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None

    def _wrap_hint(self, event):
        width = max(1, event.width - 26)
        if int(self._hint.cget('wraplength')) != width:
            self._hint.configure(wraplength=width)

    def _update_scrollbar(self, first, last):
        self._scrollbar.set(first, last)
        overflow = float(first) > 0 or float(last) < 1
        shown = bool(self._scrollbar.winfo_manager())
        if overflow and not shown:
            self._scrollbar.grid(row=0, column=2, sticky='ns')
        elif shown and not overflow:
            self._scrollbar.grid_remove()

    def _restore_mapped_view(self, _event):
        if self._following:
            self._display.see('end-1c')

    def _save_unmapped_view(self, _event):
        if self._body.winfo_manager():
            self._following = self._display.yview()[1] >= 1

    def _flush(self):
        self._pending = None
        header_shown = bool(self._header_row.winfo_manager())
        body_shown = bool(self._body.winfo_manager())
        body_visible = self._has_content and self.expanded
        resized = header_shown != self._has_content or body_shown != body_visible

        if self._has_content:
            status = '已接收' if self._finished else '接收中'
            heading = f'模型思考 · {status}' if self.expanded else f'模型思考 · {status} · 展开'
            if self._compact:
                heading = '模型说明' if self._finished else '模型正在分析'
            icon = 'chevron_up' if self.expanded else 'chevron_down'
            if self._header.value != heading or self._header.cget('icon') != icon:
                self._header.configure(text=heading, icon=icon)
            if not header_shown:
                self._header_row.pack(anchor='w')
        elif header_shown:
            self._header_row.pack_forget()

        pulse_visible = self._has_content and not self._finished
        if pulse_visible and self._pulse is None:
            scale = display_scale(self)
            self._pulse = ActivityPulse(self._header_row, bg=background(self._header_row),
                                        color=C['accent'], muted=C['line'], scale=scale)
            self._pulse.pack(side='left', padx=(round(5 * scale), 0))
            self._pulse.start()
        elif not pulse_visible and self._pulse is not None:
            self._pulse.stop()
            self._pulse.destroy()
            self._pulse = None

        if body_shown:
            self._following = self._display.yview()[1] >= 1

        if body_visible:
            content_changed = self._replace_display or self._drawn_length < len(self._text)
            if not self._drawn_length and self._finished and not self._appended:
                self._following = False
            if content_changed:
                anchor = self._display.index('@0,0') if self._replace_display and not self._following else None
                self._display.configure(state='normal')
                if self._replace_display:
                    self._display.delete('1.0', 'end')
                    self._drawn_length = 0
                    self._replace_display = False
                self._display.insert('end', self._text[self._drawn_length:])
                self._display.configure(state='disabled')
                self._drawn_length = len(self._text)
                if anchor is not None:
                    self._display.yview(anchor)
            hint = '模型返回的说明，仅供参考，以实际结果为准。'
            if len(self._text) == REASONING_LIMIT:
                hint += f'已达到 {REASONING_LIMIT:,} 字符的显示上限。'
            if self._hint.cget('text') != hint:
                self._hint.configure(text=hint)
                resized = True
            if not body_shown:
                self._body.pack(fill='x')
            if self._following and (content_changed or not body_shown):
                self._display.see('end-1c')
        elif body_shown:
            self._body.pack_forget()

        if resized and self._on_resize is not None:
            self._on_resize()
