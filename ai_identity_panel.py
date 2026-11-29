"""Choose and name persistent AI individuals without leaving the conversation."""
import tkinter as tk
from tkinter import ttk

from conversation_popovers import ActionOption, ActionRow
from ui_kit import COLORS as C, FlatButton, label, ui_font
from ui_popover import Popover


class AIIdentityPanel(Popover):
    def __init__(self, app):
        super().__init__(app.root, '我的 AI', '每个 AI 有自己的身份、对话和记忆。', icon='memory', width=480)
        self.app = app
        self.editing_id = app.ai_id
        self.rows = tk.Frame(self.body, bg=C['surface'])
        self.rows.pack(fill='x')
        actions = tk.Frame(self.body, bg=C['surface'])
        actions.pack(fill='x', pady=(self.px(10), self.px(14)))
        self.new_button = FlatButton(actions, '创建新 AI', self.new_identity, icon='plus', variant='secondary', height=34)
        self.new_button.pack(side='left')
        self.edit_button = FlatButton(actions, '编辑当前 AI', self.edit_current, icon='edit', variant='ghost', height=34)
        self.edit_button.pack(side='right')
        self.editor_title = label(self.body, '身份资料', size=12, bold=True)
        self.editor_title.pack(anchor='w')
        self.details = self.wrapped('')
        self.details.pack(fill='x', pady=(self.px(4), self.px(10)))
        label(self.body, '名字', size=10).pack(anchor='w')
        self.name = tk.StringVar(self)
        self.name_input = ttk.Entry(self.body, textvariable=self.name, font=ui_font(self, 11))
        self.name_input.pack(fill='x', pady=(self.px(5), self.px(10)))
        label(self.body, '你希望它怎样与你相处', size=10).pack(anchor='w')
        self.description = tk.Text(self.body, height=4, width=1, wrap='word', bd=0, padx=9, pady=8,
            font=ui_font(self, 10), bg=C['input'], fg=C['text'], insertbackground=C['text'], undo=True)
        self.description.pack(fill='x', pady=(self.px(5), self.px(8)))
        self.wrapped('例如：你叫小舟，喜欢一起探索问题，交流时直白、耐心。身份资料不是记忆；具体经历会另行保存。').pack(fill='x')
        self.notice = tk.StringVar(self)
        self.wrapped(textvariable=self.notice, color=C['accent']).pack(fill='x', pady=self.px(8))
        self.save_button = FlatButton(self.body, '保存身份', self.save, icon='check', variant='primary', height=36)
        self.save_button.pack(anchor='e')
        self.refresh()
        self.edit_current()
        self.finish()

    def wrapped(self, text='', color=None, **kwargs):
        item = label(self.body, text, size=9, color=color or C['muted'], justify='left', anchor='w', wraplength=400, **kwargs)
        item.bind('<Configure>', lambda event: item.configure(wraplength=max(100, event.width - 8)))
        return item

    def refresh(self):
        for widget in self.rows.winfo_children():
            widget.destroy()
        for profile in self.app.sessions.ai_profiles():
            current = profile['id'] == self.app.ai_id
            caption = f"创建于 {profile['created'][:10]} · {profile['id'][:8]}"
            row = ActionRow(self.rows, ActionOption(key=profile['id'], title=profile['name'], description=caption,
                command=lambda i=profile['id']: self.use_identity(i), icon='memory', selected=current), lambda fn: fn(), self.px)
            row.pack(fill='x', pady=self.px(3))
        self.finish()

    def use_identity(self, agent_id):
        if self.app.select_ai(agent_id):
            self.close(restore_focus=True)
        else:
            self.notice.set(self.app.status.get())

    def edit_current(self):
        profile = self.app.sessions.ai_profile(self.app.ai_id)
        self.editing_id = profile['id']
        self.name.set(profile['name'])
        self.description.delete('1.0', 'end')
        self.description.insert('1.0', profile['description'])
        self.editor_title.configure(text='编辑身份资料')
        self.details.configure(text=f"身份编号 {profile['id']}\n改名不会改变身份或丢失记忆。")
        self.save_button.configure(text='保存身份')
        self.notice.set('')

    def new_identity(self):
        if self.app.busy:
            self.notice.set('当前任务结束后再创建 AI。')
            return
        self.editing_id = None
        self.name.set('')
        self.description.delete('1.0', 'end')
        self.editor_title.configure(text='认识一个新的 AI')
        self.details.configure(text='从独立的对话和记忆开始。你明确设为“所有助手”的手工记忆仍会共享。')
        self.save_button.configure(text='创建并开始对话')
        self.notice.set('')
        self.name_input.focus_set()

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
                    self.close(restore_focus=True)
                    return
                self.notice.set(self.app.status.get())
            else:
                self.app.sessions.update_ai(self.editing_id, self.name.get(), description)
                self.app.refresh_ai_identity()
                self.notice.set('身份已保存，下次回答起生效。共同经历仍然保留。')
                self.refresh()
        except ValueError as error:
            self.notice.set(str(error))
        except Exception:
            self.notice.set('身份未能保存，请检查数据目录后重试。')
