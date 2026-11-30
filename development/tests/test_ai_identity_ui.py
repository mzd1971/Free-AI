"""Drive native identity, conversation, and memory controls with deterministic model fixtures."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_project_ui import BUNDLED_PYTHON, FixtureModel, ROOT


class CapturingBackend:
    def __init__(self, answer, *, paused=False):
        self.answer = answer
        self.calls = []
        self.entered = threading.Event()
        self.release = threading.Event()
        if not paused:
            self.release.set()

    def generate(self, prompt, history, *, on_token=None, **options):
        if prompt.startswith('从下面的本轮资料提取可长期复用的记忆。'):
            return '[]'
        self.calls.append((prompt, list(history or ())))
        self.entered.set()
        if not self.release.wait(10):
            raise AssertionError('测试未放行生成')
        if on_token is not None:
            on_token(self.answer)
        return self.answer


class NativeAIIdentityScenario(unittest.TestCase):
    def setUp(self):
        self.errors = []
        self.open_client()

    def open_client(self):
        import tkinter as tk

        from client_app import ClientApp
        from paths import ARTIFACTS

        self.assertEqual(ARTIFACTS, Path(os.environ['AI_TRAINING_DATA']))
        self.root = root = tk.Tk()
        root.withdraw()
        with patch('urllib.request.urlopen', side_effect=AssertionError('测试启动需要保持离线')):
            self.app = app = ClientApp(root)
        app.memory_automation.dispose()
        self.addCleanup(lambda: None if app._closing else app.close())
        root.report_callback_exception = lambda kind, error, traceback: self.errors.append(error)
        app.backend, app.selected_model = 'local', 'text-default'
        root.geometry('1120x760+0+0')
        root.deiconify()
        root.update()
        root.focus_force()
        return app

    def update(self):
        self.root.update()
        self.assertFalse(self.errors, self.errors)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.update()
            if predicate():
                return
            time.sleep(.01)
        self.fail(f'Tk 未到达预期状态：{self.app.status.get()} / {self.app.chat_hint.get()}')

    @staticmethod
    def put(widget, value):
        widget.delete('1.0', 'end')
        widget.insert('1.0', value)

    def draft(self):
        return self.app.input.get('1.0', 'end-1c')

    def open_identity_settings(self):
        self.app.select_page(2)
        self.app.settings_panel.select_category('general')
        self.update()

    def identities(self):
        app = self.app
        self.open_identity_settings()
        self.root.focus_force()
        self.assertTrue(app.ai_button.winfo_viewable())
        app.ai_button.invoke()
        self.update()
        panel = app._ai_panel
        self.assertTrue(panel.opened)
        self.assertTrue(panel.winfo_viewable())
        self.assertFalse(panel.editor.winfo_viewable())
        return panel

    def create_ai(self, name, description):
        panel = self.identities()
        panel.new_button.invoke()
        panel.name.set(name)
        self.put(panel.description, description)
        panel.save_button.invoke()
        self.update()
        self.assertFalse(panel.opened, panel.notice.get())
        self.assertEqual(self.app.ai_profile['name'], name)
        self.assertEqual(self.app.ai_profile['description'], description)
        return self.app.ai_id

    def select_ai(self, agent_id):
        panel = self.identities()
        row = next(row for row in panel.rows.winfo_children() if row.option.key == agent_id)
        row.invoke()
        self.update()
        self.assertFalse(panel.opened, panel.notice.get())
        self.assertEqual(self.app.ai_id, agent_id)

    def save_preference(self, title, content, scope='这个助手'):
        panel = self.app.memories
        panel.new()
        panel.title.set(title)
        self.put(panel.content, content)
        panel.scope.set(scope)
        panel.save_button.invoke()
        self.assertIn('已保存', panel.notice.get())
        return next(row for row in panel.rows if row['id'] == panel.identity)

    def send_plain(self, message, backend, *, while_busy=None):
        app = self.app
        app.project.assistant_enabled.set(False)
        self.put(app.input, message)
        with patch.object(app.manager, 'ready', return_value=True), patch('qwen_chat.runtime', return_value=backend):
            app.send_chat()
            self.assertTrue(app.busy, app.status.get())
            try:
                if while_busy is not None:
                    self.wait_for(backend.entered.is_set)
                    while_busy()
            finally:
                backend.release.set()
                self.wait_for(lambda: not app.busy)
        self.assertEqual(app.last_answer, backend.answer)
        self.assertEqual(len(backend.calls), 1)
        return backend.calls[0]

    def test_chat_drafts_shared_experience_and_restart(self):
        from shared_experience import record_shared_experience

        app = self.app
        first = self.create_ai('小舟', '一起整理观测笔记。\n先说明现象，再解释原因。')
        second = self.create_ai('青杉', '用直接、简短的语气交谈。')
        self.assertEqual(len({first, second, 'freeai'}), 3)
        self.select_ai(first)
        first_knowledge = app.knowledge
        self.open_identity_settings()
        app.memory_button.invoke()
        self.assertTrue(app.memories.opened)
        personal = self.save_preference('小舟与潮汐图', '潮汐图使用琥珀色图例。')
        common = self.save_preference('共享单位偏好', '共同格式使用公制单位。', '所有助手')
        self.assertEqual((personal['agent_id'], personal['scope'], personal['source']), (first, 'agent', 'user'))
        self.assertEqual((common['scope'], common['source']), ('global', 'user'))
        app.memories.read_enabled.set(True)
        app.memories.auto_enabled.set(True)

        message = '我们一起给周末的潮汐观测做计划。'
        answer = '我们约好周日去白鹭码头观测潮位。'
        persisted_turns = []

        def observe_recording(store, original, reply, *, session_id, **options):
            persisted_turns.append(app.sessions.messages(session_id))
            return record_shared_experience(store, original, reply, session_id=session_id, **options)

        def try_switch_during_reply():
            self.assertFalse(app.select_ai(second))
            self.assertEqual(app.ai_id, first)
            self.assertIn('当前任务结束后', app.status.get())
            self.assertIs(app.knowledge, first_knowledge)

        with patch('shared_experience.record_shared_experience', side_effect=observe_recording):
            initial_prompt, history = self.send_plain(
                message, CapturingBackend(answer, paused=True), while_busy=try_switch_during_reply)
        original_session = app.session_id
        self.assertEqual(history, [])
        self.assertIn('小舟', initial_prompt)
        self.assertIn('一起整理观测笔记。', initial_prompt)
        self.assertEqual(app.sessions.session_agent(original_session), first)
        expected_turn = [{'role': 'user', 'content': message}, {'role': 'assistant', 'content': answer}]
        self.assertEqual(persisted_turns, [expected_turn])
        self.assertEqual(app.sessions.messages(original_session), expected_turn)
        self.assertIn('[共同经历] 已记下', app.sessions.memory_notices(original_session)[1])
        self.assertNotIn('[共同经历] 已记下', app.transcript.get('1.0', 'end-1c'))
        self.assertIn('[共同经历] 已记下', app.memories.notice.get())
        app.memories.experiences_tab.invoke()
        experience, = app.memories.rows
        self.assertEqual((experience['origin'], experience['agent_id']), ('shared_experience', first))
        self.assertIn(answer, experience['content'])

        panel = self.identities()
        panel.edit_button.invoke()
        self.update()
        self.assertTrue(panel.editor.winfo_viewable())
        self.assertEqual(panel.editing_id, first)
        panel.name.set('新舟')
        panel.save_button.invoke()
        self.update()
        self.assertEqual('已保存。', panel.notice.get())
        self.assertFalse(panel.editor.winfo_viewable())
        self.assertEqual(app.sessions.ai_profile(first)['name'], '新舟')
        self.assertEqual(app.ai_id, first)
        self.assertIn('新舟', app.ai_button.cget('text'))
        self.assertIn('新舟', app.memories.heading.cget('text'))
        panel.close()

        app.new_chat_button.invoke()
        self.assertIsNone(app.session_id)
        self.put(app.input, '小舟尚未发送的草稿')
        self.select_ai(second)
        self.assertNotEqual(app.knowledge.path, first_knowledge.path)
        self.assertEqual(self.draft(), '')
        self.assertEqual(app.recent_rows, [])
        self.assertFalse(app.sidebar.rows)
        self.assertEqual(app.memories.listbox.get(0, 'end'), ())
        app.memories.manage_tab.invoke()
        self.assertEqual([row['id'] for row in app.memories.rows], [common['id']])
        self.assertIn('共享单位偏好', app.memories.listbox.get(0))
        self.put(app.input, '青杉尚未发送的草稿')
        self.select_ai(first)
        self.assertEqual(self.draft(), '小舟尚未发送的草稿')
        self.assertIn(original_session, dict(app.recent_rows))
        self.assertIn(experience['id'], [row['id'] for row in app.memories.rows])
        app.close()
        app = self.open_client()
        self.assertEqual((app.ai_id, app.ai_profile['name'], app.session_id), (first, '新舟', None))
        self.assertEqual(self.draft(), '小舟尚未发送的草稿')
        self.assertIn(original_session, dict(app.recent_rows))
        app.memories.auto_enabled.set(False)

        recall = '上次我们约定去哪里观测潮位？潮汐图图例和共同格式的单位分别是什么？'
        self.select_ai(second)
        self.assertEqual(self.draft(), '青杉尚未发送的草稿')
        other_prompt, other_history = self.send_plain(recall, CapturingBackend('我们可以开启一个新话题。'))
        self.assertEqual(other_history, [])
        self.assertIn('青杉', other_prompt)
        self.assertIn(common['content'], other_prompt)
        self.assertNotIn(personal['content'], other_prompt)
        self.assertNotIn('白鹭码头', other_prompt)
        self.assertNotIn(original_session, dict(app.recent_rows))
        second_session = app.session_id

        self.select_ai(first)
        self.assertEqual(self.draft(), '小舟尚未发送的草稿')
        recall_prompt, recall_history = self.send_plain(recall, CapturingBackend('可以继续完善观测计划。'))
        self.assertEqual(recall_history, [])
        self.assertIn('新舟', recall_prompt)
        self.assertIn('共同经历', recall_prompt)
        self.assertIn(message, recall_prompt)
        self.assertIn(answer, recall_prompt)
        self.assertIn(personal['content'], recall_prompt)
        self.assertIn(common['content'], recall_prompt)
        self.assertNotIn(second_session, dict(app.recent_rows))
        self.assertNotEqual(app.session_id, original_session)
        self.assertEqual(app.sessions.session_agent(app.session_id), first)

    def test_project_assistant_passes_active_identity_to_model_and_run(self):
        from paths import ARTIFACTS
        from project_agent import load_project_task

        app = self.app
        agent_id = self.create_ai('檀木', '根据目录里的证据回答。')
        project = app.project
        workspace = ARTIFACTS / 'test_workspace'
        workspace.mkdir()
        (workspace / 'notes.txt').write_text('Read-only fixture', encoding='utf-8')
        with patch('project_chat.filedialog.askdirectory', return_value=str(workspace)):
            project.folder_button.invoke()
        self.assertTrue(project.enabled.get())
        project.apply_permission('readonly', False)
        app.memories.auto_enabled.set(False)
        model = FixtureModel([('read_file', {'path': 'notes.txt'})], final='已经读取项目笔记。')
        self.put(app.input, '只读检查项目的 notes.txt。')
        with patch.object(app.manager, 'ready', return_value=True), patch(
                'local_project_model.LocalProjectModel', return_value=model):
            app.send_chat()
            self.assertTrue(app.busy, app.status.get())
            self.wait_for(lambda: not app.busy)

        card = project.cards[-1]
        self.assertEqual(card.result['status'], 'completed', card.result['answer'])
        self.assertEqual(app.sessions.session_agent(app.session_id), agent_id)
        request = model.requests[0]
        self.assertEqual(request[-1]['content'], '只读检查项目的 notes.txt。')
        self.assertIn('檀木', request[0]['content'])
        self.assertIn('根据目录里的证据回答。', request[0]['content'])
        self.assertIn('Read-only fixture', json.dumps(model.requests[-1], ensure_ascii=False))
        run = Path(card.result['run_dir'])
        self.assertEqual(json.loads((run / 'changes.json').read_text(encoding='utf-8'))['agent_id'], agent_id)
        load_project_task(run.parent, run, workspace, agent_id=agent_id)
        with self.assertRaises(ValueError):
            load_project_task(run.parent, run, workspace, agent_id='freeai')

    def test_restart_prefers_the_saved_ai_session_over_a_mismatched_global_session(self):
        from app_state import ACTIVE_DRAFT_SESSION

        app = self.app
        first = self.create_ai('小舟', '')
        first_session = app.sessions.create(first)
        app.sessions.append(first_session, 'user', '小舟的历史')
        second = self.create_ai('青杉', '')
        second_session = app.sessions.create(second)
        app.sessions.append(second_session, 'user', '青杉的历史')
        app.choose_session(second_session)
        self.put(app.input, '青杉会话里的草稿')
        app.sessions.set(ACTIVE_DRAFT_SESSION, first_session)
        self.assertEqual(app.sessions.get('client_active_ai'), second)
        self.assertEqual(app.sessions.get('client_ai_session:' + second), second_session)
        app.close()

        app = self.open_client()
        self.assertEqual((app.ai_id, app.session_id), (second, second_session))
        self.assertEqual(self.draft(), '青杉会话里的草稿')
        self.assertIn('青杉的历史', app.transcript.get('1.0', 'end-1c'))
        self.assertNotIn('小舟的历史', app.transcript.get('1.0', 'end-1c'))

    def test_switching_ai_clears_private_memory_rows_even_when_reading_fails(self):
        app = self.app
        second = self.create_ai('青杉', '')
        first = self.create_ai('小舟', '')
        self.open_identity_settings()
        app.memory_button.invoke()
        panel = app.memories
        personal = self.save_preference('小舟的私人记录', '在白鹭码头见。')
        self.assertEqual(panel.identity, personal['id'])
        self.assertIn('小舟的私人记录', panel.listbox.get(0))
        self.assertEqual(personal['agent_id'], first)

        retrieve = app.personal_memory.list
        read_errors = []

        def fail_target_read(*, agent_id='freeai', **kwargs):
            if agent_id == second:
                read_errors.append(agent_id)
                raise sqlite3.OperationalError('Test read failure')
            return retrieve(agent_id=agent_id, **kwargs)

        with patch.object(app.personal_memory, 'list', side_effect=fail_target_read):
            self.select_ai(second)
            self.assertIn(second, read_errors)
            self.assertTrue(panel.opened)
            self.assertEqual(panel.rows, [])
            self.assertEqual(panel.listbox.get(0, 'end'), ())
            self.assertEqual(panel.listbox.curselection(), ())
            self.assertIsNone(panel.identity)
            self.assertEqual(panel.content.get('1.0', 'end-1c'), '')

    def test_tool_tasks_record_legacy_experiences_in_the_active_ai_store(self):
        from agent_lab import ExperienceStore, run_agent

        app = self.app
        agent_id = self.create_ai('小舟', '遇到算式先核对结果。')
        app.tool_mode.set(True)
        message = '计算 17 * 13'
        self.put(app.input, message)
        backend = CapturingBackend('{"tool":"calculate","expression":"17 * 13"}')
        with patch.object(app.manager, 'ready', return_value=True), patch(
                'qwen_chat.runtime', return_value=backend), patch('agent_lab.run_agent', wraps=run_agent) as run:
            app.send_chat()
            self.assertTrue(app.busy, app.status.get())
            self.wait_for(lambda: not app.busy)

        self.assertIn('221', app.last_answer)
        self.assertEqual(app.sessions.session_agent(app.session_id), agent_id)
        store = run.call_args.kwargs['store']
        self.assertEqual(store.path.parent, app.knowledge.path.parent)
        self.assertEqual([row['task'] for row in store.recent()], [message])
        self.assertEqual(ExperienceStore().recent(), [])

    def test_embedded_training_experiences_follow_the_active_ai(self):
        app = self.app
        second = self.create_ai('青杉', '')
        second_episode = app.knowledge.record('青杉的考察记录', '已核对第二份样本。')
        self.create_ai('小舟', '')
        first_episode = app.knowledge.record('小舟的考察记录', '已核对第一份样本。')
        app.open_training()
        trainer = app.trainer
        trainer.select_page(2)
        self.wait_for(lambda: not trainer.busy)
        panel = trainer.knowledge_panel
        self.assertEqual(panel.episode_tree.get_children(), (first_episode,))
        panel.notebook.select(trainer.memory_algorithm.frame)
        self.update()
        self.assertEqual(trainer.memory_algorithm.store.knowledge.path, app.knowledge.path)

        self.select_ai(second)
        app.open_training()
        trainer.select_page(2)
        self.wait_for(lambda: not trainer.busy)
        self.assertEqual(panel.episode_tree.get_children(), (second_episode,))
        self.assertEqual(trainer.memory_algorithm.store.knowledge.path, app.knowledge.path)

    def test_identity_popover_stays_reachable_at_minimum_window_and_extra_large_text(self):
        import tkinter.font as tkfont

        self.create_ai('小舟', '')
        self.create_ai('青杉', '')
        app = self.app
        width, height = self.root.minsize()
        self.root.geometry(f'{width}x{height}+0+0')
        self.update()
        normal = self.identities()
        size = tkfont.Font(root=self.root, font=normal.title_label.cget('font')).actual('size')
        normal.close()
        app.text_size_choice.set('特大')
        app.change_text_size()
        self.update()
        panel = self.identities()
        title_font = tkfont.Font(root=self.root, font=panel.title_label.cget('font'))
        self.assertGreater(title_font.actual('size'), size)

        def inside(widget, bounds):
            left, top = bounds.winfo_rootx(), bounds.winfo_rooty()
            x, y = widget.winfo_rootx(), widget.winfo_rooty()
            self.assertTrue(widget.winfo_viewable())
            self.assertGreaterEqual(x, left)
            self.assertGreaterEqual(y, top)
            self.assertLessEqual(x + widget.winfo_width(), left + bounds.winfo_width())
            self.assertLessEqual(y + widget.winfo_height(), top + bounds.winfo_height())

        inside(panel, self.root)
        inside(panel.close_button, panel)
        inside(panel.title_label, panel)
        panel.edit_button.invoke()
        self.update()
        panel.scroll.canvas.yview_moveto(1)
        self.update()
        inside(panel.save_button, panel.scroll.canvas)
        panel.close_button.invoke()
        self.assertFalse(panel.opened)


class AIIdentityUITest(unittest.TestCase):
    def test_native_identity_workflows(self):
        executable = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
        names = unittest.defaultTestLoader.getTestCaseNames(NativeAIIdentityScenario)
        for name in names:
            with self.subTest(scenario=name), tempfile.TemporaryDirectory(
                    prefix='ui-ai-identities-', dir=ROOT / 'development') as scratch:
                code = ('import sys, unittest; from pathlib import Path; '
                        'sys.path.insert(0, str(Path("development/tests").resolve())); '
                        'from test_ai_identity_ui import NativeAIIdentityScenario; '
                        'result = unittest.TextTestRunner(verbosity=2).run(NativeAIIdentityScenario(sys.argv[1])); '
                        'sys.exit(not result.wasSuccessful())')
                result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code, name], cwd=ROOT,
                                        env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                                        text=True, encoding='utf-8', timeout=45,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(AIIdentityUITest)
