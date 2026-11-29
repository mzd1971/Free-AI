"""Exercise verified project experience in the native client and fresh chats."""
import json
from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def exercise(test, report=None):
    from ai_migration import collect_bundle, import_bundle
    from app_state import Sessions
    from agent_memory import AgentMemoryStore
    from paths import ARTIFACTS
    from test_ai_identity_ui import NativeAIIdentityScenario
    import qwen_chat

    scenario = NativeAIIdentityScenario()
    test.addCleanup(scenario.doCleanups)
    scenario.setUp()
    app, root = scenario.app, scenario.root
    runtime = None
    if report is None:
        workspace = ARTIFACTS / 'PageCounter'
        workspace.mkdir()
        result = {'run_dir': str(ARTIFACTS / 'example-run'), 'status': 'review', 'engine': 'harness',
                  'answer': 'PageCounter now multiplies copies by pages per book.'}
        task = 'Fix the PageCounter total_pages procedure.'
        command = [sys.executable, '-B', '-c', 'assert 3 * 12 == 36']
    else:
        from capability_manager import PackageManager
        from local_runtime import LocalRuntime

        workspace = Path(report['workspace'])
        result, task = report['run'], report['task']
        command = report['after']['argv']
        app.manager = PackageManager(ROOT / 'models')
        app.selected_model = report['model']
        runtime = LocalRuntime(app.manager)
        test.addCleanup(runtime.shutdown)
    owner = app.sessions.create_ai('页数伙伴', '')['id']
    original = app.sessions.create(owner)
    app.sessions.append(original, 'user', task)
    index = app.sessions.append_project_reply(original, result, str(workspace), '')
    app.sessions.set_project_settings(original, {'workspace': str(workspace), 'enabled': True})
    app.choose_session(original)
    scenario.update()
    card = app.project.cards[0]
    card.toggle()
    test.assertFalse(card.experience_button.winfo_manager())
    card.check_command.set(json.dumps(command))
    card.run_check_button.invoke()
    scenario.wait_for(lambda: not app.busy)
    test.assertEqual(card.result['acceptance']['returncode'], 0, card.result['acceptance'])
    test.assertTrue(card.experience_button.winfo_manager())

    proposal = ('In PageCounter, total_pages must multiply copies by pages per book. '
                'The source was the original project task and its passing check with exit code 0.')
    title = 'PageCounter total_pages verification'
    if report is None:
        with patch('project_chat.ExperienceReview', return_value=SimpleNamespace(result=None)):
            card.experience_button.invoke()
        test.assertFalse(app.personal_memory.list(agent_id=owner, workspace=str(workspace)))
        with patch('project_chat.ExperienceReview', return_value=SimpleNamespace(result=(title, proposal))) as review:
            card.experience_button.invoke()
            card.experience_button.invoke()
        test.assertIn('退出码 0', review.call_args.args[-1])
    else:
        from project_experience import ExperienceReview

        displayed_proof = []

        def confirm_dialog():
            dialog = next((child for child in root.winfo_children() if isinstance(child, ExperienceReview)), None)
            if dialog is None or not hasattr(dialog, 'summary'):
                root.after(20, confirm_dialog)
                return
            displayed_proof.append(dialog.draft[2])
            dialog.heading.delete(0, 'end')
            dialog.heading.insert(0, title)
            scenario.put(dialog.summary, proposal)
            dialog.ok()

        timer = root.after(20, confirm_dialog)
        card.experience_button.invoke()
        root.after_cancel(timer)
        test.assertTrue(displayed_proof and '退出码 0' in displayed_proof[0], displayed_proof)
    row, = app.personal_memory.list(agent_id=owner, workspace=str(workspace))
    test.assertEqual(row['title'], title)
    test.assertTrue(row['verified'])
    test.assertIn(original, row['evidence'])
    other = app.sessions.create_ai('另一个 AI', '')['id']
    test.assertEqual(app.personal_memory.list(agent_id=other, workspace=str(workspace)), [])
    test.assertEqual(app.personal_memory.list(agent_id=owner), [])

    app.new_conversation()
    app.project.workspace.set(str(workspace))
    app.project.enabled.set(False)
    app.project.assistant_enabled.set(False)
    app.memories.read_enabled.set(True)
    app.memories.auto_enabled.set(False)
    context = []
    generate = runtime.generate if runtime else None

    def reply(message, history, **options):
        test.assertFalse(history)
        context.append(options.get('background_context', ''))
        if generate:
            return generate(message, history, **options)
        return 'Multiply copies by pages per book. Source: PageCounter original task check, exit code 0.'

    backend = runtime if runtime else SimpleNamespace(supports_background_context=True, generate=reply)
    question = ('How did we fix total_pages in PageCounter and what verified it? '
                'Use the stored project experience. State the operation and the source check exit code in English.')
    scenario.put(app.input, question)
    readiness = nullcontext() if report else patch.object(app.manager, 'ready', return_value=True)
    with readiness, patch.object(qwen_chat, '_runtime', backend), patch.object(backend, 'generate', side_effect=reply):
        app.send_chat()
        test.assertTrue(app.busy, app.status.get())
        deadline = time.monotonic() + 150
        while app.busy and time.monotonic() < deadline:
            scenario.update()
            time.sleep(.02)
        test.assertFalse(app.busy, app.status.get())
    test.assertNotEqual(app.session_id, original)
    test.assertTrue(context and proposal in context[-1], context)
    answer = app.last_answer
    test.assertRegex(answer.casefold(), r'multipl|\bcopies\s*\*|相乘|乘以')
    test.assertRegex(answer.casefold(), r'\b(?:exit|return)\s+code\b[^.;\n\d]{0,26}\b0\b|退出码[^。\d]{0,10}0')
    panel = app.memories
    panel.show()
    panel._switch_view('experiences')
    position = next(i for i, item in enumerate(panel.rows) if item['id'] == row['id'])
    panel.listbox.selection_clear(0, 'end')
    panel.listbox.selection_set(position)
    panel.select()
    test.assertEqual(panel.conversation_button.cget('text'), '回到原任务')
    panel.source_button.invoke()
    test.assertIn(original, panel.source_text.get('1.0', 'end-1c'))
    panel.conversation_button.invoke()
    scenario.update()
    test.assertEqual(app.session_id, original)
    test.assertEqual(app.project.cards[0].assistant_index, index)
    if report is None:
        destination = ARTIFACTS / 'migration-check'
        new_sessions = Sessions(destination)
        new_store = AgentMemoryStore(destination / 'memory.sqlite3')
        bundle = collect_bundle(app.sessions, app.personal_memory, owner)
        imported = import_bundle(new_sessions, new_store, bundle, project_folders={row['workspace']: str(workspace)})
        migrated, = new_store.list(agent_id=imported['ai_id'], workspace=str(workspace))
        test.assertNotIn(original, migrated['evidence'])
        test.assertIn(proposal, migrated['content'])
    else:
        print(json.dumps({'model': app.selected_model, 'checked': card.result['acceptance']['status'],
                          'exit_code': 0, 'stored': row['title'], 'source_reopened': True,
                          'fresh_chat_answer': answer}, ensure_ascii=False), flush=True)


