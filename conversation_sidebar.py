"""Client navigation and grouped conversation history."""
from datetime import datetime
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import ttk

from conversation_popovers import ActionOption
from keyboard_shortcuts import is_ime_event
from ui_kit import COLORS as C, FlatButton, ScrollArea, label, ui_font
from ui_popover import Popover
from ui_vectors import brand_image, disc_image, icon_image


ACTIVITY_VIEW_KEY = 'client_sidebar_activity_view'


def _activity_date(updated, today):
    try:
        stamp = datetime.fromisoformat(updated)
        day = (stamp.astimezone() if stamp.tzinfo else stamp).date()
    except (TypeError, ValueError, OSError, OverflowError):
        return None, '时间未记录'
    days_ago = (today - day).days
    if days_ago == 0:
        title = '今天'
    elif days_ago == 1:
        title = '昨天'
    elif 2 <= days_ago <= 6:
        title = ('星期一', '星期二', '星期三', '星期四', '星期五', '星期六', '星期日')[day.weekday()]
    else:
        title = (f'{day.year}年' if day.year != today.year else '') + f'{day.month}月{day.day}日'
    return day, title


def _fitting_prefix(text, width, font):
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if font.measure(text[:middle]) <= width:
            low = middle
        else:
            high = middle - 1
    return low


def _clip(text, width, font):
    if font.measure(text) <= width:
        return text
    remaining = width - font.measure('…')
    return text[:_fitting_prefix(text, remaining, font)].rstrip() + '…' if remaining >= 0 else ''


class _ChatRow(FlatButton):
    def __init__(self, parent, title, choose, actions, *, height=34):
        self.actions = actions
        self.unread = False
        super().__init__(parent, title, choose, icon='file', variant='ghost',
                         anchor='w', height=height, font_size=10, radius=9)
        self.bind('<Button-3>', self._open_actions)
        self.bind('<Shift-F10>', self._open_actions)

    def _open_actions(self, event):
        self.actions(self)
        return 'break'

    def _actions_start(self, width):
        return width - round(32 * self._display_scale)

    def _activate(self, event):
        if event.num == 1 and event.x >= self._actions_start(self.winfo_width()):
            return self._open_actions(event)
        return super()._activate(event)

    def _draw_icon_content(self, width, height, color):
        super()._draw_icon_content(self._content_end(width), height, color)
        self._draw_actions(width, height / 2, color)

    def _content_end(self, width):
        end = self._actions_start(width)
        return end - round(13 * self._display_scale) if self.unread else end

    def _draw_actions(self, width, y, color):
        if self.unread:
            size = round(7 * self._display_scale)
            x = self._actions_start(width) - round(6 * self._display_scale)
            self.create_image(x, y, image=disc_image(self, size, size, C['accent']),
                              tags='unread-dot')
        if self.hovered or self.focus_get() == self or self.variant == 'selected':
            size = round(16 * self._display_scale)
            self.create_image((self._actions_start(width) + width) / 2, y,
                              image=icon_image(self, 'more', size, color))


