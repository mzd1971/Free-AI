"""Choose and name persistent AI individuals from settings."""
import tkinter as tk
from collections import Counter
from tkinter import ttk

from conversation_popovers import ActionOption, ActionRow
from ui_kit import COLORS as C, FlatButton, label, ui_font
from ui_popover import Popover


class AIIdentityPanel(Popover):
    def __init__(self, app):
        super().__init__(app.root, '我的 AI', icon='memory', width=420)
        self.app = app
        self.editing_id = app.ai_id
        self.browse = tk.Frame(self.body, bg=C['surface'])
        self.rows = tk.Frame(self.browse, bg=C['surface'])
        self.rows.pack(fill='x')
        actions = tk.Frame(self.browse, bg=C['surface'])
        actions.pack(fill='x', pady=(self.px(9), 0))
        self.new_button = FlatButton(actions, '新建', self.new_identity, icon='plus', variant='secondary', height=34)
        self.new_button.pack(side='left')
        self.light_button = FlatButton(actions, '光照实验', self.open_light_experiment, variant='ghost', height=34)
        self.light_button.pack(side='left', padx=(self.px(5), 0))
        self.migration_button = FlatButton(actions, '迁移 AI', self.open_migration, icon='file',
                                           variant='ghost', height=34)
        self.migration_button.pack(side='right')
        self.edit_button = FlatButton(actions, '编辑', self.edit_current, icon='edit', variant='ghost', height=34)
        self.edit_button.pack(side='right')
        self.editor = tk.Frame(self.body, bg=C['surface'])
        title_row = tk.Frame(self.editor, bg=C['surface'])
        title_row.pack(fill='x', pady=(0, self.px(12)))
        FlatButton(title_row, '返回', self.show_identities, icon='arrow_left', variant='ghost',
                   height=28, font_size=10).pack(side='left')
        self.editor_title = label(title_row, '身份资料', size=12, bold=True)
        self.editor_title.pack(side='left', padx=self.px(8))
        label(self.editor, '名字', size=10).pack(anchor='w')
        self.name = tk.StringVar(self)
        self.name_input = ttk.Entry(self.editor, textvariable=self.name, font=ui_font(self, 11))
        self.name_input.pack(fill='x', pady=(self.px(5), self.px(10)))
        label(self.editor, '交流方式（可选）', size=10).pack(anchor='w')
        self.description = tk.Text(self.editor, height=4, width=1, wrap='word', bd=0, padx=9, pady=8,
            font=ui_font(self, 10), bg=C['input'], fg=C['text'], insertbackground=C['text'], undo=True)
        self.description.pack(fill='x', pady=(self.px(5), self.px(8)))
        self.save_button = FlatButton(self.editor, '保存', self.save, icon='check', variant='primary', height=36)
        self.save_button.pack(anchor='e')
        self.notice = tk.StringVar(self)
        self.notice_line = self.wrapped(textvariable=self.notice, color=C['accent'])
        self.notice.trace_add('write', self.show_notice)
        self.refresh()
        self.show_identities()

    def wrapped(self, text='', color=None, **kwargs):
        item = label(self.body, text, size=9, color=color or C['muted'], justify='left', anchor='w', wraplength=400, **kwargs)
        item.bind('<Configure>', lambda event: item.configure(wraplength=max(100, event.width - 8)))
        return item

    def refresh(self):
        for widget in self.rows.winfo_children():
            widget.destroy()
        profiles = self.app.sessions.ai_profiles()
        names = Counter(profile['name'] for profile in profiles)
        for profile in profiles:
            current = profile['id'] == self.app.ai_id
            caption = f"{profile['created'][:10]} · {profile['id'][:8]}" if names[profile['name']] > 1 else ''
            row = ActionRow(self.rows, ActionOption(key=profile['id'], title=profile['name'], description=caption,
                command=lambda i=profile['id']: self.use_identity(i), icon='memory', selected=current), lambda fn: fn(), self.px)
            row.pack(fill='x', pady=self.px(3))
        self.finish()

    def show_notice(self, *_args):
        if self.notice.get():
            self.notice_line.pack(fill='x', pady=(self.px(8), 0))
        else:
            self.notice_line.pack_forget()
        self._schedule_fit()

    def show_identities(self):
        was_editing = self.editor.winfo_ismapped()
        self.editor.pack_forget()
        self.notice.set('')
        self.browse.pack(fill='x')
        self.finish()
        self.scroll.canvas.yview_moveto(0)
        if was_editing:
            self.scroll.settle(dy=-6)
        self._schedule_fit()

    def show_editor(self):
        self.browse.pack_forget()
        self.notice.set('')
        self.editor.pack(fill='x')
        self.finish()
        self.scroll.canvas.yview_moveto(0)
        self.scroll.settle(dy=6)
        self._schedule_fit()
        self.name_input.focus_set()

    def use_identity(self, agent_id):
        if self.app.select_ai(agent_id):
            self.close()
            self.app.input.focus_set()
        else:
            self.notice.set(self.app.status.get())

    def open_migration(self):
        if not self.app.can_change_ai():
            self.notice.set(self.app.status.get())
            return
        from ai_migration_panel import AIMigrationDialog

        self.close()
        AIMigrationDialog(self.app)

    def open_light_experiment(self):
        from light_experiment_panel import LightExperimentDialog

        self.close()
        return LightExperimentDialog(self.app)

    def edit_current(self):
        profile = self.app.sessions.ai_profile(self.app.ai_id)
        self.editing_id = profile['id']
        self.name.set(profile['name'])
        self.description.delete('1.0', 'end')
        self.description.insert('1.0', profile['description'])
        self.editor_title.configure(text='编辑身份资料')
        self.save_button.configure(text='保存')
        self.show_editor()

    def new_identity(self):
        if self.app.busy:
            self.notice.set('当前任务结束后再创建 AI。')
            return
        self.editing_id = None
        self.name.set('')
        self.description.delete('1.0', 'end')
        self.editor_title.configure(text='新建 AI')
        self.save_button.configure(text='创建 AI')
        self.show_editor()

    def save(self):
        if not self.app.can_change_ai():
            self.notice.set(self.app.status.get())
            return
        try:
            description = self.description.get('1.0', 'end-1c')
            if self.editing_id is None:
                profile = self.app.sessions.create_ai(self.name.get(), description)
                self.editing_id = profile['id']
                if self.app.select_ai(profile['id']):
                    self.close()
                    self.app.input.focus_set()
                    return
                self.notice.set(self.app.status.get())
            else:
                self.app.sessions.update_ai(self.editing_id, self.name.get(), description)
                self.app.refresh_ai_identity()
                self.refresh()
                self.show_identities()
                self.notice.set('已保存。')
        except ValueError as error:
            self.notice.set(str(error))
        except Exception:
            self.notice.set('身份未能保存，请检查数据目录后重试。')