class ProjectExperienceTests(unittest.TestCase):
    def test_only_confirmed_successful_checks_are_available(self):
        from project_experience import passed_check

        check = {'status': 'passed', 'current': True, 'returncode': 0, 'argv': ['python', '-m', 'unittest'],
                 'fingerprint_before': 'a', 'fingerprint_after': 'a'}
        self.assertEqual(passed_check({'run_dir': 'run', 'fixed_check': check}), check)
        for changes in ({'stale': True}, {'current': False}, {'returncode': 1}, {'fingerprint_after': 'b'}):
            with self.subTest(changes=changes):
                self.assertIsNone(passed_check({'run_dir': 'run', 'acceptance': {**check, **changes}}))
        self.assertIsNone(passed_check({'run_dir': 'run', 'capability_mode': 'assistant', 'acceptance': check}))

    def test_native_experience_and_source(self):
        with tempfile.TemporaryDirectory(prefix='project-experience-', dir=ROOT / 'development') as data:
            result = subprocess.run([sys.executable, '-E', '-s', '-B', '-X', 'utf8', str(Path(__file__).resolve())],
                                    cwd=ROOT, env=dict(os.environ, AI_TRAINING_DATA=data), capture_output=True,
                                    text=True, encoding='utf-8', timeout=55,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    report = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig')) if len(sys.argv) > 1 else None
    test = unittest.FunctionTestCase(lambda: exercise(test, report))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(test).wasSuccessful())
