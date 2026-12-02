"""Show a single copy control over fenced code in the transcript."""
import tkinter as tk

from ui_kit import FlatButton, display_scale


class ChatCodeActions:
    _TAG = 'md_code_block'
    _LEAVE_DELAY = 240

    def __init__(self, text, copy_callback):
        self.text = text
        self._copy_callback = copy_callback
        self._range = self._hide_job = self._viewport = None
        self._closed = False
        self.button = FlatButton(text, '复制代码', self._copy, icon='copy',
                                 variant='selected', height=30, font_size=9, radius=8)
        text.bind('<Motion>', self._motion, add='+')
        text.bind('<Leave>', self._leave, add='+')
        text.bind('<<Selection>>', self._selection_changed, add='+')
        text.bind('<Unmap>', self.hide, add='+')
        text.bind('<Configure>', self.hide, add='+')
        text.bind('<Destroy>', self._destroyed, add='+')
        self.button.bind('<Enter>', self._cancel_hide, add='+')
        self.button.bind('<Leave>', self._leave, add='+')

    def range_at(self, index):
        """Return the exact tagged body containing the given character."""
        if self._closed:
            return None
        text = self.text
        try:
            point = text.index(index)
            if self._TAG in text.tag_names(point):
                span = text.tag_prevrange(self._TAG, f'{point} + 1c')
                if span and text.compare(point, '<', span[1]):
                    return tuple(map(str, span))
        except tk.TclError:
            return None
        return None

    def _motion(self, event):
        text = self.text
        if text.tag_ranges('sel'):
            self.hide()
            return
        point = text.index(f'@{event.x},{event.y}')
        line = text.dlineinfo(point)
        span = None
        if line and line[1] <= event.y < line[1] + line[3]:
            # In the right margin Tk can return the first index after the body.
            span = self.range_at(point) or self.range_at(f'{point} display linestart')
        if span is None:
            self._leave()
            return
        self._cancel_hide()
        if span == self._range:
            return
        scale = display_scale(text)
        margin = round(8 * scale)
        right = text.winfo_width() - margin
        bottom = text.winfo_height() - self.button.winfo_reqheight() - margin
        if right - margin < self.button.winfo_reqwidth() or bottom < margin:
            self.hide()
            return
        first = text.dlineinfo(span[0])
        top = max(margin, min(first[1], bottom)) if first else margin
        self._range = span
        self.button.place(x=right, y=top, anchor='ne')
        self.button.tk.call('raise', str(self.button))

    def _leave(self, _event=None):
        if self._range is not None and self._hide_job is None:
            self._hide_job = self.text.after(self._LEAVE_DELAY, self._finish_leave)

    def _finish_leave(self):
        self._hide_job = None
        self.hide()

    def _cancel_hide(self, _event=None):
        if self._hide_job is not None:
            self.text.after_cancel(self._hide_job)
            self._hide_job = None

    def hide(self, _event=None):
        self._cancel_hide()
        if self._range is not None:
            self._range = None
            self.button.place_forget()

    def view_changed(self, first, last):
        viewport = (float(first), float(last))
        if viewport != self._viewport:
            self._viewport = viewport
            self.hide()

    def _selection_changed(self, _event):
        if self.text.tag_ranges('sel'):
            self.hide()

    def _copy(self):
        span = self._range
        if span is None:
            return None
        if self.range_at(span[0]) != span:
            self.hide()
            return None
        return self._copy_callback(self.text.get(*span))

    def _destroyed(self, event):
        if event.widget is self.text:
            self._closed = True
            self._cancel_hide()
            self._range = None