class _ActivityChatRow(_ChatRow):
    def __init__(self, parent, title, choose, actions, *, workspace, excerpt, running):
        self.workspace, self.excerpt, self.running = workspace, excerpt, running
        self._detail_font = ui_font(parent, 9)
        super().__init__(parent, title, choose, actions, height=64 if excerpt else 42)

    def _requested_size(self):
        width, height = super()._requested_size()
        lines = self._font.metrics('linespace') + self._detail_font.metrics('linespace') * (2 if self.excerpt else 0)
        return width, max(height, lines + round(15 * self._display_scale))

    def _draw_icon_content(self, width, height, color):
        scale = self._display_scale
        left, gap = round(10 * scale), round(7 * scale)
        end = self._content_end(width)
        usable = end - left
        if usable <= 0:
            return
        title_height = self._font.metrics('linespace')
        y = round(8 * scale) if self.excerpt else max(0, (height - title_height) / 2)
        detail_width = usable // 3
        detail = self.workspace
        if self.running:
            detail = f'{self.workspace} · 进行中' if self.workspace else '进行中'
            if self._detail_font.measure(detail) > detail_width:
                detail = '进行中'
        meta = _clip(detail, detail_width, self._detail_font)
        if meta:
            self.create_text(end, y, text=meta, anchor='ne', font=self._detail_font,
                             fill=C['accent'] if self.running else C['muted'])
        title_width = usable - (self._detail_font.measure(meta) + gap if meta else 0)
        self.create_text(left, y, text=_clip(self.value, title_width, self._font), anchor='nw', font=self._font, fill=color)
        if self.excerpt:
            available = width - left * 2
            index = _fitting_prefix(self.excerpt, available, self._detail_font)
            while 1 < index < len(self.excerpt) and self.excerpt[index] in '，。！？、；：,.!?)]」』】':
                index -= 1
            first = self.excerpt[:index].rstrip()
            second = _clip(self.excerpt[index:].lstrip(), available, self._detail_font)
            self.create_text(left, y + title_height + round(2 * scale), text='\n'.join(filter(None, (first, second))),
                             anchor='nw', font=self._detail_font, fill=C['muted'])
        self._draw_actions(width, y + title_height / 2, color)

    def _actions_start(self, width):
        return width - round(30 * self._display_scale)

    def _activate(self, event):
        top = self._font.metrics('linespace') + round(12 * self._display_scale)
        if event.num == 1 and event.y > top:
            return FlatButton._activate(self, event)
        return super()._activate(event)


