"""Route desktop task reminders back to the conversation that emitted them."""
import logging
import sqlite3
import sys

from paths import ROOT
from win_task_tray import WindowsTaskTray


_SETTING = 'client_task_tray'
_PREFERENCES = 'client_task_tray_preferences'
COMPLETION_CHOICES = {'始终提醒': 'always', '仅在后台提醒': 'background', '关闭': 'off'}
_OUTCOMES = {
    'failed': '任务出错', 'review': '任务结束 · 待验收',
    'unfinished': '任务结束 · 仍需处理', 'needs_work': '任务结束 · 仍需处理',
    'limit': '任务结束 · 达到上限', 'stopped': '任务已停止',
}


class TaskTray:
    supported = sys.platform == 'win32'

    def __init__(self, app):
        self.app, self.root = app, app.root
        self.enabled = self.supported and self.app.sessions.get(_SETTING, True) is True
        config = self.app.sessions.get(_PREFERENCES, {})
        config = config if isinstance(config, dict) else {}
        mode = config.get('completion')
        self.completion_mode = mode if mode in COMPLETION_CHOICES.values() else 'always'
        self.approval_enabled = config.get('approval', True) is not False
        self.native, self._pending = None, None
        self.root.bind('<Map>', self._mapped, add='+')
        self.root.bind('<Destroy>', self._destroyed, add='+')

    def _mapped(self, event):
        if event.widget is self.root:
            self.sync_identity()

    def _destroyed(self, event):
        if event.widget is self.root:
            self.close()

    def _save(self, key, value):
        try:
            self.app.sessions.set(key, value)
        except (OSError, sqlite3.Error):
            self.app.status.set('无法保存托盘提醒设置。')
            return False
        return True

    def set_enabled(self, enabled):
        if not self._save(_SETTING, bool(enabled)):
            return
        self.enabled = self.supported and enabled
        if self.enabled:
            self.sync_identity()
        else:
            self.close()

    def set_preferences(self, completion, approval):
        if completion not in COMPLETION_CHOICES.values():
            return
        if self._save(_PREFERENCES, {'completion': completion, 'approval': bool(approval)}):
            self.completion_mode = completion
            self.approval_enabled = bool(approval)

    def sync_identity(self):
        if not self.enabled or (self.native is None and self.root.state() == 'withdrawn'):
            return
        try:
            if self.native is None:
                self.native = WindowsTaskTray(ROOT / 'assets' / 'free-ai.ico')
            profile = self.app.ai_profile
            self.native.profile(profile['id'], profile['name'])
        except OSError:
            logging.warning('Unable to initialize task tray', exc_info=True)
            self.close()

    def notify(self, session, turn, state, engine):
        if self.native is None or self.app._closing or not session:
            return
        source = 'DeepSeek Harness' if engine == 'harness' else '内置执行器'
        name = self.app.ai_profile['name']
        self.native.notify((session, turn), f'{state} · {name}', f'{source} · 点击返回对话')

    def approval(self, session, turn, engine):
        if self.approval_enabled:
            self.notify(session, turn, '等待审批', engine)

    def finished(self, session, turn, result, *, assistant=False):
        status = result.get('status')
        if self.native is None:
            return
        if status != 'failed' and (self.completion_mode == 'off' or
                                   (self.completion_mode == 'background' and self.native.is_foreground())):
            return
        if status == 'completed':
            verification = (result.get('task_state') or {}).get('verification') or {}
            passed = (verification.get('status') == 'passed'
                      or (result.get('fixed_check') or {}).get('status') == 'passed')
            title = '回复已结束' if assistant else '任务结束 · 验收通过' if passed else '任务结束'
        else:
            title = _OUTCOMES.get(status, '任务结束')
        self.notify(session, turn, title, result.get('engine'))

    def poll(self):
        if self.native is None:
            return
        for target in self.native.poll():
            if self.root.state() in ('iconic', 'withdrawn'):
                self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
            self._pending = target
        if self._pending is None:
            return
        identity, turn = self._pending
        if identity != self.app.session_id:
            if self.app.busy:
                status = '当前任务结束后将打开提醒对应的对话。'
                if self.app.status.get() != status:
                    self.app.status.set(status)
                return
            self.app.choose_session(identity)
            if self.app.session_id != identity:
                self._pending = None
                return
        self._pending = None
        if self.app.current_page != 0:
            self.app.select_page(0)
        if turn is not None:
            card = next((card for card in self.app.project.cards if card.assistant_index == turn), None)
            if card is not None:
                self.app._jump_to_project_card(card)

    def close(self):
        self._pending = None
        if self.native is not None:
            self.native.close()
            self.native = None
