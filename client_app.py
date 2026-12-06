"""Free AI: conversations, optional capabilities and an embedded training workspace."""
import json
import logging
import os
import queue
import re
import shutil
import sqlite3
import threading
import time
import tkinter as tk
from contextlib import nullcontext
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

from app_state import ACTIVE_DRAFT_SESSION, CONTEXTS, EXCERPT_DRAFT_LIMIT, FOLLOWUP_LIMIT, Sessions
from capability_manager import PackageManager
from chat_code_actions import ChatCodeActions
from composer_recall import ComposerRecall
from model_catalog import RECOMMENDED_CHAT_MODEL_ID, chat_models, is_chat_model, model_name
from app_skills import skill_catalog, get_skill, execute_skill
from api_settings import APISettings, is_local_service
from conversation_popovers import (ActionOption, ActionPopover, ContextUsagePopover, ConversationExcerptPopover,
                                   ConversationSearchPopover, MessageBookmarksPopover, ProjectFilePopover,
                                   TranscriptMessagePopover, attachment_options, capability_options,
                                   context_options, model_options, project_workspace_options, quick_action_options,
                                   sidebar_more_options, sidebar_task_options, skill_options, workspace_mode_options)
from conversation_sidebar import ConversationSidebar
from desktop_app import DesktopApp as ExistingActions, size_text
from epistemology import KnowledgeStore
from keyboard_shortcuts import (CONTROL, SHIFT, install_shortcuts, key_modifiers, position_windows_ime,
                                load_shortcut_preferences, save_shortcut_preferences,
                                shortcut_available, shortcut_hint)
from memory_route_runtime import routing_configured
from media_request import parse_media_request
from memory_cache_usage import MemoryCachePopover, read_memory_cache
from paths import ROOT, ARTIFACTS
from sidebar_rail import SidebarRail
from accent_colors import ACCENT_CHOICES, NEUTRAL_CHOICES, accent_palette, neutral_palette
from system_theme import SystemThemeWatcher, system_theme
from ui_kit import (COLORS as C, CLIENT_SKINS, CLIENT_LIGHT_COLORS, CYBER_COLORS, DARK_COLORS,
                    FONT, FlatButton, RoundedFrame, ScrollArea,
                    apply_theme, editable_text, label, paint_circuit, setup_theme, ui_font, set_text_size, text_scale)
from ui_motion import ActivityPulse, animate, settle_page, show_page
from ui_preferences import TEXT_SIZES, load_text_size, save_text_size
from video_recognition import is_video_path


BUSY_DRAFT_HINT = '当前任务结束后再发送。你可以继续编辑草稿。'
DEFAULT_IMAGE_PROMPT = '请识别这张图片，简要描述主要内容，并转写其中清晰可见的文字。'
DEFAULT_VIDEO_PROMPT = '请概括这段视频的主要内容，并在描述可见事件时标注对应的抽样时间。'
CHAT_VISIT_LIMIT = 60
MESSAGE_BODY_TAG = 'saved-message-'
SAVED_BODY_TAG = 'saved-body'
MARKDOWN_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})([^\r\n]*)\r?$')


def _transcript_quote_options(app, owner, quote):
    options = []
    if not app._active_chat_archived and app.input.cget('state') != 'disabled':
        options.append(ActionOption('current-draft', '加入当前草稿', '', 'plus',
                                    lambda: app._use_transcript_quote(owner, quote)))
    if not app.busy:
        options.append(ActionOption('new-chat', '在新对话追问', '', 'branch',
                                    lambda: app._use_transcript_quote(owner, quote, new_chat=True)))
    return (('', options),)


def _saved_message_options(app, owner, index, state, visible_text, code=None):
    role, _, marked = state

    def run(action):
        return lambda: app._run_saved_message_action(owner, index, state, visible_text, action)

    options = [ActionOption('copy', '复制消息', '', 'copy', run('copy'))]
    if code:
        options.insert(0, ActionOption('copy-code', '复制代码', '', 'copy',
                      lambda: app._run_saved_message_action(owner, index, state, code, 'copy-code')))
    if not app.busy:
        options.append(ActionOption('bookmark', '移除书签' if marked else '添加书签', '', 'bookmark', run('bookmark')))
        options.append(ActionOption('fork', '从此处分支', '', 'branch', run('fork')))
        if role == 'user':
            options.append(ActionOption('edit-prompt', '在分支中修改提问', '', 'edit', run('edit')))
    return (('', options),)


CHECK_RESULT_LABELS = {'passed': '已通过', 'failed': '未通过', 'stopped': '已停止',
                       'timeout': '超时', 'error': '未能执行', 'stale': '需重新运行', 'blocked': '尚未执行'}
MEMORY_READ_NOTICE = r'\[长期记忆\] 本轮向模型提供了 [1-9][0-9]* 条记忆作为参考。'
LEGACY_MEMORY_NOTICE = re.compile(
    rf'(?:\n\n(?:{MEMORY_READ_NOTICE}|\[长期记忆\] AI 已记下：[^\r\n]+。可在“长期记忆”查看并核实。))+\Z'
)


def _visible_answer(content, notice=None):
    if notice is None and (suffix := LEGACY_MEMORY_NOTICE.search(content.rstrip('\r\n'))):
        return content[:suffix.start()]
    return content


def _same_project_check(manual, fixed):
    return bool(manual and fixed and manual == {k: v for k, v in fixed.items() if k not in ('source', 'repair_attempt')})


def _project_check_rows(result, turn):
    manual, fixed = result.get('acceptance'), result.get('fixed_check')
    if _same_project_check(manual, fixed):
        records = (('fixed_check', '固定检查（手动重跑）', fixed),)
    else:
        records = (('acceptance', '手动检查', manual), ('fixed_check', '固定检查', fixed))
    rows = []
    for key, title, check in records:
        if check:
            outcome = 'stale' if check.get('stale') else check.get('status')
            rows.append({'title': title, 'description': CHECK_RESULT_LABELS.get(outcome, '尚未确认'),
                         'icon': 'checklist', 'key': key, 'turn': turn})
    return rows


