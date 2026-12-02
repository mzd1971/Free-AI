"""Project task reports only describe saved evidence from the selected task."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from project_delivery_export import export_project_delivery_markdown, has_delivery_evidence


class ProjectDeliveryExportTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.path = Path(directory) / 'selected.md'

    def export(self, result, **options):
        defaults = {'workspace': r'D:\private-parent\项目', 'conversation_title': '试验 [对话]\n# 标题',
                    'ai_name': '<AI>\u202e', 'status': 'review'}
        exported = export_project_delivery_markdown(self.path, result=result, **{**defaults, **options})
        self.assertEqual(exported, self.path)
        return self.path.read_text(encoding='utf-8')

    def test_reports_task_evidence_without_raw_logs_commands_or_absolute_paths(self):
        digest = 'b' * 64
        check = {'status': 'passed', 'argv': ['python', 'opaque argument'], 'cwd': r'D:\private-parent\项目',
                 'returncode': 0, 'duration': 1.0, 'current': True, 'stdout': 'raw stdout', 'stderr': 'raw stderr'}
        result = {'engine': 'harness', 'run_dir': r'D:\private-run\opaque-id', 'answer': 'private reply',
                  'snapshot': {'status': 'partial', 'files': ['main.py', 'dir\\report.md', '../unsafe'],
                               'line_counts': [[7, 3], None, [5, 2]], 'notice': 'never copy raw notices'},
                  'changes': [{'path': 'unverified-ignored.txt', 'diff': 'private diff'}],
                  'deliverables': [{'name': '报告 [原版].md', 'path': 'out/report.md', 'sha256': digest, 'size': 1200}],
                  'acceptance': check, 'fixed_check': {**check, 'source': 'fixed', 'stale': True, 'repair_attempt': 0}}
        self.assertTrue(has_delivery_evidence(result))
        text = self.export(result, reverted=True)
        for expected in ('# 项目交付报告', '项目 · 项目', 'DeepSeek Harness', '待验收', r'试验 \[对话\] \# 标题',
                         r'\<AI\>', '本轮已撤回部分或全部', '历史文件记录', '快照只覆盖部分文件',
                         '- main.py · +7 / -3', '- dir/report.md', r'报告 \[原版\].md',
                         'out/report.md', '1,200 字节', f'SHA-256 {digest}', '需重新运行', '退出码 0'):
            self.assertIn(expected, text)
        self.assertEqual(text.count('退出码 0'), 1)
        for omitted in ('private-parent', 'private-run', 'opaque-id', 'opaque argument', 'unverified-ignored',
                        'private reply', 'private diff', 'raw stdout', 'raw stderr', 'never copy raw notices',
                        '../unsafe', '\u202e'):
            self.assertNotIn(omitted, text)

    def test_older_changes_and_structured_checks_are_available_without_their_raw_fields(self):
        result = {'changes': [{'path': 'older.txt', 'backup': 'opaque backup'}],
                  'deliverables': [{'path': r'D:\private-output\legacy.pdf'}, {'name': 'name-only.txt'}],
                  'task_state': {'verification': {'status': 'failed', 'checks': [
                      {'status': 'exited', 'command': 'private commands', 'returncode': 7, 'current': False},
                  ]}}}
        self.assertTrue(has_delivery_evidence(result))
        text = self.export(result, status=None)
        self.assertIn('Free AI 内置', text)
        self.assertIn('older.txt', text)
        self.assertIn('legacy.pdf', text)
        self.assertIn('name-only.txt', text)
        self.assertIn('任务核验记录 · 当时未通过', text)
        self.assertIn('退出码 7', text)
        self.assertNotIn('private-output', text)
        self.assertNotIn('opaque backup', text)
        self.assertNotIn('private commands', text)

    def test_no_evidence_from_plain_replies_live_metadata_or_unperformed_checks(self):
        for result in (None, {'answer': 'only text', 'run_dir': 'old path'},
                       {'changes': [{'path': '../private'}], 'snapshot': {'files': [], 'status': 'ready'}},
                       {'changes': [{'path': 'unapplied.txt', 'applied': False}]},
                       {'task_state': {'verification': {'status': 'not_run', 'checks': []}}}):
            with self.subTest(result=result):
                self.assertFalse(has_delivery_evidence(result))
        self.assertTrue(has_delivery_evidence({'acceptance': {'status': 'error'}}))

    def test_atomic_write_errors_leave_previous_reports_intact(self):
        self.path.write_bytes(b'existing report')
        with patch('conversation_export.os.replace', side_effect=PermissionError('fixture locked')):
            with self.assertRaisesRegex(PermissionError, 'fixture locked'):
                self.export({'changes': [{'path': 'recorded.txt'}]})
        self.assertEqual(self.path.read_bytes(), b'existing report')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
