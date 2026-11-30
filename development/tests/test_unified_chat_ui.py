"""Exercise the unified assistant through the native composer in isolated storage."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_project_ui import BUNDLED_PYTHON, FixtureModel, ROOT


class AssistantFixtureModel(FixtureModel):
    max_output_tokens = 2048

    def complete_tools(self, messages, tools, **kwargs):
        self.context = kwargs['context']
        return super().complete_tools(messages, tools, **kwargs)


class NativeUnifiedChatScenario(unittest.TestCase):
    def runTest(self):
        import tkinter as tk

        from app_state import Sessions
        from client_app import ClientApp
        from harness_settings import save_preferences
        from paths import ARTIFACTS
        from project_checks import load_project_check
        from project_chat import assistant_workspace
        from project_snapshot import start_snapshot
        from shared_experience import experience_session_id

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        failures = []
        root.report_callback_exception = lambda kind, error, traceback: failures.append(error)
        app = ClientApp(root)
        self.addCleanup(lambda: root.after_cancel(app.poll_id))
        app.backend, app.selected_model = 'local', 'text-default'
        project = app.project
        controls = project.controls
        web_switch = controls.switches['web']
        tool_switch = controls.switches['assistant']
        utilities = {'calculate', 'check_json', 'current_time', 'update_plan', 'remember_memory'}

        def draft(task):
            app.input.delete('1.0', 'end')
            app.input.insert('1.0', task)

        def send(task):
            draft(task)
            original_count = len(app.chat_outline.marks)
            app.send_chat()
            self.assertTrue(app.busy, app.status.get())
            self.assertEqual(len(app.chat_outline.marks), original_count + 1)
            start = app.transcript.index(app.chat_outline.marks[-1])
            self.assertEqual(app.transcript.get(f'{start} +1 line', f'{start} +1 line lineend'), task.splitlines()[0])

        def wait_for(predicate):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                root.update()
                self.assertFalse(failures, failures)
                if predicate():
                    return
                time.sleep(.01)
            self.fail('Tk task did not reach the expected state')

        def settle():
            wait_for(lambda: not app.busy)
            return project.cards[-1] if project.cards else None

        self.assertTrue(project.permissions_button.winfo_manager())
        with patch.object(controls, 'open') as open_controls:
            project.permissions_button.invoke()
            open_controls.assert_called_once_with(project.permissions_button)
        self.assertEqual(app.sidebar.mode_button.cget('text'), 'Free AI')
        self.assertTrue(project.assistant_enabled.get())
        self.assertTrue(project.allow_web.get())
        self.assertFalse(controls.mode_buttons['automatic'].option.enabled)
        for control in (controls.switches['write'], controls.actions['editor'], controls.actions['terminal'], controls.actions['check']):
            self.assertEqual(control.cget('state'), 'disabled')
        with self.assertRaises(ValueError):
            assistant_workspace('../workspace', create=True)
        legacy_identity = app.sessions.create()
        app.load_conversation(legacy_identity)
        self.assertTrue(project.assistant_enabled.get())
        app.new_conversation()
        draft('先保留这条聊天草稿')
        with patch.object(app.manager, 'ready', return_value=False), patch.object(app, 'show_capabilities') as picker:
            app.send_chat()
            picker.assert_not_called()
            self.assertEqual(app.current_page, 0)
            self.assertIn('文字模型', app.chat_hint.get())
        app.backend = 'api'
        with patch.object(app, 'make_api_client', side_effect=ValueError('test config')), patch.object(
                app, 'show_api_settings') as settings:
            app.send_chat()
            settings.assert_not_called()
            self.assertEqual(app.current_page, 0)
            self.assertIn('API 配置', app.chat_hint.get())
        app.backend = 'local'
        self.assertFalse(app.busy)
        self.assertIsNone(app.session_id)
        self.assertEqual(app.input.get('1.0', 'end-1c'), '先保留这条聊天草稿')
        tool_switch.invoke()
        with patch.object(app.manager, 'ready', return_value=True), patch(
                'qwen_chat.chat', return_value={'answer': '普通回答'}) as chat:
            send('使用关闭工具后的聊天')
            self.assertIsNone(settle())
            chat.assert_called_once()
            first_plain_session = app.session_id
        app.new_conversation()
        self.assertTrue(project.assistant_enabled.get())
        app.load_conversation(first_plain_session)
        self.assertFalse(project.assistant_enabled.get())
        app.new_conversation()
        web_switch.invoke()
        self.assertFalse(project.allow_web.get())
        workspace = ARTIFACTS / 'sample_project'
        workspace.mkdir()
        project_file = workspace / 'value.txt'
        project_file.write_text('project fixture', encoding='utf-8')
        harness_executable = ARTIFACTS / 'harness.exe'
        harness_executable.touch()
        save_preferences(app.sessions, {'engine': 'harness', 'executable': str(harness_executable)})

        preference = '今后回复时使用简体中文。'
        offline = AssistantFixtureModel([
            ('calculate', {'expression': '(6 + 4) * 3'}),
            ('check_json', {'text': '{"active": true}'}),
            ('remember_memory', {'title': '回复语言', 'content': preference, 'kind': 'preference'}),
        ], final='结果为 30，JSON 有效。')
        with patch.object(app.manager, 'ready', return_value=True), patch('local_project_model.LocalProjectModel') as model, \
                patch('agent_web.WebTools') as web, patch('harness_agent.HarnessAgent') as harness, \
                patch('project_snapshot.start_snapshot', wraps=start_snapshot) as snapshot, \
                patch('project_chat.load_project_check', wraps=load_project_check) as fixed:
            model.return_value = offline
            send('请记下这次交流。计算 (6 + 4) * 3，检查 JSON，并记住我的偏好。' + preference)
            card = settle()
            identity = app.session_id
            self.assertEqual(card.result['capability_mode'], 'assistant')
            self.assertEqual(card.result['status'], 'completed', card.result['answer'])
            self.assertEqual(app.last_answer, '结果为 30，JSON 有效。')
            usage = app._session_context_usage[identity]
            self.assertEqual(usage['unit'], 'bytes')
            self.assertGreater(usage['used'], 0)
            self.assertGreater(usage['limit'], usage['used'])
            self.assertIn('[长期记忆] AI 已记下：回复语言', card.result['memory_notice'])
            self.assertEqual(app.sessions.messages(identity)[1]['content'], app.last_answer)
            self.assertIn('回答\n结果为 30，JSON 有效。', app.transcript.get('1.0', 'end'))
            self.assertEqual(offline.tool_names[0], utilities)
            self.assertEqual(offline.context, 16384)
            self.assertEqual(card.status.get(), '已回复')
            self.assertFalse(card.result['allow_web'])
            self.assertEqual(project.workspace.get(), '')
            self.assertEqual(Path(card.workspace), ARTIFACTS / 'assistant_workspaces' / identity)
            self.assertEqual(list(Path(card.workspace).iterdir()), [])
            self.assertTrue(Path(card.result['run_dir']).is_relative_to(ARTIFACTS / 'project_runs'))
            self.assertNotIn('assistant_workspaces', str(offline.requests))
            memories = app.personal_memory.list(agent_id=app.ai_id)
            self.assertEqual([(row['kind'], row['content'], row['agent_id'])
                              for row in memories if row['kind'] != 'experience'],
                             [('preference', preference, app.ai_id)])
            experiences = [row for row in memories if row['kind'] == 'experience']
            self.assertEqual([experience_session_id(row) for row in experiences], [identity])
            for row in experiences:
                self.assertEqual((row['source'], row['origin'], row['scope'], row['agent_id'], row['verified']),
                                 ('agent', 'shared_experience', 'agent', app.ai_id, False))
            assistant_experience = next(row for row in experiences if experience_session_id(row) == identity)
            self.assertIn(preference, assistant_experience['content'])
            self.assertIn(app.last_answer, assistant_experience['content'])
            self.assertIn('[共同经历] 已记下', card.result['memory_notice'])
            transcript = app.transcript.get('1.0', 'end-1c')
            self.assertEqual(transcript.count('回答\n' + app.last_answer), 1)
            self.assertNotIn('[共同经历] 已记下', transcript)
            results = [json.loads(row['content']) for row in offline.requests[-1] if row['role'] == 'tool']
            self.assertEqual(results[0]['evidence']['value'], 30)
            self.assertTrue(results[1]['tool_execution_verified'])
            card.expand_button.invoke()
            self.assertIn('保存长期记忆', card.detail.get('1.0', 'end'))
            self.assertFalse(card.check_tools.winfo_manager())
            self.assertFalse(card.undo_button.winfo_manager())
            self.assertFalse(card.review_button.winfo_manager())
            with patch('project_chat.filedialog.askdirectory', return_value=card.workspace):
                project.folder_button.invoke()
            self.assertFalse(project.enabled.get())
            self.assertFalse(project.workspace.get())
            web.assert_not_called()

            app.load_conversation(identity)
            self.assertNotIn('[长期记忆] AI 已记下：回复语言', app.transcript.get('1.0', 'end-1c'))
            self.assertIn('[长期记忆] AI 已记下：回复语言', app.project.cards[-1].result['memory_notice'])

            web_switch.invoke()
            self.assertTrue(project.allow_web.get())
            self.assertIn('允许联网查资料', app.chat_hint.get())
            web.return_value.search.return_value = {'query': '参考', 'results': [
                {'title': '指南', 'url': 'https://example.org/guide', 'snippet': '结果'}]}
            model.return_value = AssistantFixtureModel([('web_search', {'query': '参考'})], final='已找到指南。')
            send('查找参考文档')
            online_card = settle()
            self.assertEqual(model.return_value.tool_names[0], utilities | {'web_search', 'web_fetch'})
            self.assertTrue(online_card.result['allow_web'])
            self.assertEqual(online_card.result['web_sources'][0]['url'], 'https://example.org/guide')
            self.assertIn(preference, str(model.return_value.requests[0]))
            self.assertNotIn('[长期记忆] AI 已记下', str(model.return_value.requests[0]))

            csv_path = ARTIFACTS / 'counts.csv'
            csv_path.write_text('count\n2\n4\n', encoding='utf-8')
            image_path = ARTIFACTS / 'image.png'
            with patch('client_app.filedialog.askopenfilename', return_value=str(csv_path)):
                app.choose_skill_file(assistant=True)
            draft('分析附件中的数值')
            history_before = list(app.history)
            for skill, use_tools, picture in (('general', False, None), ('writing', True, None),
                                               ('general', True, str(image_path))):
                with self.subTest(skill=skill, use_tools=use_tools, picture=picture):
                    app.select_skill(skill)
                    if project.assistant_enabled.get() != use_tools:
                        tool_switch.invoke()
                    app.image_path = picture
                    app.send_chat()
                    self.assertFalse(app.busy)
                    self.assertEqual(app.history, history_before)
                    self.assertIs(project.cards[-1], online_card)
                    self.assertEqual(app.skill_file, str(csv_path))
                    self.assertEqual(app.input.get('1.0', 'end-1c'), '分析附件中的数值')
                    self.assertIn('已选 CSV 仍保留', app.chat_hint.get())
            app.image_path = None
            model.return_value = AssistantFixtureModel([('current_time', {})], final='已读取本机时间。')
            send('现在几点？')
            clock_card = settle()
            self.assertTrue(clock_card.assistant)
            self.assertTrue(clock_card.result['csv_attachment'])
            self.assertIn('summarize_csv', model.return_value.tool_names[0])

            entered = threading.Event()
            released = threading.Event()
            blocked = AssistantFixtureModel()
            complete = blocked.complete_tools

            def wait_for_stop(*args, **kwargs):
                entered.set()
                if not released.wait(10):
                    raise AssertionError('stopped fixture was not released')
                return complete(*args, **kwargs)

            blocked.complete_tools = wait_for_stop
            model.return_value = blocked
            with patch('client_app.filedialog.askopenfilename', return_value=str(csv_path)):
                app.choose_skill_file(assistant=True)
            send('分析附件中的数值')
            try:
                wait_for(entered.is_set)
                self.assertEqual(web_switch.cget('state'), 'disabled')
                app.stop_generation()
            finally:
                released.set()
            stopped = settle()
            self.assertEqual(stopped.result['status'], 'stopped')
            self.assertTrue(stopped.can_resume())
            self.assertTrue(stopped.result['csv_attachment'])
            self.assertIn('summarize_csv', blocked.tool_names[0])
            harness.assert_not_called()
            snapshot.assert_not_called()
            fixed.assert_not_called()

            tool_switch.invoke()
            app.new_conversation()
            self.assertTrue(project.assistant_enabled.get())
            self.assertTrue(project.allow_web.get())
            app.sessions = Sessions(ARTIFACTS)
            app.load_conversation(identity)
            self.assertFalse(project.assistant_enabled.get())
            self.assertTrue(project.allow_web.get())
            restored_online = next(card for card in project.cards if card.assistant_index == online_card.assistant_index)
            self.assertEqual(restored_online.result['web_sources'], online_card.result['web_sources'])
            restored = project.cards[-1]
            self.assertTrue(restored.assistant)
            self.assertTrue(restored.can_resume())
            restored.resume_button.invoke()
            self.assertFalse(app.busy)
            self.assertIn('重新选择', app.status.get())

            web_switch.invoke()
            with patch('project_chat.filedialog.askdirectory', return_value=str(workspace)):
                project.folder_button.invoke()
            self.assertTrue(project.enabled.get())
            self.assertEqual(controls.switches['write'].cget('state'), 'normal')
            app.skill_file = str(csv_path)
            model.return_value = AssistantFixtureModel([('summarize_csv', {})], final='已统计两行。')
            restored.resume_button.invoke()
            resumed = settle()
            self.assertEqual(resumed.result['status'], 'completed')
            self.assertTrue(resumed.assistant)
            self.assertEqual(resumed.workspace, restored.workspace)
            self.assertEqual(resumed.result['task_state']['parent_run'], Path(restored.result['run_dir']).name)
            self.assertEqual(model.return_value.tool_names[0], utilities | {'summarize_csv'})
            self.assertNotIn(ARTIFACTS.name, str(model.return_value.requests))
            observation = json.loads(next(row['content'] for row in model.return_value.requests[-1] if row['role'] == 'tool'))
            self.assertEqual(observation['evidence']['data_rows'], 2)
            harness.assert_not_called()
            snapshot.assert_not_called()
            fixed.assert_not_called()

            save_preferences(app.sessions, {'engine': 'builtin'})
            model.return_value = FixtureModel([('read_file', {'path': project_file.name})])
            send('查看当前项目')
            project_card = settle()
            self.assertFalse(project_card.assistant)
            self.assertEqual(Path(project_card.workspace), workspace)
            self.assertTrue(utilities | {'read_file', 'run_command'} <= model.return_value.tool_names[0])
            project_card.expand_button.invoke()
            self.assertTrue(project_card.check_tools.winfo_manager())
            self.assertTrue(project_card.review_button.winfo_manager())
            snapshot.assert_called_once()
            fixed.assert_called_once()


class UnifiedChatUITest(unittest.TestCase):
    def test_native_assistant_and_project_workflow(self):
        with tempfile.TemporaryDirectory(prefix='ui-unified-chat-', dir=ROOT / 'development') as scratch:
            executable = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
            code = ('import sys, unittest; from pathlib import Path; '
                    'sys.path.insert(0, str(Path("development/tests").resolve())); '
                    'from test_unified_chat_ui import NativeUnifiedChatScenario; '
                    'result = unittest.TextTestRunner(verbosity=2).run(NativeUnifiedChatScenario()); '
                    'sys.exit(not result.wasSuccessful())')
            result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code], cwd=ROOT,
                                    env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                                    text=True, encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(UnifiedChatUITest)
