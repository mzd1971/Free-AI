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


def exercise_experience_reference(test, scenario, workspace, row, original):
    from conversation_popovers import ConversationExcerptPopover
    from memory_policy import user_text_blocks

    app = scenario.app
    fresh = app.sessions.create(app.ai_id)
    app.sessions.set_project_settings(fresh, {'enabled': True, 'workspace': str(workspace)})
    app.choose_session(fresh)
    test.assertTrue(app.project.enabled.get())
    test.assertEqual(app.project.workspace.get(), str(workspace))
    draft = '引用相关经验前，请保留这段补充。'
    attachment = workspace.parent / 'reference-fixture.csv'
    attachment.write_text('copies,pages\n3,12\n', encoding='utf-8')
    scenario.put(app.input, draft)
    app.skill_file = str(attachment)
    app._refresh_draft_attachments()
    scenario.update()

    def find_preview(query):
        menu = app.attachment_menu()
        test.assertIn('project-experience', menu.rows)
        picker = menu.rows['project-experience'].invoke()
        test.assertTrue(picker.opened)
        picker.query.set(query)
        scenario.wait_for(lambda: row['id'] in picker.rows)
        picker.rows[row['id']].invoke()
        scenario.wait_for(lambda: isinstance(app._conversation_popover[-1], ConversationExcerptPopover)
                          and app._conversation_popover[-1].opened)
        return app._conversation_popover[-1]

    popover = find_preview(row['title'])
    quotation = popover.preview.get('1.0', 'end-1c')
    test.assertTrue(any(line.startswith('> ') and row['title'] in line for line in quotation.splitlines()))
    test.assertIn('multiply copies by pages per book', quotation)
    test.assertIn('退出码 0', quotation)
    test.assertEqual(popover.source_button.cget('text'), '查看原任务')
    test.assertEqual(scenario.draft(), draft)
    test.assertEqual(app.history, [])
    test.assertEqual(app.skill_file, str(attachment))

    popover.insert_button.invoke()
    scenario.update()
    inserted = scenario.draft()
    test.assertTrue(inserted.startswith(draft))
    test.assertIn(quotation, inserted)
    test.assertEqual(list(user_text_blocks(inserted)), [draft])
    test.assertEqual(app.skill_file, str(attachment))
    test.assertEqual(app.session_id, fresh)
    test.assertEqual(app.history, [])
    test.assertEqual(app.sessions.messages(fresh), [])
    test.assertFalse(app.busy)

    popover = find_preview('multiply copies by')
    popover.insert_button.invoke()
    scenario.update()
    test.assertEqual(scenario.draft(), inserted)

    find_preview(row['title']).source_button.invoke()
    scenario.wait_for(lambda: app.session_id == original)
    test.assertTrue(app.project.cards[0].expanded)
    app.choose_session(fresh)
    scenario.update()
    test.assertEqual(scenario.draft(), inserted)
    test.assertEqual(app.skill_file, str(attachment))

    another = workspace.parent / 'OtherProject'
    another.mkdir()
    app.project.select_workspace(another)
    scenario.update()
    picker = app.open_project_experiences()
    test.assertTrue(picker.opened)
    picker.query.set(row['title'])
    scenario.wait_for(lambda: picker._search_job is None and picker._result_job is None)
    test.assertTrue(picker.opened)
    test.assertEqual(picker.empty_message, picker._missing_message)
    test.assertNotIn(row['id'], picker.rows)
    picker.dismiss()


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
        from ui_kit import FlatButton

        scenario.put(app.input, '保存这条项目草稿。')
        app.show_current_files()
        scenario.update()
        checks = app._detail_sections.item_buttons['checks']
        checks[0].invoke()
        preview = app._sidebar_preview

        def sidebar_action(caption):
            return next(button for section in preview.content.winfo_children()
                        for button in section.winfo_children()
                        if isinstance(button, FlatButton) and button.cget('text') == caption)

        save_button = sidebar_action('记为经验')
        with patch('project_chat.ExperienceReview', return_value=SimpleNamespace(result=None)):
            save_button.invoke()
        test.assertFalse(app.personal_memory.list(agent_id=owner, workspace=str(workspace)))
    else:
        save_button = card.experience_button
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
    save_button.invoke()
    root.after_cancel(timer)
    test.assertTrue(displayed_proof and '退出码 0' in displayed_proof[0], displayed_proof)
    row, = app.personal_memory.list(agent_id=owner, workspace=str(workspace))
    test.assertEqual(row['title'], title)
    test.assertTrue(row['verified'])
    test.assertIn(original, row['evidence'])
    if report is None:
        sidebar_action('查看任务经验').invoke()
        scenario.update()
        test.assertEqual(app.memories.identity, row['id'])
        test.assertEqual(app.memories.conversation_button.cget('text'), '回到原任务')
        test.assertEqual(scenario.draft(), '保存这条项目草稿。')
        app.memories.toggle()
        app.load_conversation(original)
        app.show_current_files()
        scenario.update()
        test.assertEqual(checks[0].description, '需重新运行')
        checks[0].invoke()
        sidebar_action('查看任务经验').invoke()
        scenario.update()
        test.assertEqual(app.memories.identity, row['id'])
        app.memories.toggle()
    other = app.sessions.create_ai('另一个 AI', '')['id']
    test.assertEqual(app.personal_memory.list(agent_id=other, workspace=str(workspace)), [])
    test.assertEqual(app.personal_memory.list(agent_id=owner), [])
    if report is None:
        exercise_experience_reference(test, scenario, workspace, row, original)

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
    if report is None:
        followup = app.session_id
        app.sessions.append(followup, 'user', 'Apply the verified PageCounter procedure again.')
        cited = {**result, 'status': 'completed', 'memory_ids': [row['id'], row['id'], None]}
        app.sessions.append_project_reply(followup, cited, str(workspace), '')
        app.sessions.append(followup, 'user', 'Run a check in a different project.')
        app.sessions.append_project_reply(followup, cited, str(workspace.parent), '')
        test.assertTrue(app.load_conversation(followup))
        scenario.update()
        referenced, unrelated = app.project.cards
        unrelated.toggle()
        test.assertFalse(unrelated.citations_button.winfo_manager())
        referenced.toggle()
        scenario.update()
        test.assertEqual(referenced.citations_button.cget('text'), '本轮参考经验 · 1',
                         (referenced.expanded, referenced.workspace, referenced.result, row))
        popover = referenced.citations_button.invoke()
        if popover is None:
            popover = app._conversation_popover[-1]
        citation, = popover.rows.values()
        test.assertEqual(citation.option.title, title)
        test.assertIn('当时验收通过 · 退出码 0', citation.option.description)
        citation.invoke()
        scenario.update()
        test.assertEqual(app.session_id, original)
        test.assertTrue(app.project.cards[0].expanded)
        app.choose_session(followup)
    app.open_plugin_action('verified-experience')
    test.assertEqual(panel._view, 'experiences')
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
