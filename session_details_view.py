"""Compact groups of recorded outputs and activity for the current conversation."""

import tkinter as tk

from ui_kit import COLORS as C, FlatButton, display_scale, label, ui_font


_HEADINGS = {'deliverables': '交付文件', 'subagents': '子智能体', 'files': '文件与图片', 'sources': '网页来源'}
_PREVIEW_ROWS = 3
_PAGE_ROWS = 6


def _caption(row):
    return row['title'], row.get('description', ''), row.get('icon') or 'file'


class _DetailButton(FlatButton):
    def __init__(self, parent, caption, command):
        title, self.description, icon = caption
        self._description_font = ui_font(parent, 9)
        super().__init__(parent, title, command, icon=icon, variant='ghost', anchor='w',
                         width=32, max_width=252, radius=8, height=30, font_size=10)

    def set_caption(self, caption):
        title, description, icon = caption
        if (self.value, self.description, self.icon) != caption:
            self.description = description
            self.configure(text=title, icon=icon)

    def _requested_size(self):
        width, height = super()._requested_size()
        if self.description:
            height = max(height, self._font.metrics('linespace') + self._description_font.metrics('linespace')
                         + round(10 * self._display_scale))
        return width, height

    def _draw_icon_content(self, width, height, color):
        if not self.description:
            super()._draw_icon_content(width, height, color)
            return
        scale = self._display_scale
        title_height = self._font.metrics('linespace')
        description_height = self._description_font.metrics('linespace')
        gap = round(2 * scale)
        top = max(0, (height - title_height - description_height - gap) / 2)
        main_height = title_height + 2 * top
        super()._draw_icon_content(width, main_height, color)

        inset = round(8 * scale)
        size = min(self._icon_size(), width - inset, main_height - inset)
        if size <= 0:
            return
        padding = min(round(12 * scale), (width - size) / 2)
        x = padding + size + round(self._ICON_GAP * scale)
        available = width - x - padding
        text = self.description
        text_width = self._description_font.measure(text)
        if text_width > available:
            if self._description_font.measure('…') > available:
                return
            text = text[:int(len(text) * available / text_width)]
            while text and self._description_font.measure(text + '…') > available:
                text = text[:-1]
            text += '…'
        y = top + title_height + gap + description_height / 2
        self.create_text(x, y, text=text, anchor='w', font=self._description_font, fill=C['muted'])


class SessionDetailsSections(tk.Frame):
    """Render the nonempty groups, reusing buttons as the conversation updates."""

    def __init__(self, parent, open_row, bind_wheel, on_layout, *, add_files):
        super().__init__(parent, bg=parent.cget('bg'))
        self._open_row = open_row
        self._bind_wheel = bind_wheel
        self._on_layout = on_layout
        self._session_id = None
        self._items = {group: () for group in _HEADINGS}
        self._limits = dict.fromkeys(_HEADINGS, _PREVIEW_ROWS)
        self._frames = {}
        self._rows = {}
        self._footers = {}
        self.item_buttons = {}
        self.more_buttons = {}
        self.collapse_buttons = {}
        self.columnconfigure(0, weight=1)
        scale = display_scale(self)
        for index, (group, heading) in enumerate(_HEADINGS.items()):
            section = self._frames[group] = tk.Frame(self, bg=self.cget('bg'))
            section.grid(row=index, column=0, sticky='ew', pady=(round(8 * scale), round(2 * scale)))
            if group != 'files':
                section.grid_remove()
            tk.Frame(section, bg=C['line'], height=max(1, round(scale))).pack(fill='x', pady=(0, round(8 * scale)))
            header = tk.Frame(section, bg=self.cget('bg'))
            header.pack(fill='x', pady=(0, round(3 * scale)))
            if group == 'files':
                FlatButton(header, '添加', add_files, icon='plus', variant='ghost',
                           height=26, font_size=9).pack(side='right')
            label(header, heading, size=10, color=C['muted'], anchor='w').pack(side='left', fill='x', expand=True)
            rows = self._rows[group] = tk.Frame(section, bg=self.cget('bg'))
            rows.pack(fill='x')
            footer = self._footers[group] = tk.Frame(section, bg=self.cget('bg'))
            self.item_buttons[group] = []
            self.more_buttons[group] = FlatButton(footer, '', lambda key=group: self._show_more(key),
                                                  icon='chevron_down', icon_side='right', variant='ghost',
                                                  height=26, font_size=9)
            self.collapse_buttons[group] = FlatButton(footer, '收起', lambda key=group: self._collapse(key),
                                                      variant='ghost', width=36, height=26, font_size=9)
        self._bind_wheel(self)

    def refresh(self, groups, session_id):
        switched = session_id != self._session_id
        if switched:
            self._session_id = session_id
            self._limits = dict.fromkeys(_HEADINGS, _PREVIEW_ROWS)
        changed = False
        for group in _HEADINGS:
            items = tuple(groups.get(group, ()))
            if not switched and items == self._items[group]:
                continue
            self._items[group] = items
            self._render(group)
            changed = True
        if changed:
            self._on_layout()

    def _show_more(self, group):
        self._limits[group] += _PAGE_ROWS
        self._render(group)
        self._on_layout()

    def _collapse(self, group):
        self._limits[group] = _PREVIEW_ROWS
        self._render(group)
        self._on_layout()

    def _open_at(self, group, index):
        return self._open_row(group, self._items[group][index], self.item_buttons[group][index])

    def _render(self, group):
        items = self._items[group]
        visible = min(len(items), self._limits[group])
        buttons = self.item_buttons[group]
        for button in buttons[visible:]:
            button.destroy()
        del buttons[visible:]
        for index, item in enumerate(items[:visible]):
            caption = _caption(item)
            state = 'disabled' if group == 'subagents' and item.get('turn') is None else 'normal'
            if index < len(buttons):
                buttons[index].set_caption(caption)
                if buttons[index].cget('state') != state:
                    buttons[index].configure(state=state)
                continue
            button = _DetailButton(self._rows[group], caption, lambda pos=index: self._open_at(group, pos))
            if state == 'disabled':
                button.configure(state=state)
            button.pack(fill='x')
            self._bind_wheel(button)
            buttons.append(button)

        section, footer = self._frames[group], self._footers[group]
        if visible or group == 'files':
            section.grid()
        else:
            section.grid_remove()
        remaining = len(items) - visible
        more, collapse = self.more_buttons[group], self.collapse_buttons[group]
        if remaining:
            caption = f'再显示 {min(remaining, _PAGE_ROWS)} 条'
            if more.cget('text') != caption:
                more.configure(text=caption)
            if not more.winfo_manager():
                more.pack(side='left', before=collapse if collapse.winfo_manager() else None)
        else:
            more.pack_forget()
        if visible > _PREVIEW_ROWS:
            collapse.pack(side='left')
        else:
            collapse.pack_forget()
        if remaining or visible > _PREVIEW_ROWS:
            footer.pack(fill='x')
        else:
            footer.pack_forget()