class ClientApp(ExistingActions):
    """Reuse tested file/audio actions; own a deliberately small client interface."""
    def __init__(self, root):
        self.root = root
        # Fonts follow Tk's DPI; fixed dimensions need the same display scale.
        self.density = max(1.0, float(root.tk.call('tk', 'scaling')) / (96 / 72))
        root._free_ai_display_scale = self.density
        root._free_ai_match_caption = True
        px = self.px
        self.sessions = Sessions(ARTIFACTS)
        try:
            self.ai_profile = self.sessions.ai_profile(self.sessions.get('client_active_ai', 'freeai'))
        except ValueError:
            self.ai_profile = self.sessions.ai_profile()
        self.ai_id = self.ai_profile['id']
        self.draft_ai_id = self.ai_id
        self._ai_panel = self._composer_api = None
        self._model_available = False
        self._knowledge_stores = {}
        self.theme_preference = self.sessions.get('client_theme', 'light')
        if self.theme_preference not in CLIENT_SKINS.values():
            self.theme_preference = 'light'
        self.accent_preference = self.sessions.get('client_accent', 'default')
        if self.accent_preference not in ACCENT_CHOICES.values():
            self.accent_preference = 'default'
        self.neutral_preference = self.sessions.get('client_neutral', 'default')
        if self.neutral_preference not in NEUTRAL_CHOICES.values():
            self.neutral_preference = 'default'
        self.theme = system_theme() if self.theme_preference == 'system' else self.theme_preference
        setup_theme(root, 'Free AI', (px(1440), px(900)), theme=self.theme, text_size=load_text_size(),
                    min_size=(px(940), px(640)), palette=self._appearance_palette(self.theme))
        font_families = {name.casefold(): name for name in tkfont.families(root)}
        self._reading_family = font_families.get('noto sans sc', FONT)
        self._code_family = font_families.get('cascadia mono', 'Consolas')
        self._reading_font = ui_font(root, 11, family=self._reading_family)
        self.events, self.buttons = queue.Queue(), []
        self.busy, self.cancellable, self.downloading = False, False, None
        self.generation_cancel, self.download_cancel = threading.Event(), threading.Event()
        self.manager, self.knowledge = PackageManager(), self.knowledge_for_ai(self.ai_id)
        from agent_memory import AgentMemoryStore
        self.personal_memory = AgentMemoryStore()
        self.api_settings = APISettings(ARTIFACTS)
        self.backend = 'api' if self.sessions.get('client_backend') == 'api' else 'local'
        # Existing files are only a cache, not consent to choose or load a model.
        self.selected_model = self.sessions.get('client_model')
        if not is_chat_model(self.manager.catalog, self.selected_model):
            self.selected_model = None
        saved_skill = self.sessions.get('client_skill', 'general')
        self.skill = tk.StringVar(value=saved_skill if saved_skill in {s['id'] for s in skill_catalog()} else 'general')
        self.skill_file = None
        self.cap_section = 'models'
        self.session_id, self.pending_chat, self.last_episode = None, None, None
        self._chat_visits = {}
        self._unread_sessions = ()
        self._saved_reading_position = None
        self._excerpt_source = None
        self._conversation_titles = {}
        self._active_chat_archived = False
        self._session_context_usage = {}
        self._context_usage_popover = None
        self._memory_cache_usage = self._memory_cache_popover = self._memory_cache_job = None
        self.draft_session_id = None
        self._saved_draft = self._draft_save_id = self._composer_size_id = None
        self._followups = []
        self._armed_followups = None
        self._followup_editor = None
        self._composer_ime_id = self._composer_ime_anchor = None
        self._memory_drawer = self._closing = False
        self._pending_memory_activity = {}
        self._chat_memory_undo = None
        self.history, self.last_answer, self.streamed = [], '', ''
        self._reasoning_views, self._plain_reasoning_current = [], None
        self._plain_wait_pulse = None
        self._plain_reasoning_buffer = ''
        self._plain_format_start = '1.0'
        self._reasoning_width = None
        self.image_path = None
        self.trainer = None
        self.studio = None
        self._studio_child = False
        self._batch_active = False
        self.plugins_panel = None
        self._training_active = False
        self._trainer_status_trace = None
        self.tool_mode = tk.BooleanVar(value=False)
        self.last_tool_result = None
        self.context = tk.StringVar(value=self.sessions.get('context', next(iter(CONTEXTS))))
        if self.context.get() not in CONTEXTS:
            self.context.set(next(iter(CONTEXTS)))
        self.status = tk.StringVar()
        self.model_state = tk.StringVar(value='未启用模型')
        self.send_key, self.shortcut_keys = load_shortcut_preferences(self.sessions)
        self.chat_hint = tk.StringVar(value=shortcut_hint(self.send_key))
        self.download_status = tk.StringVar()
        self.sidebar_rail = SidebarRail(root, commands={
            'home': self.return_to_chat, 'files': self.show_current_files, 'tasks': self.show_sidebar_tasks,
            'plugins': self.show_plugins, 'studio': self.open_studio, 'more': self.show_sidebar_more,
        }, show_usage=self.show_memory_cache, px=px)
        self.sidebar_rail.pack(side='left', fill='y')
        self.sidebar_rail.bind('<Destroy>', self._stop_memory_cache_refresh, add='+')
        self.sidebar = ConversationSidebar(self)
        self.sidebar.pack(side='left', fill='y')
        self.buttons.append(self.sidebar.mode_button)
        self.new_chat_button = self.sidebar.new_chat_button
        self.plugins_button = self.sidebar_rail.buttons['plugins']
        self.more_button = self.sidebar_rail.buttons['more']
        self.session_search_button = self.sidebar.search_button
        main = self.main = tk.Frame(root, bg=C['side'])
        main.pack(side='left', fill='both', expand=True)
        self.workspace_shell = RoundedFrame(main, bg=C['bg'], radius=14, padding=(5, 5),
                                            border=C['card_border'])
        self.workspace_shell.pack(fill='both', expand=True, padx=(px(4), px(8)), pady=(px(6), px(8)))
        workspace_surface = self.workspace_shell.body
        header = self.header = tk.Frame(workspace_surface, bg=C['bg'])
        header.pack(fill='x', padx=px(10), pady=(px(2), 0))
        self.page_title = tk.StringVar(value='新的对话')
        self.sidebar_button = FlatButton(
            header, '', self.toggle_sidebar, icon='sidebar', variant='ghost',
            width=34, height=34, font_size=11, press_outline=True)
        self.sidebar_button.pack(side='left', padx=(0, px(6)))
        self.chat_back_button = FlatButton(header, '', self.navigate_conversation, icon='chevron_left',
                                           variant='ghost', width=30, height=34, font_size=10)
        self.chat_forward_button = FlatButton(header, '', lambda: self.navigate_conversation(forward=True),
                                              icon='chevron_right', variant='ghost', width=30, height=34,
                                              font_size=10)
        self.back_to_chat_button = FlatButton(header, '返回对话', self.return_to_chat,
            icon='arrow_left', variant='ghost', height=34, font_size=11)
        self.details_button = FlatButton(
            header, '', self.toggle_project_details, icon='panel', variant='ghost',
            width=36, height=34, font_size=11, press_outline=True)
        self.undo_memory_button = FlatButton(header, '撤销记忆更正', self.undo_memory_correction,
                                            icon='arrow_left', variant='ghost', height=34, font_size=10)
        self.excerpt_source_button = FlatButton(header, '回到原对话', self._open_excerpt_source,
                                                icon='arrow_left', variant='ghost', height=34, font_size=10)
        self._archive_badge = label(header, '已归档', size=9, color=C['muted'])
        self.header_title = label(header, textvariable=self.page_title, size=11, bold=True, anchor='w')
        self.header_title.pack(side='left', fill='x', expand=True, pady=px(5))
        self.workspace_header_rule = tk.Frame(workspace_surface, bg=C['card_border'], height=max(1, px(1)))
        self.workspace_header_rule.pack(fill='x', padx=px(10), pady=(px(4), 0))
        self._header_circuit = tk.Canvas(workspace_surface, bg=C['bg'], height=18, highlightthickness=0, bd=0)
        self._header_circuit.bind('<Configure>', lambda event: paint_circuit(event.widget))
        self.footer = tk.Frame(workspace_surface, bg=C['bg'])
        self.footer_notice = label(self.footer, size=9, color=C['muted'], anchor='w', justify='left')
        self.footer_notice.pack(side='left', fill='x', expand=True)
        self.footer_notice.bind('<Configure>', lambda event: self.footer_notice.configure(wraplength=max(80, event.width)))
        self.stop_task_button = FlatButton(self.footer, '停止', self.stop_generation, icon='stop', variant='ghost', width=70, height=28, font_size=10)
        self.approval_review_button = FlatButton(self.footer, '查看待确认操作', self._review_pending_approval,
                                                 icon='shield', variant='secondary', height=28, font_size=10)
        self.progress = ttk.Progressbar(workspace_surface, mode='indeterminate', length=30)
        self.host = tk.Frame(workspace_surface, bg=C['bg'])
        self.host.pack(fill='both', expand=True)
        self.pages = [tk.Frame(self.host, bg=C['bg']) for _ in range(5)]
        self.current_page = 0
        self.build_chat(self.pages[0])
        from project_chat import ProjectConversation
        self.project = ProjectConversation(self)
        self.project.enabled.trace_add('write', self._sync_workspace_mode)
        from memory_panel import MemoryPanel
        self.memories = MemoryPanel(self)
        from task_tray import TaskTray
        self.task_tray = TaskTray(self)
        self.build_capabilities(self.pages[1])
        self.build_settings(self.pages[2])
        self.refresh_recent()
        active = self.sessions.get('client_ai_session:' + self.ai_id)
        if active is None and self.ai_id == 'freeai':
            active = self.sessions.get(ACTIVE_DRAFT_SESSION)
        if active == '':
            self.load_conversation(None)
        elif (isinstance(active, str) and self.sessions.has_session(active)
              and self.sessions.session_agent(active) == self.ai_id):
            self.load_conversation(active)
        elif self.recent_rows:
            self.load_conversation(self.recent_rows[0][0])
        else:
            self.load_conversation(None)
        self.refresh_capabilities()
        self.select_page(0)
        self.status.trace_add('write', self._sync_footer)
        self.apply_text_layout()
        install_shortcuts(self)
        self.transcript.bind('<Configure>', lambda event: self._resize_reasoning_views(), add='+')
        root.bind('<<FreeAITextSizeChanged>>', lambda event: self.apply_text_layout(), add='+')
        root.bind('<Configure>', self._layout_sidebar, add='+')
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.report_callback_exception = self.callback_error
        self.poll_id = root.after(60, self.poll)
        from memory_algorithm_auto import MemoryAlgorithmAutomation
        self.memory_automation = MemoryAlgorithmAutomation(self)
        self._system_theme_watcher = SystemThemeWatcher(root, self._apply_skin)
        self._sync_skin_decorations()
        self._sync_skin_preference()
        self._memory_cache_job = root.after_idle(self._refresh_memory_cache)

    def px(self, value):
        return round(value * self.density)

    def knowledge_for_ai(self, agent_id):
        if agent_id not in self._knowledge_stores:
            self.sessions.ai_profile(agent_id)
            path = None if agent_id == 'freeai' else ARTIFACTS / 'agent' / 'identities' / agent_id / 'knowledge.sqlite3'
            self._knowledge_stores[agent_id] = KnowledgeStore(path)
        return self._knowledge_stores[agent_id]

    def can_change_ai(self):
        automation = getattr(self, 'memory_automation', None)
        if self.busy or (automation is not None and (automation.running or automation._probing)):
            self.status.set('当前任务结束后再切换或编辑 AI，避免记忆保存到其他身份。')
            return False
        return True

    def open_ai_identities(self):
        if not self.can_change_ai():
            return
        if self._ai_panel is not None and self._ai_panel.winfo_exists():
            if self._ai_panel.opened:
                self._ai_panel.dismiss()
                return
            self._ai_panel.destroy()
        from ai_identity_panel import AIIdentityPanel
        self._ai_panel = AIIdentityPanel(self)
        self._ai_panel.open(self.ai_button)

    def select_ai(self, agent_id):
        if not self.can_change_ai():
            return False
        try:
            self.sessions.ai_profile(agent_id)
            active = self.sessions.get('client_ai_session:' + agent_id, '')
            if not (isinstance(active, str) and active and self.sessions.has_session(active)
                    and self.sessions.session_agent(active) == agent_id):
                active = None
            if not self.load_conversation(active, agent_id=agent_id):
                return False
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('无法切换 AI，当前对话和草稿仍保留。')
            return False
        self.select_page(0)
        self.status.set('')
        return True

    def refresh_ai_identity(self):
        self.ai_profile = self.sessions.ai_profile(self.ai_id)
        name = self.ai_profile['name']
        self.ai_button.configure(text=name)
        self.hero_title.configure(text='与 ' + name + ' 对话')
        self.memories.refresh()
        self.task_tray.sync_identity()

    def record_shared_experience(self, message, answer, *, session_id, turn_key, agent_id,
                                 workspace='', allowed=False, status='replied', mode='chat'):
        if not allowed or self.generation_cancel.is_set():
            return ''
        try:
            if self.sessions.session_agent(session_id) != agent_id:
                raise ValueError('经历的身份与原对话不一致。')
            from shared_experience import record_shared_experience
            saved = record_shared_experience(self.personal_memory, message, answer, agent_id=agent_id,
                session_id=session_id, turn_key=turn_key, workspace=workspace, status=status, mode=mode)
            if saved:
                self.memories.refresh()
                return '\n\n[共同经历] 已记下这次交流，可在“长期记忆”查看、核实或删除。'
        except Exception:
            logging.exception('Unable to save shared experience')
            return '\n\n[共同经历] 本次经历未能保存，对话记录仍然保留。'
        return ''

    def classify_turn_memory(self, message, context):
        from memory_routing import decide_memory_route
        from qwen_chat import runtime

        return decide_memory_route(runtime, message, context=context, cancel_event=self.generation_cancel)

    def record_routed_memory(self, route, message, answer, *, session_id, turn_key, agent_id,
                             workspace='', status='replied', mode='chat'):
        if (route is None or route.action != 'save' or self.generation_cancel.is_set()
                or status not in ('replied', 'completed', 'review')):
            return ''
        from memory_routing import save_routed_memory
        try:
            if self.sessions.session_agent(session_id) != agent_id:
                raise ValueError('记忆身份与对话不一致。')
            if (' '.join(route.source.split()) == ' '.join(message.split())
                    and (shared := self.record_shared_experience(
                        route.source, answer, session_id=session_id, turn_key=turn_key, agent_id=agent_id,
                        workspace=workspace, allowed=True, status=status, mode=mode))):
                return shared
            updates = save_routed_memory(self.personal_memory, route, agent_id=agent_id,
                                         workspace=workspace, session_id=session_id)
            return self.memories.update_notice(updates)
        except (OSError, sqlite3.Error, ValueError):
            logging.exception('Unable to save classified memory')
            return '\n\n[长期记忆] 本轮记忆未能保存。你可以手工保存。'

    def select_page(self, index):
        self._close_active_popover()
        if index != 0:
            self._save_reading_position()
            self.close_conversation_find(restore_focus=False)
        if index == 3:
            self._ensure_training()
        if index == 4 and self.studio is None:
            from agent_studio import AgentStudio
            self.studio = AgentStudio(self.pages[4], self)
            self.studio.pack(fill='both', expand=True)
        was_studio_child = self._studio_child
        self._studio_child = index in (2, 3) and (
            self.current_page == 4 or (was_studio_child and index == self.current_page))
        had_own_nav = self.current_page in (2, 4) or was_studio_child
        has_own_nav = index in (2, 4) or self._studio_child
        if has_own_nav and not had_own_nav:
            self._sidebar_before_settings = bool(self.sidebar.winfo_manager())
        if has_own_nav:
            self.sidebar.pack_forget()
        elif had_own_nav and getattr(self, '_sidebar_before_settings', False):
            self.sidebar.pack(side='left', fill='y', before=self.main)
        previous = self.pages[self.current_page]
        distance = -10 if index == 0 else 10
        show_page(self.pages[index], previous if previous.winfo_manager() else None, dy=self.px(distance))
        self.current_page = index
        if index == 0:
            self.back_to_chat_button.pack_forget()
        else:
            self.back_to_chat_button.configure(text='返回工作台' if self._studio_child else '返回对话',
                command=self.open_studio if self._studio_child else self.return_to_chat)
            self.back_to_chat_button.pack(side='left', padx=(0, self.px(10)), before=self.sidebar_button)
        self.update_navigation_rail()
        self.page_title.set(self._conversation_titles.get(self.session_id, '新对话') if index == 0 else
                            ['对话', '模型与扩展', '设置', '训练工作台', '智能体工作台'][index])
        self.update_chat_header()
        self._sync_footer()
        if index == 3:
            self.trainer.on_show()
        elif index == 4:
            self.studio.on_show()
        if index == 0:
            self.layout_chat()
        elif index == 2 and hasattr(self, 'settings_panel'):
            self.settings_panel.on_show()

    def return_to_chat(self):
        """Leave settings without creating a session or replacing the draft."""
        self.select_page(0)
        self.input.focus_set()

    def update_navigation_rail(self):
        active = 'home' if self.current_page == 0 else None
        if self.current_page == 4 or self._studio_child:
            active = 'studio'
        if self.current_page == 2 and self.settings_panel.category == 'plugins' and not self.settings_panel.query.get():
            active = 'plugins'
        self.sidebar_rail.set_active(active)

    def show_general_settings(self):
        self.select_page(2)
        self.settings_panel.select_category('general')

    def open_studio(self):
        self.select_page(4)

    def studio_batch_changed(self, active):
        if not active and not self._batch_active:
            return
        if active:
            self.generation_cancel.clear()
        self._batch_active = self.busy = self.cancellable = active
        self.status.set('正在运行本地批量推理。' if active else '本地批量推理已结束，可在工作台查看逐条结果。')
        self._sync_task_controls()

    def show_sidebar_more(self):
        return self._show_conversation_popover(self.more_button, '更多操作', sidebar_more_options,
                                               compact=True, width=420, placement='right')

    def show_sidebar_tasks(self):
        return self._show_conversation_popover(self.sidebar_rail.buttons['tasks'], '任务', sidebar_task_options,
                                               compact=True, width=335)

    def show_task_activity(self):
        if self.current_page != 0:
            self.select_page(0)
        if not self.sidebar.winfo_manager():
            self.toggle_sidebar()
        if not self.sidebar.activity_view:
            self.sidebar.toggle_activity()

    def show_plugins(self, tab='installed'):
        if self.current_page != 2:
            self.select_page(2)
        self.settings_panel.select_category('plugins', plugin_tab=tab)

    def open_plugin_action(self, key, *, anchor=None):
        if key == 'web':
            self.show_plugins('network')
        elif key in ('execution', 'harness'):
            if self.current_page != 2:
                self.select_page(2)
            self.settings_panel.select_category('coding')
            if key == 'harness' and not self.busy:
                from harness_panel import ENGINES
                panel = self.settings_panel.harness
                panel.engine.set(next(name for name, value in ENGINES.items() if value == 'harness'))
                panel.sync_busy()
        elif key == 'memory':
            self.memories.show_settings()
        elif key == 'verified-experience':
            self.memories.show_experiences()
        elif key == 'skills':
            if self.current_page != 2:
                self.select_page(2)
            self.settings_panel.select_category('skills')
        elif key in ('models', 'media'):
            self.show_capabilities('extensions' if key == 'media' else key)
        elif key == 'dictation':
            return self.dictation.start()
        elif key == 'comfy-media':
            from media_panel import show_media

            self._close_active_popover()
            return show_media(self)
        elif key in ('training', 'training-qlora'):
            self.open_training()
            if key == 'training-qlora':
                self.trainer.select_page(0)
                self.trainer.select_training_method('qlora')
        elif key == 'local-model-services':
            from local_model_plugins import open_local_model_plugins

            return open_local_model_plugins(self, anchor or self.plugins_button)
        elif key == 'ai-migration':
            if self.can_change_ai():
                from ai_migration_panel import AIMigrationDialog

                return AIMigrationDialog(self)
        elif key == 'office-authoring':
            self.attach_office()
        elif key == 'office-preview':
            from office_panel import show_preview_plugin

            show_preview_plugin(self)
        elif key in ('official_release', 'official_plugins'):
            import webbrowser
            url = ('https://github.com/deepseek-ai/deepseek-harness/releases' if key == 'official_release'
                   else 'https://deepseek-harness.github.io/deepseek-harness/guide/plugin-market')
            webbrowser.open(url)
        else:
            raise ValueError('未知插件入口。')

    def attach_office(self):
        from office_panel import attach_office

        attach_office(self)

    def export_office(self):
        from office_panel import export_office

        export_office(self)

    def export_conversation(self):
        if self.busy or self._closing or self.current_page != 0 or not self.session_id or not self.history:
            return
        from conversation_export import conversation_filename, export_conversation_markdown

        owner = (self.ai_id, self.session_id)
        title = self._conversation_titles.get(self.session_id, '对话')
        ai_name = self.ai_profile['name']
        messages = tuple(self.history)
        path = filedialog.asksaveasfilename(parent=self.root, title='导出对话', defaultextension='.md',
                                           initialfile=conversation_filename(title),
                                           filetypes=[('Markdown 文档', '*.md')])
        if not path or self._closing or self.current_page != 0 or owner != (self.ai_id, self.session_id):
            return
        try:
            notices = self.sessions.memory_notices(owner[1])
            transcript = ({'role': message['role'], 'content': _visible_answer(message['content'], notices.get(index))}
                          if message['role'] == 'assistant' else message for index, message in enumerate(messages))
            export_conversation_markdown(path, title=title, ai_name=ai_name, messages=transcript)
        except (OSError, sqlite3.Error, ValueError):
            logging.exception('Could not export the conversation')
            self.status.set('对话导出失败，请检查保存位置后重试。')
            return
        self.status.set('已导出对话 · ' + Path(path).name)
        return Path(path)

    def export_project_delivery(self):
        card = self._delivery_export_card()
        if card is None:
            return
        from conversation_export import conversation_filename
        from project_delivery_export import export_project_delivery_markdown

        owner = self.ai_id, self.session_id
        result, activity = card.result, card.activity
        title = self._conversation_titles.get(self.session_id, '对话')
        project_name = Path(card.workspace).name or '项目'
        path = filedialog.asksaveasfilename(parent=self.root, title='导出交付记录', defaultextension='.md',
                                           initialfile=conversation_filename(f'{project_name} · 交付记录'),
                                           filetypes=[('Markdown 文档', '*.md')])
        if (not path or owner != (self.ai_id, self.session_id) or self._delivery_export_card() is not card
                or card.result is not result or card.activity != activity):
            return
        try:
            destination = export_project_delivery_markdown(
                path, workspace=card.workspace, conversation_title=title, ai_name=self.ai_profile['name'],
                status=card.status_text(result.get('status')), result=result,
                reverted='[已撤回文件修改]' in activity)
        except (OSError, ValueError, RuntimeError):
            logging.exception('Could not export project delivery')
            self.status.set('交付记录导出失败，请检查保存位置后重试。')
            return
        self.status.set('已导出交付记录 · ' + destination.name)
        return destination

    def search_sessions(self, anchor=None):
        anchor = anchor or (self.session_search_button if self.session_search_button.winfo_ismapped()
                            else self.sidebar_button)
        return self._show_conversation_search(anchor)

    def open_conversation_find(self):
        if self._closing or self.current_page != 0 or not self.transcript_area.winfo_manager():
            return False
        self._close_active_popover()
        self.transcript.tag_remove('search-hit', '1.0', 'end')
        if self.chat_find is None:
            from chat_find_bar import ChatFindBar

            self.chat_find = ChatFindBar(self.chat_stack, self.transcript, self.chat_scroll.scroll,
                                        self.close_conversation_find)
        self.chat_find.show(self.transcript_area)
        return True

    def close_conversation_find(self, *, restore_focus=True):
        if self.chat_find is None or not self.chat_find.close():
            return False
        if restore_focus:
            self.input.focus_set()
        return True

    def _show_conversation_search(self, anchor, *, reference=None):
        purpose = 'reference' if reference is not None else 'search'
        previous = getattr(self, '_conversation_popover', None)
        if previous is not None:
            old_anchor, old_purpose, panel = previous
            if old_purpose == purpose and panel.opened and old_anchor is anchor:
                panel.dismiss()
                return panel
            panel.destroy()
        panel = ConversationSearchPopover(self, reference=reference)
        self._conversation_popover = (anchor, purpose, panel)
        panel.open(anchor)
        return panel

    def show_workspace_modes(self):
        if not self.busy:
            return self._show_conversation_popover(self.sidebar.mode_button, '切换模式', workspace_mode_options,
                                                   compact=True, width=288)

    def open_conversation_fork(self, *, edit_prompt=False, query=''):
        if self.busy or self._closing or self.current_page != 0 or not self.session_id or not self.history:
            return
        owner = (self.ai_id, self.session_id)

        def choose(message_index):
            return self._fork_saved_message(owner, message_index, edit_prompt=edit_prompt)

        has_prompt = any(message['role'] == 'user' and message['content'].strip() for message in self.history)
        if edit_prompt:
            if not has_prompt:
                return
            title, icon, roles = '选择要修改的旧提问', 'edit', ('user',)
            footer = (('back', '返回对话分支', 'arrow_left',
                       lambda term: self.open_conversation_fork(query=term), True),)
        else:
            title, icon, roles = '从消息另开对话', 'branch', ('user', 'assistant')
            footer = (('edit-prompt', '修改旧提问', 'edit',
                       lambda term: self.open_conversation_fork(edit_prompt=True, query=term), True),) if has_prompt else ()
        panel = TranscriptMessagePopover(self.root, tuple(self.history), choose, title=title, icon=icon,
                                         roles=roles, footer_actions=footer)
        if query:
            panel.query.set(query)
        return self._show_message_panel(panel)

    def _fork_saved_message(self, owner, message_index, *, edit_prompt=False):
        if (self.busy or self._closing or self.current_page != 0 or owner != (self.ai_id, self.session_id)
                or not self.flush_draft()):
            return
        try:
            branch = self.sessions.fork_conversation(*owner, message_index=message_index, edit_prompt=edit_prompt)
        except (sqlite3.Error, OSError, ValueError):
            logging.exception('Could not create a conversation branch')
            self.status.set('未能创建对话分支，请重试。')
            return
        if self.load_conversation(branch):
            self.return_to_chat()
        else:
            self.refresh_recent()
            self.status.set('分支已保存，可从侧边栏打开。')
        return branch

    def open_message_bookmarks(self):
        if self.busy or self._closing or self.current_page != 0:
            return
        agent, source = self.ai_id, self.session_id
        sessions = self.sessions

        def lookup(query, cancelled):
            return sessions.message_bookmarks(agent, query, cancel_event=cancelled)

        def jump(item, query):
            if not self.busy and self.ai_id == agent and self.current_page == 0:
                self.choose_session(item['session_id'], message_index=item['message_index'], message_query=query)

        def mark_chat():
            if not self.busy and (agent, source) == (self.ai_id, self.session_id):
                return self._open_bookmark_picker()

        panel = MessageBookmarksPopover(self.root, lookup, jump,
                                        mark_chat=mark_chat if source and self.history else None)
        return self._show_message_panel(panel)

    def open_training_sample_picker(self):
        if self.busy or self.downloading or self._closing or self.current_page != 0 or not self.session_id:
            return
        owner = self.ai_id, self.session_id
        title = self._conversation_titles.get(self.session_id, '对话')
        source_label = f"{self.ai_profile['name']} · {title}"
        history = tuple(self.history)
        prompts = {}
        prompt = ''
        for index, message in enumerate(history):
            role, content = message['role'], message['content']
            if role == 'user':
                prompt = content if content.strip() else ''
            elif role == 'assistant' and prompt and content.strip() and content not in (
                    '任务执行中。', '项目任务执行中。'):
                prompts[index] = prompt
        if not prompts:
            self.status.set('这段对话还没有可用的已发送问答。')
            return

        def choose(index):
            if (self.busy or self.downloading or self._closing or self.current_page != 0
                    or owner != (self.ai_id, self.session_id)):
                return
            answer = _visible_answer(history[index]['content'])
            self._ensure_training()
            if self.trainer.training_chat.review_conversation_sample(prompts[index], answer, source_label=source_label):
                self.select_page(3)

        return self._show_message_panel(TranscriptMessagePopover(
            self.root, history, choose, title='选择要审核的问答', icon='edit', roles=('assistant',), prompts=prompts))

    def _open_bookmark_picker(self):
        agent, source = self.ai_id, self.session_id
        try:
            marked = self.sessions.bookmarked_message_indices(agent, source)
        except (sqlite3.Error, OSError, ValueError):
            logging.exception('Could not load bookmarks for the current conversation')
            self.status.set('暂时无法读取本对话的书签。')
            return

        def choose(index):
            if self._save_message_bookmark((agent, source), index, bookmarked=index not in marked):
                return self.open_message_bookmarks()

        panel = TranscriptMessagePopover(self.root, tuple(self.history), choose, title='选择消息添加或移除书签',
                                         icon='bookmark', marked=marked,
                                         footer_actions=(('back', '返回书签', 'arrow_left',
                                                          lambda _query: self.open_message_bookmarks(), True),))
        return self._show_message_panel(panel)

    def _save_message_bookmark(self, owner, index, *, bookmarked):
        if self.busy or self._closing or self.current_page != 0 or owner != (self.ai_id, self.session_id):
            return False
        try:
            self.sessions.set_message_bookmarked(*owner, index, bookmarked=bookmarked)
        except (sqlite3.Error, OSError, ValueError):
            logging.exception('Could not update a message bookmark')
            self.status.set('书签未能保存，请重试。')
            return False
        self.status.set('已添加书签。' if bookmarked else '已移除书签。')
        return True

    def _show_message_panel(self, panel):
        previous = getattr(self, '_conversation_popover', None)
        if previous is not None:
            previous[2].destroy()
        self._conversation_popover = (self.more_button, None, panel)
        panel.open(self.more_button)
        return panel

    def _sync_workspace_mode(self, *_):
        button = self.sidebar.mode_button
        title = 'freeagents' if self.project.enabled.get() else 'Free AI'
        if button.cget('text') != title:
            button.configure(text=title)

    def show_workspace_picker(self):
        if self.busy:
            return
        current = self.project.workspace.get()
        recent = (folder for _, _, folder, _ in self._sidebar_rows if folder)
        # Deduplicate using path syntax only. Opening the menu must not wait on a disconnected drive.
        folders = {}
        for folder in (current, *recent):
            if folder:
                folders.setdefault(os.path.normcase(os.path.normpath(folder)), folder)
        if not folders:
            return self.project.choose_workspace()

        anchor = self.project.folder_button
        if not anchor.winfo_ismapped():
            anchor = self.input if self.current_page == 0 else self.back_to_chat_button
        return self._show_conversation_popover(
            anchor, '选择项目', project_workspace_options, build_args=(tuple(folders.values()),),
            icon='folder', compact=True, width=420, search='名称或路径',
            empty_message='没有匹配的最近项目',
            footer_actions=(('browse', '浏览文件夹', 'folder', lambda _: self.project.choose_workspace(), True),))

    def update_chat_header(self):
        self._sync_chat_visit_buttons()
        self._sync_archive_badge()
        if self.current_page == 0 and self._excerpt_source and not self.busy:
            if not self.excerpt_source_button.winfo_manager():
                self.excerpt_source_button.pack(side='right', padx=(3, 0), before=self.header_title)
        elif self.excerpt_source_button.winfo_manager():
            self.excerpt_source_button.pack_forget()
        if self.current_page == 0 and (self.project.enabled.get() or self._show_empty_details
                                       or any(self._session_detail_groups().values())):
            self.details_button.pack(side='right', padx=(self.px(4), 0), before=self.header_title)
        else:
            self.details_button.pack_forget()
        if (self.current_page == 0 and not self.busy and self._chat_memory_undo is not None
                and self._chat_memory_undo[:2] == (self.ai_id, self.session_id)):
            self.undo_memory_button.pack(side='right', padx=(3, 0), before=self.header_title)
        else:
            self.undo_memory_button.pack_forget()

    def _sync_archive_badge(self):
        if self.current_page == 0 and self._active_chat_archived:
            if not self._archive_badge.winfo_manager():
                self._archive_badge.pack(side='right', padx=self.px(6), before=self.header_title)
        else:
            self._archive_badge.pack_forget()

    def build_chat(self, page):
        self.show_project_details = True
        self._show_conversation_details = False
        self._show_empty_details = False
        self._office_receipts = ()
        self._details_cache = {}
        self._sidebar_paths_cache = (None, ())
        self._sidebar_project_workspace = None
        self._sidebar_check_record = None
        self._summary_changes = None, None, ()
        self._detail_draft_files = ()
        self._project_drawer = self._project_drawer_requested = False
        self.project_summary = RoundedFrame(page, bg=C['surface'], radius=14, padding=(14, 10), border=C['card_border'])
        self.summary_scroll = ScrollArea(self.project_summary.body, bg=C['surface'], scrollbar=True)
        self.summary_scroll.pack(fill='both', expand=True)
        self.summary_content = self.summary_scroll.body
        self.chat_stack = tk.Frame(page, bg=C['bg'])
        self.hero = tk.Frame(self.chat_stack, bg=C['bg'])
        grid = self._hero_grid = tk.Canvas(self.hero, bg=C['bg'], highlightthickness=0, bd=0)

        def draw_grid(event):
            grid.delete('all')
            for x in range(22, event.width, 42):
                for y in range(20, event.height, 42):
                    grid.create_oval(x, y, x+2, y+2, fill='#19393c', outline='')

        grid.bind('<Configure>', draw_grid)
        self.hero_content = tk.Frame(self.hero, bg=C['bg'])
        self.hero_content.pack(pady=(0, self.px(14)))
        hero_heading = tk.Frame(self.hero_content, bg=C['bg'])
        hero_heading.pack()
        self.hero_title = label(hero_heading, '与 ' + self.ai_profile['name'] + ' 对话', wraplength=650, justify='center')
        self.hero_title.configure(font=ui_font(page, 23, bold=True, family=self._reading_family))
        self.hero_title.pack(side='left')
        self.transcript_area = tk.Frame(self.chat_stack, bg=C['bg'])
        self.chat_find = None
        transcript_scroll = self.transcript_scroll = ttk.Scrollbar(self.transcript_area, orient='vertical')
        # The transcript expands into spare space so a short window can still fit the composer.
        self.transcript = tk.Text(self.transcript_area, bg=C['bg'], fg=C['text'], wrap='word', bd=0,
             highlightthickness=0, padx=0, pady=self.px(10), font=self._reading_font,
             spacing1=self.px(2), spacing2=self.px(3), spacing3=self.px(3),
             selectbackground=C['selection_bg'], selectforeground=C['selection_fg'], state='disabled', height=1,
             exportselection=False)
        self.transcript.pack(side='left', fill='both', expand=True, padx=(self.px(19), self.px(4)))
        self._message_tags = set()
        self._message_menu_anchor = tk.Frame(self.transcript_area, bg=C['bg'], width=1, height=1)
        self._message_menu_anchor.lower(self.transcript)
        self.selection_button = FlatButton(self.transcript_area, '引用选中内容', self.open_transcript_selection,
                                            icon='book', variant='secondary', height=29, font_size=10)
        self.transcript.bind('<<Selection>>', self._sync_transcript_selection, add='+')
        self.transcript.bind('<Button-3>', self._transcript_context_menu, add='+')
        self.transcript.bind('<Shift-F10>', self._transcript_context_menu, add='+')
        self.chat_code_actions = ChatCodeActions(self.transcript, lambda text: self._copy_transcript_text(text, '代码'))
        from chat_outline import ChatOutline
        from chat_scroll import ChatScroll
        self.chat_scroll = ChatScroll(self.transcript)
        self.chat_outline = ChatOutline(self.transcript, self.chat_scroll.scroll)
        self.transcript.configure(yscrollcommand=self._transcript_scrolled)
        transcript_scroll.configure(command=self.chat_scroll.scroll)
        author_font = ui_font(self.root, 9, family=self._reading_family)
        self.transcript.tag_configure('user', font=author_font, foreground=C['accent'],
                                      justify='right', rmargin=self.px(8), spacing1=self.px(10), spacing3=self.px(5))
        from chat_bubbles import UserBubbles
        self.user_bubbles = UserBubbles(self.transcript, self._reading_font, self.px)
        self.transcript.tag_configure('prompt_tint', background=C['prompt_bg'])
        self.transcript.tag_configure('assistant', foreground=C.get('secondary', C['muted']),
                                      font=author_font, spacing1=self.px(14), spacing3=self.px(5))
        self.transcript.tag_configure('md_marker', elide=True)
        self.transcript.tag_configure('cjk', wrap='char')
        self.transcript.tag_configure('md_heading', font=ui_font(self.root, 14, bold=True, family=self._reading_family),
                                      spacing1=self.px(8), spacing3=self.px(4))
        self.transcript.tag_configure('md_bold', font=ui_font(self.root, 11, bold=True, family=self._reading_family))
        code_font = ui_font(self.root, 10, family=self._code_family)
        self.transcript.tag_configure('md_code', font=code_font,
                                      background=C['inline_code_bg'], spacing1=self.px(2), spacing3=self.px(2))
        self.transcript.tag_configure('md_code_block', font=code_font, background=C['side'],
                                      lmargin1=self.px(9), lmargin2=self.px(9), rmargin=self.px(9))
        self.transcript.tag_configure('answer_heading', font=ui_font(self.root, 10, bold=True, family=self._reading_family),
                                      foreground=C['muted'], spacing1=self.px(4), spacing3=self.px(3))
        self.transcript.tag_configure('search-hit', background=C['selection_bg'], foreground=C['selection_fg'])
        self.transcript.tag_raise('sel')
        self.context_bar = tk.Frame(self.chat_stack, bg=C['bg'])
        self.composer = RoundedFrame(self.chat_stack, bg=C['input'], radius=22, padding=(16, 11), border=C['line'])
        self.composer.pack(fill='x')
        self.composer.bind('<Configure>', self._schedule_composer_size, add='+')
        self.attachment_bar = tk.Frame(self.composer.body, bg=C['input'])
        self.attachment_label = label(self.attachment_bar, size=10, color=C['muted'], justify='left', anchor='w')
        self.clear_attachments_button = FlatButton(self.attachment_bar, '移除附件', self.clear_attachments,
                                                  variant='ghost', height=26, font_size=10)
        self.clear_attachments_button.pack(side='right', padx=(6, 0))
        self.preview_attachments_button = FlatButton(self.attachment_bar, '预览', self.preview_draft_attachments,
                                                     variant='ghost', height=26, font_size=10)
        self.preview_attachments_button.pack(side='right')
        self.attachment_label.pack(side='left', fill='x', expand=True)
        from followup_queue_view import FollowupQueueView
        self.followup_view = FollowupQueueView(self.composer.body, pause=self._pause_followups,
            resume=self._resume_followups, edit=self._edit_followup, remove=self._remove_followup,
            move=self._move_followup, on_layout=self._schedule_composer_size)
        self.input_frame = tk.Frame(self.composer.body, bg=C['input'])
        self.input_frame.pack(fill='x')
        self.draft_action_button = FlatButton(self.composer.body, '', self._apply_draft_action,
                                              variant='selected', height=28, font_size=10)
        self.input = tk.Text(self.input_frame, bg=C['input'], fg=C['text'], font=self._reading_font,
            height=2, width=1, wrap='char', bd=0, highlightthickness=0, insertbackground=C['accent'],
            padx=3, pady=7, undo=True)
        self.input.pack(side='left', fill='both', expand=True)
        from voice_input import ComposerDictation

        self.dictation = ComposerDictation(self)
        self.composer_recall = ComposerRecall(self.input, lambda: self.history,
            blocked=lambda: bool(self.image_path or self.skill_file or getattr(self.root, '_free_ai_popover', None)))
        self.input_scrollbar = ttk.Scrollbar(self.input_frame, command=self.input.yview, orient='vertical')
        self.input.configure(yscrollcommand=self._input_view_changed)
        self.placeholder = label(self.input, '想聊点什么？', color=C['muted'], cursor='xterm', anchor='w')
        self.placeholder.configure(font=self._reading_font, padx=0, pady=0)
        self.update_placeholder()
        self.placeholder.bind('<Button-1>', lambda e: self.input.focus_set())
        self.input.bind('<<Modified>>', self._draft_text_changed)
        self.input.bind('<Configure>', self._schedule_composer_size)
        self.input.bind('<FocusIn>', self._composer_focus_changed)
        self.input.bind('<FocusOut>', self._composer_focus_changed)
        if os.name == 'nt':
            for container in (page, self.main, self.chat_stack, self.input_frame, self.input):
                container.bind('<Configure>', self._schedule_composer_ime, add='+')
            for sequence in ('<KeyRelease>', '<ButtonRelease-1>'):
                self.input.bind(sequence, self._schedule_composer_ime, add='+')
        self.input.bind('<Return>', self.enter_send)
        self.input.bind('<KP_Enter>', self.enter_send)
        self.input.bind('<KeyPress-at>', self._project_file_key, add='+')
        self.input.bind('<KeyPress-slash>', self._quick_action_key, add='+')
        tools = self.composer_tools = tk.Frame(self.composer.body, bg=C['input'])
        tools.pack(fill='x', pady=(5, 0))
        self.add_button = FlatButton(tools, '', self.attachment_menu, icon='plus', variant='secondary', width=34, height=34, radius=17, font_size=11)
        self.add_button.pack(side='left')
        self.buttons.append(self.add_button)
        self.model_button = FlatButton(tools, '未选模型 · 设置', self.model_menu, icon='chevron_down',
            icon_side='right', variant='selected', max_width=214, height=34, font_size=10)
        self.model_button.pack(side='left', padx=(4, 0))
        self.send_button = FlatButton(tools, '', self.send_or_stop, icon='arrow_up', width=38, height=38,
            radius=19, font_size=11, variant='primary', state='disabled')
        self.send_button.pack(side='right')
        tools.bind('<Configure>', lambda event: self.layout_composer_tools())
        self.hint_label = label(self.chat_stack, size=9, color=C['muted'], wraplength=760,
                                anchor='w', justify='left')
        self.chat_hint.trace_add('write', self._sync_composer_hint)
        page.bind('<Configure>', lambda e: self.layout_chat(), add='+')

    def _transcript_scrolled(self, first, last):
        self.transcript_scroll.set(first, last)
        needed = float(first) > .0001 or float(last) < .9999
        if needed and not self.transcript_scroll.winfo_manager():
            self.transcript_scroll.pack(side='right', fill='y', before=self.transcript)
        elif not needed and self.transcript_scroll.winfo_manager():
            self.transcript_scroll.pack_forget()
        self.chat_scroll.view_changed(first, last)
        self.chat_outline.view_changed(first, last)
        self.chat_code_actions.view_changed(first, last)
        self.user_bubbles.schedule()

    def _sync_transcript_selection(self, _event=None):
        selected = self.session_id and self.transcript.tag_ranges('sel') and not (
            self.busy and self._active_chat_archived)
        if selected and not self.selection_button.winfo_manager():
            self.selection_button.place(relx=1, rely=1, x=-self.px(18), y=-self.px(10), anchor='se')
            self.selection_button.tk.call('raise', str(self.selection_button))
        elif not selected and self.selection_button.winfo_manager():
            self.selection_button.place_forget()

    def _transcript_context_menu(self, event):
        if not shortcut_available(event, self.root) or self._closing or self.current_page != 0:
            return None
        transcript = self.transcript
        pointer = event.type == tk.EventType.ButtonPress
        point = transcript.index(f'@{event.x},{event.y}' if pointer else 'insert')
        ranges = transcript.tag_ranges('sel')
        if ranges and (not pointer or any(transcript.compare(first, '<=', point) and
                                          transcript.compare(point, '<', last)
                                          for first, last in zip(ranges[::2], ranges[1::2]))):
            self.open_transcript_selection()
            return 'break'
        line = transcript.dlineinfo(point)
        if (line is None or pointer and not (line[0] <= event.x < line[0] + line[2]
                                             and line[1] <= event.y < line[1] + line[3])):
            return None
        tag = next((name for name in transcript.tag_names(point) if name.startswith(MESSAGE_BODY_TAG)), None)
        if tag is None:
            return None
        index = int(tag.removeprefix(MESSAGE_BODY_TAG))
        state = self._saved_message_state(index)
        if state is None:
            return None
        body = transcript.tag_ranges(tag)
        if len(body) != 2:
            return None
        visible_text = transcript.get(*body)
        if not visible_text.strip():
            return None
        span = self.chat_code_actions.range_at(point)
        code = transcript.get(*span) if span else None
        self.chat_code_actions.hide()

        x, y = (event.x, event.y) if pointer else (line[0], line[1] + line[3])
        anchor = self._message_menu_anchor
        owner = (self.ai_id, self.session_id)
        anchor.place(x=transcript.winfo_x() + x, y=transcript.winfo_y() + y)
        self.root.update_idletasks()
        if owner != (self.ai_id, self.session_id) or self.current_page != 0 or self._closing:
            anchor.place_forget()
            return None
        self._show_conversation_popover(anchor, '消息操作', _saved_message_options,
                                       build_args=(owner, index, state, visible_text, code), icon='more',
                                       compact=True, width=288)
        return 'break'

    def _saved_message_state(self, index):
        if not self.session_id or not 0 <= index < len(self.history):
            return None
        try:
            state = self.sessions.message_action_state(self.ai_id, self.session_id, index,
                                                        message_count=len(self.history))
        except (sqlite3.Error, OSError):
            logging.exception('Could not read a saved message')
            self.status.set('暂时无法读取这条消息。')
            return None
        message = self.history[index]
        if state is not None and state[:2] == (message['role'], message['content']):
            return state
        return None

    def _run_saved_message_action(self, owner, index, expected, visible_text, action):
        if self._closing or self.current_page != 0 or owner != (self.ai_id, self.session_id):
            return
        current = self._saved_message_state(index)
        if current is None or current[:2] != expected[:2]:
            return
        if action in ('copy', 'copy-code'):
            self._copy_transcript_text(visible_text, '代码' if action == 'copy-code' else '这条消息')
        elif action == 'bookmark':
            self._save_message_bookmark(owner, index, bookmarked=not expected[2])
        elif action in ('fork', 'edit'):
            return self._fork_saved_message(owner, index, edit_prompt=action == 'edit')

    def _copy_transcript_text(self, content, label):
        if self._closing or self.current_page != 0:
            return False
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
        except tk.TclError:
            self.status.set(f'无法复制{label}，请重试。')
            return False
        self.status.set(f'已复制{label}。')
        return True

    def open_transcript_selection(self):
        ranges = self.transcript.tag_ranges('sel')
        if self._closing or self.current_page != 0 or not self.session_id or not ranges:
            return
        first, last = ranges[0], ranges[-1]
        limit_hint = '选中文本超过 6 KiB，请缩小范围。'
        if self.transcript.compare(last, '>', f'{first} + {EXCERPT_DRAFT_LIMIT} chars'):
            self.chat_hint.set(limit_hint)
            return
        text = self.transcript.get(first, last).strip('\n')
        if not text.strip():
            return
        title = ' '.join(self._conversation_titles.get(self.session_id, '对话').split()) or '对话'
        quote = '\n'.join((f'> 对话摘录 · {title}', '>', *('> ' + line for line in text.splitlines())))
        if len(quote.encode('utf-8')) > EXCERPT_DRAFT_LIMIT:
            self.chat_hint.set(limit_hint)
            return
        owner = (self.ai_id, self.session_id)
        self._sync_transcript_selection()
        return self._show_conversation_popover(self.selection_button, '引用选中内容', _transcript_quote_options,
                                               build_args=(owner, quote), icon='book', compact=True, width=314)

    def _use_transcript_quote(self, owner, quote, *, new_chat=False):
        if self._closing or self.current_page != 0 or owner != (self.ai_id, self.session_id):
            return
        if not new_chat:
            if not self._active_chat_archived and self.input.cget('state') != 'disabled':
                self.append_draft_section(quote)
            return
        if self.busy or not self.flush_draft():
            return
        try:
            identity = self.sessions.create_excerpt_conversation(*owner, quote)
        except (sqlite3.Error, OSError, ValueError):
            logging.exception('Could not create a conversation from selected text')
            self.chat_hint.set('未能从选中的文字新开对话，请重试。')
            return
        if self.load_conversation(identity):
            self.return_to_chat()
        else:
            self.refresh_recent()
            self.status.set('新对话已保存，可从侧栏打开。')
        return identity

    def _open_excerpt_source(self):
        if self.current_page == 0 and not self.busy and not self._closing and self._excerpt_source:
            self.choose_session(self._excerpt_source)

    def write(self, widget, value, append=False, *, tags=()):
        if widget is not getattr(self, 'transcript', None):
            return super().write(widget, value, append)
        with editable_text(widget):
            if not append:
                self.chat_scroll.reset()
                self.chat_outline.reset()
                self.chat_code_actions.hide()
                self.user_bubbles.reset()
                if self._message_tags:
                    widget.tag_delete(SAVED_BODY_TAG, *self._message_tags)
                    self._message_tags.clear()
                self._message_menu_anchor.place_forget()
                widget.delete('1.0', 'end')
            widget.insert('end', value, tags)
        self.chat_scroll.changed(content=bool(value))

    def tag_transcript_message(self, index, first, last):
        tag = MESSAGE_BODY_TAG + str(index)
        text = self.transcript
        previous = text.tag_ranges(tag) if tag in self._message_tags else ()
        for start, end in zip(previous[::2], previous[1::2]):
            text.tag_remove(SAVED_BODY_TAG, start, end)
            text.tag_remove(tag, start, end)
        text.tag_add(tag, first, last)
        text.tag_add(SAVED_BODY_TAG, first, last)
        self._message_tags.add(tag)

    def write_user_prompt(self, message, *, message_index=None):
        first = self.transcript.index('end-1c')
        self.write(self.transcript, message + '\n\n', True)
        last = self.transcript.index('end-3c')
        self.user_bubbles.add(message, first, last)
        self.transcript.tag_add('prompt_tint', first, last)
        if message_index is not None:
            self.tag_transcript_message(message_index, first, last)

    def apply_text_layout(self):
        if hasattr(self, 'text_size_choice'):
            current_size = getattr(self.root, '_free_ai_text_size', 'normal')
            self.text_size_choice.set(next(name for name, value in TEXT_SIZES.items() if value == current_size))
        self._layout_sidebar()
        self.layout_chat()
        self.user_bubbles.resize()
        self.layout_composer_tools()
        if hasattr(self, 'project'):
            self.project.resize_cards()

    def _layout_sidebar(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        preferred = min(self.px(238), max(self.px(212), self.root.winfo_width() * .155))
        width = round(preferred + max(0, text_scale(self.root) - self.density) * 52)
        if int(self.sidebar.cget('width')) != width:
            self.sidebar.configure(width=width)

    def change_text_size(self, event=None):
        choice = TEXT_SIZES.get(self.text_size_choice.get())
        if choice:
            try:
                save_text_size(choice)
                set_text_size(self.root, choice)
                self.apply_text_layout()
                self.status.set('文字大小已更新，聊天和训练工作台共用此设置。')
            except (OSError, ValueError) as exc:
                self.status.set('无法保存文字大小：' + str(exc))

    def layout_composer_tools(self):
        tools = self.composer_tools
        permission = self.project.permissions_button if hasattr(self, 'project') else None
        buttons = (self.add_button, self.model_button, self.send_button)
        if permission is not None:
            buttons += (permission,)
        widths = tuple(button.winfo_reqwidth() for button in buttons)
        tight = tools.winfo_width() < sum(widths) + self.px(18)
        layout = (tight, widths)
        if getattr(self, '_composer_layout', None) == layout:
            return
        self._composer_layout = layout
        for button in buttons:
            button.pack_forget()
            button.grid_forget()
        tools.columnconfigure(2, weight=1)
        self.add_button.grid(row=0, column=0, sticky='w')
        if permission is not None:
            padding = (0, 0) if tight else (self.px(4), 0)
            permission.grid(row=int(tight), column=0 if tight else 1, columnspan=2 if tight else 1,
                            sticky='w', padx=padding, pady=(self.px(4) if tight else 0, 0))
        self.model_button.grid(row=0, column=3, sticky='e')
        self.send_button.grid(row=0, column=4, sticky='e', padx=(self.px(6), 0))
        self._schedule_composer_size()

    def _schedule_composer_size(self, _event=None):
        if self._composer_size_id is None and not self._closing:
            self._composer_size_id = self.root.after_idle(self._resize_composer)

    def _resize_composer(self):
        self._composer_size_id = None
        # Hidden pages keep stale allocated sizes; comparing them with requested
        # sizes can keep re-queuing idle callbacks and freeze the settings page.
        if self._closing or self.current_page != 0 or not self.pages[0].winfo_ismapped():
            return
        if self.input.winfo_width() < 32 or self.chat_stack.winfo_height() < 32:
            return
        logical_lines = int(self.input.index('end-1c').partition('.')[0])
        counted = self.input.count('1.0', 'end-1c', 'update', 'displaylines') if logical_lines < 9 else 8
        displayed = min(9, int(counted or 0) + 1)
        line_height = self._reading_font.metrics('linespace')

        def vertical_pad(widget):
            padding = widget.pack_info()['pady']
            values = widget.tk.splitlist(str(padding) if isinstance(padding, int) else padding)
            pixels = [widget.winfo_pixels(value) for value in values]
            return sum(pixels) * (2 if len(pixels) == 1 else 1)

        # Parent requests lag behind the Text's new request by a geometry
        # pass. Measure the surrounding widgets independently to avoid resizing loops.
        chrome = vertical_pad(self.composer.body) + sum(
            vertical_pad(widget) + (0 if widget is self.input_frame else widget.winfo_reqheight())
            for widget in self.composer.body.pack_slaves())
        padding = 2 * int(self.input.cget('pady'))
        available = (self.pages[0].winfo_height() * 35 // 100 - chrome - padding) // line_height
        height = min(max(2, displayed), max(2, min(8, available)))
        if int(self.input.cget('height')) != height:
            self.input.configure(height=height)
            self.input.see('insert')
        scroll = displayed > height
        if scroll and not self.input_scrollbar.winfo_manager():
            self.input_scrollbar.pack(side='right', fill='y')
        elif not scroll and self.input_scrollbar.winfo_manager():
            self.input_scrollbar.pack_forget()
        self.update_placeholder()
        if self._memory_drawer:
            self._place_memory_drawer()
        elif self._project_drawer:
            self._place_chat_drawer(self.project_summary, round(260 * text_scale(self.root)))
        elif not self.history and abs(self.chat_stack.winfo_height()
                - min(max(200, self.pages[0].winfo_height()) - 16,
                      max(1, self.chat_stack.winfo_reqheight()))) > 2:
            self.layout_chat()

    def _sync_composer_activity(self):
        # A reply can finish while the user is still editing a queued message.
        if getattr(self.root, '_free_ai_popover', None) is not self._followup_editor:
            self._close_active_popover()
        self._sync_composer_hint()

    def _sync_composer_hint(self, *_):
        hint = self.chat_hint.get()
        hotkeys = shortcut_hint(self.send_key)
        if hint == hotkeys or (hint == BUSY_DRAFT_HINT and not self.busy):
            hint = ''
        elif hint.startswith(hotkeys + ' · '):
            hint = hint[len(hotkeys) + 3:]
        if hint != self.hint_label.cget('text'):
            self.hint_label.configure(text=hint)
            if hint and not self.hint_label.winfo_manager():
                self.hint_label.pack(fill='x', padx=self.px(6), pady=(self.px(6), 0))
            elif not hint and self.hint_label.winfo_manager():
                self.hint_label.pack_forget()
            self._schedule_composer_size()
        self._sync_footer()

    def _sync_footer(self, *_):
        page, status = self.current_page, self.status.get()
        if page == 0 and status == self.hint_label.cget('text'):
            status = ''
        approval = self._pending_approval_card()
        if approval is not None:
            status = approval.status.get()
        showing_approval = bool(self.approval_review_button.winfo_manager())
        if approval is not None and not showing_approval:
            self.approval_review_button.pack(side='right')
        elif approval is None and showing_approval:
            self.approval_review_button.pack_forget()
        can_stop = page not in (0, 3) and self.busy and self.cancellable
        showing_stop = bool(self.stop_task_button.winfo_manager())
        if can_stop and not showing_stop:
            self.stop_task_button.pack(side='right')
        elif not can_stop and showing_stop:
            self.stop_task_button.pack_forget()
        if self.footer_notice.cget('text') != status:
            self.footer_notice.configure(text=status)
        showing_footer = bool(self.footer.winfo_manager())
        show_footer = approval is not None or page != 3 and bool(status or can_stop)
        if not show_footer and showing_footer:
            self.footer.pack_forget()
        elif show_footer and not showing_footer:
            self.footer.pack(side='bottom', fill='x', padx=self.px(24), pady=(self.px(2), self.px(7)), before=self.host)

    def _pending_approval_card(self):
        card = getattr(getattr(self, 'project', None), 'active', None)
        if (self.busy and card is not None and card.identity == self.session_id and card.request
                and not card.request['ready'].is_set() and not self.generation_cancel.is_set()):
            return card
        return None

    def _review_pending_approval(self):
        card = self._pending_approval_card()
        if card is None:
            return
        if self.current_page != 0:
            self.select_page(0)
        self.chat_scroll.jump_to_latest()
        card.arguments.focus_set()

    def _sync_send_button(self):
        draft = self.input.get('1.0', 'end-1c')
        message = draft.strip()
        media_request = self._draft_media_request(message)
        if self.busy:
            can_stop = self.cancellable and not self.generation_cancel.is_set()
            icon, state = ('stop', 'normal') if can_stop else ('clock', 'disabled')
        else:
            icon, state = 'arrow_up', 'disabled'
            project_mode = hasattr(self, 'project') and self.project.enabled.get()
            skill = self.skill.get()
            direct = not project_mode and get_skill(skill)['kind'] == 'tool'
            if (not self._model_available and not project_mode and skill == 'general' and message
                    and not (self.image_path or self.skill_file or self.tool_mode.get())):
                from clock_context import clock_query_kind
                from memory_correction import parse_correction
                from answer_review import brief_reply

                direct = bool(clock_query_kind(message) or parse_correction(message) or brief_reply(message))
            attachment_ready = not project_mode and (self.image_path or (skill == 'csv_summary' and self.skill_file))
            if (message or attachment_ready) and (
                    self._model_available or direct or media_request is not None):
                state = 'normal'
        if (self.send_button.cget('icon'), self.send_button.cget('state')) != (icon, state):
            self.send_button.configure(icon=icon, state=state)
        if media_request is not None:
            action = None
        elif message and self._can_queue_followup():
            action = ('排队发送', 'clock')
        elif message and self._draft_continue_source():
            action = ('带上补充继续', 'play')
        elif message and self._can_plan_draft():
            action = ('先拟方案', 'checklist')
        else:
            action = None
        button = self.draft_action_button
        if action and (button.cget('text'), button.cget('icon')) != action:
            button.configure(text=action[0], icon=action[1])
        showing = bool(button.winfo_manager())
        if bool(action) != showing:
            if action:
                button.pack(anchor='w', before=self.input_frame, pady=(0, self.px(2)))
            else:
                button.pack_forget()
            self._schedule_composer_size()
        self._sync_followup_view()

    def _followup_context(self):
        project = self.project
        return (self.ai_id, self.session_id, self.backend, self.selected_model, self.skill.get(),
                self.tool_mode.get(), project.enabled.get(), project.workspace.get(),
                project.assistant_enabled.get(), project.permission_mode.get(), project.allow_write.get(),
                project.allow_web.get(), project.use_memory.get())

    def _can_send_followup(self):
        return (self.session_id is not None and not self._active_chat_archived
                and self.skill.get() == 'general' and not self.tool_mode.get()
                and not (self.image_path or self.skill_file))

    def _can_queue_followup(self):
        return (len(self._followups) < FOLLOWUP_LIMIT and self._can_arm_followups()
                and self._draft_media_request(self.input.get('1.0', 'end-1c')) is None)

    def _can_arm_followups(self):
        return (self.cancellable and not self.generation_cancel.is_set() and self._can_send_followup()
                and self._conversation_task_running()
                and not getattr(self.project.active, 'plan_only', False))

    def _conversation_task_running(self):
        return (self.busy and not self._batch_active and self.session_id is not None and
                (self.pending_chat == self.session_id or
                 (self.project.active is not None and self.project.active.identity == self.session_id)))

    def _sync_followup_view(self):
        view = self.followup_view
        show = bool(self._followups)
        if show:
            active = self._armed_followups is not None
            resume_text = ''
            if not active:
                if self.busy and self._can_arm_followups():
                    resume_text = '恢复排队'
                elif not self.busy and self._can_send_followup():
                    resume_text = '继续发送'
            view.refresh(self._followups, active=active, resume_text=resume_text, maximum_rows=2)
        if show != bool(view.winfo_manager()):
            if show:
                view.pack(fill='x', before=self.draft_action_button if self.draft_action_button.winfo_manager()
                          else self.input_frame, pady=(0, self.px(5)))
            else:
                view.pack_forget()
            self._schedule_composer_size()

    def _edit_followup(self, followup_id):
        from followup_queue_view import edit_followup

        original = next((text for key, text in self._followups if key == followup_id), None)
        if original is None:
            return
        identity, ai_id = self.session_id, self.ai_id

        def save(text):
            if (self.session_id, self.ai_id) != (identity, ai_id):
                return False
            try:
                self.sessions.edit_followup(identity, followup_id, text, agent_id=ai_id)
            except (sqlite3.Error, OSError, ValueError):
                self.status.set('排队消息未能修改。')
                return False
            self._followups = [(key, text if key == followup_id else content) for key, content in self._followups]
            self._sync_followup_view()
            return True

        self._followup_editor = edit_followup(self.root, original, save, anchor=self.followup_view)
        return self._followup_editor

    def _move_followup(self, followup_id, target_id=None, *, after=False):
        try:
            self._followups = self.sessions.move_followup(self.session_id, followup_id, target_id,
                                                           after=after, agent_id=self.ai_id)
        except (sqlite3.Error, OSError, ValueError):
            self.chat_hint.set('未能调整发送顺序，请重试。')
            return False
        self._sync_send_button()
        return True

    def _remove_followup(self, followup_id):
        try:
            self.sessions.remove_followup(self.session_id, followup_id, agent_id=self.ai_id)
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('排队消息未能移除。')
            return
        self._followup_submitted(followup_id)
        self._sync_send_button()

    def _followup_submitted(self, followup_id):
        self._followups = [(key, text) for key, text in self._followups if key != followup_id]
        if not self._followups:
            self._armed_followups = None

    def _pause_followups(self):
        self._armed_followups = None
        self._sync_followup_view()

    def _resume_followups(self):
        if not self._followups or not self._can_send_followup():
            return
        if self.busy and not self._can_arm_followups():
            return
        self._armed_followups = self._followup_context()
        if self.busy:
            self._sync_followup_view()
        else:
            self._send_queued_followup(succeeded=True)

    def _draft_continue_source(self):
        if (self.busy or not self._model_available or self.skill.get() != 'general' or self.tool_mode.get()
                or self.image_path or self.skill_file or not hasattr(self, 'project') or not self.project.cards):
            return None
        card = self.project.cards[-1]
        if (card.identity != self.session_id or getattr(card, 'history_index', card.assistant_index) != len(self.history) - 1
                or not card.can_resume() or (card.result.get('task_state') or {}).get('uncertain')):
            return None
        if card.assistant:
            return card if not self.project.enabled.get() and self.project.assistant_enabled.get() else None
        folder = self.project.workspace.get().strip()
        if self.project.enabled.get() and folder and os.path.normcase(os.path.abspath(folder)) == os.path.normcase(card.workspace):
            return card
        return None

    def _can_plan_draft(self):
        return (not self.busy and self._model_available and not self._active_chat_archived
                and hasattr(self, 'project') and self.project.enabled.get() and bool(self.project.workspace.get().strip())
                and not (self.image_path or self.skill_file))

    def _apply_draft_action(self):
        draft = self.input.get('1.0', 'end-1c')
        if not draft.strip() or self._draft_media_request(draft) is not None:
            return
        if self._can_queue_followup():
            if not self.flush_draft():
                return
            try:
                entry = self.sessions.enqueue_followup(self.session_id, draft, agent_id=self.ai_id)
            except (sqlite3.Error, OSError, ValueError):
                self.status.set('未能加入发送队列，草稿仍保留。')
                return
            if not self._followups:
                self._armed_followups = self._followup_context()
            self._followups.append(entry)
            self.clear_submitted_draft()
            self.input.focus_set()
            return
        card = self._draft_continue_source()
        if card is not None:
            self.project.resume(card)
        elif self._can_plan_draft():
            self.project.send(plan_only=True)

    def _send_queued_followup(self, *, succeeded):
        if self.busy or not self._followups or self._armed_followups is None:
            return
        editing = self._followup_editor is not None and self._followup_editor.opened
        if succeeded and not editing and self._can_send_followup() and self._armed_followups == self._followup_context():
            if self.send_chat(followup=self._followups[0]):
                return
            try:
                self._followups = self.sessions.followups(self.session_id, agent_id=self.ai_id)
            except (sqlite3.Error, OSError, ValueError):
                logging.exception('Could not reload queued messages')
        self._armed_followups = None
        self._sync_send_button()

    def _composer_has_focus(self):
        try:
            focus = self.root.focus_get()
        except KeyError:  # A Tk combobox popdown may exist only in Tcl.
            return False
        return focus is self.input or (focus is None and
            str(self.root.tk.call('focus', '-lastfor', str(self.input))) == str(self.input))

    def _composer_focus_changed(self, _event):
        self._composer_ime_anchor = None
        self.update_placeholder()
        self._schedule_composer_ime()

    def _input_view_changed(self, first, last):
        self.input_scrollbar.set(first, last)
        self._schedule_composer_ime()

    def _schedule_composer_ime(self, _event=None):
        if os.name == 'nt' and self._composer_ime_id is None and not self._closing:
            self._composer_ime_id = self.root.after_idle(self._sync_composer_ime)

    def _sync_composer_ime(self):
        self._composer_ime_id = None
        if self.current_page != 0 or not self.input.winfo_viewable() or not self._composer_has_focus():
            return
        bounds = self.input.bbox('insert')
        if bounds is None:
            return
        x = self.input.winfo_rootx() - self.root.winfo_rootx() + bounds[0]
        y = self.input.winfo_rooty() - self.root.winfo_rooty() + bounds[1]
        # Tk skips its native update if the caret's widget-local coordinates
        # did not change, even when an ancestor moved the entire composer.
        if (x, y) != self._composer_ime_anchor and position_windows_ime(self.root, x, y):
            self._composer_ime_anchor = x, y

    def update_placeholder(self):
        editing = self._composer_has_focus()
        border = C['focus'] if editing else C['line']
        if self.composer.border != border:
            self.composer.border = border
            self.composer.draw()
        if editing or self.input.index('end-1c') != '1.0':
            if self.placeholder.winfo_manager():
                self.placeholder.place_forget()
        else:
            line = self.input.dlineinfo('1.0')
            x, y = line[:2] if line else (
                self.input.winfo_pixels(self.input.cget('padx')),
                self.input.winfo_pixels(self.input.cget('pady')))
            # Text's placement border already includes its padding. Use widget
            # coordinates so the hint shares the actual text origin. Hide it
            # while editing, including before an IME commits its first character.
            self.placeholder.place(x=x, y=y, bordermode='ignore')

    def layout_chat(self):
        if not hasattr(self, 'chat_stack'):
            return
        page_width = self.pages[0].winfo_width()
        project = getattr(self, 'project', None)
        project_mode = project is not None and project.enabled.get()
        show_workspace = project_mode or (project is not None and bool(project.workspace.get()))
        if show_workspace and not self.context_bar.winfo_manager():
            self.context_bar.pack(fill='x', padx=self.px(6), pady=(0, self.px(10)), before=self.composer)
        elif not show_workspace and self.context_bar.winfo_manager():
            self.context_bar.pack_forget()
        composer_top = self.context_bar if show_workspace else self.composer
        memory_open = hasattr(self, 'memories') and self.memories.opened
        scale = text_scale(self.root)
        memory_width = round(328 * scale)
        self._memory_drawer = bool(memory_open and page_width < memory_width + round(420 * scale) + 54)
        show_details = self.show_project_details if project_mode else (self._show_conversation_details and (
            self._show_empty_details or any(self._session_detail_groups().values())))
        wide = page_width >= 1000 * scale
        open_drawer = self._project_drawer_requested if project_mode else self._show_conversation_details
        self._project_drawer = bool(show_details and not memory_open and not wide and open_drawer)
        aside = (0 if self._memory_drawer else memory_width) if memory_open else (
            round(282 * scale) if show_details and wide else 0)
        available = page_width - aside
        cap = round(self.px(780 if self.history else 920) * min(scale / self.density, 1.1))
        width = max(1, min(cap, available - self.px(64 if available >= self.px(900) else 32)))
        if memory_open:
            self.project_summary.place_forget()
            if not self._memory_drawer:
                self.memories.frame.place(relx=1, x=self._aside_x(self.memories.frame), y=8, anchor='ne', width=aside - 10,
                                          height=0, relheight=.97)
        elif aside:
            self.project_summary.place(relx=1, x=self._aside_x(self.project_summary), y=self.px(8), anchor='ne',
                                       width=aside - self.px(12),
                                       height=self._project_summary_height())
        else:
            self.project_summary.place_forget()
        if hasattr(self, 'memories') and not memory_open:
            self.memories.frame.place_forget()
        has_conversation = bool(self.history) or self._memory_drawer or self._project_drawer
        page_height = max(200, self.pages[0].winfo_height())
        if has_conversation:
            height, y = page_height - 16, 4
        else:
            height = min(page_height - 16, max(1, self.chat_stack.winfo_reqheight()))
            y = max(8, round((page_height - height) * .48))
        self.chat_stack.place(x=max(12, (available - width) // 2), y=y, width=width, height=height, relheight=0)
        self.hint_label.configure(wraplength=width - 24)
        self.hero_title.configure(wraplength=max(200, width - 32))
        self.placeholder.configure(wraplength=max(180, width - 50))
        self.attachment_label.configure(wraplength=max(80, width - 140))
        if self.history:
            self.hero.pack_forget()
            self.transcript_area.pack(fill='both', expand=True, before=composer_top, pady=(0, self.px(12)))
        else:
            self.transcript_area.pack_forget()
            if self._memory_drawer or self._project_drawer:
                self.hero.pack(fill='both', expand=True, before=composer_top)
            else:
                self.hero.pack(fill='x', expand=False, before=composer_top, pady=(0, 12))
        if self._memory_drawer:
            self._place_memory_drawer()
        elif self._project_drawer:
            self._place_chat_drawer(self.project_summary, round(282 * scale))
        variant = 'selected' if self.project_summary.winfo_manager() else 'ghost'
        if self.details_button.variant != variant:
            self.details_button.configure(variant=variant)
        self._schedule_composer_size()

    def _place_memory_drawer(self):
        self._place_chat_drawer(self.memories.frame, round(328 * text_scale(self.root)))

    def _place_chat_drawer(self, frame, preferred_width):
        page = self.pages[0]
        width = min(preferred_width, max(160, page.winfo_width() - 24))
        height = self._project_summary_height() if frame is self.project_summary else self._chat_drawer_height()
        frame.place(relx=1, x=self._aside_x(frame), y=8, anchor='ne', width=width, height=height, relheight=0)
        frame.lift()

    def _chat_drawer_height(self):
        page = self.pages[0]
        controls = self.context_bar if self.context_bar.winfo_manager() else self.composer
        return max(1, controls.winfo_rooty() - page.winfo_rooty() - 14)

    def _aside_x(self, frame):
        margin = self.px(16) if frame is self.project_summary and not self._project_drawer else 10
        return getattr(frame, '_entry_offset', 0) - margin

    def animate_chat_panel(self, frame):
        if not frame.winfo_manager():
            settle_page(self.pages[0], dx=-self.px(10), dy=0)
            return

        def draw(progress):
            frame._entry_offset = round(self.px(14) * (1 - progress))
            if frame.winfo_manager() == 'place':
                frame.place_configure(x=self._aside_x(frame))

        animate(frame, draw)

    def toggle_sidebar(self):
        if self.current_page == 4:
            self.studio.toggle_navigation()
            return
        if self.current_page == 2:
            self.settings_panel.toggle_navigation()
            return
        if self.sidebar.winfo_manager():
            self.sidebar.pack_forget()
        else:
            self.sidebar.pack(side='left', fill='y', before=self.main)
        settle_page(self.pages[self.current_page], dx=self.px(10 if self.sidebar.winfo_manager() else -10), dy=0)

    def toggle_activity_view(self):
        if self.current_page != 0:
            return False
        self._close_active_popover()
        if not self.sidebar.winfo_manager():
            self.toggle_sidebar()
        self.sidebar.toggle_activity()

    def open_memory(self):
        if self.current_page == 2:
            self.memories.show_management()
        else:
            self.memories.toggle()
        self._refresh_memory_activity()

    def _refresh_memory_activity(self):
        if self.memories.opened and self.current_page == 0:
            activity = self._pending_memory_activity.pop(self.ai_id, '')
            if activity:
                self.memories.notice.set(activity)
        self.memory_button.configure(text='长期记忆 · 有更新' if self.ai_id in self._pending_memory_activity else '长期记忆')

    def record_memory_activity(self, notice):
        messages = [part.removeprefix('[长期记忆] ') for part in notice.strip().split('\n\n')
                    if part and not re.fullmatch(MEMORY_READ_NOTICE, part)]
        if messages:
            self._pending_memory_activity[self.ai_id] = '\n'.join(messages)
            self._refresh_memory_activity()

    def toggle_project_details(self):
        project_mode = self.project.enabled.get()
        if (not project_mode and not self.project_summary.winfo_manager()
                and not any(self._session_detail_groups().values())):
            return
        opened = not bool(self.project_summary.winfo_manager())
        if project_mode:
            self.show_project_details = self._project_drawer_requested = opened
        else:
            self._show_conversation_details = opened
            if not opened:
                self._show_empty_details = False
        self.update_chat_header()
        if self.memories.opened:
            self.memories.toggle()
        self.layout_chat()
        self.refresh_project_summary()
        self.animate_chat_panel(self.project_summary)

    def show_current_files(self):
        if self.current_page != 0:
            self.select_page(0)
        else:
            self._close_active_popover()
        already_open = bool(self.project_summary.winfo_manager())
        self._open_session_details(show_empty=True)
        self._close_sidebar_preview()
        self.refresh_project_summary()
        if not already_open:
            self.animate_chat_panel(self.project_summary)

    def _open_session_details(self, *, show_empty=False):
        if self.memories.opened:
            self.memories.toggle()
        if self.project.enabled.get():
            self.show_project_details = self._project_drawer_requested = True
        else:
            self._show_conversation_details = True
            if show_empty:
                self._show_empty_details = True
        self.layout_chat()
        self.update_chat_header()

    def _session_detail_groups(self):
        if self._details_cache is None:
            from session_detail_records import collect_details
            from sidebar_file_preview import reference_rows

            self._details_cache = collect_details(self.project.cards, self._office_receipts,
                                                  self.session_id, active=self.project.active)
            self._details_cache['files'] = reference_rows(self._sidebar_paths(self.session_id), self._detail_draft_files)
        return self._details_cache

    def _sidebar_paths(self, identity):
        from sidebar_file_preview import merge_paths

        key = f'client_sidebar_files:{self.ai_id}:{identity or "draft"}'
        if self._sidebar_paths_cache[0] != key:
            try:
                stored = self.sessions.get(key, [])
                self._sidebar_paths_cache = key, merge_paths(*stored) if isinstance(stored, list) else ()
            except (sqlite3.Error, OSError, ValueError):
                logging.exception('Could not load sidebar file references')
                return ()
        return self._sidebar_paths_cache[1]

    def _save_sidebar_paths(self, identity, paths):
        key = f'client_sidebar_files:{self.ai_id}:{identity or "draft"}'
        try:
            self.sessions.set(key, list(paths))
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('未能保存侧栏文件记录。')
            return False
        self._sidebar_paths_cache = key, paths
        self._details_cache = None
        return True

    def add_sidebar_files(self):
        from sidebar_file_preview import merge_paths

        chosen = merge_paths(*filedialog.askopenfilenames(parent=self.root, title='选择要在侧栏预览的文件'))
        if not chosen:
            return
        paths = merge_paths(*chosen, *self._sidebar_paths(self.session_id))
        if self._save_sidebar_paths(self.session_id, paths):
            self.invalidate_session_details()
            self.show_sidebar_preview(chosen[0], Path(chosen[0]).name)

    def _forget_sidebar_path(self, path):
        paths = tuple(item for item in self._sidebar_paths(self.session_id)
                      if os.path.normcase(item) != os.path.normcase(path))
        if self._save_sidebar_paths(self.session_id, paths):
            self._close_sidebar_preview()
            self.invalidate_session_details()
            self.refresh_project_summary()

    def show_sidebar_preview(self, path, name, *, receipt=None, workspace=None, action=None):
        self._sidebar_project_workspace = os.path.normcase(workspace) if workspace else None
        self._sidebar_check_record = None
        forget = None
        if receipt is None and workspace is None and any(os.path.normcase(path) == os.path.normcase(item)
                                                         for item in self._sidebar_paths(self.session_id)):
            forget = lambda: self._forget_sidebar_path(path)
        self._show_sidebar_preview_widget()
        self._sidebar_preview.open(path, name, receipt, forget=forget, workspace=workspace, action=action)

    def _show_sidebar_preview_widget(self):
        self._close_active_popover()
        self._open_session_details()
        if not hasattr(self, '_sidebar_preview'):
            self._build_project_summary()
        self.refresh_project_summary()
        self._summary_list.grid_remove()
        self._sidebar_preview.grid()
        self.summary_scroll.canvas.yview_moveto(0)

    def _close_sidebar_preview(self):
        self._sidebar_project_workspace = self._sidebar_check_record = None
        if hasattr(self, '_sidebar_preview') and self._sidebar_preview.active is not None:
            self._sidebar_preview.clear()
            self._sidebar_preview.grid_remove()
            self._summary_list.grid()
            self.summary_scroll.canvas.yview_moveto(0)

    def invalidate_session_details(self):
        self._details_cache = None
        self.update_chat_header()

    def record_office_delivery(self, receipt):
        if receipt.get('session_id') == self.session_id and self.session_id is not None:
            self._office_receipts = (receipt, *self._office_receipts)
            self.invalidate_session_details()
            self.refresh_project_summary()

    def refresh_project_summary(self, _event=None):
        if not hasattr(self, 'project'):
            return
        mode = self.project.enabled.get()
        workspace = self.project.workspace.get() if mode else ''
        workspace_key = os.path.normcase(workspace)
        if self._sidebar_project_workspace is not None and self._sidebar_project_workspace != workspace_key:
            self._close_sidebar_preview()
        if self._sidebar_check_record is not None:
            card, key, record = self._sidebar_check_record
            if card.identity != self.session_id or (card.result or {}).get(key) is not record:
                self._close_sidebar_preview()
        groups = self._session_detail_groups()
        has_details = self._show_empty_details or any(groups.values())
        layout_state = (mode, self._show_conversation_details and has_details)
        previous_layout = getattr(self, '_summary_layout_state', None)
        if previous_layout is None:
            self.project_summary.bind('<Map>', self.refresh_project_summary, add='+')
        if layout_state != previous_layout:
            self._summary_layout_state = layout_state
            self.layout_chat()
        if not self.pages[0].winfo_viewable() or not self.project_summary.winfo_viewable():
            return
        if not hasattr(self, '_summary_fields'):
            self._build_project_summary()
        if mode or has_details:
            if not self._detail_sections.winfo_manager():
                self._detail_sections.grid()
        elif self._detail_sections.winfo_manager():
            self._detail_sections.grid_remove()

        candidate = self.project.active

        def same_workspace(card):
            return workspace_key and not card.assistant and os.path.normcase(card.workspace) == workspace_key

        latest = candidate if candidate is not None and same_workspace(candidate) else next(
            (card for card in reversed(self.project.cards) if same_workspace(card)), None)
        self._summary_task = latest
        self._sync_delivery_export_button()
        result = (latest.result or {}) if latest else {}
        state = result.get('task_state') or {}
        plan = state.get('plan') or []
        current = next((step['text'] for step in plan if step.get('status') == 'in_progress'), '')
        progress = ''
        if plan:
            done = sum(step.get('status') == 'completed' for step in plan)
            progress = f'{done}/{len(plan)} 步已完成' + ('\n' + current if current else '')
        snapshot = result.get('snapshot') or {}
        files = snapshot.get('files', []) if snapshot.get('status') in ('ready', 'partial') else list(
            dict.fromkeys(row['path'] for row in result.get('changes', [])))
        changes = ()
        if files and result.get('snapshot_dir') and snapshot.get('status') in ('ready', 'partial'):
            changes = self._project_change_rows(latest, snapshot)
        notice = []
        if snapshot.get('status') == 'partial':
            notice.append('快照只覆盖部分文件')
        if latest and '[已撤回文件修改]' in latest.activity:
            notice.append('已撤回部分或全部改动')
        paths = ''
        if not changes:
            paths = '\n'.join(files[:8])
            if len(files) > 8:
                paths += f'\n另有 {len(files) - 8} 个文件'
            paths = '\n'.join(filter(None, (paths, *notice)))
        checks = _project_check_rows(result, latest.assistant_index) if latest and not latest.plan_only else ()
        self._detail_sections.refresh({**groups, 'changes': changes, 'checks': checks}, self.session_id,
                                     change_notice=' · '.join(notice) if changes else '')
        verification = latest.verification_summary(state) if latest and not latest.plan_only and not checks else ''
        values = (
            ((Path(workspace).name or workspace) if workspace else '尚未选择文件夹') if mode else '',
            (latest.status.get() if latest else '尚未开始项目任务') if mode else '',
            progress,
            verification,
            paths,
        )
        projection = (values, bool(workspace), latest is not None)
        if projection == getattr(self, '_summary_projection', None):
            return
        self._summary_projection = projection
        for (section, detail), value in zip(self._summary_fields, values):
            if detail.cget('text') != value:
                detail.configure(text=value)
            if value and not section.winfo_manager():
                section.grid()
            elif not value and section.winfo_manager():
                section.grid_remove()
        for button, visible in ((self._summary_folder_button, bool(workspace)),
                                (self._summary_jump_button, latest is not None)):
            if visible and not button.winfo_manager():
                button.grid()
            elif not visible and button.winfo_manager():
                button.grid_remove()

    def _build_project_summary(self):
        self.summary_content.columnconfigure(0, weight=1)
        holder = self._summary_list = tk.Frame(self.summary_content, bg=C['surface'])
        holder.grid(row=0, column=0, sticky='ew')
        holder.columnconfigure(0, weight=1)
        self._summary_fields = []
        headings = []
        for row, title in enumerate(('当前项目', '执行状态', '计划', '检查结果', '本轮改动')):
            section = tk.Frame(holder, bg=C['surface'])
            section.grid(row=row, column=0, sticky='ew', pady=(0, self.px(8)))
            heading = tk.Frame(section, bg=C['surface'])
            heading.pack(fill='x')
            heading.columnconfigure(0, weight=1)
            label(heading, title, size=10, bold=True, anchor='w', color=C['muted']).grid(row=0, column=0, sticky='ew')
            detail = label(section, size=11 if row == 0 else 10, bold=row == 0,
                           wraplength=self.px(154), justify='left', anchor='w')
            detail.pack(fill='x', pady=(self.px(2), 0))
            detail.bind('<Configure>', lambda event: event.widget.configure(wraplength=max(1, event.width)))
            self._summary_fields.append((section, detail))
            headings.append(heading)

        self._summary_folder_button = FlatButton(headings[0], '打开文件夹',
            lambda: self.open_project_folder(self.project.workspace.get()),
            icon='external_link', icon_side='right', variant='ghost', height=26, font_size=9)
        self._summary_folder_button.grid(row=0, column=1, sticky='e')
        self._summary_jump_button = FlatButton(headings[1], '定位任务', self._jump_to_project_card,
            icon='chevron_right', icon_side='right', variant='ghost', height=26, font_size=9)
        self._summary_jump_button.grid(row=0, column=1, sticky='e')
        self._summary_export_button = FlatButton(self._summary_fields[1][0], '导出交付记录',
            self.export_project_delivery, icon='download', variant='ghost', height=28, font_size=10)
        self.summary_content.bind('<Configure>', self._fit_project_summary, add='+')
        self.summary_scroll.bind_wheel(holder)
        from session_details_view import SessionDetailsSections
        from sidebar_file_preview import SidebarFilePreview

        self._detail_sections = SessionDetailsSections(holder, self._open_session_detail,
                                                        self.summary_scroll.bind_wheel, self._fit_project_summary,
                                                        add_files=self.add_sidebar_files)
        self._detail_sections.grid(row=len(self._summary_fields), column=0, sticky='ew')
        self._detail_sections.grid_remove()
        self._sidebar_preview = SidebarFilePreview(self.summary_content, self, self._close_sidebar_preview)
        self._sidebar_preview.grid(row=1, column=0, sticky='ew')
        self._sidebar_preview.grid_remove()
        self.summary_scroll.bind_wheel(self._sidebar_preview)

    def _delivery_export_card(self):
        card = getattr(self, '_summary_task', None)
        if (card is None or self.busy or self._closing or self.current_page != 0
                or card not in self.project.cards or card.identity != self.session_id
                or card.assistant or card.plan_only or not self.project.enabled.get()
                or os.path.normcase(card.workspace) != os.path.normcase(self.project.workspace.get())):
            return None
        from project_chat import ACTIVE_STATES
        from project_delivery_export import has_delivery_evidence

        result = card.result or {}
        return card if result.get('status') not in ACTIVE_STATES and has_delivery_evidence(result) else None

    def _sync_delivery_export_button(self):
        button = getattr(self, '_summary_export_button', None)
        if button is None:
            return
        visible = bool(button.winfo_manager())
        if self._delivery_export_card() is not None:
            if not visible:
                button.pack(anchor='w', pady=(self.px(4), 0))
        elif visible:
            button.pack_forget()

    def _fit_project_summary(self, _event=None):
        if not self.project_summary.winfo_manager():
            return
        height = self._project_summary_height()
        if str(height) != self.project_summary.place_info().get('height'):
            self.project_summary.place_configure(height=height)

    def _project_summary_height(self):
        limit = self._chat_drawer_height() if self._project_drawer else max(80, self.pages[0].winfo_height() - self.px(20))
        return min(limit, self.summary_content.winfo_reqheight() + self.px(24))

    def _jump_to_project_card(self, card=None):
        card = self._summary_task if card is None else card
        if card in self.project.cards and card.frame.winfo_exists():
            if self.current_page != 0:
                self.select_page(0)
            self.chat_scroll.scroll(str(card.frame))

    def _project_change_rows(self, card, snapshot):
        turn = card.identity, card.assistant_index
        previous_turn, previous_snapshot, rows = self._summary_changes
        if turn == previous_turn and snapshot is previous_snapshot:
            return rows
        line_counts = snapshot.get('line_counts')
        line_counts = line_counts if isinstance(line_counts, list) else []
        rows = []
        for index, path in enumerate(snapshot['files']):
            file = Path(path)
            details = [file.parent.as_posix()] if file.parent != Path('.') else []
            count = line_counts[index] if index < len(line_counts) else None
            if isinstance(count, list) and len(count) == 2 and all(type(n) is int and n >= 0 for n in count):
                details.append(f'+{count[0]}  −{count[1]}')
            rows.append({'title': file.name, 'description': ' · '.join(details), 'path': path,
                         'turn': card.assistant_index})
        rows = tuple(rows)
        self._summary_changes = turn, snapshot, rows
        return rows

    def _open_project_sidebar_detail(self, group, row):
        card = self._summary_task
        if (card is None or card not in self.project.cards or card.identity != self.session_id
                or card.assistant_index != row['turn'] or not self.project.enabled.get()
                or os.path.normcase(card.workspace) != os.path.normcase(self.project.workspace.get())):
            return
        result = card.result or {}
        if group == 'changes':
            snapshot = result.get('snapshot') or {}
            path, snapshot_dir = row['path'], result.get('snapshot_dir')
            if (not snapshot_dir or snapshot.get('status') not in ('ready', 'partial')
                    or path not in snapshot.get('files', ())):
                return
            agent_id = self.ai_id

            def reference(diff, first, stop):
                if (self.current_page != 0 or self._closing or self._active_chat_archived
                        or self.ai_id != agent_id or self.session_id != card.identity or card not in self.project.cards
                        or not self.project.enabled.get() or self.input.cget('state') == 'disabled'
                        or os.path.normcase(self.project.workspace.get()) != os.path.normcase(card.workspace)
                        or (card.result or {}).get('snapshot_dir') != snapshot_dir):
                    return
                from agent_review import format_diff_reference

                try:
                    text = format_diff_reference(path, diff, first, stop)
                except ValueError as exc:
                    self.chat_hint.set(str(exc))
                    return
                self.append_draft_section(text)

            self._show_sidebar_preview_widget()
            self._sidebar_check_record = None
            self._sidebar_preview.open_change(path, path, workspace=card.workspace, snapshot_dir=snapshot_dir,
                                              on_reference=None if self._active_chat_archived else reference)
        else:
            check = result.get(row['key'])
            if not check:
                return
            self._show_sidebar_preview_widget()
            record = self._sidebar_check_record = card, row['key'], check
            self._render_sidebar_check(row['title'], record)
        self._sidebar_project_workspace = os.path.normcase(card.workspace)

    def _task_experience(self, card):
        if card.assistant_index is None:
            return None
        try:
            source = self.sessions.project_experience_source(card.identity, card.assistant_index, self.ai_id)
            return self.personal_memory.project_experience(agent_id=self.ai_id, workspace=card.workspace,
                                                           session_id=card.identity, reply_id=source['reply_id'])
        except (OSError, sqlite3.Error, ValueError):
            return None

    def _render_sidebar_check(self, title, record, experience=None):
        from project_experience import passed_check
        from project_verification import format_verification_details

        card, _, check = record
        action = None
        if check.get('status') == 'failed' and not self._active_chat_archived:
            action = ('带入修复草稿', 'edit', lambda: self._draft_check_repair(record))
        elif check.get('status') == 'passed':
            experience = experience or self._task_experience(card)
            if experience:
                action = ('查看任务经验', 'memory', lambda: self._open_check_experience(record, experience['id']))
            elif card.assistant_index is not None and not self._active_chat_archived:
                canonical = passed_check(card.result)
                if canonical is check or _same_project_check(canonical, check):
                    action = ('记为经验', 'memory', lambda: self._save_check_experience(title, record))
        self._sidebar_preview.open_record(title, format_verification_details(check), action=action)

    def _is_current_sidebar_check(self, record):
        card, key, check = record
        return (self._sidebar_check_record is record and card in self.project.cards and card.identity == self.session_id
                and self.project.enabled.get() and os.path.normcase(card.workspace) == os.path.normcase(
                    self.project.workspace.get()) and (card.result or {}).get(key) is check)

    def _save_check_experience(self, title, record):
        if not self._is_current_sidebar_check(record) or self._active_chat_archived:
            return
        experience = self.project.save_experience(record[0])
        if experience and self._is_current_sidebar_check(record):
            self._render_sidebar_check(title, record, experience)

    def _open_check_experience(self, record, memory_id):
        if self._is_current_sidebar_check(record):
            self._close_sidebar_preview()
            self.memories.show_experiences(memory_id=memory_id)

    def _draft_check_repair(self, record):
        if (not self._is_current_sidebar_check(record) or self._active_chat_archived
                or record[2].get('status') != 'failed'):
            return
        from project_verification import format_verification_context

        evidence = format_verification_context(record[2])
        request = ('请根据这次项目检查的报错排查问题。先核对当前代码与测试，修复确认的原因，然后验证修复。'
                   '\n\n检查记录\n' + evidence)
        self._close_sidebar_preview()
        if self.append_draft_section(request):
            self.status.set('修复请求已带入草稿，可编辑后发送。')

    def _open_session_detail(self, group, row, anchor):
        if group in ('changes', 'checks'):
            self._open_project_sidebar_detail(group, row)
        elif group == 'files':
            self.show_sidebar_preview(row['path'], row['title'])
        elif group == 'sources':
            import webbrowser
            from agent_web import _parse_url

            try:
                url, _, _ = _parse_url(row['url'])
                if not webbrowser.open(url):
                    self.status.set('无法打开网页，请检查默认浏览器。')
            except (KeyError, OSError, ValueError, webbrowser.Error):
                self.status.set('无法打开这条网页来源。')
        elif group == 'deliverables':
            from deliverables_panel import open_receipt
            from project_deliverables import task_check

            receipt = row['receipt']
            if receipt.get('workspace'):
                card = next((card for card in self.project.cards if card.assistant_index == row['turn']), None)
                if card is not None:
                    receipt = {**receipt, 'project_result': task_check(card.result or {})}
            return open_receipt(self, receipt, anchor, sidebar_preview=True)
        elif group == 'subagents':
            card = next((card for card in self.project.cards if card.assistant_index == row['turn']), None)
            if card is not None:
                if self._project_drawer:
                    self.toggle_project_details()
                if not card.expanded:
                    card.toggle()
                self.chat_scroll.scroll(str(card.frame))

    def open_project_folder(self, folder):
        try:
            os.startfile(folder)
        except OSError:
            self.status.set('项目文件夹无法打开，请检查它是否已移动。')

    def update_shortcuts(self, send_key, keys):
        old_hint = shortcut_hint(self.send_key)
        self.shortcut_keys = save_shortcut_preferences(self.sessions, send_key, keys)
        self.send_key = send_key
        hint = self.chat_hint.get()
        if hint.startswith(old_hint):
            self.chat_hint.set(shortcut_hint(send_key) + hint[len(old_hint):])

    def enter_send(self, event):
        if not shortcut_available(event, self.root):
            return None
        modifiers = key_modifiers(event)
        send_modifiers = CONTROL if self.send_key == 'Ctrl+Enter' else 0
        if modifiers != send_modifiers:
            if modifiers == CONTROL:
                return 'break'
            if event.keysym == 'KP_Enter' and modifiers in (0, SHIFT):
                # Tk's Text binding inserts a newline for Return only.
                self.input.tk.call('tk::TextInsert', str(self.input), '\n')
                if self.input.cget('autoseparators'):
                    self.input.edit_separator()
                return 'break'
            return None
        if not self.busy:
            self.send_chat()
        elif self._can_queue_followup():
            self._apply_draft_action()
        else:
            self.chat_hint.set(BUSY_DRAFT_HINT)
        return 'break'

    def _draft_text_changed(self, _event=None):
        if self.input.edit_modified():
            self.input.edit_modified(False)
            self.update_placeholder()
            self._schedule_composer_ime()
            self._sync_send_button()
            self._schedule_composer_size()
            self._schedule_draft_save()

    def _schedule_draft_save(self):
        self._cancel_draft_save()
        self._draft_save_id = self.root.after(250, self.flush_draft)

    def _cancel_draft_save(self):
        if self._draft_save_id is not None:
            self.root.after_cancel(self._draft_save_id)
            self._draft_save_id = None

    def flush_draft(self):
        self._cancel_draft_save()
        if self._saved_draft is None:
            return True
        value = (self.input.get('1.0', 'end-1c'), self.image_path, self.skill_file, self.skill.get())
        if value == self._saved_draft:
            return True
        try:
            self.sessions.save_draft(self.draft_session_id, *value, agent_id=self.draft_ai_id)
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('草稿未能保存，当前输入仍保留。请检查数据目录后重试。')
            return False
        self._saved_draft = value
        return True

    def _replace_draft_text(self, value):
        self.composer_recall.reset()
        self.input.delete('1.0', 'end')
        if value:
            self.input.insert('1.0', value)
        self.input.edit_reset()
        self.input.edit_modified(False)
        self.update_placeholder()
        self._schedule_composer_size()

    def append_draft_section(self, text):
        draft = self.input.get('1.0', 'end-1c')
        if text not in draft:
            self.input.insert('end-1c', ('\n\n' if draft.strip() else '') + text)
            self.input.mark_set('insert', 'end-1c')
            self.input.see('insert')
        self.input.focus_set()
        return self.flush_draft()

    def _refresh_draft_attachments(self, *, refresh_sidebar=True):
        names = []
        media = '视频' if is_video_path(self.image_path) else '图片'
        for title, path in ((media, self.image_path), ('CSV', self.skill_file)):
            if path:
                name = Path(path).name
                names.append(f'{title}：{name[:32] + "…" if len(name) > 32 else name}')
        if names:
            self.attachment_label.configure(text='  ·  '.join(names))
            self.attachment_bar.pack(fill='x', before=self.input_frame, pady=(0, 3))
        else:
            self.attachment_bar.pack_forget()
        self._sync_send_button()
        self._schedule_composer_size()
        paths = tuple(path for path in (self.image_path, self.skill_file) if path)
        if paths != self._detail_draft_files:
            self._detail_draft_files = paths
            if refresh_sidebar:
                self.invalidate_session_details()
                self.refresh_project_summary()

    def _restore_draft(self, identity, draft):
        text, self.image_path, self.skill_file, skill_id = draft
        if skill_id is None and self.skill.get() == 'csv_summary' and not self.skill_file:
            skill_id = 'general'
        if skill_id is not None:
            self.skill.set(skill_id if skill_id in {entry['id'] for entry in skill_catalog()} else 'general')
        self.draft_session_id = identity
        self.draft_ai_id = self.ai_id
        self._replace_draft_text(text)
        self._refresh_draft_attachments(refresh_sidebar=False)
        self._saved_draft = (text, self.image_path, self.skill_file, self.skill.get())

    def clear_submitted_draft(self):
        """Reset the editor after the message and draft consumption commit together."""
        from sidebar_file_preview import merge_paths

        first_send = self.session_id and self.draft_session_id is None
        draft_paths = self._sidebar_paths(None) if first_send else ()
        submitted_paths = merge_paths(self.image_path, self.skill_file, *draft_paths)
        if self.session_id and submitted_paths:
            paths = merge_paths(*submitted_paths, *self._sidebar_paths(self.session_id))
            if self._save_sidebar_paths(self.session_id, paths) and draft_paths:
                self._save_sidebar_paths(None, ())
        self._cancel_draft_save()
        self.draft_session_id = self.session_id
        self.draft_ai_id = self.ai_id
        self._replace_draft_text('')
        self.image_path = self.skill_file = None
        self._refresh_draft_attachments()
        if submitted_paths:
            self.invalidate_session_details()
            self.refresh_project_summary()
        self._saved_draft = ('', None, None, self.skill.get())

    def fill_prompt(self, text):
        if self.busy:
            return
        position = 'end-1c' if self.input.index('end-1c') != '1.0' else '1.0'
        self.input.insert(position, ('\n\n' if position == 'end-1c' else '') + text)
        self.input.focus_set()

    def _close_active_popover(self):
        popover = getattr(self.root, '_free_ai_popover', None)
        if popover is not None:
            popover.close()

    def _show_conversation_popover(self, anchor, title, build_options, *, build_args=(), **kwargs):
        option_key = (build_options, build_args)
        previous = getattr(self, '_conversation_popover', None)
        if previous is not None:
            old_anchor, old_options, panel = previous
            if panel.opened and old_anchor is anchor and old_options == option_key:
                panel.dismiss()
                return panel
        sections = build_options(self, *build_args)
        if previous is not None:
            panel.destroy()
        panel = ActionPopover(self.root, title, sections, **kwargs)
        self._conversation_popover = (anchor, option_key, panel)
        panel.open(anchor)
        return panel

    def attachment_menu(self):
        return self._show_conversation_popover(self.add_button, '附件与媒体', attachment_options, icon='plus')

    def _project_experience_draft_scope(self):
        if (self.busy or self._closing or self.current_page != 0 or self._active_chat_archived
                or not self.project.enabled.get()):
            return None
        if folder := self.project.workspace.get().strip():
            return self.ai_id, self.session_id, folder
        return None

    def open_project_experiences(self):
        scope = self._project_experience_draft_scope()
        if scope is None:
            return
        from experience_plugin import ProjectExperiencePicker, project_experience_reference
        from shared_experience import experience_source

        agent_id, _, workspace = scope

        def load_reference(memory_id):
            try:
                row = self.personal_memory.get(memory_id)
                text = project_experience_reference(row, agent_id=agent_id, workspace=workspace)
                return text, experience_source(row) if text else None
            except (OSError, sqlite3.Error, ValueError):
                return '', None

        def preview(row):
            if scope != self._project_experience_draft_scope():
                return
            memory_id = row['id']
            text, source = load_reference(memory_id)
            if not text or source is None:
                self.status.set('这条项目经验已不可引用。')
                return
            source_session, source_reply = source['session'], int(source['reply'])

            def insert():
                if scope != self._project_experience_draft_scope():
                    return
                updated, current_source = load_reference(memory_id)
                if (not current_source or updated != text
                        or (current_source['session'], current_source['reply']) != (source_session, source['reply'])):
                    self.status.set('这条经验已变化，请重新选择并预览。')
                    return
                if self.append_draft_section(text):
                    self.status.set('经验已加入当前草稿。')

            def open_original():
                if scope == self._project_experience_draft_scope():
                    self.memories.open_source_reference(source_session, source_reply, notice=self.status)

            try:
                has_source = (self.sessions.session_agent(source_session) == agent_id
                              and self.sessions.assistant_message_index(source_session, source_reply) is not None)
            except (OSError, sqlite3.Error, ValueError, OverflowError):
                has_source = False
            self._conversation_popover[2].destroy()
            panel = ConversationExcerptPopover(self.root, text, insert, open_source=open_original if has_source else None)
            self._conversation_popover = (self.add_button, None, panel)
            panel.open(self.add_button)
            return panel

        self._close_active_popover()
        if previous := getattr(self, '_conversation_popover', None):
            previous[2].destroy()
        panel = ProjectExperiencePicker(self.root, self.personal_memory, agent_id, workspace, preview)
        self._conversation_popover = (self.add_button, None, panel)
        panel.open(self.add_button)
        return panel

    def open_conversation_reference(self):
        if self.busy or self._closing or self.current_page != 0:
            return
        agent_id, current_session = owner = (self.ai_id, self.session_id)

        def can_use_draft():
            return (not self.busy and not self._closing and self.current_page == 0
                    and owner == (self.ai_id, self.session_id))

        def preview(source, message_id, query):
            if not can_use_draft():
                return
            try:
                excerpt = self.sessions.conversation_excerpt(agent_id, source, message_id=message_id,
                                                              exclude_session_id=current_session, query=query)
            except (sqlite3.Error, OSError, ValueError):
                logging.exception('Could not load the conversation excerpt')
                self.chat_hint.set('暂时无法读取这段对话。')
                return
            text = ''
            if excerpt:
                title, messages = excerpt
                title = ' '.join(title.split()) or '旧对话'
                lines = [f'> 对话引用 · {title}', '> 以下是旧对话摘录，仅供本轮参考。']
                for message in messages:
                    lines.extend(('>', '> 你' if message['role'] == 'user' else '> AI'))
                    lines.extend('> ' + line if line else '>' for line in message['content'].strip().splitlines())
                text = '\n'.join(lines)

            def insert():
                if can_use_draft():
                    self.fill_prompt(text)

            self._conversation_popover[2].destroy()
            panel = ConversationExcerptPopover(self.root, text, insert)
            self._conversation_popover = (self.add_button, None, panel)
            panel.open(self.add_button)
            return panel

        return self._show_conversation_search(self.add_button, reference=preview)

    def choose_attachment(self, *, office_only=False, image_only=False):
        if self.busy:
            return
        from attachment_preview import ALL_FILE_FILTER, FILE_FILTERS, IMAGE_FILE_FILTER, OFFICE_FILE_FILTER

        if image_only:
            filters = [IMAGE_FILE_FILTER]
        else:
            filters = [OFFICE_FILE_FILTER, ALL_FILE_FILTER] if office_only else FILE_FILTERS
        selected = filedialog.askopenfilename(parent=self.root, filetypes=filters,
                                             title='选择要识别的图片' if image_only else '选择要预览的文件')
        if not selected:
            return
        path = Path(selected)
        identity = (self.ai_id, self.session_id)

        def show_preview():
            if not self._closing and self.current_page == 0 and identity == (self.ai_id, self.session_id):
                return self._open_attachment_preview(self.add_button, (('文件', path),),
                                                     add=lambda result: self._apply_attachment_preview(identity, result))

        if self.current_page == 0:
            return show_preview()
        self.select_page(0)
        self.root.after_idle(show_preview)

    def choose_image(self):
        return self.choose_attachment(image_only=True)

    def _image_model_problem(self, api_client=None):
        if self.backend == 'api':
            if api_client is None:
                from remote_api import api_supports_vision

                profile = self.api_settings.public()
                supported = api_supports_vision(profile['base_url'], profile['model'])
            else:
                supported = getattr(api_client, 'supports_vision', False) is True
            return '' if supported else '请将 API 模型切换为 DeepSeek Flash，或选用本地看图模型。'
        if not self.manager.catalog.get(self.selected_model, {}).get('supports_vision'):
            return '请在输入框旁选择 Qwen3.5 4B，或连接 DeepSeek Flash API。'
        if not self.manager.ready('vision'):
            return '请到「模型与扩展 → 扩展能力」下载「看图与截图问答」。'
        return ''

    def preview_draft_attachments(self):
        media = '视频' if is_video_path(self.image_path) else '图片'
        files = tuple((name, Path(path)) for name, path in ((media, self.image_path), ('CSV', self.skill_file)) if path)
        if files:
            return self._open_attachment_preview(self.preview_attachments_button, files)

    def _open_attachment_preview(self, anchor, files, *, add=None):
        from attachment_preview_panel import AttachmentPreview

        previous = getattr(self, '_attachment_preview', None)
        if previous is not None:
            previous.destroy()
        panel = self._attachment_preview = AttachmentPreview(self.root, files, add=add, manager=self.manager)
        panel.open(anchor)
        return panel

    def _apply_attachment_preview(self, identity, result):
        if self.busy or self.current_page != 0 or identity != (self.ai_id, self.session_id):
            return
        if result.can_insert_text:
            self.fill_prompt(result.draft_text())
        elif result.can_attach_video or result.can_attach_image:
            self.image_path = str(result.path)
            if result.can_attach_video:
                self.chat_hint.set(self._video_problem() or '可直接发送识别视频，也可以输入具体问题。')
            elif self.project.enabled.get():
                self.chat_hint.set('切回聊天模式后即可识别这张图片。')
            else:
                hint = self._image_model_problem()
                if not hint:
                    hint = ('发送时图片将交给 DeepSeek，可直接发送或输入问题。' if self.backend == 'api' else
                            '可直接发送识别图片，也可以输入具体问题。')
                self.chat_hint.set(hint)
            self._refresh_draft_attachments()
            self._schedule_draft_save()
            self.input.focus_set()

    def _video_problem(self):
        if self.project.enabled.get() or self.tool_mode.get() or self.skill.get() != 'general':
            return '请切回普通聊天，并关闭工具任务后识别视频。'
        if not self.manager.ready('video-decoder'):
            return '请在「模型与扩展 → 扩展能力」下载「视频识别解码器」。'
        if self.backend != 'local' or not self.manager.catalog.get(self.selected_model, {}).get('supports_vision'):
            return '视频识别在本机处理，请在输入框旁选用 Qwen3.5 4B。'
        return self._image_model_problem()

    def _quick_action_key(self, event):
        if (self.current_page == 0 and key_modifiers(event) in (0, SHIFT)
                and shortcut_available(event, self.root)
                and self.input.compare('1.0', '==', 'end-1c')):
            self.root.after_idle(self._open_typed_quick_actions)

    def _open_typed_quick_actions(self):
        if (not self._closing and self._composer_has_focus()
                and self.input.get('1.0', 'end-1c') == '/'):
            self.open_quick_actions(draft_marker=(self.ai_id, self.session_id))

    def open_quick_actions(self, *, draft_marker=None):
        in_chat = self.current_page == 0
        if self._closing or (draft_marker is not None and not in_chat):
            return False
        anchor = self.input if in_chat else self.sidebar_button
        query_sections = None if draft_marker is None else lambda text: self._slash_media_options(text, draft_marker)
        return self._show_conversation_popover(anchor, '快捷操作', quick_action_options,
            build_args=(draft_marker,), search='搜索操作', width=440,
            empty_message='没有找到该操作', compact=True, query_sections=query_sections)

    def _slash_media_options(self, query, draft_marker):
        command = '/' + query.strip().removeprefix('/')
        request = self._draft_media_request(command)
        if self.busy or request is None:
            return None

        def send():
            self.fill_prompt(command)
            return self.send_chat()

        def invoke():
            if not self._closing and not self.busy and self._draft_media_request(command) is not None:
                return self.run_quick_action(send, draft_marker)

        name, icon = ('视频', 'play') if request.kind == 'video' else ('图片', 'image')
        title = '生成' + name if request.prompt else '打开' + name + '面板'
        return (('', (ActionOption('media-command', title, request.prompt[:100], icon, invoke),)),)

    def run_quick_action(self, command, draft_marker):
        if self._closing:
            return
        if draft_marker is not None:
            if (self.current_page != 0 or draft_marker != (self.ai_id, self.session_id)
                    or self.input.get('1.0', 'end-1c') != '/'):
                return
            self.input.delete('1.0', 'end-1c')
            self._draft_text_changed()
        return command()

    def _project_file_key(self, event):
        if not (self.project.enabled.get() and self.project.workspace.get().strip()
                and shortcut_available(event, self.root)) or self.input.tag_ranges('sel'):
            return
        before = self.input.get('insert -1c', 'insert')
        if before and before.isascii() and (before.isalnum() or before in '._+-@'):
            return  # Keep ordinary addresses and identifiers as text.
        self.root.after_idle(self._open_typed_project_reference)

    def _open_typed_project_reference(self):
        if self._closing or not self._composer_has_focus():
            return
        start, end = self.input.index('insert -1c'), self.input.index('insert')
        if self.input.get(start, end) == '@':
            self.open_project_files((start, end))

    def open_project_files(self, typed_range=None, *, preview=False):
        workspace = self.project.workspace.get().strip()
        if self.current_page != 0 or not self.project.enabled.get() or not workspace:
            return None
        owner = self.ai_id, self.session_id, workspace
        original_range = typed_range or (self.input.index('insert'),) * 2

        def in_context():
            return (self.current_page == 0 and self.project.enabled.get()
                    and owner == (self.ai_id, self.session_id, self.project.workspace.get().strip()))

        def insert(path):
            from project_file_picker import file_reference

            start, end = (self.input.index('insert'),) * 2 if preview else original_range
            if not in_context() or (typed_range and self.input.get(start, end) != '@'):
                return
            before = self.input.get(start + ' -1c', start)
            after = self.input.get(end, end + ' +1c')
            prefix = ' ' if before and not before.isspace() else ''
            suffix = ' ' if end == self.input.index('end-1c') or not after.isspace() else ''
            self.input.mark_set('insert', start)
            self.input.replace(start, end, prefix + file_reference(path) + suffix)
            self.input.focus_set()
            self.input.see('insert')

        def choose_preview(path):
            if in_context():
                self.show_sidebar_preview(path, path, workspace=workspace,
                                          action=('引用到草稿', 'file', lambda: insert(path)))

        previous = getattr(self, '_conversation_popover', None)
        if previous is not None:
            previous[2].destroy()
        panel = ProjectFilePopover(self.root, workspace, choose_preview if preview else insert, preview=preview)
        self._conversation_popover = (self.input, None, panel)
        panel.open(self.input)
        return panel

    def mode_changed(self):
        if self.tool_mode.get() and self.project.enabled.get():
            self.project.set_mode(False)
        if self.tool_mode.get():
            self.skill.set('general')
            self.sessions.set('client_skill', 'general')
        self.chat_hint.set('工具任务只支持计算和读取本项目训练摘要。其他问题会给出建议。' if self.tool_mode.get()
                           else shortcut_hint(self.send_key))
        self._schedule_draft_save()
        self.refresh_model_state()

    def refresh_model_state(self):
        if hasattr(self, 'project') and self.project.enabled.get():
            self.project.refresh()
        elif hasattr(self, 'memories'):
            self.memories.refresh_mode()
        if self.backend == 'api':
            profile = self.api_settings.public()
            self._model_available = profile['key_available']
            local = is_local_service(profile['base_url'])
            provider = 'LM Studio' if profile['provider'] == 'lmstudio' else '本机 API' if local else '在线'
            title = provider + ' · ' + profile['model'] if self._model_available else 'API 待配置'
            state = title if local or not self._model_available else '联网 API · ' + profile['model']
        else:
            known = is_chat_model(self.manager.catalog, self.selected_model)
            self._model_available = known and self.manager.ready(self.selected_model)
            if self._model_available:
                # Inspect the existing runtime without starting it.
                import qwen_chat
                process = getattr(getattr(qwen_chat, '_runtime', None), '_process', None)
                state = '模型运行中' if process is not None and process.poll() is None else '已选模型 · 尚未加载'
                title = model_name(self.manager.catalog, self.selected_model)
            elif self.selected_model:
                title, state = '模型不可用 · 设置', '所选模型记录已移除或损坏，请重新选择'
            else:
                title, state = '未选模型 · 设置', '未启用模型'
        self.model_state.set(state)
        self.model_button.configure(text=title, variant='ghost' if self._model_available else 'selected')
        self._sync_send_button()
        self.layout_composer_tools()

    def require_chat_model(self):
        self.refresh_model_state()
        self.status.set('')
        action = '检查 API 配置' if self.backend == 'api' else '选择本机文字模型或连接 API'
        self.chat_hint.set(f'请在输入框旁{action}。草稿已保留。')

    def open_composer_api(self):
        from api_panel import ComposerAPISettings

        if self._composer_api is not None:
            self._composer_api.destroy()
        self._composer_api = ComposerAPISettings(self)
        self._composer_api.open(self.model_button)
        return self._composer_api

    def model_menu(self):
        online_ready = self.backend != 'api' and self.api_settings.public()['key_available']
        api_action = self.enable_api if online_ready else self.open_composer_api
        recommendation = RECOMMENDED_CHAT_MODEL_ID
        footer_actions = (
            ('online-search', '联网搜索模型', 'globe', self.open_model_search, True),
            ('api-settings', '切换到 API' if online_ready else '配置 API', 'settings',
             lambda _: api_action(), not self.busy),
        )
        if not self.manager.ready(recommendation):
            name = model_name(self.manager.catalog, recommendation)
            footer_actions = (('recommended-model', f'下载 {name}', 'download',
                               lambda _: self.show_capabilities('models'), not self.busy), *footer_actions)
        return self._show_conversation_popover(
            self.model_button, '选择本机模型', model_options, icon='grid',
            subtitle='从已下载的模型中选择。', search='筛选本机模型',
            empty_message='没有匹配的已下载模型。', footer_actions=footer_actions,
        )

    def open_model_search(self, query=''):
        self.show_capabilities('hf-models')
        if query:
            self.hf_model_panel.query.set(query)
            self.hf_model_panel.search()

    def show_api_settings(self):
        self.select_page(2)
        self.settings_panel.select_category('models')
        self.root.update_idletasks()
        self.settings_area.canvas.yview_moveto(0)

    def make_api_client(self):
        from remote_api import APIClient
        profile, key = self.api_settings.connection()
        return APIClient(profile['base_url'], profile['model'], key,
                         max_output_tokens=profile['max_output_tokens'],
                         thinking=profile['thinking'] if profile['provider'] == 'deepseek' else None)

    def enable_api(self, *, from_composer=False):
        if self.busy:
            self.status.set('当前任务结束后再切换到 API。')
            return
        try:
            self.make_api_client()  # Validate configuration only; no network request.
        except Exception:
            if not from_composer:
                self.show_api_settings()
                self.status.set('请先填写有效的 API 地址、模型名和密钥。你的输入已保留。')
            return False
        from qwen_chat import shutdown
        shutdown()
        self.backend = 'api'
        self.sessions.set('client_backend', 'api')
        self.refresh_capabilities()
        self.select_page(0)
        from urllib.parse import urlsplit
        profile = self.api_settings.public()
        host = urlsplit(profile['base_url']).netloc
        if not self.project.enabled.get():
            self.chat_hint.set(shortcut_hint(self.send_key))
        self.status.set('发送时通过本机服务生成回答。' if is_local_service(profile['base_url'])
                        else '已选择联网 API。发送消息时，当前对话会发往 ' + host + '，服务商可能计费。')
        return True

    def use_local_mode(self):
        if self.busy:
            self.status.set('当前任务结束后再切回本机。')
            return
        self.backend = 'local'
        self.sessions.set('client_backend', 'local')
        self.refresh_capabilities()
        self.select_page(0)
        self.status.set('已切回本机模式。选择已下载的模型后再发送，也可以直接使用本机小工具。')

    def skill_menu(self):
        return self._show_conversation_popover(self.more_button, '选择技能', skill_options,
            icon='sparkle', subtitle='按当前任务选择合适的技能。', search='搜索技能', placement='right')

    def on_skill_library_changed(self, removed=None):
        self._close_active_popover()
        if removed is not None:
            if self.skill.get() == removed:
                self.skill.set('general')
                self.chat_hint.set('')
                self._schedule_draft_save()
            if self.sessions.get('client_skill') == removed:
                self.sessions.set('client_skill', 'general')
        if self.cap_section == 'skills':
            self.refresh_capabilities()

    def select_skill(self, identity):
        if self.busy:
            self.status.set('当前任务结束后再切换技能。')
            return
        spec = get_skill(identity)
        if self.project.enabled.get():
            self.project.set_mode(False)
        self.skill.set(identity)
        self.sessions.set('client_skill', identity)
        self.tool_mode.set(False)
        self.chat_hint.set(spec['input_hint'] if identity != 'general' else '')
        self.status.set('')
        self._schedule_draft_save()
        self.refresh_capabilities()
        self.select_page(0)

    def choose_skill_file(self, *, assistant=False):
        if self.busy:
            return
        path = filedialog.askopenfilename(parent=self.root, title='选择要统计的 CSV 文件', filetypes=[('CSV 表格', '*.csv')])
        if path:
            self.select_skill('general' if assistant else 'csv_summary')
            if assistant:
                self.project.assistant_enabled.set(True)
                self.project.save_settings()
            self.skill_file = str(Path(path).absolute())
            self.chat_hint.set('输入分析要求后发送。使用 API 时，统计结果会发给所选模型。'
                               if assistant else '点击发送开始统计。')
            self._refresh_draft_attachments()
            self._schedule_draft_save()

    def attach_image(self):
        super().attach_image()
        self._refresh_draft_attachments()
        self._schedule_draft_save()

    def _remove_draft_attachment(self, attribute):
        setattr(self, attribute, None)
        self._refresh_draft_attachments()
        self._schedule_draft_save()
        self.chat_hint.set('')

    def clear_attachments(self):
        self.image_path = self.skill_file = None
        self._refresh_draft_attachments()
        self._schedule_draft_save()
        self.chat_hint.set('')

    def enable_model(self, identity='text-default'):
        if self.busy:
            self.status.set('当前任务结束后再选择模型。')
            return
        if not is_chat_model(self.manager.catalog, identity):
            self.status.set('请选择聊天模型，训练模型可在“工具与插件 → 训练工作台”管理。')
            return
        if not self.manager.ready(identity):
            self.show_capabilities('models')
            self.status.set('请先下载推荐模型，下载完成后再点击“使用”。')
            return
        if self.selected_model != identity:
            from qwen_chat import shutdown
            shutdown()
        self.selected_model = identity
        self.backend = 'local'
        self.sessions.set('client_backend', 'local')
        self.sessions.set('client_model', self.selected_model)
        self.refresh_capabilities()
        self.select_page(0)
        if not self.project.enabled.get():
            self.chat_hint.set(shortcut_hint(self.send_key))
        self.status.set('')

    def disable_model(self):
        if self.busy:
            self.status.set('请先停止当前任务，再停用模型。')
            return
        from qwen_chat import shutdown
        shutdown()
        self.selected_model = None
        self.backend = 'local'
        self.sessions.set('client_backend', 'local')
        self.sessions.set('client_model', None)
        self.refresh_capabilities()
        self.status.set('已停用模型，文件仍保留，可以随时再次使用。')

    def release_model(self):
        if self.busy:
            self.status.set('先停止当前任务，再释放模型。')
            return
        from qwen_chat import shutdown
        shutdown()
        self.refresh_model_state()
        self.status.set('本机模型已释放，当前仍选择联网 API。' if self.backend == 'api'
                        else '模型已释放。已选择的模型会在下次发送消息时加载。')

    def context_menu(self):
        return self._show_conversation_popover(self.more_button, '对话长度', context_options,
            icon='book', subtitle='下次回答时生效，较长的上下文会占用更多内存。', width=420, placement='right')

    def _refresh_memory_cache(self):
        self._memory_cache_job = None
        if self.sidebar_rail.winfo_viewable():
            self._sample_memory_cache()
        self._memory_cache_job = self.root.after(2000, self._refresh_memory_cache)

    def _sample_memory_cache(self):
        usage = read_memory_cache()
        if usage != self._memory_cache_usage:
            self._memory_cache_usage = usage
            self.sidebar_rail.set_usage(usage)
            panel = self._memory_cache_popover
            if panel is not None and panel.opened:
                panel.update_usage(usage)

    def _stop_memory_cache_refresh(self, event):
        if event.widget is self.sidebar_rail and self._memory_cache_job is not None:
            self.root.after_cancel(self._memory_cache_job)
            self._memory_cache_job = None

    def show_memory_cache(self):
        anchor = self.sidebar_rail.usage_button
        self._sample_memory_cache()
        if self._memory_cache_popover is None:
            self._memory_cache_popover = MemoryCachePopover(self.root, lambda: self.show_context_usage(anchor))
        panel = self._memory_cache_popover
        panel.update_usage(self._memory_cache_usage)
        panel.open(anchor)
        return panel

    def show_context_usage(self, anchor=None):
        if self._context_usage_popover is None:
            self._context_usage_popover = ContextUsagePopover(self.root)
        panel = self._context_usage_popover
        panel.update_usage(self._session_context_usage.get(self.session_id))
        panel.open(anchor or self.more_button)
        return panel

    def set_context_usage(self, identity, usage):
        if identity != self.session_id or not identity:
            return
        if usage is None:
            self._session_context_usage.pop(identity, None)
        elif isinstance(usage, dict):
            used, limit = usage.get('used'), usage.get('limit')
            unit, source = usage.get('unit'), usage.get('source')
            if (type(used) is not int or not 0 <= used < 2**64 or
                    (limit is not None and (type(limit) is not int or not 0 <= limit < 2**64)) or
                    unit not in ('bytes', 'tokens') or not isinstance(source, str) or not source.strip()):
                return
            self._session_context_usage[identity] = dict(used=used, limit=limit, unit=unit, source=source)
        else:
            return
        panel = self._context_usage_popover
        if panel is not None and panel.opened:
            panel.update_usage(self._session_context_usage.get(identity))

    def refresh_recent(self):
        self._sidebar_rows = self.sessions.sidebar_rows(self.ai_id, active_id=self.session_id)
        archived = self.sessions.archived_rows(self.ai_id, active_id=self.session_id)
        self._unread_sessions = self.sessions.unread_sessions(self.ai_id)
        self.recent_rows = [(identity, title) for identity, title, _, _ in self._sidebar_rows]
        titles = {identity: title for identity, title, _, _ in archived}
        self._active_chat_archived = self.session_id in titles
        titles.update(self.recent_rows)
        self._conversation_titles = titles
        if hasattr(self, 'page_title') and self.current_page == 0:
            title = titles.get(self.session_id, '新对话')
            if self.page_title.get() != title:
                self.page_title.set(title)
        self.sidebar.refresh(self._sidebar_rows, archived)
        self._sync_archive_badge()

    def new_conversation(self):
        if self.busy:
            self.status.set('先停止当前回答，再开始新的对话。')
            return
        if self.load_conversation(None):
            self.select_page(0)

    def choose_session(self, identity, *, message_index=None, message_query=''):
        if self.busy:
            self.status.set('先停止当前回答，再切换对话。')
            return
        reuse = identity is not None and identity == self.session_id
        if reuse and message_index is not None:
            reuse = bool(self.transcript.tag_ranges(MESSAGE_BODY_TAG + str(message_index)))
        if reuse:
            self._close_active_popover()
            if identity in self._unread_sessions:
                self.set_chat_unread(identity, False)
        elif not self.load_conversation(identity, message_index=message_index, mark_read=True):
            return
        if not reuse or self.current_page != 0:
            self.select_page(0)
        if message_index is not None:
            marker = self._search_jump = object()
            self.root.after_idle(self._jump_to_message, marker, message_query, message_index)
        return True

    def open_recent_chat(self, index):
        if self.busy or self._closing or not 0 <= index < len(self.recent_rows):
            return False
        if not self.choose_session(self.recent_rows[index][0]):
            return False
        self.input.focus_set()
        return True

    def set_chat_unread(self, identity, unread):
        if self._closing or not identity:
            return False
        try:
            self.sessions.set_session_unread(identity, unread, agent_id=self.ai_id)
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('暂时无法更新未读标记。')
            return False
        self.refresh_recent()
        return True

    def mark_current_chat_unread(self):
        if self.current_page != 0 or self._active_chat_archived:
            return False
        return self.set_chat_unread(self.session_id, True)

    def next_unread_session(self):
        return next((identity for identity in self._unread_sessions if identity != self.session_id), None)

    def open_next_unread_chat(self):
        if self.busy or self._closing:
            return False
        identity = self.next_unread_session()
        return bool(identity and self.choose_session(identity))

    def _sync_chat_visit_buttons(self):
        back, forward = self._chat_visits.get(self.ai_id, ((), ()))
        show = self.current_page == 0 and bool(back or forward)
        for button, visits in ((self.chat_back_button, back), (self.chat_forward_button, forward)):
            state = 'normal' if visits and not self.busy else 'disabled'
            if button.cget('state') != state:
                button.configure(state=state)
            if show and not button.winfo_manager():
                button.pack(side='left', before=self.header_title)
            elif not show and button.winfo_manager():
                button.pack_forget()

    def navigate_conversation(self, *, forward=False):
        if self.current_page != 0 or self.busy or self._closing:
            return False
        back, ahead = self._chat_visits.get(self.ai_id, ([], []))
        source, destination = (ahead, back) if forward else (back, ahead)
        current = self.session_id
        while source:
            target = source[-1]
            if target == current:
                source.pop()
                continue
            if self.load_conversation(target, agent_id=self.ai_id, remember_visit=False, mark_read=True):
                source.pop()
                destination.append(current)
                self._sync_chat_visit_buttons()
                self.input.focus_set()
                return True
            try:
                if target is None or self.sessions.has_session(target):
                    break
            except (sqlite3.Error, OSError):
                break
            source.pop()
            self.status.set('这段对话已不存在。')
        self._sync_chat_visit_buttons()
        return False

    def _jump_to_message(self, marker, query, message_index):
        if self._closing or self.current_page != 0 or self._search_jump is not marker:
            return
        self._search_jump = None
        text = self.transcript
        marks = 'search-message-start', 'search-message-end'
        body = text.tag_ranges(MESSAGE_BODY_TAG + str(message_index))
        if body:
            start, end = body[0], body[-1]
        elif marks[0] in text.mark_names():
            start, end = marks
        else:
            return
        text.tag_remove('search-hit', '1.0', 'end')
        length = tk.IntVar(self.root)
        match = text.search(query, start, stopindex=end, exact=True, nocase=True, count=length) if query else ''
        if match:
            text.tag_add('search-hit', match, f'{match} + {length.get()} chars')
        self.chat_scroll.scroll(match or start)
        text.mark_unset(*marks)

    def _visible_reading_position(self):
        if self.chat_scroll.following or self.chat_scroll.at_bottom():
            return None
        text = self.transcript
        top = text.index('@0,0')
        body = text.tag_prevrange(SAVED_BODY_TAG, f'{top} + 1 indices')
        if not body or text.compare(top, '>=', body[1]):
            # A heading or tool card may sit above the next message body.
            next_body = text.tag_nextrange(SAVED_BODY_TAG, top)
            if next_body and (not body or text.dlineinfo(next_body[0])):
                body = next_body
        if not body:
            return None
        start, end = body
        tag = next(name for name in text.tag_names(start) if name.startswith(MESSAGE_BODY_TAG))
        if text.compare(top, '>', start):
            if text.compare(top, '>=', end):
                top = text.index(f'{end} - 1 chars')
            offset = (text.count(start, top, 'chars') or (0,))[0]
        else:
            offset = 0
        return int(tag.removeprefix(MESSAGE_BODY_TAG)), offset

    def _save_reading_position(self):
        if self.current_page != 0 or not self.session_id or not self.chat_scroll.can_capture_position():
            return
        position = self._visible_reading_position()
        if position != self._saved_reading_position:
            try:
                self.sessions.save_reading_position(self.session_id, position)
                self._saved_reading_position = position
            except (sqlite3.Error, OSError):
                logging.exception('Could not save conversation reading position')

    def _restore_reading_position(self):
        if self._saved_reading_position is None:
            return
        index, offset = self._saved_reading_position
        body = self.transcript.tag_ranges(MESSAGE_BODY_TAG + str(index))
        if body:
            start, end = body[0], body[-1]
            length = self.transcript.count(start, end, 'chars')[0]
            self.chat_scroll.restore_position(f'{start} + {min(offset, length - 1)} chars')

    def load_conversation(self, identity, *, agent_id=None, message_index=None, remember_visit=True, mark_read=False):
        self._close_active_popover()
        if not self.flush_draft():
            return False
        self._save_reading_position()
        previous_session = self.session_id
        try:
            target_ai = self.sessions.session_agent(identity) if identity else agent_id or self.ai_id
            if agent_id is not None and target_ai != agent_id:
                return False
            if target_ai != self.ai_id and not self.can_change_ai():
                return False
            profile = self.sessions.ai_profile(target_ai)
            knowledge = self.knowledge_for_ai(target_ai)
            draft = self.sessions.draft(identity, agent_id=target_ai)
            followups = self.sessions.followups(identity, agent_id=target_ai)
            excerpt_source = self.sessions.excerpt_conversation_source(target_ai, identity) if identity else None
            history = self.sessions.messages(identity) if identity else []
            reasoning_rows = self.sessions.reasoning(identity) if identity else {}
            memory_notices = self.sessions.memory_notices(identity) if identity else {}
            active_ai_session = 'client_ai_session:' + target_ai
            if target_ai != self.ai_id and target_ai in self._chat_visits:
                previous_session = self.sessions.get(active_ai_session) or None
            self.sessions.set_many({
                ACTIVE_DRAFT_SESSION: identity if identity is not None else '',
                'client_active_ai': target_ai,
                active_ai_session: identity if identity is not None else '',
            })
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('无法读取对话草稿，当前输入仍保留。')
            return False
        self.close_conversation_find(restore_focus=False)
        changed_ai = self.ai_id != target_ai
        changed_conversation = changed_ai or self.session_id != identity
        if changed_conversation:
            self.chat_hint.set('')
            self.status.set('')
            self._show_empty_details = False
        self.ai_id, self.ai_profile, self.knowledge = target_ai, profile, knowledge
        if changed_ai:
            self.memories.rows.clear()
            self.memories.listbox.delete(0, 'end')
            self.memories.clear_editor()
            self.memories.retrieval.reset()
            automation = getattr(self, 'memory_automation', None)
            if automation is not None:
                automation._store = None
            if self.trainer is not None:
                self.trainer.switch_knowledge(knowledge)
        self.session_id, self._excerpt_source = identity, excerpt_source
        try:
            self._saved_reading_position = self.sessions.reading_position(identity) if identity else None
        except (sqlite3.Error, OSError):
            self._saved_reading_position = None
            logging.exception('Could not read conversation reading position')
        self._details_cache = {}
        self._office_receipts = ()
        self._followups = followups
        if changed_conversation:
            self._armed_followups = None
            self._close_sidebar_preview()
            if hasattr(self, '_detail_sections'):
                self._detail_sections.refresh({}, identity)
                self._detail_sections.grid_remove()
        self.chat_scroll.reset()
        self.history = history
        self.last_episode = None
        self.last_tool_result = None
        self.last_answer = ''
        self._restore_draft(identity, draft)
        project_rows = self.project.load(identity)
        from deliverables_panel import office_by_answer
        try:
            office_rows = office_by_answer(self, target_ai, identity)
        except (sqlite3.Error, OSError, ValueError):
            logging.exception('Could not load Office file receipts')
            office_rows = {}
        self._office_receipts = tuple(receipt for receipts in office_rows.values() for receipt in receipts)
        self._plain_reasoning_current = None
        self._clear_plain_wait()
        for wrapper, panel in self._reasoning_views:
            wrapper.destroy()
        self._reasoning_views.clear()
        self._search_jump = None
        self.transcript.mark_unset('search-message-start', 'search-message-end')
        self.transcript.tag_remove('search-hit', '1.0', 'end')
        self._render_saved_history(project_rows, reasoning_rows, memory_notices, office_rows, message_index)
        self.project.finish_restoring_cards()
        if identity and self.project.cards:
            last_card = self.project.cards[-1]
            if last_card.assistant_index == len(self.history) - 1:
                self.set_context_usage(identity, (last_card.result or {}).get('context_usage'))
        self.update_placeholder()
        if mark_read and identity and (changed_ai or identity in self._unread_sessions):
            try:
                self.sessions.set_session_unread(identity, False, agent_id=self.ai_id)
            except (sqlite3.Error, OSError, ValueError):
                self.status.set('对话已打开，未读标记暂时未能清除。')
        self.refresh_recent()
        self.invalidate_session_details()
        self.layout_chat()
        self.refresh_project_summary()
        self.format_transcript()
        if message_index is None:
            self._restore_reading_position()
        self._sync_send_button()
        self.refresh_ai_identity()
        self._refresh_memory_activity()
        if target_ai not in self._chat_visits:
            self._chat_visits[target_ai] = ([], [])
        elif remember_visit and previous_session != identity:
            back, ahead = self._chat_visits[target_ai]
            back.append(previous_session)
            del back[:-CHAT_VISIT_LIMIT]
            ahead.clear()
        self._sync_chat_visit_buttons()
        if changed_conversation and self.pages[0].winfo_viewable():
            settle_page(self.pages[0], dy=self.px(8))
        return True

    def _render_saved_history(self, project_rows, reasoning_rows, memory_notices, office_rows, message_index):
        from deliverables_panel import render_office_deliveries

        with editable_text(self.transcript) as text:
            self.write(text, '')
            for index, message in enumerate(self.history):
                card = None
                user_message = message['role'] == 'user'
                if user_message:
                    self.append_heading('你', 'user', prompt=message['content'])
                else:
                    self.append_heading(self.ai_profile['name'], 'assistant')
                    notice, mark = memory_notices.get(index), None
                    if index in project_rows:
                        card = self.project.restore(project_rows[index])
                        notice, mark = card.result.get('memory_notice'), card.answer_mark
                    elif index in reasoning_rows:
                        panel = self._mount_reasoning_view()
                        panel.set_text(reasoning_rows[index])
                        panel.finish()
                    content = _visible_answer(message['content'], notice)
                    self.last_answer = content
                    self.start_answer(mark)
                if index == message_index:
                    text.mark_set('search-message-start', 'end-1c')
                    text.mark_gravity('search-message-start', 'left')
                if user_message:
                    self.write_user_prompt(message['content'], message_index=index)
                else:
                    self.finish_answer(content, message_index=index)
                if index == message_index:
                    text.mark_set('search-message-end', 'end-1c')
                    text.mark_gravity('search-message-end', 'left')
                if card is not None:
                    card.mount_changes()
                if index in office_rows and not user_message:
                    render_office_deliveries(self, index, office_rows[index])

    def _mount_reasoning_view(self, index='end-1c'):
        from reasoning_view import ReasoningPanel
        width = max(180, self.transcript.winfo_width() - 28)
        wrapper = tk.Frame(self.transcript, bg=C['bg'], width=width, height=7)
        panel = ReasoningPanel(wrapper, compact=True)
        # Place fixes the width but leaves the panel at its requested height.
        # Its configure event sizes only this embedded window after Tk lays it out.
        panel.place(x=0, y=0, relwidth=1)

        def fit_height(event):
            height = event.height + 6
            if int(wrapper.cget('height')) != height:
                wrapper.configure(height=height)
                self.chat_scroll.changed()

        panel.bind('<Configure>', fit_height, add='+')
        self._reasoning_views.append((wrapper, panel))
        with editable_text(self.transcript) as text:
            position = text.index(index)
            text.window_create(position, window=wrapper)
            text.insert(position + ' + 1 chars', '\n')
        self.chat_scroll.changed(content=True)
        return panel

    def _resize_reasoning_views(self):
        width = max(180, self.transcript.winfo_width() - 28)
        if width == self._reasoning_width or self._closing:
            return
        self._reasoning_width = width
        for wrapper, _ in self._reasoning_views:
            wrapper.configure(width=width)
        self.chat_scroll.changed()

    def _show_plain_reasoning(self, text):
        if not isinstance(text, str) or not text or self.pending_chat is None:
            return
        if self._plain_reasoning_current is None:
            self._plain_reasoning_buffer = (self._plain_reasoning_buffer + text)[:24000]
            if not self._plain_reasoning_buffer.strip():
                return
            self._clear_plain_wait()
            self._plain_reasoning_current = self._mount_reasoning_view('reasoning_insert')
            self._plain_reasoning_current.append(self._plain_reasoning_buffer)
            self._plain_reasoning_buffer = ''
        else:
            self._plain_reasoning_current.append(text)
        if self.generation_cancel.is_set():
            self._plain_reasoning_current.finish()
        self.chat_scroll.changed(content=True)

    def _show_plain_activity(self, event):
        if self.pending_chat is None:
            return
        if self._plain_reasoning_current is None:
            self._plain_reasoning_current = self._mount_reasoning_view('reasoning_insert')
        self._plain_reasoning_current.set_activity(*event)
        self.chat_scroll.changed(content=True)

    def _begin_plain_review(self, _):
        if self.pending_chat is None:
            return
        if self.streamed:
            self.transcript.configure(state='normal')
            try:
                self.transcript.delete('plain_answer_start', 'end-1c')
            finally:
                self.transcript.configure(state='disabled')
            self.streamed = ''
        self._show_plain_activity(('review', '正在复盘，重新核对本轮问题…', 'refresh'))

    def save_interrupted_answer(self, reason):
        if self.pending_chat is None:
            return
        panel = self._plain_reasoning_current
        if panel:
            panel.finish()
        self.last_answer = (self.streamed.rstrip() + '\n\n' if self.streamed else '') + '[' + reason + ']'
        self.finish_answer(self.last_answer, streamed=True, message_index=len(self.history))
        self.sessions.append(self.pending_chat, 'assistant', self.last_answer,
                             reasoning=panel.text if panel else None, memory_notice='')
        self.history.append({'role': 'assistant', 'content': self.last_answer})
        self.pending_chat = None
        self.format_transcript(self._plain_format_start)

    def format_transcript(self, start='1.0'):
        # Style the existing text in place: copying, persistence and undo still use its exact source.
        self.chat_code_actions.hide()
        text = self.transcript
        start = text.index(f'{start} linestart')
        ranges = {tag: [] for tag in ('md_marker', 'md_heading', 'md_bold', 'md_code', 'md_code_block', 'cjk')}
        for tag in ranges:
            text.tag_remove(tag, start, 'end')
        assistant_lines = {int(str(index).split('.')[0]) for index in text.tag_ranges('assistant')[::2]}
        user_lines = {int(str(index).split('.')[0]) for index in text.tag_ranges('user')[::2]}
        answer_headings = {int(str(index).split('.')[0]) for index in text.tag_ranges('answer_heading')[::2]}
        assistant, fence = False, None
        fence_has_code = False
        lines = text.get(start, 'end-1c').split('\n')
        for number, line in enumerate(lines, int(start.split('.')[0])):
            if fence is None and re.search(r'[\u3400-\u9fff]', line):
                ranges['cjk'].extend((f'{number}.0', f'{number}.end'))
            if number in user_lines or number in assistant_lines:
                assistant, fence = number in assistant_lines, None
                continue
            if number in answer_headings or not assistant:
                continue
            line_start = f'{number}.0'
            match = MARKDOWN_FENCE.fullmatch(line)
            if fence is not None:
                opening, delimiter, message_tag = fence
                if (match and match[1][0] == delimiter[0] and len(match[1]) >= len(delimiter)
                        and not match[2].strip()):
                    ranges['md_marker'].extend((line_start, f'{number + 1}.0'))
                    if fence_has_code and message_tag and message_tag in text.tag_names(line_start):
                        ranges['md_code_block'].extend((f'{opening + 1}.0', line_start))
                    fence = None
                else:
                    fence_has_code = fence_has_code or bool(line.strip())
                    ranges['md_code'].extend((line_start, f'{number}.end'))
                continue
            if match and (match[1][0] == '~' or '`' not in match[2]):
                message_tag = next((name for name in text.tag_names(line_start)
                                    if name.startswith(MESSAGE_BODY_TAG)), None)
                fence = number, match[1], message_tag
                fence_has_code = False
                ranges['md_marker'].extend((line_start, f'{number + 1}.0'))
                continue
            heading = re.match(r'^(#{1,6})\s+', line)
            if heading:
                ranges['md_marker'].extend((f'{number}.0', f'{number}.{heading.end()}'))
                ranges['md_heading'].extend((f'{number}.{heading.end()}', f'{number}.end'))
            for pattern, tag, delimiter in ((r'\*\*(.+?)\*\*', 'md_bold', 2), (r'`([^`]+)`', 'md_code', 1)):
                for match in re.finditer(pattern, line):
                    first, last = match.span()
                    left, right = f'{number}.{first + delimiter}', f'{number}.{last - delimiter}'
                    ranges['md_marker'].extend((f'{number}.{first}', left, right, f'{number}.{last}'))
                    ranges[tag].extend((left, right))
        for tag, indices in ranges.items():
            for offset in range(0, len(indices), 1024):
                text.tag_add(tag, *indices[offset:offset + 1024])

    def append_heading(self, text, role, *, prompt=None):
        if prompt is not None:
            self.chat_outline.add(prompt)
        with editable_text(self.transcript) as transcript:
            transcript.insert('end', text + '\n', role)
        self.chat_scroll.changed(content=True)

    def start_answer(self, mark=None, *, title='回答', thinking=False):
        self.append_heading(title, 'answer_heading')
        if thinking:
            pulse = self._plain_wait_pulse = ActivityPulse(self.transcript, bg=C['bg'], color=C['accent'],
                                                          muted=C['line'], scale=text_scale(self.root))
            self.transcript.configure(state='normal')
            try:
                self.transcript.window_create('end-2c', window=pulse, padx=self.px(7))
            finally:
                self.transcript.configure(state='disabled')
            pulse.start()
        if mark is not None:
            self.transcript.mark_set(mark, 'end-1c')
            self.transcript.mark_gravity(mark, 'left')

    def _clear_plain_wait(self):
        pulse, self._plain_wait_pulse = self._plain_wait_pulse, None
        if pulse is not None and pulse.winfo_exists():
            pulse.destroy()

    def _show_plain_answer_title(self):
        self._clear_plain_wait()
        text = self.transcript
        start = 'plain_answer_start -1 lines linestart'
        end = 'plain_answer_start -1 lines lineend'
        if text.get(start, end) != '回答':
            text.replace(start, end, '回答', 'answer_heading')

    def finish_answer(self, content, *, memory_notice='', streamed=False, message_index=None):
        text = self.transcript
        content = content.strip('\r\n')
        first = None
        with editable_text(text):
            if streamed:
                self._show_plain_answer_title()
            if message_index is not None:
                first = text.index('plain_answer_start' if streamed else 'end-1c')
            if streamed and self.streamed != content:
                text.delete('plain_answer_start', 'end-1c')
            if not streamed or self.streamed != content:
                text.insert('end', content, ())
            if streamed:
                text.mark_unset('plain_answer_start', 'reasoning_insert')
            text.insert('end', '\n\n', ())
        if first is not None:
            self.tag_transcript_message(message_index, first, 'end-3c')
        if memory_notice:
            self.record_memory_activity(memory_notice)
        self.chat_scroll.changed(content=True)

    def send_or_stop(self):
        self.stop_generation() if self.busy else self.send_chat()

    def stop_generation(self):
        if self._batch_active:
            self.studio.batch.stop()
            return
        if self._training_active and self.trainer is not None:
            self.trainer.stop_training()
            self.status.set(self.trainer.status.get())
            return
        super().stop_generation()
        if self.busy:
            self._sync_footer()
            self._armed_followups = None
            self._sync_send_button()
            if self.pending_chat:
                self._clear_plain_wait()
                if self._plain_reasoning_current is not None:
                    self._plain_reasoning_current.finish()
                self.chat_hint.set(self.status.get())
            elif self.project.active is not None:
                self.project.active.stop_analysis()

    def _choose_memory_to_correct(self, message, choices):
        owner = (self.ai_id, self.session_id)

        def choose(row):
            if ((self.ai_id, self.session_id) != owner or self.input.get('1.0', 'end-1c') != message
                    or self.skill.get() != 'general' or self.project.enabled.get()
                    or self.tool_mode.get() or self.image_path or self.skill_file):
                self.status.set('当前对话或草稿已变更。请重新发送要更正的内容。')
                return
            self.send_chat(correction_target=row)

        def options(_app):
            return (('', [ActionOption(row['id'], row['title'], row['content'][:250], 'memory',
                                       lambda current=row: choose(current)) for row in choices]),)

        self._show_conversation_popover(self.send_button, '选择要更正的记忆', options, icon='edit',
                                       subtitle='找到多条可能的记录，选择一条后保存更正。')

    def undo_memory_correction(self):
        pending = self._chat_memory_undo
        if self.busy or pending is None or pending[:2] != (self.ai_id, self.session_id):
            return
        from memory_correction import undo_correction
        ai_id, identity, receipt = pending
        try:
            restored = undo_correction(self.personal_memory, receipt, agent_id=ai_id)
        except ValueError as error:
            self._chat_memory_undo = None
            self.update_chat_header()
            self.status.set(str(error))
            return
        except (sqlite3.Error, OSError):
            self.status.set('暂时无法撤销，请检查数据目录后重试。')
            return
        self._chat_memory_undo = None
        self.update_chat_header()
        previous_content = restored['content']
        if restored['origin'] == 'shared_experience':
            from agent_memory import _shared_excerpts
            previous_content, _ = _shared_excerpts(previous_content)
        try:
            self.sessions.append(identity, 'user', '撤销刚才的记忆更正。')
            self.sessions.append(identity, 'assistant', '已恢复之前的记忆。\n' + previous_content)
            self.load_conversation(identity)
            self.chat_scroll.jump_to_latest()
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('已恢复之前的记忆。撤销提示暂时未能写入对话。')
        else:
            self.status.set('')
        self.memories.refresh()

    def review_current_answer(self):
        if not self.can_review_answer():
            self.status.set('请先回到文字聊天，再复盘回答。')
            return
        if not self.input.get('1.0', 'end-1c').strip():
            question = next((row['content'] for row in reversed(self.history) if row['role'] == 'user'), '')
            if not question:
                self.status.set('请输入要复盘的问题。')
                return
            self.input.insert('1.0', question)
            self.update_placeholder()
        self.send_chat(review_requested=True)

    def can_review_answer(self):
        return not (self.busy or self.project.enabled.get() or self.tool_mode.get() or self.image_path or self.skill_file
                    or get_skill(self.skill.get())['kind'] == 'tool')

    def open_review_file(self, *, log=False):
        from answer_review import log_path, method_path

        try:
            path = (log_path if log else method_path)(ARTIFACTS, self.ai_id)
            os.startfile(path)
        except (OSError, ValueError):
            self.status.set('无法打开 Markdown 文件，请检查数据目录和默认编辑器。')

    def send_chat(self, *, correction_target=None, review_requested=False, followup=None):
        if self.busy:
            self.chat_hint.set(BUSY_DRAFT_HINT)
            return
        raw_message = self.input.get('1.0', 'end-1c') if followup is None else followup[1]
        if followup is None and correction_target is None and not review_requested:
            if request := self._draft_media_request(raw_message):
                return self._invoke_media_request(request)
        video = is_video_path(self.image_path)
        if video and (problem := self._video_problem()):
            self.chat_hint.set(problem)
            return
        if self.project.enabled.get():
            if followup is not None:
                return self.project.send(followup=followup)
            self.project.send()
            return
        skill_id = self.skill.get()
        skill = get_skill(skill_id)
        direct_tool = skill['kind'] == 'tool'
        use_api = self.backend == 'api' and not direct_tool
        api_client = None
        api_memory = False
        skill_file = self.skill_file if skill_id == 'csv_summary' else None
        if self.skill_file and skill_id != 'csv_summary' and (
                self.image_path or skill_id != 'general' or self.tool_mode.get()
                or not self.project.assistant_enabled.get()):
            self.chat_hint.set('已选 CSV 仍保留。请使用智能助手并开启自动工具、移除图片，'
                               '或选择“表格统计”；不需要表格时可在 + 菜单移除。')
            return
        message = raw_message.strip()
        if not message and self.image_path and not direct_tool:
            message = DEFAULT_VIDEO_PROMPT if video else DEFAULT_IMAGE_PROMPT
        if skill_id == 'csv_summary':
            if not skill_file:
                self.chat_hint.set('先点击 +，选择要统计的 CSV 文件，然后发送。')
                return
            if not Path(skill_file).is_file():
                self.chat_hint.set('找不到上次选择的 CSV 文件。请重新选择，当前草稿仍保留。')
                return
            message = ('统计 CSV 文件：' + Path(skill_file).name + '\n' + message).strip()
        if not message:
            return
        correction = None
        if skill_id == 'general' and not (self.image_path or self.skill_file or self.tool_mode.get()):
            from memory_correction import correction_candidates, parse_correction
            try:
                correction = parse_correction(raw_message)
                if correction is not None and correction_target is None:
                    candidates = correction_candidates(self.personal_memory, correction, agent_id=self.ai_id)
                    if len(candidates) > 1:
                        if followup is None:
                            self._choose_memory_to_correct(raw_message, candidates)
                        else:
                            self.chat_hint.set('这条排队消息涉及多条记忆，请说明要更正哪一条。')
                        return
                    correction_target = next(iter(candidates), None)
            except (sqlite3.Error, OSError, ValueError):
                self.status.set('无法准备记忆更正，请检查内容或数据目录。草稿仍保留。')
                return
        from clock_context import local_clock_reply
        from answer_review import brief_reply
        ordinary_text = skill_id == 'general' and not (self.image_path or self.skill_file or self.tool_mode.get())
        clock_reply = local_clock_reply(message) if ordinary_text else None
        brief = brief_reply(message) if ordinary_text and not review_requested else None
        if correction is not None or clock_reply is not None or brief is not None:
            direct_tool, use_api = True, False
        elif (skill_id == 'general' and not self.image_path and not self.tool_mode.get()
              and self.project.assistant_enabled.get() and not review_requested):
            if followup is not None:
                return self.project.send(assistant=True, followup=followup)
            self.project.send(assistant=True)
            return
        if use_api:
            try:
                api_client = self.make_api_client()
                api_memory = self.api_settings.public()['include_memory']
            except Exception:
                self.require_chat_model()
                return
        if (not direct_tool and not use_api and
                (not is_chat_model(self.manager.catalog, self.selected_model) or not self.manager.ready(self.selected_model))):
            self.require_chat_model()
            return
        if self.image_path and not Path(self.image_path).is_file():
            self.chat_hint.set('找不到上次选择的视频。当前草稿仍保留。' if video else
                               '找不到上次选择的图片。请重新选择或移除图片，当前草稿仍保留。')
            return
        if self.image_path and direct_tool:
            self.chat_hint.set('当前技能只处理文字或表格。切回日常对话即可识别图片。')
            return
        if self.tool_mode.get() and self.image_path:
            self.chat_hint.set('图片问答请先在 + 菜单关闭“工具任务”。图片仍保留。')
            return
        if self.image_path and (problem := self._image_model_problem(api_client)):
            self.chat_hint.set(problem)
            return
        history = list(self.history)
        picture, context = self.image_path, CONTEXTS[self.context.get()]
        tool_mode = self.tool_mode.get()
        personal_options = self.memories.snapshot(self.backend)
        if review_requested:
            personal_options['write'] = False
        if video:
            personal_options.update(read=False, write=False)
        routed_writing = personal_options['write'] and routing_configured(self.manager)
        memory_workspace = self.project.workspace.get()
        model_id = self.selected_model
        ai_id, ai_profile = self.ai_id, dict(self.ai_profile)
        knowledge = self.knowledge
        try:
            identity = self.session_id or self.sessions.create(agent_id=ai_id)
            self.project.save_settings(session_id=identity)
            if followup is None:
                self.sessions.append(identity, 'user', message, draft_from=self.draft_session_id,
                                     draft_agent_id=self.draft_ai_id)
                self.sessions.set('client_ai_session:' + ai_id, identity)
            else:
                self.sessions.append(identity, 'user', message, followup_id=followup[0])
        except (sqlite3.Error, OSError, ValueError):
            self.status.set('消息未能保存，草稿仍保留。' if followup is None else '未能发送排队消息。')
            return
        self.session_id = identity
        self.set_context_usage(identity, None)
        if followup is None:
            self.chat_scroll.jump_to_latest()
            self.clear_submitted_draft()
        else:
            self._followup_submitted(followup[0])
        self.pending_chat, self.streamed = identity, ''
        self.last_episode, self.last_tool_result = None, None
        self.history.append({'role': 'user', 'content': message})
        self._plain_format_start = self.transcript.index('end-1c')
        self.append_heading('你', 'user', prompt=message)
        self.write_user_prompt(message, message_index=len(self.history) - 1)
        self.append_heading(ai_profile['name'], 'assistant')
        self._plain_reasoning_current = None
        self._plain_reasoning_buffer = ''
        self.transcript.mark_set('reasoning_insert', 'end-1c')
        self.transcript.mark_gravity('reasoning_insert', 'left')
        title = ('正在提取视频画面' if video else '正在更正记忆' if correction is not None else
                 '正在执行本机技能' if direct_tool else '正在准备回答')
        self.start_answer('plain_answer_start', title=title + '…' if direct_tool else title,
                          thinking=not direct_tool)
        self.layout_chat()
        self.refresh_recent()
        self.chat_hint.set('')
        started = time.monotonic()
        shown_seconds = None

        def token(value):
            nonlocal shown_seconds
            has_answer = bool(self.streamed.strip('\r\n'))
            visible = value if has_answer else value.lstrip('\r\n')
            self.streamed += value
            if visible:
                if not has_answer:
                    if self._plain_reasoning_current is not None:
                        self._plain_reasoning_current.finish()
                    self.transcript.configure(state='normal')
                    try:
                        self._show_plain_answer_title()
                    finally:
                        self.transcript.configure(state='disabled')
                self.write(self.transcript, visible, True)
            elapsed = int(time.monotonic() - started)
            if elapsed != shown_seconds and not self.generation_cancel.is_set():
                shown_seconds = elapsed
                self.chat_hint.set('正在回答…' if elapsed == 0 else f'正在回答 · {elapsed} 秒')
        def work():
            if correction is not None:
                if correction_target is None:
                    return {'answer': f'没找到「{correction.target}」对应的记忆。你可以在「长期记忆」里新建或查看记录。'}
                from memory_correction import apply_correction
                try:
                    receipt = apply_correction(self.personal_memory, correction, correction_target,
                                               agent_id=ai_id, message=raw_message)
                except ValueError as error:
                    return {'answer': str(error)}
                if not receipt['changed']:
                    return {'answer': '这条记忆已经是你指定的内容。'}
                return {'answer': f'已更新「{receipt["after"]["title"]}」。\n' + receipt['after']['content'],
                        'memory_correction': receipt}
            if clock_reply is not None:
                return clock_reply
            if brief is not None:
                return {'answer': brief, 'source': 'conversation_signal'}
            if direct_tool:
                result = execute_skill(skill_id, message, file_path=skill_file)
                return {**result, 'tool_details': result}
            from qwen_chat import chat
            if tool_mode:
                from agent_lab import ExperienceStore, run_agent
                result = run_agent(message, api_memory if use_api else True, planner=lambda prompt: chat(prompt, use_memory=False,
                    context=context, model_id=model_id, api_client=api_client, api_use_memory=False,
                    cancel_event=self.generation_cancel, memory_agent_id=ai_id, ai_identity=ai_profile), knowledge=knowledge,
                    store=ExperienceStore(knowledge.path.with_name('experience.sqlite3')) if ai_id != 'freeai' else None)
                answer = result.get('answer', result.get('observation', '工具未返回结果。'))
                if not isinstance(answer, str):
                    answer = json.dumps(answer, ensure_ascii=False, indent=2)
                status = '已核验' if result.get('verified') else '工具执行完成，内容仍需检查' if result.get('tool_execution_verified') else '尚未核验'
                return {**result, 'answer': answer + '\n\n' + status, 'tool_details': result}
            review = {}
            if not picture and (skill_id == 'general' or review_requested):
                from answer_review import AnswerReview

                review = dict(answer_review=AnswerReview(ARTIFACTS, ai_id, identity,
                                    force=review_requested, read_method=not use_api),
                              on_review_stage=lambda: self.events.put(('update', self._begin_plain_review, None)))
            request = nullcontext((message, picture))
            if video:
                from qwen_chat import runtime
                from video_recognition import video_question

                def stage(text):
                    self.events.put(('update', self.chat_hint.set, text))

                request = video_question(picture, message, self.manager, runtime().transcribe,
                                         self.generation_cancel, stage, context=context)
            with request as (prompt, visual):
                result = chat(prompt, history, memory_store=knowledge, return_details=True, context=context,
                              image_path=visual, model_id=model_id, skill_id=skill_id, cancel_event=self.generation_cancel,
                              api_client=api_client, api_use_memory=api_memory, use_memory=not video,
                              personal_memory=self.personal_memory, read_personal_memory=personal_options['read'],
                              write_personal_memory=personal_options['write'] and not routed_writing,
                              memory_workspace=memory_workspace,
                              memory_evidence='对话：' + identity,
                              memory_agent_id=ai_id, ai_identity=ai_profile,
                              on_memory_stage=lambda: self.events.put(('update', lambda _: self.chat_hint.set('回答已生成，正在整理可长期记住的信息…'), None)),
                              on_reasoning=lambda value: self.events.put(('stream', self._show_plain_reasoning, value)),
                              on_token=lambda value: self.events.put(('stream', token, value)), **review)
            if routed_writing and not picture and not skill_file and result['answer'].strip():
                result['memory_route'] = self.classify_turn_memory(raw_message, context)
            return result
        def done(result):
            self.last_episode, self.last_answer = result.get('episode_id'), result['answer']
            if (usage := result.get('context_usage')) is not None:
                self.set_context_usage(identity, usage)
            receipt = result.get('memory_correction')
            if receipt is not None:
                self._chat_memory_undo = (ai_id, identity, receipt)
                self.update_chat_header()
            canonical_reasoning = result.get('reasoning')
            if isinstance(canonical_reasoning, str) and canonical_reasoning.strip():
                if self._plain_reasoning_current is None:
                    self._plain_reasoning_current = self._mount_reasoning_view('reasoning_insert')
                self._plain_reasoning_current.set_text(canonical_reasoning)
            elif self._plain_reasoning_current and result.get('answer_review_replaced'):
                self._plain_reasoning_current.set_text('')
            if reviewed := result.get('answer_review'):
                self._show_plain_activity(('review', reviewed, 'refresh'))
            self.last_tool_result = result.get('tool_details')
            routing = result.get('memory_route')
            memory_notice = ''
            if not direct_tool and not tool_mode:
                memory_notice = (self.memories.read_notice(result.get('memory_ids', [])) if routed_writing
                                 else self.memories.chat_notice(result, message, backend='api' if use_api else 'local'))
            panel = self._plain_reasoning_current
            if panel:
                panel.finish()
            message_id = self.sessions.append(identity, 'assistant', self.last_answer,
                                             reasoning=panel.text if panel else None, memory_notice=memory_notice)
            if not direct_tool and not tool_mode:
                if routed_writing:
                    shared_notice = self.record_routed_memory(routing, raw_message, self.last_answer,
                        session_id=identity, turn_key=message_id, agent_id=ai_id)
                else:
                    shared_notice = self.record_shared_experience(message, self.last_answer, session_id=identity,
                        turn_key=message_id, agent_id=ai_id,
                        allowed=personal_options['write'] and not picture and not skill_file)
                if shared_notice:
                    memory_notice += shared_notice
                    try:
                        self.sessions.set_memory_notice(identity, message_id, memory_notice)
                    except (sqlite3.Error, OSError, ValueError):
                        logging.exception('Unable to persist shared experience notice')
            self.finish_answer(self.last_answer, memory_notice=memory_notice, streamed=True,
                               message_index=len(self.history))
            self.history.append({'role': 'assistant', 'content': self.last_answer})
            self.format_transcript(self._plain_format_start)
            self.pending_chat = None
            import qwen_chat
            if direct_tool:
                notice = '' if result.get('source') == 'system_clock' else result.get('verification_note', '')
            else:
                backend = api_client if use_api else getattr(qwen_chat, '_runtime', None)
                notice = getattr(backend, 'last_context_notice', '')
            self.chat_hint.set('' if correction is not None else getattr(routing, 'hint', '') or notice)
            if receipt is not None:
                self.memories.refresh()
            if not direct_tool:
                self.refresh_model_state()
            return bool(self.last_answer.strip())
        self.submit(title, work, done, cancellable=not direct_tool)
        return True

    def open_project_assistant(self):
        self.project.set_mode(True)

    def open_epistemology(self):
        if not self.last_episode:
            self.status.set('这条回答暂时没有可关联的经验记录。新回答生成后可以反馈。')
            return
        correction = simpledialog.askstring('纠正这次回答', '写下哪里有误，以及正确的做法。\n反馈会保存在本机，训练端可以继续核实。', parent=self.root)
        if correction:
            try:
                self.knowledge.feedback(self.last_episode, outcome='failure', correction=correction, evidence='用户在客户端反馈')
                self.status.set('反馈已记录，可在训练端的经验改进中查看。')
            except Exception as exc:
                self.status.set(str(exc))

    def draw_image(self):
        from media_panel import show_media

        self._close_active_popover()
        prompt = self.input.get('1.0', 'end-1c') if self.current_page == 0 else None
        return show_media(self, prompt=prompt)

    def generate_video(self):
        from media_panel import show_media

        self._close_active_popover()
        prompt = self.input.get('1.0', 'end-1c') if self.current_page == 0 else None
        return show_media(self, prompt=prompt, video=True)

    def _draft_media_request(self, text):
        if self._active_chat_archived or self.image_path or self.skill_file:
            return None
        return parse_media_request(text)

    def _invoke_media_request(self, request):
        from media_panel import show_media

        self._close_active_popover()
        panel = show_media(self)
        if panel is None:
            return False
        panel.run_text_request(request)
        return True

    def build_capabilities(self, page):
        area = ScrollArea(page, max_width=1100, scrollbar=True)
        area.pack(fill='both', expand=True, padx=24, pady=(8, 16))
        self.cap_area, self.cap_host = area, area.body
        tabs = tk.Frame(self.cap_host, bg=C['bg'])
        tabs.pack(fill='x', pady=(8, 12))
        self.cap_tabs = {}
        for section, title, icon in [('hf-models', '联网搜索', 'search'), ('models', '聊天模型', 'grid'),
                                      ('skills', '技能', 'sparkle'), ('extensions', '扩展能力', 'plus')]:
            button = FlatButton(tabs, title, lambda s=section: self.show_capabilities(s), icon=icon,
                                variant='ghost', width=120, height=36)
            button.pack(side='left', padx=(0, 8))
            self.cap_tabs[section] = button
        def layout_tabs(event=None):
            columns = 4 if tabs.winfo_width() >= sum(b.winfo_reqwidth() for b in self.cap_tabs.values()) + 32 else 2
            if getattr(self, '_cap_tab_columns', None) == columns:
                return
            self._cap_tab_columns = columns
            for button in self.cap_tabs.values():
                button.pack_forget()
                button.grid_forget()
            for index, button in enumerate(self.cap_tabs.values()):
                button.grid(row=index // columns, column=index % columns, sticky='ew', padx=(0, 8), pady=(0, 6))
            for index in range(4):
                tabs.columnconfigure(index, weight=1 if index < columns else 0)
        tabs.bind('<Configure>', layout_tabs)
        self.cap_cards = tk.Frame(self.cap_host, bg=C['bg'])
        self.cap_cards.pack(fill='x')
        from hf_model_panel import HuggingFacePanel
        self.hf_model_panel = HuggingFacePanel(self, self.cap_cards)
        self.download_panel = RoundedFrame(self.cap_host, bg=C['side'], padding=16)
        label(self.download_panel.body, textvariable=self.download_status, size=11, wraplength=790, justify='left', anchor='w').pack(fill='x')
        self.download_progress = ttk.Progressbar(self.download_panel.body, maximum=100)
        self.download_progress.pack(fill='x', pady=(12, 8))
        self.pause_button = FlatButton(self.download_panel.body, '暂停下载', self.download_cancel.set, icon='stop', variant='ghost', width=105, height=32, state='disabled', font_size=10)
        self.pause_button.pack(anchor='e')
        self.space = tk.StringVar()
        label(self.cap_host, textvariable=self.space, size=10, color=C['muted'], wraplength=800, anchor='w', justify='left').pack(anchor='w', pady=(10, 16))

    def show_capabilities(self, section='models'):
        if section not in ('models', 'hf-models', 'skills', 'extensions'):
            raise ValueError('未知能力页面')
        changed_tab = self.current_page == 1 and section != self.cap_section
        self.cap_section = section
        online_search = section == 'hf-models'
        self.refresh_capabilities()
        self.select_page(1)
        self.root.update_idletasks()
        self.cap_area.canvas.yview_moveto(0)
        if changed_tab:
            self.cap_area.settle()
        if online_search:
            self.hf_model_panel.entry.focus_set()

    def capability_card(self, title, description, detail=''):
        card = RoundedFrame(self.cap_cards, padding=(18, 14), radius=16)
        card.pack(fill='x', pady=5)
        right = tk.Frame(card.body, bg=C['surface'])
        right.pack(side='right', padx=(14, 0))
        words = tk.Frame(card.body, bg=C['surface'])
        words.pack(side='left', fill='x', expand=True)
        texts = [label(words, title, size=13, bold=True, anchor='w', justify='left'),
                 label(words, description, size=11, color=C['muted'], anchor='w', justify='left')]
        if detail:
            texts.append(label(words, detail, size=10, color=C['muted'], anchor='w', justify='left'))
        for index, text in enumerate(texts):
            text.pack(fill='x', pady=(5 if index else 0, 0))
        words.bind('<Configure>', lambda event: [text.configure(wraplength=max(80, event.width)) for text in texts])
        return right

    def refresh_capabilities(self):
        online_search = self.cap_section == 'hf-models'
        if not online_search:
            self.manager.refresh_trained_models()
            self.package_rows = {row['id']: row for row in self.manager.list_packages()}
        for widget in self.cap_cards.winfo_children():
            if widget is self.hf_model_panel:
                if not online_search:
                    widget.pack_forget()
            else:
                widget.destroy()
        for section, button in self.cap_tabs.items():
            button.configure(variant='selected' if section == self.cap_section else 'ghost')
        if self.downloading:
            placement = {'before' if online_search else 'after': self.cap_cards}
            self.download_panel.pack(fill='x', pady=(12, 8), **placement)
        else:
            self.download_panel.pack_forget()
        if online_search:
            self.hf_model_panel.pack(fill='x')
            self.hf_model_panel.sync_busy()
        elif self.cap_section == 'skills':
            for spec in skill_catalog():
                right = self.capability_card(spec['title'], spec['description'],
                    ('本机小工具 · 无需模型' if spec['kind'] == 'tool' else 'AI 工作方式 · 需要模型') + '\n' + spec['input_hint'])
                if self.skill.get() == spec['id']:
                    label(right, '使用中', size=10, color=C['success']).pack()
                else:
                    FlatButton(right, '使用', lambda i=spec['id']: self.select_skill(i),
                               icon='play', variant='secondary', width=90, height=34).pack()
        else:
            if self.cap_section == 'models':
                identities = [spec['id'] for spec in chat_models(self.manager.catalog)]
                FlatButton(self.cap_cards, '不下载模型 · 配置 API 连接', self.show_api_settings,
                           icon='globe', variant='accent', width=270, height=36).pack(anchor='w', pady=(0, 10))
                label(self.cap_cards, '下载大小包含尚未安装的基础组件。内存建议按日常短对话估算，长对话会占用更多。',
                      size=11, color=C['muted'], wraplength=800, justify='left').pack(anchor='w', pady=(0, 12))
            else:
                identities = ['engine-cuda', 'vision', 'video-decoder', 'speech-model', 'image-model']
            for identity in identities:
                row = self.package_rows[identity]
                is_model = is_chat_model(self.manager.catalog, identity)
                title = model_name(self.manager.catalog, identity) if is_model else row['title']
                if identity == 'text-default':
                    title += ' · 日常推荐'
                detail = ''
                if is_model:
                    detail = '适合：' + '、'.join(row.get('use_cases', [])) if row.get('use_cases') else '联网添加的模型，实际表现与运行兼容性需要验证。'
                    if row.get('recommended_ram_gb'):
                        detail += f"\n内存建议 {row['recommended_ram_gb']} GB · 显卡加速建议 {row.get('recommended_vram_gb', '—')} GB 显存"
                if identity == 'vision':
                    detail = '当前看图扩展搭配 Qwen3.5 4B 使用；下载后需要选用它。'
                right = self.capability_card(title, row['description'], detail)
                chosen = self.backend == 'local' and self.selected_model == identity
                state = ('已选用' if chosen else '已下载') if row['installed'] else '可继续下载' if row['status'] == 'paused' else size_text(row['download_size'])
                if row.get('local_training'):
                    state = ('已选用' if chosen else '训练成果 · 可使用') if row['installed'] else '需要配套模型或重新发布'
                label(right, state, size=10, color=C['success'] if row['installed'] else C['muted']).pack(pady=(0, 7))
                actions = tk.Frame(right, bg=C['surface'])
                actions.pack()
                if row['installed']:
                    if is_model:
                        FlatButton(actions, '停用' if chosen else '使用', self.disable_model if chosen else lambda i=identity: self.enable_model(i),
                                   icon='stop' if chosen else 'play', variant='secondary', width=64, height=34, font_size=11).pack(side='left')
                    self.capability_manage_button(actions, identity)
                else:
                    if row.get('local_training'):
                        base_id = row['base_model_id']
                        missing_base = not self.manager.ready(base_id)
                        FlatButton(actions, '下载配套模型' if missing_base else '重新发布成果',
                                   (lambda i=base_id: self.start_download(i)) if missing_base else self.open_training,
                                   icon='download' if missing_base else 'grid', variant='secondary', width=140, height=34, font_size=11,
                                   state='disabled' if self.downloading else 'normal').pack(side='left')
                        self.capability_manage_button(actions, identity)
                        continue
                    FlatButton(actions, '继续' if row['status'] == 'paused' else '下载', lambda i=identity: self.start_download(i),
                               icon='download', variant='secondary', width=72, height=34, font_size=11, state='disabled' if self.downloading else 'normal').pack(side='left')
                    FlatButton(actions, '详情', lambda i=identity: self.package_details(i), icon='info', variant='ghost', width=60, height=34, font_size=11).pack(side='left')
        self.cap_area.bind_wheel(self.cap_host)
        disk_path = self.manager.root
        while not disk_path.exists() and disk_path.parent != disk_path:
            disk_path = disk_path.parent
        try:
            available = '可用 ' + size_text(shutil.disk_usage(disk_path).free)
        except OSError:
            available = '暂时无法读取剩余空间'
        self.space.set('模型和扩展：' + str(self.manager.root) + '  ·  ' + available +
                       '\n聊天和训练记录：' + str(ARTIFACTS))
        self.refresh_model_state()
        self.layout_chat()

    def package_details(self, identity):
        row = self.package_rows[identity]
        if row.get('local_training'):
            self.show_details('训练成果与来源', f"{row['title']}\n\n{row['description']}\n\n"
                              '这是本机训练后通过验收的独立成果。使用时会加载匹配的基础模型和训练补丁。\n'
                              '通过验收只代表保存的检查题达标；实际任务仍需验证。移除客户端成果不会删除训练原始记录。')
            return
        self.show_details('来源与说明', f"{row['title']}\n\n{row['description']}\n\n来源：{row['source']}\n"
            f"许可：{row['license']}\n固定版本：{row['version']}\n" +
            (f"量化文件：{row.get('quantized_source', row['source'])}\n" if is_chat_model(self.manager.catalog, identity) else '') +
            '\n下载会校验完整性。模型目录中的配置建议不代表所有模型都已在本机实测。')

    def capability_manage_button(self, parent, identity):
        button = FlatButton(parent, '管理', icon='settings', variant='ghost', height=34, font_size=11)
        button.configure(command=lambda: self.capability_menu(identity, button))
        button.pack(side='left')
        return button

    def capability_menu(self, identity, anchor):
        row = self.package_rows[identity]
        return self._show_conversation_popover(anchor, '管理模型与扩展', capability_options,
            build_args=(identity,), icon='settings', subtitle=row['title'])

    def remove_capability(self, identity):
        if self.busy or self.downloading:
            self.status.set('当前任务结束后再移除能力。')
            return
        if not messagebox.askyesno('移除能力', '移除已下载的能力文件？聊天和经验都会保留。', parent=self.root):
            return
        try:
            from qwen_chat import shutdown
            shutdown()
            from compute_guard import busy_reason
            occupied = busy_reason()
            if occupied:
                self.status.set(occupied + ' 当前能力文件保持不变。')
                return
            self.manager.uninstall(identity)
            if identity == self.selected_model:
                self.selected_model = None
                self.sessions.set('client_model', None)
            self.refresh_capabilities()
        except Exception as exc:
            self.status.set(str(exc))

    def start_download(self, identity, *, show_progress=True):
        if self._batch_active:
            self.status.set('本地批量推理正在使用模型，请在任务结束后再准备下载。')
            return
        if self._training_active:
            self.status.set('训练工作台有任务正在进行，请结束或停止后再下载。')
            return
        if self.downloading:
            self.status.set('已有下载在进行，暂停或完成后可准备其他能力。')
            return
        if show_progress:
            self.select_page(1)
        self.downloading = identity
        self.status.set('')
        if self.trainer is not None:
            self.trainer.sync_host_busy()
        self.download_cancel.clear()
        self.pause_button.configure(state='normal')
        self.download_status.set('正在准备下载…')
        self.refresh_capabilities()
        def work():
            try:
                self.manager.install(identity, progress=lambda item: self.events.put(('update', self.download_event, item)), cancel_event=self.download_cancel)
                message = '下载完成。点击“使用”选用模型。' if is_chat_model(self.manager.catalog, identity) else '下载完成。'
            except Exception as exc:
                message = '下载已暂停，文件已保留。' if self.download_cancel.is_set() else '下载未完成：' + str(exc)
            self.events.put(('update', self.download_finished, message))
        threading.Thread(target=work, daemon=True).start()

    def download_finished(self, message):
        self.downloading = None
        if self.trainer is not None:
            self.trainer.sync_host_busy()
        self.download_status.set(message)
        self.pause_button.configure(state='disabled')
        self.refresh_capabilities()
        self.status.set(message)

    def build_settings(self, page):
        from client_settings import SettingsPanel
        self.settings_panel = SettingsPanel(self, page)

    def open_project_in_editor(self, folder=None):
        from coding_tools import launch_editor, load_preferences
        try:
            opened = launch_editor(folder or self.project.workspace.get(), load_preferences(self.sessions))
            self.status.set('已用 ' + opened['tool'] + ' 打开项目。')
        except (OSError, ValueError):
            self.status.set('无法打开编辑器。请先选择项目，并在“设置 → 编程工具”检查程序位置。')

    def open_project_terminal(self, folder=None):
        from coding_tools import launch_terminal, load_preferences
        try:
            opened = launch_terminal(folder or self.project.workspace.get(), load_preferences(self.sessions))
            self.status.set('已在项目目录打开 ' + opened['tool'] + '。')
        except (OSError, ValueError):
            self.status.set('无法打开终端。请先选择项目，并检查所选终端程序是否存在。')

    def save_skin(self, event=None):
        choice = CLIENT_SKINS.get(self.skin_choice.get())
        if choice is None:
            return
        try:
            self.sessions.set('client_theme', choice)
        except (OSError, sqlite3.Error):
            self.skin_choice.set(next(name for name, value in CLIENT_SKINS.items() if value == self.theme_preference))
            self.skin_notice.set('皮肤设置未能保存。')
            return
        self.theme_preference = choice
        self._sync_skin_preference()

    def _sync_skin_preference(self):
        if self.theme_preference == 'system':
            self._apply_skin(self._system_theme_watcher.start())
        else:
            self._system_theme_watcher.stop()
            self._apply_skin(self.theme_preference)

    def _apply_skin(self, theme):
        if theme != self.theme:
            self.theme = theme
            apply_theme(self.root, theme, palette=self._appearance_palette(theme))
            self._sync_skin_decorations()
        if self.theme_preference == 'system':
            self.skin_notice.set('当前为深色' if theme == 'dark' else '当前为浅色')
        else:
            self.skin_notice.set('')

    def _appearance_palette(self, theme):
        base = {'light': CLIENT_LIGHT_COLORS, 'dark': DARK_COLORS, 'cyberpunk': CYBER_COLORS}[theme]
        palette = accent_palette(base, theme, self.accent_preference)
        return neutral_palette(palette, theme, self.neutral_preference)

    def save_accent(self, _event=None):
        self.accent_preference = self._save_color_choice(
            'client_accent', self.accent_choice, ACCENT_CHOICES, self.accent_preference, '强调色')
        apply_theme(self.root, self.theme, palette=self._appearance_palette(self.theme))

    def save_neutral(self, _event=None):
        self.neutral_preference = self._save_color_choice(
            'client_neutral', self.neutral_choice, NEUTRAL_CHOICES, self.neutral_preference, '非强调色')
        apply_theme(self.root, self.theme, palette=self._appearance_palette(self.theme))

    def _save_color_choice(self, key, variable, choices, current, title):
        choice = choices.get(variable.get(), current)
        if choice == current:
            return current
        try:
            self.sessions.set(key, choice)
        except (OSError, sqlite3.Error):
            variable.set(next(name for name, value in choices.items() if value == current))
            self.status.set(f'{title}设置未能保存。')
            return current
        return choice

    def _sync_skin_decorations(self):
        if self.theme == 'cyberpunk':
            self._header_circuit.pack(fill='x', padx=self.px(10), pady=(0, self.px(2)), after=self.workspace_header_rule)
            self._hero_grid.place(x=0, y=0, relwidth=1, relheight=1)
            self._hero_grid.tk.call('lower', self._hero_grid._w)
            paint_circuit(self._header_circuit)
        else:
            self._header_circuit.pack_forget()
            self._hero_grid.place_forget()

    def open_model_folder(self):
        try:
            self.manager.root.mkdir(parents=True, exist_ok=True)
            os.startfile(self.manager.root)
        except OSError:
            self.status.set('暂时无法打开模型文件夹，请检查磁盘是否连接以及文件夹权限。')

    def open_training(self):
        self.select_page(3)

    def _ensure_training(self):
        if self.trainer is None:
            from trainer_app import TrainerApp
            self.trainer = TrainerApp(self.root, parent=self.pages[3], client=self)
            self._trainer_status_trace = self.trainer.status.trace_add('write', self._training_status_changed)

    def _training_status_changed(self, *_):
        # Completion callbacks can refine the outcome after releasing the task lock.
        if self._training_active or not self.busy:
            self.status.set('训练工作台 · ' + self.trainer.status.get())

    def training_state_changed(self, trainer):
        """Use the existing client task lock for a job owned by the training page."""
        if trainer is not self.trainer:
            return
        was_active = self._training_active
        if not trainer.busy and not was_active:
            return
        self._training_active = self.busy = trainer.busy
        self.cancellable = trainer.busy and trainer.cancellable
        self.status.set('训练工作台 · ' + trainer.status.get())
        self._sync_task_controls()
        if not trainer.busy:
            try:
                self.manager.refresh_trained_models()
                if self.current_page == 1:
                    self.refresh_capabilities()
                else:
                    self.refresh_model_state()
            except Exception:
                # A directory refresh must not consume the trainer's completion
                # callback, which saves results and releases dataset requests.
                logging.exception('Unable to refresh models after training task')

    def _sync_task_controls(self):
        self._sync_composer_activity()
        self.update_chat_header()
        self._sync_transcript_selection()
        self.ai_button.configure(state='disabled' if self.busy else 'normal')
        self.project.sync_busy()
        self._sync_delivery_export_button()
        if hasattr(self, 'settings_panel'):
            self.settings_panel.sync_busy()
        if hasattr(self, 'hf_model_panel'):
            self.hf_model_panel.sync_busy()
        if self.plugins_panel is not None:
            self.plugins_panel.sync_busy()
        self.memories.sync_busy()
        self._sync_send_button()
        for button in self.buttons:
            button.configure(state='disabled' if self.busy else 'normal')
        if self.trainer is not None:
            self.trainer.sync_host_busy()

    def submit(self, title, work, done, cancellable=False):
        if self.busy:
            return
        self.busy, self.cancellable = True, cancellable
        self.generation_cancel.clear()
        self._sync_task_controls()
        if self.sidebar.activity_view and self._conversation_task_running():
            self.refresh_recent()
        self.status.set('' if self.pending_chat and self.current_page == 0 else title + '…')
        def worker():
            try:
                self.events.put(('done', done, work()))
            except Exception as exc:
                logging.exception('Client task failed: %s', title)
                self.events.put(('error', None, str(exc)))
        threading.Thread(target=worker, daemon=True).start()
        if self.poll_id is not None:
            self.root.after_cancel(self.poll_id)
            self.poll_id = self.root.after(16, self.poll)

    def poll(self):
        self.poll_id = None
        deadline = time.monotonic() + .008
        chunks = []
        stream_handler = None

        def flush_stream():
            if chunks:
                stream_handler(''.join(chunks))
                chunks.clear()

        try:
            self.task_tray.poll()
            for _ in range(128):
                try:
                    kind, handler, payload = self.events.get_nowait()
                except queue.Empty:
                    break
                if kind == 'stream':
                    if handler != stream_handler:
                        flush_stream()
                        stream_handler = handler
                    chunks.append(payload)
                    if time.monotonic() >= deadline:
                        break
                    continue
                flush_stream()
                if kind == 'update':
                    handler(payload)
                else:
                    refresh_activity = self.sidebar.activity_view and self._conversation_task_running()
                    self.busy = False
                    self._sync_task_controls()
                    if kind == 'error':
                        reason = '已停止，已有内容已保存。' if self.generation_cancel.is_set() else str(payload)
                        self.status.set(reason)
                        self.chat_hint.set(reason)
                        if self.pending_chat:
                            self.save_interrupted_answer(reason)
                        self.refresh_model_state()
                        self._send_queued_followup(succeeded=False)
                    else:
                        self.status.set('')
                        outcome = handler(payload)
                        self._send_queued_followup(succeeded=outcome is True and not self.generation_cancel.is_set())
                    self.update_placeholder()
                    self._sync_send_button()
                    if refresh_activity:
                        self.refresh_recent()
                if time.monotonic() >= deadline:
                    break
            flush_stream()
        except Exception:
            logging.exception('Client task update failed')
            if self._armed_followups is not None:
                self._armed_followups = None
                self._sync_send_button()
            self.status.set('处理任务反馈时发生错误，请查看运行记录。')
        finally:
            if not self._closing:
                delay = 8 if not self.events.empty() else 20 if self.busy or self.downloading else 60
                self.poll_id = self.root.after(delay, self.poll)

    def close(self):
        self._close_active_popover()
        if not self.flush_draft():
            return
        if self._batch_active:
            self.studio.batch.stop()
            self.status.set('正在停止批量推理，结束后可以关闭。')
            return
        if self.trainer is not None and self.trainer.busy:
            if self.trainer.stop_training() is False:
                return
            self.status.set('正在停止训练工作台中的任务。结束后可以关闭，已有记录会保留。')
            return
        if self.busy:
            self.generation_cancel.set()
            self._armed_followups = None
            self._sync_send_button()
            self.status.set('正在停止，请稍候再关闭。')
            return
        self._closing = True
        self._save_reading_position()
        self._system_theme_watcher.stop()
        self.close_conversation_find(restore_focus=False)
        self.chat_outline.dispose()
        self.chat_scroll.dispose()
        self.memory_automation.dispose()
        self.download_cancel.set()
        if self.trainer is not None:
            if self._trainer_status_trace is not None:
                self.trainer.status.trace_remove('write', self._trainer_status_trace)
                self._trainer_status_trace = None
            self.trainer.dispose()
        from qwen_chat import shutdown
        shutdown()
        if self.poll_id is not None:
            self.root.after_cancel(self.poll_id)
        if self._composer_size_id is not None:
            self.root.after_cancel(self._composer_size_id)
        if self._composer_ime_id is not None:
            self.root.after_cancel(self._composer_ime_id)
        self.root.destroy()


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=ARTIFACTS / 'desktop.log', encoding='utf-8', level=logging.INFO)
    root = tk.Tk()
    ClientApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
