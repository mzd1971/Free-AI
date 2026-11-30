"""Short, interruptible transitions for the native Tk interface."""

import sys
import tkinter as tk
from time import monotonic


SPI_GETCLIENTAREAANIMATION = 0x1042


def motion_enabled():
    if sys.platform != 'win32':
        return True
    from ctypes import WinDLL, byref
    from ctypes.wintypes import BOOL

    enabled = BOOL()
    success = WinDLL('user32').SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, byref(enabled), 0)
    return not success or bool(enabled.value)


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
