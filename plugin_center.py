"""Native plugin discovery and management entry points for Free AI."""
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import ttk

import harness_settings
from ui_kit import COLORS as C, FlatButton, Icon, RoundedFrame, ScrollArea, display_scale, label, ui_font


@dataclass(frozen=True)
class _Plugin:
    key: str
    title: str
    description: str
    icon: str
    action: str
    keywords: str = ''


_TABS = {'installed': '已安装', 'discover': '发现', 'connectors': '连接器',
         'network': '联网工具', 'indexes': '自定义索引'}
_TOOLS_TABS = ('connectors', 'network', 'indexes')
_BUILT_INS = (
    ('对话工具', (
        _Plugin('web', '网页搜索与阅读', '搜索公开网页，并读取页面内容作为回答参考。',
                'globe', '管理联网权限', '联网 浏览器 网站 web'),
        _Plugin('memory', '长期记忆', '查看和管理 AI 的长期记忆，调整自动保存和联网授权。',
                'memory', '管理记忆', '知识 检索 memory'),
        _Plugin('skills', '技能与本机工具', '浏览写作、翻译、代码审查等技能，以及计算、JSON 检查和 CSV 统计工具。',
                'sparkle', '查看技能', '任务 skill'),
        _Plugin('office-authoring', 'Office 文件', '读取 Word、Excel 和 PowerPoint 文件。回答可另存为 Office 文件。',
                'file', '添加 Office 文件', 'office 文档 表格 演示 docx xlsx pptx'),
    )),
    ('项目与训练', (
        _Plugin('execution', '项目执行工具', '配置项目助手使用的执行方式、编辑器和终端。',
                'terminal', '打开编程工具', '项目 文件 命令 执行 引擎 代码 code'),
        _Plugin('training', '训练工作台', '准备训练数据、训练模型并查看训练记录和验收结果。',
                'grid', '打开工作台', '数据集 微调 经验 training'),
    )),
)
_HARNESS = _Plugin('harness', 'DeepSeek Harness', '为项目助手安装和配置可选的 DeepSeek Harness 执行组件。',
                   'terminal', '管理执行组件', 'dsh 项目 执行 审查 编程 代码 安装')
_MODELS = _Plugin('models', '聊天模型', '查找并下载可在本机使用的聊天模型。',
                  'memory', '浏览模型', '本机 本地 Hugging Face LLM 下载')
_MEDIA = _Plugin('media', '媒体扩展', '按需添加看图、语音识别和图片生成组件。',
                 'image', '浏览媒体扩展', '语音 转文字 图片 音频 多模态 下载')
_COMFY_MEDIA = _Plugin('comfy-media', '图像与视频', '本机画图，或连接 ComfyUI 运行 H3 等图像与视频工作流。',
                       'image', '打开生成面板', '画图 图片 视频 H3 MiniMax ComfyUI 图生视频')
_OFFICE_PREVIEW = _Plugin('office-preview', 'Office 预览与转换', '生成 PDF 预览或转换格式，也可重新计算 Excel 公式。',
                         'file', '下载插件', 'office 文档 表格 预览 转换 pdf 重算')
