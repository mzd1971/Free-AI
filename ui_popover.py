"""Shared, window-bound popover surface for the native client."""
import sys
import tkinter as tk

from ui_kit import COLORS as C, FlatButton, RoundedFrame, ScrollArea, display_scale, label, rounded, _paint_button_icon
from ui_motion import fade_window, motion_enabled, stop_motion, window_alpha


def _monitor_work_area(owner):
    if sys.platform == 'win32':
        from ctypes import POINTER, Structure, WinDLL, byref, sizeof
        from ctypes.wintypes import BOOL, DWORD, HMONITOR, HWND, RECT

        class MonitorInfo(Structure):
            _fields_ = [('size', DWORD), ('monitor', RECT), ('work', RECT), ('flags', DWORD)]

        user32 = WinDLL('user32')
        monitor_from_window = user32.MonitorFromWindow
        monitor_from_window.argtypes = (HWND, DWORD)
        monitor_from_window.restype = HMONITOR
        get_monitor_info = user32.GetMonitorInfoW
        get_monitor_info.argtypes = (HMONITOR, POINTER(MonitorInfo))
        get_monitor_info.restype = BOOL
        monitor = monitor_from_window(owner.winfo_id(), 2)  # MONITOR_DEFAULTTONEAREST
        info = MonitorInfo(size=sizeof(MonitorInfo))
        if monitor and get_monitor_info(monitor, byref(info)):
            rect = info.work
            return rect.left, rect.top, rect.right, rect.bottom

    left, top = owner.winfo_vrootx(), owner.winfo_vrooty()
    return left, top, left + owner.winfo_vrootwidth(), top + owner.winfo_vrootheight()


