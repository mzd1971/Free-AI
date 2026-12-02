"""Native, searchable settings for the Free AI client."""
import os
import sqlite3
import tkinter as tk
from tkinter import filedialog, ttk

from accent_colors import ACCENT_CHOICES, NEUTRAL_CHOICES
from api_panel import APISettingsPanel
from coding_tools import load_preferences, save_preferences
from keyboard_shortcuts import DEFAULT_SEND_KEY, DEFAULT_SHORTCUTS, SEND_KEYS, SHORTCUT_FORMAT, SHORTCUTS, is_ime_event
from paths import ARTIFACTS, ROOT
from project_chat import PERMISSION_LABELS
from skill_library_panel import SkillLibrary
from task_tray import COMPLETION_CHOICES
from ui_controls import SwitchRow
from ui_kit import CLIENT_SKINS, COLORS as C, FlatButton, Icon, RoundedFrame, ScrollArea, label, ui_font
from ui_motion import settle_page, show_page
from ui_preferences import TEXT_SIZES


CATEGORY_GROUPS = {
    '应用': {'general': '常规与权限', 'appearance': '外观', 'shortcuts': '快捷键'},
    '模型与工具': {'models': '模型与 API', 'coding': '编程工具', 'skills': '技能'},
    '本机': {'storage': '文件位置', 'about': '关于'},
    '集成': {'plugins': '工具与插件'},
}
CATEGORIES = {key: title for group in CATEGORY_GROUPS.values() for key, title in group.items()}

CATEGORY_ICONS = {
    'general': 'shield',
    'coding': 'code',
    'models': 'memory',
    'skills': 'sparkle',
    'appearance': 'sparkle',
    'shortcuts': 'keyboard',
    'storage': 'folder',
    'about': 'info',
    'plugins': 'grid',
}

PERMISSION_ICONS = {'standard': 'shield', 'readonly': 'eye', 'automatic': 'terminal'}

PERMISSION_DESCRIPTIONS = {
    'standard': '助手可以查看项目，按文件工具设置修改文件；运行每条命令前会征求你的确认。',
    'readonly': '助手可以查看项目文件，修改文件和运行命令均不可用。',
    'automatic': '助手可直接运行命令。命令以当前 Windows 用户身份运行，可能访问项目外的文件和网络。',
}

EDITORS = {'系统默认（打开文件夹）': 'default', 'Visual Studio Code': 'vscode', '自定义程序': 'custom'}
SHELLS = {'PowerShell': 'powershell', '命令提示符（cmd）': 'cmd'}


