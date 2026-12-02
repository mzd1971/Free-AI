"""A compact jump list in the gutter beside the transcript."""

import tkinter as tk

from ui_kit import COLORS as C, RoundedFrame, display_scale, label


class ChatOutline:
    def __init__(self, text, scroll):
        self.text = text
        self.marks = []
        self._prompts = []
        self._scroll = scroll
        self._serial = 0
        self._closed = False
        self._scale = display_scale(text)
        self._step = max(9, round(11 * self._scale))
        self._inset = max(4, round(5 * self._scale))
        self._render_job = self._preview_job = None
        self._active = 0
        self._reading = self._jump_target = None
        self._browse_start = self._keyboard = self._pointer_y = self._preview_index = None
        self._visible = range(0)
        self._placement = self._painted = None

        self.canvas = tk.Canvas(text.master, bg=text.cget('bg'), bd=0, highlightthickness=0,
                                takefocus=True, cursor='hand2')
        self.preview = RoundedFrame(text.master, bg=C['surface'], radius=10, padding=(10, 7), border=C['line'])
        self._preview_heading = label(self.preview.body, size=9, color=C['muted'], anchor='w')
        self._preview_heading.pack(fill='x')
        self.preview_text = label(self.preview.body, size=10, justify='left', anchor='w')
        self.preview_text.pack(fill='x', pady=(round(2 * self._scale), 0))

        self.canvas.bind('<Motion>', self._motion)
        self.canvas.bind('<Leave>', self._leave)
        self.canvas.bind('<Button-1>', self._click)
        for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            self.canvas.bind(sequence, self._wheel)
        for key in ('Up', 'Down', 'Home', 'End', 'Return', 'KP_Enter', 'space'):
            self.canvas.bind(f'<{key}>', self._navigate)
        self.canvas.bind('<FocusIn>', self._focus)
        self.canvas.bind('<FocusOut>', self._blur)
        self._bindings = {sequence: text.bind(sequence, callback, add='+') for sequence, callback in (
            ('<Map>', self.view_changed), ('<Configure>', self._resized),
            ('<Unmap>', self._hide), ('<Destroy>', self._destroyed),
        )}

    def add(self, prompt):
        self._serial += 1
        mark = f'outline-{id(self):x}-{self._serial}'
        self.text.mark_set(mark, 'end-1c')
        self.text.mark_gravity(mark, 'left')
        self.marks.append(mark)
        excerpt = ' '.join(prompt[:180].split())
        self._prompts.append(excerpt + ('…' if len(prompt) > 180 else ''))
        self._schedule()
        return mark

    def reset(self):
        self._cancel('_render_job')
        if self.marks:
            self.text.mark_unset(*self.marks)
        self.marks.clear()
        self._prompts.clear()
        self._active = 0
        self._reading = self._jump_target = None
        self._hide()

    def view_changed(self, _first=None, _last=None):
        self._schedule()

    def _schedule(self):
        if not self._closed and self._render_job is None:
            self._render_job = self.text.after_idle(self._render)

    def _cancel(self, name):
        job = getattr(self, name)
        if job is not None:
            setattr(self, name, None)
            try:
                self.text.after_cancel(job)
            except tk.TclError:
                pass

    def _resized(self, _event):
        self._set_preview(None)
        self._schedule()

    def _hide(self, _event=None):
        self._set_preview(None)
        self.canvas.place_forget()
        self._placement = None
        self._visible = range(0)
        self._browse_start = self._keyboard = self._pointer_y = None

    def _reading_index(self):
        top = self.text.index('@0,0')
        reading = (top, len(self.marks), self._jump_target)
        if reading == self._reading:
            return self._active
        if self._jump_target is not None and top == self._jump_target[0]:
            index = self._jump_target[1]
        else:
            self._jump_target = None
            # Find the last turn starting at or above the visible text.
            left, right = 0, len(self.marks)
            while left < right:
                middle = (left + right) // 2
                if self.text.compare(self.marks[middle], '<=', top):
                    left = middle + 1
                else:
                    right = middle
            index = max(0, left - 1)
        self._reading = (top, len(self.marks), self._jump_target)
        return index

    def _render(self):
        self._render_job = None
        if self._closed:
            return
        text_height = self.text.winfo_height()
        width = min(round(16 * self._scale), self.text.winfo_x() - 3)
        margin = round(9 * self._scale)
        capacity = min(48, (text_height - 2 * (margin + self._inset)) // self._step)
        if len(self.marks) < 2 or width < 8 or capacity < 2 or not self.text.winfo_viewable():
            self._hide()
            return

        self._active = self._reading_index()
        count = min(capacity, len(self.marks))
        center = self._keyboard if self._keyboard is not None else self._active
        start = center - count // 2 if self._browse_start is None else self._browse_start
        start = max(0, min(start, len(self.marks) - count))
        self._visible = range(start, start + count)
        height = count * self._step + 2 * self._inset
        x = max(0, self.text.winfo_x() - width - round(2 * self._scale))
        placement = (x, self.text.winfo_y() + (text_height - height) // 2, width, height)
        if placement != self._placement:
            self._placement = placement
            self.canvas.place(x=placement[0], y=placement[1], width=width, height=height)
            self.canvas.tk.call('raise', self.canvas._w)
        hovered = self._hit(self._pointer_y)
        state = (self._visible, width, height, self._active, self._keyboard, hovered, len(self.marks))
        if state != self._painted:
            self._painted = state
            self._draw(width, height, hovered)
        self._set_preview(hovered if hovered is not None else self._keyboard)

    def _tick_y(self, index):
        return self._inset + (index - self._visible.start + .5) * self._step

    def _draw(self, width, height, hovered):
        self.canvas.delete('all')
        for index in self._visible:
            active, focused = index == self._active, index in (hovered, self._keyboard)
            span = min(width - 4, round((10 if active or focused else 5) * self._scale))
            y = self._tick_y(index)
            self.canvas.create_line((width - span) / 2, y, (width + span) / 2, y, capstyle='round',
                                    width=max(1, round((2 if active or focused else 1) * self._scale)),
                                    fill=C['accent'] if active or focused else C['card_border'], tags='outline-tick')
        for hidden, y in ((self._visible.start > 0, 2), (self._visible.stop < len(self.marks), height - 2)):
            if hidden:
                x = width / 2
                self.canvas.create_oval(x - 1, y - 1, x + 1, y + 1, fill=C['muted'], outline='')

    def _hit(self, y):
        if y is not None:
            offset = (y - self._inset) // self._step
            if 0 <= offset < len(self._visible):
                return self._visible[offset]
        return None

    def _motion(self, event):
        self._pointer_y = event.y
        self._schedule()

    def _leave(self, _event):
        self._pointer_y = self._browse_start = None
        self._set_preview(None)
        self._schedule()

    def _click(self, event):
        if (index := self._hit(event.y)) is not None:
            self._pointer_y = None
            self._jump(index)
        return 'break'

    def _jump(self, index):
        self._scroll(self.marks[index])
        self._jump_target = (self.text.index('@0,0'), index)
        self._browse_start = None
        if self._keyboard is not None:
            self._keyboard = index
        self._set_preview(None)
        self._schedule()

    def _wheel(self, event):
        if not self._visible:
            return 'break'
        delta = event.delta if isinstance(getattr(event, 'delta', None), int) else 0
        direction = -1 if event.num == 4 or delta > 0 else 1
        notches = max(1, abs(delta) // 120)
        if len(self._visible) < len(self.marks):
            shift = direction * notches * max(1, len(self._visible) // 4)
            start = self._visible.start if self._browse_start is None else self._browse_start
            self._browse_start = max(0, min(start + shift, len(self.marks) - len(self._visible)))
            self._pointer_y = event.y
            self._schedule()
        else:
            self._scroll('scroll', direction * notches * 3, 'units')
        return 'break'

    def _focus(self, _event):
        self._keyboard = self._active
        self._schedule()

    def _blur(self, _event):
        self._keyboard = None
        self._schedule()

    def _navigate(self, event):
        if not self._visible:
            return 'break'
        index = self._keyboard if self._keyboard is not None else self._active
        if event.keysym in ('Return', 'KP_Enter', 'space'):
            self._jump(index)
        else:
            last = len(self.marks) - 1
            choices = {'Up': max(0, index - 1), 'Down': min(last, index + 1), 'Home': 0, 'End': last}
            self._keyboard = choices[event.keysym]
            self._browse_start = self._pointer_y = None
            self._schedule()
        return 'break'

    def _set_preview(self, index):
        if index == self._preview_index or self._closed:
            return
        self._cancel('_preview_job')
        self.preview.place_forget()
        self._preview_index = index
        if index is not None:
            self._preview_job = self.text.after(300, self._prepare_preview, index)

    def _prepare_preview(self, index):
        self._preview_job = None
        if self._placement is None or index not in self._visible:
            return
        x = self._placement[0] + self._placement[2] + round(6 * self._scale)
        width = min(round(280 * self._scale), self.text.winfo_x() + self.text.winfo_width() - x - 4)
        if width < round(75 * self._scale):
            return
        self._preview_heading.configure(text=f'第 {index + 1} 轮')
        self.preview_text.configure(text=self._prompts[index], wraplength=width - round(20 * self._scale))
        self._preview_job = self.text.after_idle(self._place_preview, index, x, width)

    def _place_preview(self, index, x, width):
        self._preview_job = None
        if index != self._preview_index or index not in self._visible or self._placement is None:
            return
        top = self.text.winfo_y()
        height = self.preview.winfo_reqheight()
        y = self._placement[1] + self._tick_y(index) - height // 2
        y = max(top, min(y, top + self.text.winfo_height() - height))
        self.preview.place(x=x, y=round(y), width=width)
        self.preview.lift()

    def _destroyed(self, event):
        if event.widget is self.text:
            self.dispose()

    def dispose(self):
        if self._closed:
            return
        self._closed = True
        self._cancel('_render_job')
        self._cancel('_preview_job')
        try:
            if self.marks:
                self.text.mark_unset(*self.marks)
            for sequence, identifier in self._bindings.items():
                self.text.unbind(sequence, identifier)
        except tk.TclError:
            pass
        self.marks.clear()
        self._prompts.clear()
        for widget in (self.preview, self.canvas):
            try:
                widget.destroy()
            except tk.TclError:
                pass
