"""Only eligible project experiences appear as quoted drafts or picker results."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
from threading import Event
import unittest

from agent_memory import AgentMemoryStore
from experience_plugin import _search_project_experiences, project_experience_reference


class ProjectExperienceReferenceTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.workspace = Path(scratch) / 'project'
        self.workspace.mkdir()
        self.time = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.store = AgentMemoryStore(Path(scratch) / 'memory', clock=lambda: self.time)

    def save(self, reply, title='验收流程', method='先核对输入。', *, agent='writer', workspace=None):
        self.time += timedelta(seconds=1)
        saved, _ = self.store.save_project_experience(
            title, f'当时验收通过 · 退出码 0 · python -m unittest\n做法：{method}', agent_id=agent,
            workspace=workspace or self.workspace, session_id='source-session', reply_id=reply)
        return saved

    def test_reference_is_quoted_bounded_and_rejects_ineligible_or_malformed_records(self):
        row = self.save(1, '人工确认标题', '每次对齐原始版本。\n\n' + '示例😀' * 550)
        text = project_experience_reference(row, agent_id='WRITER', workspace=self.workspace / '.')
        self.assertIn('> 项目经验引用 · 人工确认标题', text)
        self.assertIn('> 历史核验 · 当时验收通过 · 退出码 0 · python -m unittest', text)
        self.assertIn('> 每次对齐原始版本。', text)
        self.assertTrue(all(line.startswith('>') for line in text.splitlines()))
        self.assertLess(len(text.encode('utf-8')), 4000)
        self.assertNotIn(row['id'], text)
        self.assertNotIn('source-session', text)
        many_lines = self.save(2, '多行做法', '\n'.join('步骤' for _ in range(500)))
        multiline = project_experience_reference(many_lines, agent_id='writer', workspace=self.workspace)
        self.assertTrue(multiline.endswith('…'))
        self.assertTrue(all(line == '>' or line.startswith('> ') for line in multiline.splitlines()))
        for changes in ({'scope': 'agent'}, {'workspace': 'different'}, {'agent_id': 'reviewer'},
                        {'status': 'disabled'}, {'verified': False}, {'archived': True}, {'stale': True},
                        {'origin': 'shared_experience'}, {'evidence': 'malformed'}, {'title': 'password=secret'},
                        {'content': row['content'] + '\n密码是外部令牌'}, {'content': '缺少核验流程'}):
            with self.subTest(changes=changes):
                self.assertEqual(project_experience_reference({**row, **changes}, agent_id='writer',
                                                              workspace=self.workspace), '')

    def test_search_is_ordered_bounded_literal_and_scoped(self):
        rows = [self.save(index, f'检查 {index}', '保留 Straße 与字面符号[旧]。') for index in range(1, 19)]
        disabled = self.save(19, '其他', 'Straße')
        self.store.set_status(disabled['id'], 'disabled')
        archived = self.save(20, '其他', 'Straße')
        with self.store._connect(write=True) as db:
            db.execute('UPDATE memories SET archived=1 WHERE id=?', (archived['id'],))
        self.save(21, '另一个 AI', 'Straße', agent='reviewer')
        self.save(22, '另一个项目', 'Straße', workspace=self.workspace.parent / 'different')
        self.save(23, '禁止引用', 'Straße。密码是外部令牌。')
        titled = self.save(24, '标题单独命中', '旧内容。')

        def lookup(query, event=None):
            return [result['id'] for result, _, _ in _search_project_experiences(
                self.store, 'writer', self.workspace, query, event or Event())]

        self.assertEqual(lookup('STRASSE'), [row['id'] for row in reversed(rows[-16:])])
        self.assertEqual(lookup('标题单独'), [titled['id']])
        self.assertEqual(lookup('[旧]'), lookup('STRASSE'))
        self.assertEqual(lookup('[.*]'), [])
        cancelled = Event()
        cancelled.set()
        self.assertEqual(lookup('', cancelled), [])
