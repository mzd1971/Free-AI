"""Exercise corrections through the native composer using disposable storage."""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_project_ui import BUNDLED_PYTHON, ROOT


def run_native_scenario(test):
    from test_ai_identity_ui import NativeAIIdentityScenario

    scenario = NativeAIIdentityScenario()
    test.addCleanup(scenario.doCleanups)
    scenario.setUp()
    app = scenario.app
    store = app.personal_memory
    app.backend, app.selected_model = 'api', None
    original = '我们给读书角取名为蓝芽731。'
    reply = '好，名字定下来了。'
    source_chat = app.sessions.create(app.ai_id)
    app.sessions.append(source_chat, 'user', original)
    source_reply = app.sessions.append(source_chat, 'assistant', reply)
    shared = store.remember_shared_experience(original, reply, agent_id=app.ai_id,
                                              session_id=source_chat, turn_key=source_reply)
    note = store.save_user('读书角名字', '这里放名字候选清单。', agent_id=app.ai_id)
    message = '读书角现在叫云雀916，以后就这么叫。'

    def no_model(*args, **kwargs):
        test.fail('记忆更正不应调用模型或项目助手')

    with patch.object(app, 'make_api_client', side_effect=no_model), patch.object(app.project, 'send', side_effect=no_model):
        app.new_conversation()
        scenario.put(app.input, message)
        app.send_chat()
        scenario.update()
        panel = app._conversation_popover[-1]
        test.assertTrue(panel.opened)
        test.assertEqual(set(panel.rows), {shared['id'], note['id']})
        panel.close()
        test.assertEqual(scenario.draft(), message)
        test.assertIsNone(app.session_id)
        test.assertEqual(store.get(shared['id'])['content'], shared['content'])
        app.send_chat()
        app._conversation_popover[-1].rows[shared['id']].invoke()
        scenario.wait_for(lambda: not app.busy)
        correction_chat = app.session_id
        test.assertIn('已更新', app.sessions.messages(correction_chat)[-1]['content'])
        test.assertFalse(app.footer.winfo_viewable())
        test.assertFalse(app.hint_label.winfo_viewable())
        test.assertIn('云雀916', app.transcript.get('1.0', 'end-1c'))
        test.assertEqual(store.get(note['id'])['content'], note['content'])
        test.assertTrue(app.undo_memory_button.winfo_viewable())

        app.new_conversation()
        scenario.update()
        test.assertFalse(app.undo_memory_button.winfo_viewable())
        recalled = store.before_call('读书角现在叫什么？', agent_id=app.ai_id)['context']
        test.assertIn('云雀916', recalled)
        test.assertNotIn('蓝芽731', recalled)
        scenario.put(app.input, '书签柜现在叫铃兰，以后就这么叫。')
        app.send_chat()
        scenario.wait_for(lambda: not app.busy)
        test.assertIn('没找到「书签柜」对应的记忆', app.last_answer)
        test.assertFalse(app.hint_label.winfo_viewable())

        app.choose_session(correction_chat)
        scenario.update()
        test.assertTrue(app.undo_memory_button.winfo_viewable())
        scenario.put(app.input, '保留这段未发送的草稿')
        app.undo_memory_button.invoke()
        scenario.update()
        test.assertFalse(app.undo_memory_button.winfo_viewable())
        test.assertEqual(scenario.draft(), '保留这段未发送的草稿')
        test.assertIn('已恢复之前的记忆', app.transcript.get('1.0', 'end-1c'))
        test.assertEqual(store.get(shared['id'])['content'], shared['content'])
        test.assertEqual(store.get(shared['id'])['evidence'], shared['evidence'])
        versions = store.revisions(shared['id'], agent_id=app.ai_id)
        test.assertEqual(len(versions), 2)
        test.assertIn('云雀916', versions[0]['content'])


class ChatMemoryCorrectionUITest(unittest.TestCase):
    def test_native_correction_workflow(self):
        executable = str(BUNDLED_PYTHON) if BUNDLED_PYTHON.is_file() else sys.executable
        code = ('import sys, unittest; from pathlib import Path; '
                'sys.path.insert(0, str(Path("development/tests").resolve())); '
                'from test_chat_memory_correction_ui import run_native_scenario; '
                'case = unittest.FunctionTestCase(lambda: run_native_scenario(case)); '
                'result = unittest.TextTestRunner(verbosity=2).run(case); '
                'sys.exit(not result.wasSuccessful())')
        with tempfile.TemporaryDirectory(prefix='ui-memory-correction-', dir=ROOT / 'development') as scratch:
            result = subprocess.run([executable, '-E', '-s', '-B', '-X', 'utf8', '-c', code], cwd=ROOT,
                                    env=dict(os.environ, AI_TRAINING_DATA=scratch), capture_output=True,
                                    text=True, encoding='utf-8', timeout=45,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
