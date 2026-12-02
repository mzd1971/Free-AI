"""Native plugin discovery and management entry points for Free AI."""
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import ttk

import harness_settings
from keyboard_shortcuts import is_ime_event
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, ScrollArea, display_scale, label, ui_font
from ui_motion import show_page


@dataclass(frozen=True)
class _Plugin:
    key: str
    title: str
    description: str
    icon: str
    action: str
    keywords: str = ''


_MAIN_TABS = {'installed': ('本机能力', 'grid'), 'connectors': ('MCP', 'code'), 'network': ('联网权限', 'globe')}
_TOOLS_TABS = ('connectors', 'network', 'indexes')
_SEARCH_LABELS = {'installed': '搜索本机能力', 'discover': '搜索目录', 'connectors': '搜索连接器'}
_CHAT_TOOLS = (
    _Plugin('web', '网页搜索与阅读', '搜索公开网页，并读取页面内容作为回答参考。联网权限随对话保存。',
            'globe', '管理联网权限', '联网 浏览器 网站 web'),
    _Plugin('skills', '技能库', '在聊天中选用内置技能，或导入自己的 SKILL.md。',
            'sparkle', '打开技能库', '任务 方法 导入 Agent Skills skill'),
    _Plugin('office-authoring', 'Office 文件', '读取 Word、Excel 和 PowerPoint 文件。回答可另存为 Office 文件。',
            'file', '添加 Office 文件', 'office 文档 表格 演示 docx xlsx pptx'),
)
_PROJECT_TOOLS = (
    _Plugin('execution', '项目执行工具', '配置项目助手使用的执行方式、编辑器和终端。',
            'terminal', '打开编程工具', '项目 文件 命令 执行 引擎 代码 code'),
    _Plugin('verified-experience', '验收经验', '浏览已通过项目检查的做法和原始验收记录。',
            'memory', '查看共同经历', '经验 记忆 验收 来源'),
    _Plugin('ai-migration', 'AI 迁移与项目证据', '预览和导出当前 AI，也可选择带走项目验收证据。',
            'file', '打开迁移', '导入 导出 备份 记忆 经验 Hermes'),
    _Plugin('training', '训练工作台', '准备训练数据、训练模型并查看训练记录和验收结果。',
            'grid', '打开工作台', '数据集 微调 经验 training'),
)
_HARNESS = _Plugin('harness', 'DeepSeek Harness', '为项目助手安装和配置可选的 DeepSeek Harness 执行组件。',
                   'terminal', '管理执行组件', 'dsh 项目 执行 审查 编程 代码 安装')
_MODELS = _Plugin('models', '聊天模型', '查找并下载可在本机使用的聊天模型。',
                  'memory', '浏览模型', '本机 本地 Hugging Face LLM 下载')
_LOCAL_MODELS = _Plugin('local-model-services', '本机模型服务', '连接 LM Studio、Ollama 或 Jan，读取可用模型。',
                        'memory', '配置本机连接', '本机 本地 模型 推理 localhost LM Studio Ollama Jan')
_MEDIA = _Plugin('media', '媒体扩展', '按需添加图片理解、视频识别和图片生成组件。',
                 'image', '浏览媒体扩展', '图片 视频 抽帧 视觉 多模态 下载')
_DICTATION = _Plugin('dictation', '麦克风输入', '本机识别录音，把文字加入当前草稿。',
                     'microphone', '使用麦克风', '语音 听写 录音 Whisper 转文字')
_COMFY_MEDIA = _Plugin('comfy-media', '图像与视频', '本机画图、文生视频和自定义 ComfyUI 工作流。',
                       'image', '打开生成面板', '画图 图片 视频 Wan H3 MiniMax ComfyUI 图生视频')
_OFFICE_PREVIEW = _Plugin('office-preview', 'Office 预览与转换', '生成 PDF 预览或转换格式，也可重新计算 Excel 公式。',
                         'file', '下载插件', 'office 文档 表格 预览 转换 pdf 重算')
_QLORA = _Plugin('training-qlora', '4-bit QLoRA 训练', '以 4-bit NF4 加载训练基座，降低 NVIDIA CUDA 训练的显存占用。',
                 'memory', '打开训练工作台', 'qlora bitsandbytes 本地训练 微调 量化')
