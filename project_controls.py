"""Conversation permissions beside the composer."""
import tkinter as tk

from conversation_popovers import ActionOption, ActionRow
from ui_controls import SwitchRow
from ui_kit import COLORS as C, FlatButton
from ui_popover import Popover


_MODE_OPTIONS = (
    ('readonly', '只看项目', '只读取项目文件。', 'eye'),
    ('standard', '逐条确认命令', '运行命令前询问，文件修改由工具开关控制。', 'shield'),
    ('automatic', '自动执行命令', '命令直接运行，可访问项目外的文件和网络。', 'terminal'),
)


class ProjectControls(Popover):
    def __init__(self, controller):
        self.controller = controller
        self.app = controller.app
        super().__init__(self.app.root, '项目权限', width=350, compact=True)
        self.body.columnconfigure(0, weight=1)
        self.modes = tk.Frame(self.body, bg=C['surface'])
        self.modes.grid(row=0, column=0, sticky='ew')
        self.mode_buttons = {}
        self._mode_options = None
        self.details_button = FlatButton(
            self.body, '更多工具设置', self.toggle_details, icon='chevron_down',
            icon_side='right', variant='ghost', anchor='w', height=30, font_size=9,
        )
        self.details_button.grid(row=1, column=0, sticky='ew', pady=(self.px(3), 0))
        self.details = tk.Frame(self.body, bg=C['surface'])
        self.details.grid(row=2, column=0, sticky='ew')
        self.details.columnconfigure(0, weight=1)
        self.details_open = False
        self.switches = {}
        rows = (
            ('write', '修改项目文件', '仅修改所选项目内的文件。', controller.allow_write,
             controller.save_file_permission),
            ('web', '联网查资料', '使用内置工具搜索和阅读公开网页。', controller.menu_allow_web,
             controller.save_web_permission),
            ('assistant', '自动使用工具', '按需要使用时间、计算等工具。', controller.menu_assistant_enabled,
             controller.save_assistant_permission),
            ('memory', '参考项目经验', '', controller.use_memory, controller.save_settings),
            ('team', '本轮子智能体复核', '两位助手只读检查，在线模型会额外发起请求。',
             controller.team_review_enabled, None),
        )
        for index, (key, title, description, variable, command) in enumerate(rows):
            switch = SwitchRow(self.details, title, variable, command, description, font_size=10)
            switch.grid(row=index, column=0, sticky='ew')
            self.switches[key] = switch

        self.project_actions = tk.Frame(self.details, bg=C['surface'])
        self.project_actions.grid(row=len(rows), column=0, sticky='ew', pady=(self.px(4), 0))
        self.actions = {}
        for key, title, icon, command in (
            ('editor', '打开编辑器', 'code', controller.open_project_in_editor),
            ('check', '固定检查', 'checklist', controller.configure_fixed_check),
            ('terminal', '打开终端', 'terminal', controller.open_project_terminal),
        ):
            button = FlatButton(self.project_actions, title, lambda action=command: self._run_action(action),
                                icon=icon, anchor='w', variant='ghost', height=29, font_size=9)
            button.pack(fill='x')
            self.actions[key] = button
        self.finish()

    def _select_mode(self, mode):
        if self.controller.set_permission_mode(mode):
            self.dismiss()

    def _sync_modes(self, mode, enabled):
        if self._mode_options == (mode, enabled):
            return
        self._mode_options = (mode, enabled)
        for row in self.mode_buttons.values():
            row.destroy()
        self.mode_buttons.clear()
        for key, title, description, icon in _MODE_OPTIONS:
            option = ActionOption(key, title, description, icon, lambda mode=key: self._select_mode(mode),
                                  selected=key == mode, enabled=enabled)
            row = ActionRow(self.modes, option, lambda command: command(), self.px, compact=True)
            row.pack(fill='x', pady=(0, self.px(2)))
            self.mode_buttons[key] = row
        self.scroll.bind_wheel(self.modes)

    def toggle_details(self):
        self.details_open = not self.details_open
        self._layout_details(self.controller.enabled.get())
        if not self.details_open:
            self.scroll.canvas.yview_moveto(0)
        self.scroll.settle(dy=6 if self.details_open else -6)

    def _layout_details(self, project):
        for widget in (self.modes, self.details_button, self.project_actions):
            (widget.grid if project else widget.grid_remove)()
        visible = ('write', 'web', 'memory', 'team') if project else ('web', 'assistant')
        for key, switch in self.switches.items():
            (switch.grid if key in visible else switch.grid_remove)()
        (self.details.grid if not project or self.details_open else self.details.grid_remove)()
        self.details_button.configure(text='收起工具设置' if self.details_open else '更多工具设置')

    def sync_state(self):
        controller = self.controller
        busy, project = self.app.busy, controller.enabled.get()
        state = 'disabled' if busy else 'normal'
        project_state = state if project else 'disabled'
        mode = controller.permission_mode.get()
        self._sync_modes(mode, project and not busy)
        self.switches['write'].configure(state='disabled' if mode == 'readonly' else project_state)
        self.switches['web'].configure(state=state)
        self.switches['assistant'].configure(state='disabled' if project else state)
        self.switches['memory'].configure(state=project_state)
        self.switches['team'].configure(state=project_state)
        for button in self.actions.values():
            button.configure(state=project_state)
        self.title_label.configure(text='项目权限' if project else '聊天工具')
        self._layout_details(project)
        if busy:
            self.close()

    def open(self, anchor):
        if self.app.busy:
            return
        if not self.opened:
            self.details_open = False
            self.controller.menu_allow_web.set(self.controller.allow_web.get())
            self.controller.menu_assistant_enabled.set(self.controller.assistant_enabled.get())
            self.sync_state()
        super().open(anchor)

    def _run_action(self, command):
        if self.app.busy or not self.controller.enabled.get():
            return
        self.close()
        command()
