"""Graphical capabilities popover beside the conversation composer."""
from pathlib import Path
import tkinter as tk

from ui_controls import SwitchRow
from ui_kit import COLORS as C, FlatButton, label
from ui_popover import Popover


class ProjectControls(Popover):
    def __init__(self, controller):
        self.controller = controller
        self.app = controller.app
        super().__init__(self.app.root, '助手能力与权限', '为当前对话设置', icon='settings', width=530)
        body = self.body
        label(body, '项目权限', size=10, color=C['muted']).pack(anchor='w', pady=(0, self.px(8)))
        choices = tk.Frame(body, bg=C['surface'])
        choices.pack(fill='x')
        self.mode_buttons = {}
        for index, (mode, title, icon) in enumerate((
                ('readonly', '只看项目', 'eye'), ('standard', '逐条确认', 'shield'),
                ('automatic', '自动执行', 'terminal'))):
            choices.columnconfigure(index, weight=1, uniform='mode')
            button = FlatButton(choices, title, lambda mode=mode: controller.set_permission_mode(mode),
                                icon=icon, variant='secondary', height=44, font_size=10)
            button.grid(row=0, column=index, sticky='ew', padx=(0 if index == 0 else self.px(5), 0))
            self.mode_buttons[mode] = button
        self.mode_notice = label(body, '', size=9, color=C['muted'], anchor='w', justify='left')
        self.mode_notice.pack(fill='x', pady=(self.px(8), self.px(14)))
        self.mode_notice.bind('<Configure>', lambda event: event.widget.configure(wraplength=max(1, event.width)))
        self._section(body, '可以做什么')
        self.switches = {}
        rows = (
            ('write', '修改项目文件', '文件工具可以编辑所选项目中的文件。', 'edit',
             controller.allow_write, controller.save_file_permission),
            ('web', '联网查资料', '搜索公开网页，读取页面内容。', 'globe',
             controller.menu_allow_web, controller.save_web_permission),
            ('assistant', '自动使用工具', '按问题使用时间、计算和其他工具。', 'sparkle',
             controller.menu_assistant_enabled, controller.save_assistant_permission),
            ('memory', '参考项目经验', '做项目时参考之前整理的经验。', 'memory',
             controller.use_memory, controller.save_settings),
            ('team', '本轮子智能体复核', '两位助手只读定位代码和测试。使用当前模型，API 会额外发起请求。', 'checklist',
             controller.team_review_enabled, None),
        )
        for key, title, description, icon, variable, command in rows:
            row = tk.Frame(body, bg=C['surface'])
            row.pack(fill='x', pady=self.px(4))
            self.badge(row, icon).pack(side='left', padx=(0, self.px(3)))
            switch = SwitchRow(row, title, variable, command, description=description, font_size=10)
            switch.pack(side='left', fill='x', expand=True)
            self.switches[key] = switch
        self._section(body, '项目工具', top=14)
        actions = tk.Frame(body, bg=C['surface'])
        actions.pack(fill='x', pady=(self.px(8), 0))
        self.actions = {}
        for index, (key, text, icon, command) in enumerate((
                ('editor', '打开编辑器', 'code', controller.open_project_in_editor),
                ('check', '固定检查', 'checklist', controller.configure_fixed_check),
                ('terminal', '打开终端', 'terminal', controller.open_project_terminal))):
            actions.columnconfigure(index, weight=1, uniform='action')
            button = FlatButton(actions, text, lambda command=command: self._run_action(command),
                                icon=icon, variant='secondary', height=40, font_size=9)
            button.grid(row=0, column=index, sticky='ew', padx=(0 if index == 0 else self.px(5), 0))
            self.actions[key] = button
        self.scope_note = label(body, '', size=9, color=C['muted'], anchor='w', justify='left')
        self.scope_note.pack(fill='x', pady=(self.px(10), self.px(4)))
        self.scope_note.bind('<Configure>', lambda event: event.widget.configure(wraplength=max(1, event.width)))
        self.finish()

    def _section(self, parent, title, top=0):
        tk.Frame(parent, bg=C['card_border'], height=1).pack(fill='x', pady=(self.px(top), self.px(12)))
        label(parent, title, size=10, color=C['muted']).pack(anchor='w')

    def sync_state(self):
        controller = self.controller
        busy, project = self.app.busy, controller.enabled.get()
        state = 'normal' if not busy else 'disabled'
        project_state = state if project else 'disabled'
        mode = controller.permission_mode.get()
        for value, button in self.mode_buttons.items():
            button.configure(variant='selected' if mode == value else 'secondary', state=project_state)
        self.switches['write'].configure(state='disabled' if mode == 'readonly' else project_state)
        self.switches['web'].configure(state=state)
        self.switches['assistant'].configure(state='disabled' if project else state,
            description='项目助手默认使用工具，无需另行开启。' if project else '按问题使用时间、计算和其他工具。')
        self.switches['memory'].configure(state=project_state)
        self.switches['team'].configure(state=project_state)
        for button in self.actions.values():
            button.configure(state=project_state)
        folder = controller.workspace.get()
        name = Path(folder).name if folder else '尚未选择项目'
        if len(name) > 30:
            name = name[:29] + '…'
        self.subtitle.configure(text=('项目助手 · ' + name) if project else '智能助手 · 当前对话')
        descriptions = {
            'readonly': '只读取项目文件，不修改文件或运行命令。',
            'standard': '运行每条命令前先确认；文件修改由下面的开关控制。',
            'automatic': '命令以你的电脑账户直接运行，可访问项目之外的文件和网络。',
        }
        self.mode_notice.configure(text=descriptions[mode] if project else '切换到项目助手后，可以选择项目权限和使用项目工具。')
        self.scope_note.configure(text='文件工具仅修改所选项目；联网开关控制内置网页搜索。' if project
                                  else '设置随当前对话保存；自动工具关闭后，只生成文字回答。')
        if busy:
            self.close()

    def open(self, anchor):
        if self.app.busy:
            return
        if not self.opened:
            self.controller.menu_allow_web.set(self.controller.allow_web.get())
            self.controller.menu_assistant_enabled.set(self.controller.assistant_enabled.get())
            self.sync_state()
        super().open(anchor)

    def _run_action(self, command):
        if self.app.busy or not self.controller.enabled.get():
            return
        self.close()
        command()