_DISCOVERY = (
    ('可选扩展', (_HARNESS, _MODELS, _MEDIA, _COMFY_MEDIA, _OFFICE_PREVIEW)),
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
        self._installed = ()
        self._rendered = None

        scale = display_scale(self)
        margin = round(24 * scale)
        gap = round(10 * scale)
        hero = RoundedFrame(self, bg=C['tint'], padding=(18, 14), radius=16)
        hero.pack(fill='x', padx=margin, pady=(gap, gap))
        top = tk.Frame(hero.body, bg=C['tint'])
        top.pack(fill='x')
        Icon(top, 'grid', size=24).pack(side='left', padx=(0, gap))
        label(top, '插件中心', size=21, bold=True).pack(side='left')
        self._description(hero.body, '管理 Free AI 内置工具、可选扩展和外部服务。').pack(fill='x', pady=(5, 0))

        bar = tk.Frame(self, bg=C['bg'])
        bar.pack(fill='x', padx=margin, pady=(0, gap))
        self.tabs = {}
        for key, title in _TABS.items():
            button = FlatButton(bar, title, lambda key=key: self.show_tab(key), width=78,
                                height=36, font_size=11, radius=9)
            button.pack(side='left', padx=(0, round(4 * scale)))
            self.tabs[key] = button

        self.search = tk.Frame(bar, bg=C['side'], highlightthickness=1, highlightbackground=C['card_border'])
        Icon(self.search, 'search', size=16, color=C['muted']).pack(side='left', padx=(gap, round(5 * scale)))
        search_label = label(self.search, '搜索插件', size=10, color=C['muted'])
        search_label.pack(side='left')
        self.search_entry = ttk.Entry(self.search, textvariable=self.query, width=14, font=ui_font(self, 10))
        self.search_entry.pack(side='left', fill='x', expand=True, padx=round(5 * scale), pady=round(2 * scale))
        search_label.bind('<Button-1>', lambda _event: self.search_entry.focus_set())
        self.search_entry.bind('<Escape>', lambda _event: self.query.set(''))
        self.search_entry.bind('<FocusIn>', lambda _event: self.search.configure(highlightbackground=C['focus']))
        self.search_entry.bind('<FocusOut>', lambda _event: self.search.configure(highlightbackground=C['card_border']))

        tk.Frame(self, bg=C['card_border'], height=1).pack(fill='x', padx=margin)
        self.content = tk.Frame(self, bg=C['bg'])
        self.content.pack(fill='both', expand=True, padx=margin, pady=(gap, 0))
        self.area = ScrollArea(self.content, scrollbar=True)
        self._trace = self.query.trace_add('write', self._render_catalog)
        self.bind('<Destroy>', self._destroyed)
        self.show_tab('installed')

    def _destroyed(self, event):
        if event.widget is self:
            self.query.trace_remove('write', self._trace)

    def show_tab(self, tab):
        if tab not in _TABS:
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
        self.active_tab = tab
        for key, button in self.tabs.items():
            button.configure(variant='selected' if key == tab else 'ghost')
        for key in _TOOLS_TABS:
            panel = getattr(self, key)
            if panel is not None and key != tab:
                panel.pack_forget()
        if tab in _TOOLS_TABS:
            self.search.pack_forget()
            self.area.pack_forget()
            getattr(self, tab).pack(fill='both', expand=True)
        else:
            self.search.pack(side='right', padx=(6, 0))
            self.area.pack(fill='both', expand=True)
        self.refresh()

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

        if office_preview_ready():
            downloaded.append(_Plugin(_OFFICE_PREVIEW.key, _OFFICE_PREVIEW.title, _OFFICE_PREVIEW.description,
                                      _OFFICE_PREVIEW.icon, '打开插件', _OFFICE_PREVIEW.keywords))
        packages = getattr(self.app, 'package_rows', {})
        installed = {key: package for key, package in packages.items() if package.get('installed')}
        model_count = sum(package.get('kind') == 'model' for package in installed.values())
        if model_count:
            downloaded.append(_Plugin('models', '本机聊天模型', f'已有 {model_count} 个可用的本机聊天模型。',
                                      _MODELS.icon, '管理模型', _MODELS.keywords))
        media = '、'.join(name for key, name in (
            ('vision', '看图'), ('speech-model', '语音识别'), ('image-model', '图片生成'),
        ) if key in installed)
        if media:
            downloaded.append(_Plugin('media', _MEDIA.title, f'已下载 {media}。',
                                      _MEDIA.icon, '管理媒体扩展', _MEDIA.keywords))
        return (*_BUILT_INS, ('已下载的扩展', tuple(downloaded))) if downloaded else _BUILT_INS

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
                    self._card(plugin, scale)
        if not matched:
            empty = RoundedFrame(body, padding=(18, 16), radius=13)
            empty.pack(fill='x', padx=(0, 8), pady=(8, 0))
            label(empty.body, '没有找到匹配的插件。', size=12, bold=True).pack(anchor='w')
            FlatButton(empty.body, '清除搜索', lambda: self.query.set(''), variant='secondary',
                       height=32, font_size=10).pack(anchor='w', pady=(8, 0))
        self.area.bind_wheel(body)
        self.area.canvas.yview_moveto(0)

    def _card(self, plugin, scale):
        card = RoundedFrame(self.area.body, padding=(13, 10), radius=12)
        card.pack(fill='x', padx=(0, round(8 * scale)), pady=(0, round(7 * scale)))
        mark = RoundedFrame(card.body, bg=C['tint'], border=C['tint'], radius=9, padding=(8, 8))
        mark.pack(side='left', padx=(0, round(12 * scale)), anchor='n')
        Icon(mark.body, plugin.icon, size=21).pack()
        action = FlatButton(card.body, plugin.action, lambda: self.app.open_plugin_action(plugin.key),
                            variant='primary' if plugin.key == 'harness' and self.active_tab == 'discover' else 'secondary',
                            height=32, font_size=10, radius=8)
        action.pack(side='right', padx=(round(10 * scale), 0))
        action.bind('<FocusIn>', lambda _event: self._scroll_to_card(card), add='+')
        copy = tk.Frame(card.body, bg=C['surface'])
        copy.pack(side='left', fill='x', expand=True)
        self._description(copy, plugin.title, title=True).pack(fill='x')
        self._description(copy, plugin.description).pack(fill='x', pady=(3, 0))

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