class ConversationSidebar(tk.Frame):
    def __init__(self, app):
        self.app = app
        px = self.px = app.px
        super().__init__(app.root, bg=C['side'], width=px(226))
        self.pack_propagate(False)
        tk.Frame(self, bg=C['card_border'], width=px(1)).pack(side='right', fill='y')
        brand = tk.Frame(self, bg=C['side'])
        brand.pack(fill='x', padx=px(8), pady=(px(12), px(9)))
        actions = tk.Frame(self, bg=C['side'])
        actions.pack(fill='x', padx=px(10))
        self.search_button = FlatButton(actions, '', app.search_sessions, icon='search',
                                        variant='ghost', width=34, height=34, font_size=10)
        self.search_button.pack(side='right')
        self.activity_button = FlatButton(actions, '', app.toggle_activity_view, icon='activity',
                                          variant='ghost', width=34, height=34, radius=17, font_size=10)
        self.activity_button.pack(side='right', padx=(0, px(2)))
        self._activity_hint = label(self, size=9, color=C['text'], padx=px(8), pady=px(4))
        self._activity_hint.configure(bg=C['surface'])
        for show, hide in (('<Enter>', '<Leave>'), ('<FocusIn>', '<FocusOut>')):
            self.activity_button.bind(show, self._show_activity_hint, add='+')
            self.activity_button.bind(hide, lambda event: self._activity_hint.place_forget(), add='+')
        label(brand, image=brand_image(brand, px(24))).pack(side='left', padx=(px(2), 0))
        self.mode_button = FlatButton(brand, 'Free AI', app.show_workspace_modes, icon='chevron_down',
                                      icon_side='right', variant='ghost', height=36, font_size=12, radius=9)
        self.mode_button.pack(side='left')

        self.new_chat_button = FlatButton(actions, '新对话', app.new_conversation,
            icon='plus', variant='secondary', anchor='w', height=36, font_size=11, radius=9)
        self.new_chat_button.pack(side='left', fill='x', expand=True, padx=(0, px(4)))
        self.history = ScrollArea(self, bg=C['side'], scrollbar=True)
        self.history.pack(fill='both', expand=True, padx=(px(10), px(5)), pady=(px(8), px(8)))
        self.rows = {}
        self.project_headers = {}
        self.section_headers = {}
        self._groups = {}
        self._row_groups = {}
        self._collapsed_by_ai = {}
        self._archived = ()
        self._rendered = None
        self._active = None
        self._pinned = set()
        self.activity_view = app.sessions.get(ACTIVITY_VIEW_KEY, False) is True
        self._scroll_positions = {}
        self.activity_button.configure(variant='selected' if self.activity_view else 'ghost')

    def _show_activity_hint(self, _event):
        button = self.activity_button
        shortcut = self.app.shortcut_keys['activity_view']
        self._activity_hint.configure(text=f'活动视图  ·  {shortcut}')
        self._activity_hint.place(relx=1, x=-self.px(9), anchor='ne',
                                  y=button.master.winfo_y() + button.winfo_y() + button.winfo_height() + self.px(4))
        self._activity_hint.lift()

    def toggle_activity(self):
        self.activity_view = not self.activity_view
        self.activity_button.configure(variant='selected' if self.activity_view else 'ghost')
        self._activity_hint.place_forget()
        try:
            self.app.sessions.set(ACTIVITY_VIEW_KEY, self.activity_view)
        except (OSError, sqlite3.Error):
            self.app.status.set('活动视图偏好未能保存。')
        self.app.refresh_recent()

    @property
    def _collapsed(self):
        return self._collapsed_by_ai.setdefault(self.app.ai_id, {'archived'})

    def refresh(self, rows, archived=()):
        active = self.app.session_id
        self._archived = tuple(archived)
        view = (self.app.ai_id, self.activity_view)
        unread_ids = self.app._unread_sessions
        unread = set(unread_ids)
        running, today = None, None
        if self.activity_view:
            rows = self.app.sessions.activity_rows(self.app.ai_id, active_id=active)
            running = active if self.app._conversation_task_running() else None
            today = datetime.now().astimezone().date()
        self._pinned = {row[0] for row in rows if row[3]}
        unread_priority = tuple(identity for identity in unread_ids
                                if identity != running and identity not in self._pinned) if self.activity_view else ()
        rendered = (view, tuple(rows), self._archived if not self.activity_view else (), running, today, unread_priority)
        if rendered != self._rendered:
            if self._rendered is not None:
                self._scroll_positions[self._rendered[0]] = self.history.canvas.yview()[0]
            first = self._scroll_positions.get(view, 0)
            self._rendered = rendered
            self._rebuild(rows, running=running, today=today, unread_priority=unread_priority)
            self.history.canvas.yview_moveto(first)
            rebuild = True
        else:
            rebuild = False
        if active != self._active or rebuild:
            previous, self._active = self._active, active
            if not rebuild and previous in self.rows:
                self.rows[previous].configure(variant='ghost')
            if active in self.rows:
                self.rows[active].configure(variant='selected')
                if active != previous:
                    for key in self._row_groups[active]:
                        if key in self._collapsed:
                            self._toggle_group(key)
        for identity, row in self.rows.items():
            marked = identity in unread and self._row_groups[identity][0] != 'archived'
            if marked != row.unread:
                row.unread = marked
                row.draw()

    def _rebuild(self, rows, *, running=None, today=None, unread_priority=()):
        for child in self.history.body.winfo_children():
            child.destroy()
        self.rows.clear()
        self.project_headers.clear()
        self.section_headers.clear()
        self._groups.clear()
        self._row_groups.clear()
        if self.activity_view:
            self._build_activity(rows, running, today, unread_priority)
            self.history.bind_wheel(self.history.body)
            return
        pinned, recent, projects = [], [], {}
        for identity, title, workspace, pin in rows:
            if pin:
                pinned.append((identity, title))
            elif workspace:
                projects.setdefault(workspace, []).append((identity, title))
            else:
                recent.append((identity, title))
        if pinned:
            group = self._make_group(self.history.body, 'pinned', '置顶')
            self._add_rows(group, pinned, ('pinned',))
        if projects:
            group = self._make_group(self.history.body, 'projects', '项目')
            for workspace, chats in projects.items():
                key = ('workspace', workspace)
                project = self._make_group(group, key, Path(workspace).name or workspace)
                self._add_rows(project, chats, ('projects', key))
        if recent:
            group = self._make_group(self.history.body, 'recent', '最近对话')
            self._add_rows(group, recent, ('recent',))
        if self._archived:
            self._make_group(self.history.body, 'archived', '已归档')
        if not rows and not self._archived:
            label(self.history.body, '暂无对话', size=10, color=C['muted']).pack(
                anchor='w', padx=self.px(12), pady=self.px(6))
        self.history.bind_wheel(self.history.body)

    def _build_activity(self, rows, running, today, unread_priority):
        groups = {}
        priority = []
        unread_rows = dict.fromkeys(unread_priority)
        for row in rows:
            identity, _, _, pinned, updated, _ = row
            if identity == running:
                priority.insert(0, row)
            elif pinned:
                priority.append(row)
            elif identity in unread_rows:
                unread_rows[identity] = row
            else:
                groups.setdefault(_activity_date(updated, today), []).append(row)
        priority.extend(row for row in unread_rows.values() if row is not None)
        if priority:
            self._activity_group('activity-priority', '优先事项', priority, running)
        for (day, title), items in groups.items():
            self._activity_group(f'activity-date:{day}', title, items, running)
        if not rows:
            label(self.history.body, '暂无活动', size=10, color=C['muted']).pack(
                anchor='w', padx=self.px(12), pady=self.px(6))

    def _activity_group(self, key, title, items, running):
        group = tk.Frame(self.history.body, bg=C['side'])
        group.pack(fill='x', pady=(0, self.px(11)))
        heading = label(group, title, size=9, bold=True, color=C['muted'])
        heading.pack(anchor='w', padx=self.px(10), pady=(self.px(5), self.px(5)))
        self.section_headers[key] = heading
        for identity, title, workspace, _, _, excerpt in items:
            row = _ActivityChatRow(group, title, lambda item=identity: self.app.choose_session(item),
                                   lambda anchor, item=identity: self.show_chat_actions(anchor, item),
                                   workspace=(Path(workspace).name or workspace) if workspace else '',
                                   excerpt=excerpt, running=identity == running)
            row.pack(fill='x', pady=(0, self.px(3)))
            row.bind('<FocusIn>', self._reveal_focus, add='+')
            self.rows[identity] = row
            self._row_groups[identity] = (key,)

    def _make_group(self, parent, key, title):
        project = isinstance(key, tuple)
        item = tk.Frame(parent, bg=C['side'])
        item.pack(fill='x', pady=(0, self.px(3 if project else 8)))
        header = FlatButton(item, title, lambda: self._toggle_group(key),
            icon='folder' if project else 'chevron_down', variant='ghost',
            anchor='w', height=31, font_size=10 if project else 9, radius=8)
        header.pack(fill='x')
        header.bind('<FocusIn>', self._reveal_focus, add='+')
        content = tk.Frame(item, bg=C['side'])
        self._groups[key] = (header, content)
        if project:
            self.project_headers[key[1]] = header
        else:
            self.section_headers[key] = header
        self._layout_group(key)
        return content

    def _layout_group(self, key):
        header, content = self._groups[key]
        collapsed = key in self._collapsed
        if collapsed:
            content.pack_forget()
        else:
            if key == 'archived' and not content.winfo_children():
                self._add_rows(content, [(identity, title) for identity, title, _, _ in self._archived], (key,))
                self.history.bind_wheel(content)
            content.pack(fill='x', padx=(self.px(9 if isinstance(key, tuple) else 3), 0))
        if isinstance(key, tuple):
            icon = 'folder' if collapsed else 'folder_open'
        else:
            icon = 'chevron_right' if collapsed else 'chevron_down'
        if header.icon != icon:
            header.configure(icon=icon)

    def _toggle_group(self, key):
        if key in self._collapsed:
            self._collapsed.remove(key)
        else:
            self._collapsed.add(key)
        self._layout_group(key)

    def _add_rows(self, group, chats, keys):
        for identity, title in chats:
            row = _ChatRow(group, title, lambda item=identity: self.app.choose_session(item),
                           lambda anchor, item=identity: self.show_chat_actions(anchor, item))
            if identity == self.app.session_id:
                row.configure(variant='selected')
            row.pack(fill='x', pady=(0, self.px(1)))
            row.bind('<FocusIn>', self._reveal_focus, add='+')
            self.rows[identity] = row
            self._row_groups[identity] = keys

    def _reveal_focus(self, event):
        canvas = self.history.canvas
        top = event.widget.winfo_rooty() - self.history.body.winfo_rooty()
        bottom = top + event.widget.winfo_height()
        shown = canvas.canvasy(0)
        height = canvas.winfo_height()
        if top < shown or bottom > shown + height:
            target = top if top < shown else bottom - height
            canvas.yview_moveto(target / max(1, self.history.body.winfo_reqheight()))

    def show_chat_actions(self, row, identity):
        return self.app._show_conversation_popover(row, '对话操作', self._chat_actions,
            build_args=(identity,), width=220, compact=True)

    def _chat_actions(self, app, identity):
        group = self._row_groups[identity][0]
        actions = [ActionOption('rename', '重命名', '', 'edit', lambda: self._rename_chat(identity))]
        if group == 'archived':
            actions.append(ActionOption('restore', '恢复对话', '', 'refresh',
                                        lambda: self._set_archive(identity, False)))
        else:
            pinned = identity in self._pinned
            unread = identity in app._unread_sessions
            actions.extend((ActionOption('pin', '取消置顶' if pinned else '置顶对话', '', 'pin',
                                         lambda: self._set_pin(identity, not pinned)),
                            ActionOption('unread', '标为已读' if unread else '标为未读', '',
                                         'check' if unread else 'eye', lambda: self._set_unread(identity, not unread)),
                            ActionOption('archive', '归档对话', '', 'archive',
                                         lambda: self._set_archive(identity, True))))
        return (('', actions),)

    def _rename_chat(self, identity):
        row = self.rows.get(identity)
        if row is None:
            return
        app = self.app
        owner = app.ai_id
        previous = getattr(app, '_conversation_popover', None)
        if previous is not None:
            previous[2].destroy()
        panel = _RenameConversation(app.root, row.cget('text'),
            lambda title: app.sessions.rename_session(identity, title, agent_id=owner),
            lambda: self._refresh_chat(identity))
        app._conversation_popover = (row, None, panel)
        panel.open(row)
        return panel

    def _set_archive(self, identity, archived):
        try:
            self.app.sessions.set_session_archived(identity, archived, agent_id=self.app.ai_id)
        except (OSError, sqlite3.Error, ValueError):
            self.app.status.set('未能更新归档状态，请重试。')
            return
        if archived:
            self.app.refresh_recent()
            self.section_headers.get('archived', self.search_button).focus_set()
        else:
            self._refresh_chat(identity)

    def _set_pin(self, identity, pinned):
        try:
            self.app.sessions.set_session_pinned(identity, pinned, agent_id=self.app.ai_id)
        except (OSError, sqlite3.Error, ValueError):
            self.app.status.set('未能保存置顶状态，请重试。')
            return
        self._refresh_chat(identity)

    def _set_unread(self, identity, unread):
        previous = self.rows.get(identity)
        if self.app.set_chat_unread(identity, unread):
            row = self.rows.get(identity)
            if row is not previous:
                (row or self.search_button).focus_set()

    def _refresh_chat(self, identity):
        self.app.refresh_recent()
        row = self.rows.get(identity)
        if row is None:
            self.search_button.focus_set()
            return
        for key in self._row_groups[identity]:
            if key in self._collapsed:
                self._toggle_group(key)
        row.focus_set()