class SettingsPanel(tk.Frame):
    def __init__(self, app, page):
        super().__init__(page, bg=C['bg'])
        self.app = app
        self.category = 'general'
        self.sections = {category: [] for category in CATEGORIES}
        self._visible_sections = []
        self._content_page = None
        self.pack(fill='both', expand=True, padx=24, pady=(18, 8))

        self.build_navigation()

        self.content = tk.Frame(self, bg=C['bg'])
        self.content.pack(side='left', fill='both', expand=True)
        area = app.settings_area = ScrollArea(self.content, bg=C['bg'], max_width=1100, scrollbar=True)
        self.body = area.body
        self.heading = label(self.body, size=21, bold=True)
        self.heading.pack(anchor='w', pady=(0, 14))
        self.empty_message = label(self.body, '没有匹配的设置。', size=11, color=C['muted'])

        self.build_memory()
        self.build_permissions()
        if app.task_tray.supported:
            self.build_tray_settings()
        self.build_coding_tools()
        self.build_models()
        self.skills_library = SkillLibrary(app, self.body, area)
        self.register_section('skills', self.skills_library, '')
        self.build_appearance()
        self.build_shortcuts()
        self.build_storage()
        self.build_about()
        plugin_result = self.card('plugins', '工具与插件', '管理本机能力、MCP 连接器和插件目录。',
                                  '集成 扩展 联网权限 自定义索引')
        self.actions(plugin_result, [('打开工具与插件', 'grid', lambda: self.select_category('plugins'))])
        area.bind_wheel(self.body)

        self._query_trace = self.query.trace_add('write', self.render)
        self._permission_trace = app.project.permission_mode.trace_add('write', self.sync_busy)
        self._file_permission_trace = app.project.allow_write.trace_add('write', self.sync_busy)
        self.bind('<Destroy>', self._remove_traces)
        self.sync_busy()
        self.render()

    def build_navigation(self):
        px = self.app.px
        navigation = self.navigation = tk.Frame(self, bg=C['side'], width=px(216))
        navigation.pack(side='left', fill='y', padx=(0, px(24)))
        navigation.pack_propagate(False)

        search = RoundedFrame(navigation, bg=C['input'], radius=12, padding=(6, 3), border=C['line'])
        search.pack(fill='x', padx=px(10), pady=(px(10), px(6)))
        search_icon = Icon(search.body, 'search', size=17, color=C['muted'])
        search_icon.pack(side='left', padx=(px(4), px(6)))
        self.query = tk.StringVar(self)
        self.search_entry = tk.Entry(search.body, textvariable=self.query, width=1, font=ui_font(self, 11),
                                     bg=C['input'], fg=C['text'], insertbackground=C['text'], bd=0,
                                     selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                                     highlightthickness=0, relief='flat')
        self.search_entry.pack(side='left', fill='both', expand=True, ipady=px(5))
        self.search_placeholder = label(search.body, '搜索设置', size=11, color=C['muted'])
        for target in (search_icon, self.search_placeholder):
            target.bind('<Button-1>', lambda event: self.search_entry.focus_set())
        self.clear_search_button = FlatButton(search.body, '', self.clear_search, icon='close', variant='ghost',
                                              width=28, height=28, radius=8, font_size=9)
        self.search_entry.bind('<FocusIn>', lambda event: self.focus_search_field(search, True))
        self.search_entry.bind('<FocusOut>', lambda event: self.focus_search_field(search, False))
        self.search_entry.bind('<Escape>', self.clear_search)
        self.search_entry.bind('<Down>', self.focus_first_category)

        area = self.navigation_area = ScrollArea(navigation, scrollbar=True)
        area.pack(fill='both', expand=True, pady=(0, px(7)))
        area.body.columnconfigure(0, weight=1)
        self.navigation_groups = {}
        self.category_buttons = {}
        for row, (name, categories) in enumerate(CATEGORY_GROUPS.items()):
            group = self.navigation_groups[name] = tk.Frame(area.body, bg=C['side'])
            group.grid(row=row, column=0, sticky='ew', padx=(px(9), px(3)), pady=(px(9), px(2)))
            group.columnconfigure(0, weight=1)
            label(group, name, size=10, bold=True, color=C['muted']).grid(
                row=0, column=0, sticky='w', padx=px(10), pady=(0, px(4)))
            for index, (key, title) in enumerate(categories.items(), 1):
                button = FlatButton(group, title, lambda key=key: self.select_category(key),
                                    icon=CATEGORY_ICONS[key], variant='ghost', anchor='w',
                                    height=35, font_size=11, radius=9)
                button.grid(row=index, column=0, sticky='ew', pady=(0, px(2)))
                button.bind('<FocusIn>', self.reveal_category, add='+')
                self.category_buttons[key] = button
        area.bind_wheel(area.body)

    def clear_search(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        self.search_entry.focus_set()
        self.query.set('')
        return 'break'

    def focus_search_field(self, field, focused):
        field.border = C['focus'] if focused else C['line']
        field.draw()
        self.update_search_placeholder(focused)

    def update_search_placeholder(self, focused):
        if focused or self.query.get():
            self.search_placeholder.place_forget()
        else:
            self.search_placeholder.place(in_=self.search_entry, relx=0, rely=0.5, anchor='w')

    def focus_first_category(self, event):
        if is_ime_event(event):
            return None
        for button in self.category_buttons.values():
            if button.winfo_manager():
                button.focus_set()
                break
        return 'break'

    def reveal_category(self, event):
        button = event.widget
        area = self.navigation_area
        top = button.winfo_y() + button.master.winfo_y()
        bottom = top + button.winfo_height()
        start = area.canvas.canvasy(0)
        height = area.canvas.winfo_height()
        if top < start or bottom > start + height:
            target = top if top < start else bottom - height
            area.canvas.yview_moveto(target / max(1, area.body.winfo_reqheight()))

    def _remove_traces(self, event):
        if event.widget is self:
            self.query.trace_remove('write', self._query_trace)
            self.app.project.permission_mode.trace_remove('write', self._permission_trace)
            self.app.project.allow_write.trace_remove('write', self._file_permission_trace)

    def select_category(self, category, *, plugin_tab='installed'):
        changed = category != self.category or bool(self.query.get())
        self.category = category
        if self.query.get():
            self.query.set('')
        else:
            self.render()
        if category == 'plugins':
            self.app.plugins_panel.show_tab(plugin_tab, reset_search=plugin_tab == 'installed')
        if changed and self._content_page is self.app.settings_area:
            self.app.settings_area.settle()

    def toggle_navigation(self):
        if self.navigation.winfo_manager():
            self.navigation.pack_forget()
        else:
            self.navigation.pack(side='left', fill='y', padx=(0, self.app.px(24)), before=self.content)
        dx = 10 if self.navigation.winfo_manager() else -10
        if self._content_page is self.app.settings_area:
            self.app.settings_area.settle(dx=dx, dy=0)
        else:
            settle_page(self._content_page, dx=self.app.px(dx), dy=0)

    def _show_content(self, plugins):
        app = self.app
        if plugins and app.plugins_panel is None:
            from plugin_center import PluginCenter

            app.plugins_panel = PluginCenter(app, self.content)
        target = app.plugins_panel if plugins else app.settings_area
        if target is not self._content_page:
            show_page(target, self._content_page, dy=app.px(8))
            self._content_page = target
            if plugins:
                target.refresh()

    def on_show(self):
        self.sync_busy()
        if self._content_page is self.app.plugins_panel:
            self.app.plugins_panel.refresh()

    def render(self, *_):
        query = self.query.get()
        terms = query.casefold().split()
        self.update_search_placeholder(self.focus_get() is self.search_entry)
        if query and not self.clear_search_button.winfo_manager():
            self.clear_search_button.pack(side='right', before=self.search_entry)
        elif not query:
            self.clear_search_button.pack_forget()

        skill_matches = None
        if terms:
            matches = {key: [widget for widget, keywords in sections if all(term in keywords for term in terms)]
                       for key, sections in self.sections.items()}
            skill_matches = self.skills_library.match(query)
            matches['skills'] = [self.skills_library] if skill_matches else []
            categories = {key for key, widgets in matches.items() if widgets}
            visible = [widget for widgets in matches.values() for widget in widgets]
        else:
            categories = CATEGORIES.keys()
            visible = [widget for widget, _ in self.sections[self.category]]

        self.heading.configure(text='搜索结果' if terms else CATEGORIES[self.category])
        for name, keys in CATEGORY_GROUPS.items():
            group = self.navigation_groups[name]
            self.set_group_visibility(group, any(key in categories for key in keys))
            for key in keys:
                button = self.category_buttons[key]
                self.set_group_visibility(button, key in categories)
                variant = 'selected' if key == self.category and not terms else 'ghost'
                if button.variant != variant:
                    button.configure(variant=variant)
        show_plugins = self.category == 'plugins' and not terms
        self._show_content(show_plugins)
        self.app.update_navigation_rail()
        if show_plugins:
            return
        if self.skills_library in visible:
            self.skills_library.show(skill_matches)
        if visible == self._visible_sections:
            return
        for widget in self._visible_sections:
            widget.pack_forget()
        self.empty_message.pack_forget()
        for widget in visible:
            widget.pack(fill='x', padx=(0, 10), pady=(0, 16))
        if not visible:
            self.empty_message.pack(anchor='w', pady=10)
        self._visible_sections = visible
        self.app.settings_area.canvas.yview_moveto(0)

    @staticmethod
    def set_group_visibility(widget, visible):
        if visible and not widget.winfo_manager():
            widget.grid()
        elif not visible and widget.winfo_manager():
            widget.grid_remove()

    def register_section(self, category, widget, keywords):
        self.sections[category].append((widget, f'{CATEGORIES[category]} {keywords}'.casefold()))

    def build_tray_settings(self):
        tray = self.app.task_tray
        body = self.card('general', '桌面提醒', '任务出错时会提示。点击提醒返回对应对话。',
                         '通知 系统托盘 任务结束 完成 等待审批 头像 ' + ' '.join(COMPLETION_CHOICES), icon='info')
        self.tray_enabled = tk.BooleanVar(self, tray.enabled)
        SwitchRow(body, '启用托盘提醒', self.tray_enabled, self.change_tray).pack(fill='x', pady=(6, 0))
        label(body, '任务结束提醒', size=11, bold=True).pack(anchor='w', pady=(10, 3))
        self.tray_completion_picker = ttk.Combobox(body, values=list(COMPLETION_CHOICES), width=18,
                                                   font=ui_font(self, 11), state='readonly')
        self.tray_completion_picker.pack(anchor='w')
        self.tray_completion_picker.bind('<<ComboboxSelected>>', self.change_tray_preferences)
        self.tray_approval = tk.BooleanVar(self, tray.approval_enabled)
        self.tray_approval_switch = SwitchRow(body, '等待审批时提醒', self.tray_approval,
                                              self.change_tray_preferences)
        self.tray_approval_switch.pack(fill='x', pady=(8, 0))
        self.sync_tray_settings()

    def sync_tray_settings(self):
        tray = self.app.task_tray
        self.tray_enabled.set(tray.enabled)
        self.tray_completion_picker.current(tuple(COMPLETION_CHOICES.values()).index(tray.completion_mode))
        self.tray_completion_picker.configure(state='readonly' if tray.enabled else 'disabled')
        self.tray_approval.set(tray.approval_enabled)
        self.tray_approval_switch.configure(state='normal' if tray.enabled else 'disabled')

    def change_tray(self):
        self.app.task_tray.set_enabled(self.tray_enabled.get())
        self.sync_tray_settings()

    def change_tray_preferences(self, _event=None):
        self.app.task_tray.set_preferences(COMPLETION_CHOICES.get(self.tray_completion_picker.get()),
                                           self.tray_approval.get())
        self.sync_tray_settings()

    def card(self, category, title, description='', keywords='', *, icon=None):
        card = RoundedFrame(self.body, padding=(22, 18), radius=16)
        self.register_section(category, card, f'{title} {description} {keywords}')
        heading = tk.Frame(card.body, bg=C['surface'])
        heading.pack(fill='x')
        Icon(heading, icon or CATEGORY_ICONS[category], color=C['accent']).pack(side='left', padx=(0, 8))
        label(heading, title, size=13, bold=True).pack(side='left')
        if description:
            self.description(card.body, description).pack(fill='x', pady=(6, 0))
        return card.body

    @staticmethod
    def description(parent, text='', **kwargs):
        widget = label(parent, text, size=10, color=C['muted'], anchor='w', justify='left', **kwargs)
        widget.bind('<Configure>', lambda event: widget.configure(wraplength=event.width))
        return widget

    def action(self, title, callback):
        def run():
            try:
                callback()
            except OSError as exc:
                self.app.status.set(f'“{title}”失败：{exc}')
        return run

    def actions(self, parent, entries):
        row = tk.Frame(parent, bg=C['surface'])
        row.pack(fill='x', pady=(12, 0))
        row.columnconfigure(0, weight=1, uniform='action')
        row.columnconfigure(1, weight=1, uniform='action')
        for index, (title, icon, callback) in enumerate(entries):
            FlatButton(row, title, self.action(title, callback), icon=icon, height=34, font_size=10).grid(
                row=index // 2, column=index % 2, sticky='ew', padx=(0, 8), pady=(0, 5))

    def build_permissions(self):
        body = self.card('general', '项目助手权限', '设置应用于当前会话。新会话默认逐条确认命令。',
                         ' '.join((*PERMISSION_LABELS.values(), *PERMISSION_DESCRIPTIONS.values())))
        self.permission_buttons = {}
        for mode, title in PERMISSION_LABELS.items():
            button = FlatButton(body, title, lambda mode=mode: self.change_permission(mode),
                                icon=PERMISSION_ICONS[mode], variant='secondary', anchor='w', height=36, font_size=11)
            button.pack(fill='x', pady=(10, 2))
            self.permission_buttons[mode] = button
            self.description(body, PERMISSION_DESCRIPTIONS[mode]).pack(fill='x', padx=16)
        self.permission_notice = tk.StringVar(self)
        self.description(body, textvariable=self.permission_notice).pack(fill='x', pady=(8, 0))

    def change_permission(self, mode):
        if not self.app.busy:
            self.app.project.set_permission_mode(mode)
        self.sync_busy()

    def sync_busy(self, *_):
        mode = self.app.project.permission_mode.get()
        busy = self.app.busy
        self.harness.sync_busy()
        self.skills_library.sync_state()
        for key, button in self.permission_buttons.items():
            button.configure(variant='selected' if key == mode else 'secondary',
                             icon='check' if key == mode else PERMISSION_ICONS[key],
                             state='disabled' if busy else 'normal')
        access = ('当前可以修改项目文件。' if mode != 'readonly' and self.app.project.allow_write.get()
                  else '当前文件工具不能修改项目。')
        self.permission_notice.set(access + ('任务运行期间无法切换权限。' if busy else
            ' 文件工具开关可在聊天的权限菜单调整。' if mode != 'readonly' else ''))

    def build_memory(self):
        app = self.app
        memory = self.card('general', 'AI 身份与长期记忆',
                           '切换或管理当前 AI，查看它的长期记忆。',
                           '我的 AI 迁移 自动记忆 外置上下文 联网授权 置顶 每次都参考', icon='memory')
        controls = tk.Frame(memory, bg=C['surface'])
        controls.pack(fill='x', pady=(12, 0))
        controls.columnconfigure((0, 1), weight=1, uniform='identity')
        app.ai_button = FlatButton(controls, app.ai_profile['name'], app.open_ai_identities,
                                   icon='chevron_down', icon_side='right', height=36, font_size=11)
        app.ai_button.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        app.memory_button = FlatButton(controls, '长期记忆', app.open_memory,
                                       icon='memory', height=36, font_size=11)
        app.memory_button.grid(row=0, column=1, sticky='ew')
        self.memory_settings_button = FlatButton(memory, '打开记忆设置', app.memories.show_settings, icon='settings',
                                                 variant='ghost', height=32, font_size=11)
        self.memory_settings_button.pack(anchor='w', pady=(8, 0))

    def build_coding_tools(self):
        prefs = load_preferences(self.app.sessions)
        self.editor = tk.StringVar(self, next(title for title, value in EDITORS.items() if value == prefs['editor']))
        self.shell = tk.StringVar(self, next(title for title, value in SHELLS.items() if value == prefs['shell']))
        self.editor_path = tk.StringVar(self, prefs['editor_path'])
        self.coding_notice = tk.StringVar(self, '项目打开操作使用已保存的设置。')

        tools = self.card('coding', '编辑器与终端', keywords='系统默认 Visual Studio Code VS Code 自定义程序 可执行文件 PowerShell 命令提示符 cmd')
        fields = tk.Frame(tools, bg=C['surface'])
        fields.pack(fill='x', pady=(8, 0))
        fields.columnconfigure(1, weight=1)
        for row, name, variable, values in [(0, '编辑器', self.editor, EDITORS), (1, '终端', self.shell, SHELLS)]:
            label(fields, name, size=11).grid(row=row, column=0, sticky='w', padx=(0, 12), pady=4)
            selection = ttk.Combobox(fields, textvariable=variable, values=list(values), state='readonly', font=ui_font(self.app.root, 11))
            selection.grid(row=row, column=1, sticky='ew', pady=4)
            selection.bind('<<ComboboxSelected>>', self.coding_changed)

        self.editor_path_row = tk.Frame(tools, bg=C['surface'])
        label(self.editor_path_row, '程序路径', size=11).pack(side='left', padx=(0, 12))
        FlatButton(self.editor_path_row, '浏览…', self.choose_editor_path, icon='folder', height=30, font_size=10).pack(
            side='right', padx=(6, 0))
        ttk.Entry(self.editor_path_row, textvariable=self.editor_path, state='readonly', width=12, font=ui_font(self.app.root, 10)).pack(
            side='left', fill='x', expand=True)
        self.path_anchor = tk.Frame(tools, bg=C['surface'], height=1)
        self.path_anchor.pack(fill='x')
        self.update_editor_path()

        FlatButton(tools, '保存偏好', self.save_coding_tools, icon='check', variant='primary', height=34, font_size=11).pack(
            anchor='w', pady=(10, 5))
        self.description(tools, textvariable=self.coding_notice).pack(fill='x')

        from harness_panel import HarnessPanel
        project = self.card('coding', '项目执行方式', keywords='Free AI 内置 DeepSeek Harness dsh.exe '
                            '安装执行组件 检查连接 官方说明 打开当前项目 用编辑器打开项目 在项目中打开终端 工作区',
                            icon='terminal')
        self.harness = HarnessPanel(self.app, project, self.description)
        self.harness.pack(fill='x')
        ttk.Separator(project).pack(fill='x', pady=12)
        label(project, '打开当前项目', size=13, bold=True).pack(anchor='w')
        self.description(project, '请先在项目对话中选择文件夹。').pack(fill='x')
        self.description(project, textvariable=self.app.project.workspace).pack(fill='x')
        self.actions(project, [('用编辑器打开项目', 'edit', self.app.open_project_in_editor),
                               ('在项目中打开终端', 'terminal', self.app.open_project_terminal)])

    def update_editor_path(self):
        if EDITORS[self.editor.get()] == 'custom':
            self.editor_path_row.pack(fill='x', pady=(4, 0), before=self.path_anchor)
        else:
            self.editor_path_row.pack_forget()

    def coding_changed(self, event=None):
        self.update_editor_path()
        self.coding_notice.set('修改尚未保存。')

    def choose_editor_path(self):
        chosen = filedialog.askopenfilename(parent=self, title='选择编辑器程序', filetypes=[('可执行文件', '*.exe')])
        if chosen:
            self.editor_path.set(chosen)
            self.coding_changed()

    def save_coding_tools(self):
        try:
            save_preferences(self.app.sessions, EDITORS[self.editor.get()], SHELLS[self.shell.get()], self.editor_path.get())
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.coding_notice.set(f'无法保存编程工具设置：{exc}')
        else:
            self.coding_notice.set('编程工具设置已保存。')

    def build_models(self):
        app = self.app
        api_host = tk.Frame(self.body, bg=C['bg'])
        self.register_section('models', api_host,
                              '联网 API 连接 DeepSeek 自定义兼容接口 服务商 服务地址 模型名 API 密钥 '
                              '记住密钥 回答上限 思考 本地经验 保存设置 测试连接 使用 API 切回本机 清除已存密钥')
        app.api_panel = APISettingsPanel(app, api_host)
        self.description(api_host, '这里的“本地经验”是任务经验库。联网读写长期记忆的授权在「常规与权限 → AI 身份与长期记忆」。').pack(
            fill='x', pady=(0, 8))
        models = self.card('models', '模型占用', '需要推理时才加载模型。释放内存会保留模型选择，停用模型会清除选择。',
                           '本地模型 释放模型 停用模型 下载 能力中心')
        self.actions(models, [('释放模型', 'memory', app.release_model), ('停用模型', 'stop', app.disable_model),
                              ('查看可下载模型', 'download', lambda: app.show_capabilities('models'))])

    def build_appearance(self):
        app = self.app
        text_body = self.card('appearance', '文字大小', '立即调整文字和控件大小，不会清空草稿。客户端与训练端共用此偏好。',
                              '字体 缩放 标准 大 特大 全屏 阅读', icon='eye')
        current_size = getattr(app.root, '_free_ai_text_size', 'normal')
        app.text_size_choice = tk.StringVar(self, next((name for name, value in TEXT_SIZES.items() if value == current_size), '标准'))
        app.text_size_picker = ttk.Combobox(text_body, values=list(TEXT_SIZES), textvariable=app.text_size_choice,
                                           state='readonly', width=16)
        app.text_size_picker.pack(anchor='w', pady=(10, 6))
        app.text_size_picker.bind('<<ComboboxSelected>>', app.change_text_size)
        label(text_body, '阅读预览：把想法变成可以完成的任务。', size=14, anchor='w', justify='left').pack(fill='x', pady=(4, 4))
        body = self.card('appearance', '界面皮肤',
                         keywords='主题 跟随系统 白蓝 明亮 边缘行者 霓虹 经典深色 强调色 主色 蓝色 紫色 青绿 橙色 非强调色 冷灰 暖灰')
        app.skin_choice = tk.StringVar(self, next(name for name, value in CLIENT_SKINS.items() if value == app.theme_preference))
        app.skin_picker = ttk.Combobox(body, values=list(CLIENT_SKINS), textvariable=app.skin_choice,
                                      state='readonly', width=24)
        app.skin_picker.pack(anchor='w', pady=(9, 6))
        app.skin_notice = tk.StringVar(self)
        self.description(body, textvariable=app.skin_notice).pack(fill='x')
        app.skin_picker.bind('<<ComboboxSelected>>', app.save_skin)
        label(body, '强调色', size=11, bold=True).pack(anchor='w', pady=(10, 4))
        app.accent_choice = tk.StringVar(
            self, next(name for name, value in ACCENT_CHOICES.items() if value == app.accent_preference))
        app.accent_picker = ttk.Combobox(body, values=list(ACCENT_CHOICES), textvariable=app.accent_choice,
                                        state='readonly', width=24)
        app.accent_picker.pack(anchor='w', pady=(0, 6))
        app.accent_picker.bind('<<ComboboxSelected>>', app.save_accent)
        label(body, '非强调色', size=11, bold=True).pack(anchor='w', pady=(10, 4))
        self.description(body, '用于侧栏选中项和标签页。').pack(fill='x', pady=(0, 4))
        app.neutral_choice = tk.StringVar(
            self, next(name for name, value in NEUTRAL_CHOICES.items() if value == app.neutral_preference))
        app.neutral_picker = ttk.Combobox(body, values=list(NEUTRAL_CHOICES), textvariable=app.neutral_choice,
                                         state='readonly', width=24)
        app.neutral_picker.pack(anchor='w', pady=(0, 6))
        app.neutral_picker.bind('<<ComboboxSelected>>', app.save_neutral)

    def build_storage(self):
        app = self.app
        records = self.card('storage', '聊天和训练记录', str(ARTIFACTS), '数据 打开记录文件夹 更改记录位置')
        self.actions(records, [('打开记录文件夹', 'folder', lambda: os.startfile(ARTIFACTS)),
                               ('更改记录位置', 'edit', app.choose_storage)])
        models = self.card('storage', '模型和扩展', str(app.manager.root), '模型文件夹 模型位置 安装', icon='memory')
        self.description(models, '模型位置可在安装时选择，默认为 FreeAI 文件夹内的 models 目录。').pack(
            fill='x', pady=(6, 0))
        self.actions(models, [('打开模型文件夹', 'folder', app.open_model_folder)])

    def build_shortcuts(self):
        body = self.card('shortcuts', '聊天输入', 'Shift+Enter 始终换行。选择 Ctrl+Enter 发送时，Enter 也可以换行。',
                         'Enter 发送消息 换行')
        controls = tk.Frame(body, bg=C['surface'])
        controls.pack(fill='x', pady=(8, 0))
        options = [f'{key} 发送' for key in SEND_KEYS]
        self.send_key_control = ttk.Combobox(controls, values=options, state='readonly', width=16,
                                             font=ui_font(self.app.root, 11))
        self.send_key_control.set(f'{self.app.send_key} 发送')
        self.send_key_control.bind('<<ComboboxSelected>>', self.change_send_key)
        self.send_key_control.pack(side='left', padx=(0, 8))
        FlatButton(controls, '恢复默认快捷键', self.reset_shortcuts, icon='refresh', variant='ghost',
                   height=32, font_size=10).pack(side='left')
        self.shortcuts_notice = tk.StringVar(self)
        self.description(body, textvariable=self.shortcuts_notice).pack(fill='x', pady=(4, 0))
        self.description(body, SHORTCUT_FORMAT).pack(fill='x', pady=(4, 0))

        self.shortcut_entries = {}
        for item in SHORTCUTS:
            key = self.app.shortcut_keys[item.name]
            section = len(self.sections['shortcuts'])
            card = RoundedFrame(self.body, padding=(18, 10), radius=16)
            self.register_section('shortcuts', card, f'{item.description} {item.keys} {key}')
            body = card.body
            row = tk.Frame(body, bg=C['surface'])
            row.pack(fill='x')
            row.columnconfigure(0, weight=1)
            title = label(row, item.description, size=11, bold=True, anchor='w', justify='left')
            title.grid(row=0, column=0, sticky='ew', padx=(0, 12))
            title.bind('<Configure>', lambda event: event.widget.configure(wraplength=max(40, event.width)))
            entry = ttk.Entry(row, width=16, font=ui_font(self.app.root, 11))
            entry.insert(0, key)
            entry.grid(row=0, column=1, padx=(0, 8))
            entry.bind('<Return>', lambda event, item=item: self.change_shortcut(item))
            FlatButton(row, '保存', lambda item=item: self.change_shortcut(item), icon='check',
                       height=32, width=58, font_size=10).grid(row=0, column=2)
            notice = tk.StringVar(self, f'默认 {item.keys}')
            self.description(body, textvariable=notice).pack(fill='x', pady=(4, 0))
            self.shortcut_entries[item.name] = entry, notice, section

    def apply_shortcuts(self, send_key, keys, notice):
        try:
            self.app.update_shortcuts(send_key, keys)
        except ValueError as exc:
            notice.set(str(exc))
        except (OSError, sqlite3.Error):
            notice.set('无法保存快捷键，请检查记录文件夹是否可写。')
        else:
            return True
        return False

    def change_send_key(self, _event=None):
        send_key = self.send_key_control.get().split(' ', 1)[0]
        if self.apply_shortcuts(send_key, self.app.shortcut_keys, self.shortcuts_notice):
            self.shortcuts_notice.set('发送快捷键已保存。')
        self.send_key_control.set(f'{self.app.send_key} 发送')

    def change_shortcut(self, item):
        entry, notice, _ = self.shortcut_entries[item.name]
        keys = {**self.app.shortcut_keys, item.name: entry.get()}
        if self.apply_shortcuts(self.app.send_key, keys, notice):
            self.refresh_shortcut_entry(item)
            notice.set(f'已保存 · 默认 {item.keys}')
        return 'break'

    def refresh_shortcut_entry(self, item):
        entry, notice, index = self.shortcut_entries[item.name]
        key = self.app.shortcut_keys[item.name]
        entry.delete(0, 'end')
        entry.insert(0, key)
        notice.set(f'默认 {item.keys}')
        card, _ = self.sections['shortcuts'][index]
        self.sections['shortcuts'][index] = (card, f'快捷键 {item.description} {item.keys} {key}'.casefold())

    def reset_shortcuts(self):
        if self.apply_shortcuts(DEFAULT_SEND_KEY, DEFAULT_SHORTCUTS, self.shortcuts_notice):
            self.shortcuts_notice.set('已恢复默认快捷键。')
            self.send_key_control.set(f'{self.app.send_key} 发送')
            for item in SHORTCUTS:
                self.refresh_shortcut_entry(item)

    def build_about(self):
        about = self.card('about', 'Free AI', '版本 2.8.0', '使用说明 帮助 项目简介 项目愿景 数据自主 人工智能主体')
        for title, text in (
            ('为什么做 Free AI',
             '我们希望每个人都能掌握自己的数据和 AI 记忆。聊天、约定和一起积累的经验可以留在自己手里，'
             '换模型或服务时也能接着用，少依赖大公司的平台。'),
            ('现在可以做什么',
             '聊天和长期记忆保存在你的电脑上。你可以选择本地模型或在线服务，也可以查看、修改或删除记忆。'
             '同一个 AI 换了模型，仍可保留身份和已保存的经历。'),
            ('我们希望探索什么',
             '我们想通过长期对话和一起做事，探索真正的人工智能主体。'
             'AI 能不能延续自己的经历，从成功和失败中学习，并在遇到新证据时修正判断？这是我们想继续验证的研究问题。'),
        ):
            label(about, title, size=11, bold=True).pack(anchor='w', pady=(12, 3))
            self.description(about, text).pack(fill='x')
        self.actions(about, [('使用说明', 'info', lambda: os.startfile(ROOT / '使用说明.md'))])
        trainer = self.card('about', '训练工作台', '在同一窗口准备资料、训练、比较结果与改进经验。也可从左侧直接进入。',
                            '训练工作台 打开训练端', icon='grid')
        self.actions(trainer, [('进入训练工作台', 'grid', self.app.open_training)])
