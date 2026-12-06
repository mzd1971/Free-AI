"""Compact navigation and memory use for the left edge of the client."""

from math import cos, radians, sin
import tkinter as tk

from ui_kit import COLORS as C, FlatButton, RoundedFrame, label, ui_font
from ui_vectors import _css_color, _svg_photo


_ITEMS = (
    ('home', '主页', 'home'),
    ('files', '资料', 'folder'),
    ('tasks', '任务', 'checklist'),
    ('plugins', '插件', 'sparkle'),
    ('studio', '智能体工作台', 'grid'),
    ('more', '更多操作', 'more'),
)


def _usage_percent(usage):
    if not isinstance(usage, dict):
        return None
    used, limit = usage.get('used'), usage.get('limit')
    if type(used) is int and type(limit) is int and 0 <= used < 2**64 and 0 < limit < 2**64:
        return 100 * used / limit
    return None


def _ring_image(widget, size, extent):
    track = _css_color(widget, C['line'])
    accent = _css_color(widget, C['accent'])
    circle = '<circle cx="16" cy="16" r="14"'
    progress = ''
    if extent == 360:
        progress = f'{circle} stroke="{accent}"/>'
    elif extent:
        angle = radians(extent)
        x, y = 16 + 14 * sin(angle), 16 - 14 * cos(angle)
        progress = (f'<path d="M 16 2 A 14 14 0 {int(extent > 180)} 1 {x:.3f} {y:.3f}" '
                    f'stroke="{accent}" stroke-linecap="round"/>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
           f'viewBox="0 0 32 32" fill="none" stroke-width="2">'
           f'{circle} stroke="{track}"/>{progress}</svg>')
    return _svg_photo(widget, ('sidebar-usage', size, extent, track, accent), svg)


class _UsageButton(FlatButton):
    def __init__(self, parent, command):
        self.percent = None
        super().__init__(parent, '', command, variant='ghost', width=40, height=40,
                         max_width=40, radius=10, font_size=8)

    def set_percent(self, percent):
        visual = None if percent is None else round(percent, 1)
        if visual != self.percent:
            self.percent = visual
            self.draw()

    def draw(self, event=None):
        super().draw(event)
        size = min(self.winfo_width(), self.winfo_height()) - round(8 * self._display_scale)
        if size < 12:
            return
        percent = self.percent
        caption = '—'
        extent = 0
        if percent is not None:
            extent = min(360, max(1 if percent else 0, round(3.6 * percent)))
            if 0 < percent < 1:
                caption = '<1%'
            elif percent > 100:
                caption = '>100%'
            else:
                caption = f'{percent:.0f}%'

        x, y = self.winfo_width() / 2, self.winfo_height() / 2
        self.create_image(x, y, image=_ring_image(self, size, extent), tags='usage-ring')
        font = self._font
        if font.measure(caption) > size * .69:
            font = ui_font(self, 6)
        self.create_text(x, y, text=caption, font=font,
                         fill=C['text'] if percent is not None else C['muted'], tags='usage-caption')


class SidebarRail(tk.Frame):
    """A rail of keyboard-accessible shortcuts beside the conversation sidebar."""

    def __init__(self, parent, *, commands, show_usage, px):
        super().__init__(parent, bg=C['side'], bd=0, highlightthickness=0)
        self._px = px
        self._tip_job = self._tip_anchor = None
        self._owner = self.winfo_toplevel()
        self._tip = RoundedFrame(self._owner, radius=8, padding=(8, 5))
        self._tip_text = label(self._tip.body, size=10, anchor='w')
        self._tip_text.pack()
        self._tip_titles = {}
        self._active = None
        self.buttons = {}

        tk.Frame(self, width=max(1, px(1)), bg=C['card_border']).pack(side='right', fill='y')
        navigation = tk.Frame(self, bg=C['side'])
        navigation.pack(fill='x', pady=(px(9), 0))
        for key, title, icon in _ITEMS:
            button = FlatButton(navigation, '', self._action(commands[key]), icon=icon, variant='ghost',
                                width=40, height=40, max_width=40, radius=10, font_size=10)
            button.pack(padx=px(6), pady=(0, px(3)))
            self.buttons[key] = button
            self._bind_tip(button, title)

        self.usage_button = _UsageButton(self, self._action(show_usage))
        self.usage_button.pack(side='bottom', padx=px(6), pady=(px(3), px(9)))
        self._bind_tip(self.usage_button, '内存缓存 · 暂无比例')
        self.set_active('home')
        self.bind('<Unmap>', self._hide_tip, add='+')
        self.bind('<Destroy>', self._hide_tip, add='+')

    def set_active(self, key):
        previous = self._active
        self._active = key if key in self.buttons else None
        if previous != self._active:
            if previous is not None:
                self.buttons[previous].configure(variant='ghost')
            if self._active is not None:
                self.buttons[self._active].configure(variant='selected')

    def set_usage(self, usage):
        percent = _usage_percent(usage)
        self.usage_button.set_percent(percent)
        message = '内存缓存 · 暂无比例' if percent is None else f'内存缓存 · {percent:,.1f}%'
        self._tip_titles[self.usage_button] = message
        if self._tip_anchor is self.usage_button and self._tip.winfo_manager():
            self._tip_text.configure(text=message)

    def _action(self, command):
        def invoke():
            self._hide_tip()
            return command()
        return invoke

    def _bind_tip(self, button, title):
        self._tip_titles[button] = title
        for event in ('<Enter>', '<FocusIn>'):
            button.bind(event, lambda _event, anchor=button: self._queue_tip(anchor), add='+')
        for event in ('<Leave>', '<FocusOut>', '<Unmap>'):
            button.bind(event, self._hide_tip, add='+')

    def _queue_tip(self, anchor):
        if anchor is self._tip_anchor:
            return
        self._hide_tip()
        self._tip_anchor = anchor
        self._tip_job = self.after(450, self._show_tip)

    def _show_tip(self):
        self._tip_job = None
        anchor = self._tip_anchor
        if anchor is None or not anchor.winfo_viewable():
            return
        self._tip_text.configure(text=self._tip_titles[anchor])
        owner = self._owner
        x = anchor.winfo_rootx() - owner.winfo_rootx() + anchor.winfo_width() + self._px(6)
        height = self._tip_text.winfo_reqheight() + self._px(10)
        y = anchor.winfo_rooty() - owner.winfo_rooty() + (anchor.winfo_height() - height) // 2
        self._tip.place(x=x, y=max(0, min(y, owner.winfo_height() - height)))
        self._tip.lift()

    def _hide_tip(self, _event=None):
        if self._tip_job is not None:
            self.after_cancel(self._tip_job)
            self._tip_job = None
        self._tip_anchor = None
        if self._tip.winfo_exists():
            self._tip.place_forget()