class _RenameConversation(Popover):
    def __init__(self, owner, title, save_title, saved):
        super().__init__(owner, '重命名对话', width=330, compact=True)
        self._save_title, self._saved = save_title, saved
        self.title_var = tk.StringVar(self, value=title)
        self.entry = ttk.Entry(self.body, textvariable=self.title_var, font=ui_font(self, 11))
        self.entry.pack(fill='x', pady=(0, self.px(8)))
        self.entry.bind('<Return>', self._save)
        self.entry.bind('<KP_Enter>', self._save)
        self.error = label(self.body, size=9, color=C['muted'], justify='left', anchor='w',
                           wraplength=self.px(260))
        self.save_button = FlatButton(self.body, '保存', self._save, icon='check',
                                      variant='primary', height=31, font_size=10)
        self.save_button.pack(anchor='e')
        self.finish()

    def open(self, anchor):
        super().open(anchor)
        if self.opened:
            self.entry.focus_set()
            self.entry.selection_range(0, 'end')

    def dismiss(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        return super().dismiss(event)

    def _save(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        if not self.opened:
            return 'break'
        try:
            self._save_title(self.title_var.get())
        except ValueError as error:
            self.error.configure(text=str(error))
        except (OSError, sqlite3.Error):
            self.error.configure(text='未能保存名称，请重试。')
        else:
            self.close()
            self._saved()
            return 'break'
        self.error.pack(fill='x', before=self.save_button, pady=(0, self.px(6)))
        self.entry.focus_set()
        return 'break'