def _popover_bounds(owner_geometry, work_area, inset):
    x, y, width, height = owner_geometry
    left, top, right, bottom = work_area
    left, top = max(left, x), max(top, y)
    right, bottom = min(right, x + width), min(bottom, y + height)
    if right <= left or bottom <= top:
        return None
    inset_x = min(inset, (right - left - 1) // 2)
    inset_y = min(inset, (bottom - top - 1) // 2)
    return left + inset_x, top + inset_y, right - inset_x, bottom - inset_y


def _absolute_geometry(width, height, x, y):
    # A leading '+' makes Tk measure from the left/top even for negative coordinates.
    return f'{width}x{height}+{x}+{y}'


class Popover(tk.Toplevel):
    def __init__(self, owner, title, subtitle='', icon='grid', width=480, *, compact=False, placement='auto',
                 scrollbar=True):
        self.owner = owner
        super().__init__(owner, bg=C['surface'])
        self.withdraw()
        self.overrideredirect(True)
        self.transient(owner)
        self.opened = False
        self._bindings = []
        self._focus_job = self._placement_job = None
        self._anchor = self._previous_focus = None
        self._fade_on_fit = False
        self._focus_entered = False
        self._scale = display_scale(self)
        self._width = width
        self._placement = placement
        self._vertical_padding = 9 if compact else 14
        self.shell = RoundedFrame(self, radius=13 if compact else 20,
                                  padding=(10 if compact else 16, self._vertical_padding))
        self.shell.pack(fill='both', expand=True)
        self.header = header = tk.Frame(self.shell.body, bg=C['surface'])
        header.pack(fill='x')
        if not compact:
            self.badge(header, icon).pack(side='left', padx=(0, self.px(10)))
        title_box = tk.Frame(header, bg=C['surface'])
        title_box.pack(side='left', fill='x', expand=True)
        self.title_label = label(title_box, title, size=11 if compact else 14, bold=True)
        self.title_label.pack(anchor='w')
        self.subtitle = label(title_box, subtitle, size=9, color=C['muted'])
        if not compact:
            self.subtitle.pack(anchor='w', pady=(self.px(2), 0))
        self.close_button = FlatButton(header, '', self.dismiss,
                                       icon='close', variant='ghost', width=30, height=30, font_size=10)
        self.close_button.pack(side='right', anchor='n')
        self.scroll = ScrollArea(self.shell.body, bg=C['surface'], scrollbar=scrollbar)
        self.scroll.pack(fill='both', expand=True, pady=(self.px(4 if compact else 14), 0))
        self.body = self.scroll.body
        self.bind('<Escape>', self.dismiss)
        self.bind('<FocusIn>', self._focus_entered_popup)
        self.bind('<FocusOut>', self._schedule_focus_check)
        self.bind('<Map>', self._schedule_fit)
        self.body.bind('<Configure>', self._schedule_fit, add='+')
        self.protocol('WM_DELETE_WINDOW', self.dismiss)

    def px(self, value):
        return round(value * self._scale)

    def badge(self, parent, icon):
        size = self.px(34)
        canvas = tk.Canvas(parent, width=size, height=size, bg=C['surface'], bd=0, highlightthickness=0)
        rounded(canvas, 1, 1, size - 1, size - 1, self.px(10), fill=C['tint'], outline='')
        _paint_button_icon(canvas, icon, self.px(7), self.px(7), self.px(20), C['accent'])
        return canvas

    def finish(self):
        self.scroll.bind_wheel(self.body)

    def open(self, anchor):
        if self.opened:
            self.dismiss()
            return
        if not self.owner.winfo_viewable():
            return
        owner_geometry = self._geometry_of_owner()
        bounds = _popover_bounds(owner_geometry, _monitor_work_area(self.owner), self.px(12))
        if bounds is None:
            return
        previous = getattr(self.owner, '_free_ai_popover', None)
        if previous is not None and previous is not self:
            previous.close()
        reopening = previous is self
        if reopening:
            stop_motion(self)
            self._hide()
        self._anchor = anchor
        if not reopening:
            self._previous_focus = self.owner.focus_get()
        left, top, right, bottom = bounds
        width = min(self.px(self._width), right - left)
        self._bounds = (left, top, right, bottom, width)
        self.attributes('-topmost', self.owner.attributes('-topmost'))
        self.opened = True
        self.owner._free_ai_popover = self
        self._owner_geometry = owner_geometry
        self._focus_entered = False
        self._fit()
        self._fade_on_fit = motion_enabled()
        window_alpha(self, 0.0 if self._fade_on_fit else 1.0)
        self.deiconify()
        self.scroll.canvas.yview_moveto(0)
        self._schedule_fit()
        for event, callback in (('<ButtonPress-1>', self._outside_click),
                                ('<Configure>', self._owner_changed),
                                ('<Unmap>', self._owner_changed),
                                ('<<FreeAITextSizeChanged>>', lambda event: self.close())):
            self._bindings.append((event, self.owner.bind(event, callback, add='+')))
        self.lift()
        self.close_button.focus_set()

    def _geometry_of_owner(self):
        return (self.owner.winfo_rootx(), self.owner.winfo_rooty(), self.owner.winfo_width(), self.owner.winfo_height())

    def _schedule_fit(self, event=None):
        if self.opened and self._placement_job is None:
            self._placement_job = self.after_idle(self._fit)

    def _chrome_height(self):
        # Use requested sizes, not transient WM/child heights while resize events settle.
        height = 2 * self.px(self._vertical_padding)
        for child in self.shell.body.pack_slaves():
            padding = child.pack_info().get('pady', 0)
            values = padding if isinstance(padding, (tuple, list)) else self.tk.splitlist(str(padding))
            values = tuple(int(value) for value in values)
            height += 2 * values[0] if len(values) == 1 else sum(values)
            if child is not self.scroll:
                height += child.winfo_reqheight()
        return height

    def _fit(self):
        self._placement_job = None
        if not self.opened:
            return
        left, top, right, bottom, width = self._bounds
        height = min(bottom - top, self._chrome_height() + self.body.winfo_reqheight())
        anchor_x = self._anchor.winfo_rootx()
        anchor_y = self._anchor.winfo_rooty()
        gap = self.px(8)
        beside = max(left, anchor_x + self._anchor.winfo_width() + gap) if self._placement == 'right' else None
        if beside is not None and beside + width <= right:
            x = beside
            y = max(top, min(anchor_y, bottom - height))
        else:
            x = min(max(left, anchor_x), right - width)
            above = anchor_y - height - gap
            below = anchor_y + self._anchor.winfo_height() + gap
            y = max(top, above if above >= top else min(below, bottom - height))
        geometry = _absolute_geometry(width, height, x, y)
        if geometry != self.geometry():
            self.geometry(geometry)
        if self._fade_on_fit:
            self._fade_on_fit = False
            fade_window(self, .62, 1.0)

    def _outside_click(self, event):
        if self.opened and event.widget is not self._anchor:
            self.close(fade=True)

    def _owner_changed(self, event):
        if event.widget is self.owner and (event.type == tk.EventType.Unmap or self._geometry_of_owner() != self._owner_geometry):
            self.close()

    def _schedule_focus_check(self, event):
        if self.opened and self._focus_entered and self._focus_job is None:
            self._focus_job = self.after_idle(self._check_focus)

    def _focus_entered_popup(self, _event):
        if self.opened:
            self._focus_entered = True

    def _check_focus(self, retry_empty=True):
        self._focus_job = None
        # Ttk creates combobox popdowns in Tcl, without a Python widget object.
        focus = str(self.tk.call('focus'))
        if focus in (str(self._anchor), str(self)) or focus.startswith(str(self) + '.'):
            return
        if self.opened:
            if not focus and retry_empty:
                # Windows may briefly report no focus while transferring between popovers.
                self._focus_job = self.after(40, self._check_focus, False)
                return
            self.close()

    def dismiss(self, event=None):
        if self.opened:
            self.close(restore_focus=True, fade=True)
        return 'break'

    def close(self, restore_focus=False, *, fade=False):
        fade = fade and self.opened and self.winfo_viewable() and not self._fade_on_fit
        self.opened = False
        self._fade_on_fit = False
        for name in ('_placement_job', '_focus_job'):
            job = getattr(self, name)
            if job is not None:
                self.after_cancel(job)
                setattr(self, name, None)
        for event, binding in self._bindings:
            self.owner.unbind(event, binding)
        self._bindings.clear()
        if restore_focus:
            focus = self._previous_focus
            if focus is None or not focus.winfo_exists():
                focus = self._anchor
            if focus is not None and focus.winfo_exists():
                focus.focus_set()
        if fade:
            fade_window(self, None, .24, duration=110, finish=self._hide)
        else:
            stop_motion(self)
            self._hide()
        return 'break'

    def _hide(self):
        if getattr(self.owner, '_free_ai_popover', None) is self:
            self.owner._free_ai_popover = None
        self.withdraw()

    def destroy(self):
        self.close()
        super().destroy()
