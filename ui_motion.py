"""Short, interruptible transitions for the native Tk interface."""

import sys
import tkinter as tk
from time import monotonic

from ui_vectors import disc_image


SPI_GETCLIENTAREAANIMATION = 0x1042


def motion_enabled():
    if sys.platform != 'win32':
        return True
    from ctypes import WinDLL, byref
    from ctypes.wintypes import BOOL

    enabled = BOOL()
    success = WinDLL('user32').SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, byref(enabled), 0)
    return not success or bool(enabled.value)


class ActivityPulse(tk.Canvas):
    """A stable-size indicator that animates only while visible and active."""

    _INTERVAL = 220

    def __init__(self, parent, *, bg, color, muted, scale=1.0):
        width, height = max(18, round(23 * scale)), max(10, round(13 * scale))
        super().__init__(parent, bg=bg, width=width, height=height, bd=0,
                         highlightthickness=0, takefocus=False)
        self._active = False
        self._pulse_job = None
        self._step = 0
        self._size = max(4, round(4 * scale))
        self._color, self._muted = color, muted
        self._on = disc_image(self, self._size, self._size, self._color)
        self._off = disc_image(self, self._size, self._size, self._muted)
        self._dots = tuple(self.create_image(round(x), round(height / 2), image=self._on if index == 0 else self._off)
                           for index, x in enumerate((width / 6, width / 2, 5 * width / 6)))
        self.bind('<Map>', self._resume)
        self.bind('<Unmap>', self._pause)
        self.bind('<Destroy>', self._pause)

    def refresh_theme(self, replacements):
        self._color = replacements.get(self._color, self._color)
        self._muted = replacements.get(self._muted, self._muted)
        self._on = disc_image(self, self._size, self._size, self._color)
        self._off = disc_image(self, self._size, self._size, self._muted)
        for index, dot in enumerate(self._dots):
            self.itemconfigure(dot, image=self._on if index == self._step else self._off)

    def start(self):
        if not self._active:
            self._active = True
            self._resume()

    def stop(self):
        self._active = False
        self._pause()

    def _resume(self, _event=None):
        if self._active and self._pulse_job is None and self.winfo_viewable() and motion_enabled():
            self._pulse_job = self.after(self._INTERVAL, self._advance)

    def _pause(self, _event=None):
        if self._pulse_job is not None:
            self.after_cancel(self._pulse_job)
            self._pulse_job = None

    def _advance(self):
        self._pulse_job = None
        if not self._active or not self.winfo_viewable():
            return
        self.itemconfigure(self._dots[self._step], image=self._off)
        self._step = (self._step + 1) % len(self._dots)
        self.itemconfigure(self._dots[self._step], image=self._on)
        self._pulse_job = self.after(self._INTERVAL, self._advance)


def stop_motion(widget):
    job = getattr(widget, '_motion_job', None)
    if job is not None:
        widget._root().after_cancel(job)
        widget._motion_job = None


def _destroyed(event):
    stop_motion(event.widget)


def animate(widget, draw, *, duration=140, finish=None):
    stop_motion(widget)

    def complete():
        draw(1.0)
        if finish is not None:
            finish()

    if not widget.master.winfo_viewable() or not motion_enabled():
        complete()
        return
    if not getattr(widget, '_motion_bound', False):
        widget.bind('<Destroy>', _destroyed, add='+')
        widget._motion_bound = True

    started = monotonic()
    root = widget._root()

    def tick():
        widget._motion_job = None
        elapsed = (monotonic() - started) * 1000
        if elapsed >= duration or not widget.master.winfo_viewable():
            complete()
            return
        draw(1 - (1 - elapsed / duration) ** 3)
        widget._motion_job = root.after(15, tick)

    draw(0.0)
    widget._motion_job = root.after(15, tick)


def settle_page(page, *, dx=0, dy=10):
    def draw(progress):
        if page.winfo_manager() == 'place':
            page.place_configure(x=round(dx * (1 - progress)), y=round(dy * (1 - progress)))

    animate(page, draw)


def show_page(page, previous=None, *, dy=10):
    if previous is page and page.winfo_manager():
        return
    if previous is not None:
        stop_motion(previous)
        previous.place_forget()
    page.place(x=0, y=0, relwidth=1, relheight=1)
    if previous is not None:
        settle_page(page, dy=dy)


def settle_packed(widget, *, top=0, finish=None):
    def draw(progress):
        if widget.winfo_manager() == 'pack':
            widget.pack_configure(pady=(top + round(5 * (1 - progress)), 0))

    animate(widget, draw, duration=120, finish=finish)


def window_alpha(window, value):
    try:
        window.attributes('-alpha', value)
    except tk.TclError:
        # Some window managers have no opacity support.
        pass


def fade_window(window, start, end, *, duration=130, finish=None):
    if start is None:
        try:
            start = float(window.attributes('-alpha'))
        except (TypeError, ValueError, tk.TclError):
            start = 1.0

    def draw(progress):
        window_alpha(window, start + (end - start) * progress)

    animate(window, draw, duration=duration, finish=finish)


def show_dialog(window):
    reopening = getattr(window, '_motion_closing', False)
    window._motion_closing = False
    start = None if reopening else .58
    if not reopening:
        window_alpha(window, start if window.master.winfo_viewable() and motion_enabled() else 1.0)
    window.deiconify()
    fade_window(window, start, 1.0)


def dismiss_dialog(window, close):
    if not getattr(window, '_motion_closing', False):
        window._motion_closing = True
        fade_window(window, None, .24, duration=110, finish=close)
    return 'break'
