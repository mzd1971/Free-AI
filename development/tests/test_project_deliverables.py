"""Exercise project attribution and saved Office files through real local paths."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app_state import Sessions
from office_documents import save_office
from project_deliverables import capture, collect, inspect_file, office_records, recent_deliverables, store_office
from project_snapshot import finish_snapshot, start_snapshot
from test_project_ui import BUNDLED_PYTHON, ROOT


class ProjectDeliverablesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='delivery-fixture-', dir=ROOT / 'development')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.project = self.directory / 'workspace'
        self.project.mkdir()

    def test_non_git_delivers_only_attributed_file_tool_versions(self):
        # The checkout itself is Git, so explicitly test a nested non-Git work folder without walking to that parent.
        with patch('project_deliverables._git_workspace', return_value=False):
            self.assertIsNone(capture(self.project))
        target = self.project / 'report.md'
        target.write_text('本轮报告', encoding='utf-8')
        unknown = self.project / 'other.txt'
        unknown.write_text('后来编辑', encoding='utf-8')
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        result = {'changes': [{'path': 'report.md', 'applied': True, 'after_sha256': digest},
                              {'path': '../private.txt', 'applied': True, 'after_sha256': digest},
                              {'path': 'other.txt', 'applied': True, 'after_sha256': digest}],
                  'snapshot': {'files': ['other.txt']}}
        recorded = collect(self.project, result)
        self.assertEqual([(row['path'], row['origin']) for row in recorded], [('report.md', 'file_tool')])
        target.write_text('新版本', encoding='utf-8')
        self.assertNotEqual(inspect_file('report.md', workspace=self.project)['sha256'], recorded[0]['sha256'])
        self.assertEqual(collect(self.project, result), [])

    @unittest.skipUnless(shutil.which('git'), 'Git binary is required to create the test repository')
    def test_git_collects_new_binary_and_text_preserving_actual_sources(self):
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True, timeout=10)
        save_office(self.project / '旧报告.docx', '# 旧报告')
        baseline = capture(self.project)
        snapshots_root = self.directory / 'snapshots'
        snapshot_dir = start_snapshot(snapshots_root, self.project)
        target = save_office(self.project / '采购明细.xlsx', '项目,金额\n材料,16')
        (self.project / '记录.md').write_text('本轮记录', encoding='utf-8')
        (self.project / '后来改过.md').write_text('本轮结束时', encoding='utf-8')
        result = {'snapshot_dir': snapshot_dir, 'snapshot': finish_snapshot(snapshots_root, snapshot_dir, self.project)}
        (self.project / '后来改过.md').write_text('之后补记', encoding='utf-8')
        rows = collect(self.project, result, baseline=baseline, snapshots_root=snapshots_root)
        self.assertEqual({row['name'] for row in rows}, {target.name, '记录.md'})
        self.assertEqual(next(row for row in rows if row['name'] == target.name)['structure'], 'valid')
        self.assertTrue(all(row['origin'] == 'workspace' for row in rows))

    def test_office_receipts_reopen_with_conversation_and_isolate_ai(self):
        sessions = Sessions(self.directory)
        identity = sessions.create()
        sessions.append(identity, 'user', '写会议纪要')
        sessions.append(identity, 'assistant', '# 会议纪要')
        path = save_office(self.project / '会议纪要.docx', '# 会议纪要')
        row = store_office(sessions, 'freeai', path, session_id=identity, assistant_index=1)
        new_sessions = Sessions(self.directory)
        recorded = recent_deliverables(new_sessions, 'freeai')
        self.assertEqual(recorded, [row])
        self.assertEqual(row['structure'], 'valid')
        self.assertEqual(row['session_id'], identity)
        self.assertEqual(row['assistant_index'], 1)
        self.assertEqual(office_records(new_sessions, sessions.create_ai('小杉')['id']), [])
        with self.assertRaisesRegex(ValueError, '原回答'):
            store_office(sessions, 'freeai', path, session_id=identity, assistant_index=0)

    def test_native_office_export_reloads_and_can_follow_source(self):
        scenario = ('import sys; from pathlib import Path; sys.path.insert(0, str(Path("development/tests").resolve())); '
                    'from test_project_deliverables import native_ui; native_ui()')
        result = subprocess.run([str(BUNDLED_PYTHON), '-E', '-s', '-B', '-X', 'utf8', '-c', scenario], cwd=ROOT,
                                env=dict(os.environ, AI_TRAINING_DATA=str(self.directory)), timeout=35,
                                capture_output=True, encoding='utf-8', text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def native_ui():
    from conversation_popovers import answer_options
    from paths import ARTIFACTS
    from test_ai_identity_ui import NativeAIIdentityScenario
    from test_project_ui import FixtureModel

    scenario = NativeAIIdentityScenario()
    scenario.setUp()
    try:
        app = scenario.app
        identity = app.sessions.create()
        app.sessions.append(identity, 'user', '起草纪要')
        app.sessions.append(identity, 'assistant', '# 会议纪要\n\n会议记录已核对。')
        app.choose_session(identity)
        output = ARTIFACTS / '成果.docx'
        with patch('office_panel.filedialog.asksaveasfilename', return_value=str(output)):
            app.export_office()
            scenario.wait_for(lambda: not app.busy)
        assert output.is_file(), app.status.get()
        assert 'office-delivery-1' in app.transcript.mark_names()
        assert app._session_detail_groups()['deliverables'][0]['title'] == '成果.docx'
        app.details_button.invoke()
        scenario.update()
        button, = app._detail_sections.item_buttons['deliverables']
        assert button.winfo_viewable()
        with patch('ui_popover._monitor_work_area', return_value=(0, 0, 16000, 16000)):
            panel = button.invoke()
            scenario.update()
        assert panel.opened
        assert any(child.cget('text') == '成果.docx' for child in panel.body.winfo_children()[0].winfo_children()
                   if hasattr(child, 'cget') and child.winfo_class() == 'Label')
        panel.close()
        app.new_conversation()
        menu = next(option for _, options in answer_options(app) for option in options if option.key == 'deliverables')
        menu.command()
        scenario.update()
        row = app._delivery_panel.body.winfo_children()[0]
        actions = row.winfo_children()[-1]
        source = next(button for button in actions.winfo_children() if button.cget('text') == '回到来源')
        source.invoke()
        scenario.update()
        assert app.session_id == identity
        assert 'office-delivery-1' in app.transcript.mark_names()
        assert app._session_detail_groups()['deliverables'][0]['title'] == '成果.docx'
        assert '成果.docx' == recent_deliverables(app.sessions, app.ai_id)[0]['name']

        workspace = ARTIFACTS / 'project'
        workspace.mkdir()
        app.open_project_assistant()
        with patch('project_chat.filedialog.askdirectory', return_value=str(workspace)):
            app.project.folder_button.invoke()
        app.project.set_permission_mode('automatic')
        app.input.insert('1.0', '写一份记录并核对实际文件。')
        model = FixtureModel([
            ('write_file', {'path': '成果.md', 'content': '经核对'}),
            ('run_command', {'argv': [sys.executable, '-B', '-c',
                'from pathlib import Path; assert Path("成果.md").read_text(encoding="utf-8") == "经核对"'],
                'timeout': 10, 'purpose': 'check'}),
        ])
        with patch.object(app.manager, 'ready', return_value=True), patch(
                'local_project_model.LocalProjectModel', return_value=model):
            app.send_chat()
            scenario.wait_for(lambda: not app.busy)
        card = app.project.cards[-1]
        assert (workspace / '成果.md').read_text(encoding='utf-8') == '经核对', card.activity
        assert card.result['deliverables'][0]['origin'] == 'file_tool'
        assert card._delivery_frame.winfo_manager() == 'pack'
        assert recent_deliverables(app.sessions, app.ai_id)[0]['project_result']['status'] == 'passed'
        file_card = card._delivery_frame.winfo_children()[1]
        buttons = file_card.winfo_children()[-1].winfo_children()
        verify = next(button for button in buttons if button.cget('text') == '查看验证')
        with patch('deliverables_panel.messagebox.showinfo') as show:
            verify.invoke()
            scenario.wait_for(lambda: not app.busy)
            assert '退出码 0' in show.call_args.args[1]
            assert '当前版本与交付时一致' in show.call_args.args[1]
        app.new_conversation()
        app.choose_session(identity)
        assert app.project.cards[-1].result['deliverables'][0]['name'] == '成果.md'
    finally:
        scenario.doCleanups()