_DISCOVERY = (
    ('可选扩展', (_HARNESS, _MEDIA, _DICTATION, _COMFY_MEDIA, _OFFICE_PREVIEW, _QLORA)),
    ('DeepSeek Harness 官方资源', (
        _Plugin('official_plugins', 'DeepSeek Harness 插件指南', '在浏览器查看 DSH 的插件索引和安装说明。',
                'globe', '查看官方指南', 'dsh 原生 第三方 市场 marketplace'),
        _Plugin('official_release', 'DeepSeek Harness 版本发布', '在浏览器查看上游版本信息和发布说明。',
                'file', '查看官方发布', 'dsh GitHub release 下载 更新'),
    )),
)


class PluginCenter(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C['bg'])
        self.app = app
        self.active_tab = 'installed'
        self.connectors = None
        self.network = None
        self.indexes = None
        self.query = tk.StringVar(self)
        self._queries = {}
        self._installed = ()
        self._rendered = None

        scale = display_scale(self)
        gap = round(10 * scale)
        self.surface = tk.Frame(self, bg=C['bg'])
        self.bind('<Configure>', self._layout_surface)
        heading = tk.Frame(self.surface, bg=C['bg'])
        heading.pack(fill='x', pady=(0, round(14 * scale)))
        self.tabs = {}
        self.tabs['discover'] = FlatButton(heading, '浏览目录', lambda: self.show_tab('discover'),
                                          icon='book', variant='secondary', height=34, font_size=10, radius=9)
        self.tabs['indexes'] = FlatButton(heading, '管理目录源', lambda: self.show_tab('indexes'),
                                         icon='settings', variant='secondary', height=34, font_size=10, radius=9)
        title = tk.Frame(heading, bg=C['bg'])
        title.pack(side='left', fill='x', expand=True)
        label(title, '工具与插件', size=21, bold=True, anchor='w').pack(fill='x')
        self.subtitle = label(title, size=10, color=C['muted'], anchor='w')
        self.subtitle.pack(fill='x', pady=(round(3 * scale), 0))
        self.subtitle.bind('<Configure>', lambda event: self.subtitle.configure(wraplength=max(1, event.width)))

        bar = tk.Frame(self.surface, bg=C['bg'])
        bar.pack(fill='x', pady=(0, gap))
        for key, (caption, icon) in _MAIN_TABS.items():
            button = FlatButton(bar, caption, lambda key=key: self.show_tab(key), icon=icon,
                                height=34, font_size=10, radius=9)
            button.pack(side='left', padx=(0, round(3 * scale)))
            self.tabs[key] = button

        self.search = RoundedFrame(bar, bg=C['input'], radius=10, padding=(6, 2), border=C['line'])
        search_icon = Icon(self.search.body, 'search', size=16, color=C['muted'])
        search_icon.pack(side='left', padx=(round(3 * scale), round(6 * scale)))
        self.search_entry = tk.Entry(self.search.body, textvariable=self.query, width=13, font=ui_font(self, 10),
                                     bg=C['input'], fg=C['text'], insertbackground=C['text'], bd=0,
                                     selectbackground=C['selection_bg'], selectforeground=C['selection_fg'],
                                     relief='flat', highlightthickness=0)
        self.search_entry.pack(side='left', fill='x', expand=True, ipady=round(6 * scale))
        self.search_prompt = label(self.search.body, size=10, color=C['muted'], anchor='w')
        for control in (search_icon, self.search_prompt):
            control.bind('<Button-1>', lambda _event: self.search_entry.focus_set())
        self.clear_button = FlatButton(self.search.body, '', self._clear_search, icon='close',
                                       variant='ghost', width=28, height=28, radius=8, font_size=9)
        self.search_entry.bind('<Escape>', self._clear_search)
        self.search_entry.bind('<FocusIn>', lambda _event: self._search_focus(True))
        self.search_entry.bind('<FocusOut>', lambda _event: self._search_focus(False))

        tk.Frame(self.surface, bg=C['card_border'], height=max(1, round(scale))).pack(fill='x')
        self.content = tk.Frame(self.surface, bg=C['bg'])
        self.content.pack(fill='both', expand=True, pady=(gap, 0))
        self.area = ScrollArea(self.content, scrollbar=True)
        self._trace = self.query.trace_add('write', self._apply_search)
        self.bind('<Destroy>', self._destroyed)
        self.show_tab('installed')

    def _layout_surface(self, event):
        self.surface.place(relx=.5, anchor='n', width=min(event.width, self.app.px(1000)), relheight=1)

    def _clear_search(self, event=None):
        if event is not None and is_ime_event(event):
            return None
        self.search_entry.focus_set()
        self.query.set('')
        return 'break'

    def _search_focus(self, focused):
        self.search.border = C['focus'] if focused else C['line']
        self.search.draw()
        self._update_search_prompt(focused)

    def _update_search_prompt(self, focused):
        if focused or self.query.get() or self.active_tab not in _SEARCH_LABELS:
            self.search_prompt.place_forget()
        else:
            self.search_prompt.place(in_=self.search_entry, rely=.5, anchor='w')

    def _apply_search(self, *_):
        query = self.query.get()
        self._update_search_prompt(self.focus_get() is self.search_entry)
        if query and not self.clear_button.winfo_manager():
            self.clear_button.pack(side='right', before=self.search_entry)
        elif not query and self.clear_button.winfo_manager():
            self.clear_button.pack_forget()
        if self.active_tab == 'connectors':
            self.connectors.set_query(query)
        else:
            self._render_catalog()

    def _destroyed(self, event):
        if event.widget is self:
            self.query.trace_remove('write', self._trace)

    def show_tab(self, tab, *, reset_search=False):
        if tab not in self.tabs:
            raise ValueError(f'未知插件标签页 {tab}')
        if tab == 'connectors' and self.connectors is None:
            from plugin_connectors_panel import ConnectorsPanel
            self.connectors = ConnectorsPanel(self.app, self.content)
        elif tab == 'network' and self.network is None:
            from plugin_tools_panel import NetworkPanel
            self.network = NetworkPanel(self.app, self.content)
        elif tab == 'indexes' and self.indexes is None:
            from plugin_tools_panel import PluginIndexesPanel
            self.indexes = PluginIndexesPanel(self.app, self.content)
        changed = self.active_tab != tab
        previous = getattr(self, self.active_tab) if self.active_tab in _TOOLS_TABS else self.area
        shown = getattr(self, tab) if tab in _TOOLS_TABS else self.area
        if changed:
            self._queries[self.active_tab] = self.query.get()
        self.active_tab = tab
        for key in _MAIN_TABS:
            self.tabs[key].configure(variant='selected' if key == tab else 'ghost')
        directory = self.tabs['discover']
        sources = self.tabs['indexes']
        if tab == 'discover':
            directory.pack_forget()
            sources.pack(side='right', padx=(8, 0))
            self.subtitle.configure(text='浏览可选扩展和 DeepSeek Harness 资源。')
        else:
            sources.pack_forget()
            directory.configure(text='返回目录' if tab == 'indexes' else '浏览目录')
            directory.pack(side='right', padx=(8, 0))
            self.subtitle.configure(text='管理本机能力、外部连接器和插件目录。' if tab != 'indexes'
                                   else '管理用于发现第三方插件的索引地址。')
        if tab in _SEARCH_LABELS:
            self.search_prompt.configure(text=_SEARCH_LABELS[tab])
            self.search.pack(side='right', padx=(6, 0))
        else:
            self.search.pack_forget()
        show_page(shown, previous if previous.winfo_manager() else None)
        if reset_search:
            self.query.set('')
        elif changed:
            self.query.set(self._queries.get(tab, ''))
        else:
            self._apply_search()
        self.refresh()
        if reset_search:
            self.area.canvas.yview_moveto(0)
        if previous is shown and changed:
            self.area.settle()

    def refresh(self):
        if self.active_tab in _TOOLS_TABS:
            getattr(self, self.active_tab).refresh()
        elif self.active_tab == 'installed':
            self._installed = self._installed_groups()
        self._render_catalog()
        self.sync_busy()

    def sync_busy(self):
        for key in _TOOLS_TABS:
            panel = getattr(self, key)
            if panel is not None:
                panel.sync_busy()

    def _installed_groups(self):
        downloaded = []
        try:
            configured = harness_settings.load_preferences(self.app.sessions)['executable']
            executable = Path(configured) if configured else harness_settings.default_executable()
            if executable.is_file():
                downloaded.append(_Plugin(_HARNESS.key, _HARNESS.title, '执行组件已下载，可在编程工具检查连接和选用。',
                                          _HARNESS.icon, _HARNESS.action, _HARNESS.keywords))
        except OSError:
            pass
        from office_preview import ready as office_preview_ready
        from training_extension import qlora_ready

        if office_preview_ready():
            downloaded.append(_Plugin(_OFFICE_PREVIEW.key, _OFFICE_PREVIEW.title, _OFFICE_PREVIEW.description,
                                      _OFFICE_PREVIEW.icon, '打开插件', _OFFICE_PREVIEW.keywords))
        if qlora_ready():
            downloaded.append(_QLORA)
        packages = getattr(self.app, 'package_rows', {})
        installed = {key: package for key, package in packages.items() if package.get('installed')}
        model_count = sum(package.get('kind') == 'model' for package in installed.values())
        models = _Plugin(_MODELS.key, _MODELS.title, f'已有 {model_count} 个本机模型。查找、下载或切换模型。',
                         _MODELS.icon, '管理模型', _MODELS.keywords) if model_count else _MODELS
        if 'speech-model' in installed:
            downloaded.append(_DICTATION)
        media = '、'.join(name for key, name in (
            ('vision', '看图'), ('video-decoder', '视频解码'), ('image-model', '图片生成')) if key in installed)
        if media:
            downloaded.append(_Plugin('media', _MEDIA.title, f'已下载 {media}。',
                                      _MEDIA.icon, '管理媒体扩展', _MEDIA.keywords))
        groups = (('常用', (models, *_CHAT_TOOLS)), ('项目与训练', _PROJECT_TOOLS),
                  ('按需连接', (_LOCAL_MODELS,)))
        return (*groups, ('已下载的扩展', tuple(downloaded))) if downloaded else groups

    def _render_catalog(self, *_):
        tab = self.active_tab
        if tab in _TOOLS_TABS:
            return
        groups = self._installed if tab == 'installed' else _DISCOVERY
        search = self.query.get().casefold().split()
        state = (tab, groups, search)
        if state == self._rendered:
            return
        self._rendered = state
        body = self.area.body
        for child in body.winfo_children():
            child.destroy()

        scale = display_scale(self)
        matched = False
        for group, plugins in groups:
            visible = [plugin for plugin in plugins if all(term in
                       f'{group} {plugin.title} {plugin.description} {plugin.keywords}'.casefold() for term in search)]
            if visible:
                matched = True
                label(body, group, size=12, bold=True).pack(anchor='w', padx=2, pady=(round(9 * scale), round(7 * scale)))
                for plugin in visible:
                    self._plugin_row(plugin, scale)
        if not matched:
            empty = RoundedFrame(body, padding=(18, 16), radius=13)
            empty.pack(fill='x', padx=(0, 8), pady=(8, 0))
            label(empty.body, '没有找到匹配的插件。', size=12, bold=True).pack(anchor='w')
            FlatButton(empty.body, '清除搜索', lambda: self.query.set(''), variant='secondary',
                       height=32, font_size=10).pack(anchor='w', pady=(8, 0))
        self.area.bind_wheel(body)
        self.area.canvas.yview_moveto(0)

    def _plugin_row(self, plugin, scale):
        row = tk.Frame(self.area.body, bg=C['bg'])
        row.pack(fill='x', padx=(0, round(8 * scale)))
        content = tk.Frame(row, bg=C['bg'])
        content.pack(fill='x', padx=round(3 * scale), pady=(round(9 * scale), round(10 * scale)))
        mark = RoundedFrame(content, bg=C['tint'], border=C['tint'], radius=9, padding=(8, 8))
        mark.pack(side='left', padx=(0, round(12 * scale)))
        Icon(mark.body, plugin.icon, size=21).pack()
        action = FlatButton(content, plugin.action, lambda: self.app.open_plugin_action(plugin.key, anchor=action),
                            icon='chevron_right', icon_side='right', variant='ghost',
                            height=32, font_size=10, radius=8)
        action.pack(side='right', padx=(round(10 * scale), 0))
        action.bind('<FocusIn>', lambda _event: self._scroll_to_card(row), add='+')
        copy = tk.Frame(content, bg=C['bg'])
        copy.pack(side='left', fill='x', expand=True)
        self._description(copy, plugin.title, title=True).pack(fill='x')
        self._description(copy, plugin.description).pack(fill='x', pady=(3, 0))
        tk.Frame(row, height=max(1, round(scale)), bg=C['card_border']).pack(fill='x')

    def _scroll_to_card(self, card):
        canvas, body = self.area.canvas, self.area.body
        top = card.winfo_rooty() - body.winfo_rooty()
        bottom = top + card.winfo_height()
        visible_top = canvas.canvasy(0)
        visible_height = canvas.winfo_height()
        if top < visible_top:
            canvas.yview_moveto(top / body.winfo_reqheight())
        elif bottom > visible_top + visible_height:
            canvas.yview_moveto((bottom - visible_height) / body.winfo_reqheight())

    @staticmethod
    def _description(parent, text, *, title=False):
        widget = label(parent, text, size=12 if title else 10, bold=title,
                       color=C['text'] if title else C['muted'], anchor='w', justify='left')
        widget.bind('<Configure>', lambda event: widget.configure(wraplength=max(1, event.width)))
        return widget
