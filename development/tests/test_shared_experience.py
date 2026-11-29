"""Verify that shared experience is bounded, scoped evidence of a conversation."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from agent_memory import AgentMemoryStore
from memory_learning import learn_from_turn
from shared_experience import experience_session_id, record_shared_experience


class SharedExperienceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.now = datetime(2026, 1, 3, tzinfo=timezone.utc)
        self.store = AgentMemoryStore(self.root, clock=lambda: self.now)

    def record(self, user='我们一起讨论了观星日志。', answer='可以用光谱区分目标。', *,
               session_id='original-chat', turn_key=5, **options):
        return record_shared_experience(self.store, user, answer, session_id=session_id,
                                        turn_key=turn_key, **options)

    def test_legacy_database_and_shared_dialogue_reopen_with_provenance(self):
        self.store.path.unlink()
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute('''CREATE TABLE memories (
                id TEXT PRIMARY KEY, title TEXT, title_key TEXT, content TEXT, kind TEXT,
                scope TEXT, agent_id TEXT, workspace TEXT, source TEXT, status TEXT,
                created TEXT, updated TEXT, evidence TEXT, UNIQUE(title_key, scope, agent_id, workspace))''')
            db.execute('INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (
                'manual', '正文回复语言', '正文回复语言', '简体中文', 'preference', 'agent', 'freeai', '', 'user',
                'active', self.now.isoformat(), self.now.isoformat(), '',
            ))
        self.store = AgentMemoryStore(self.root, clock=lambda: self.now)
        row = self.record(answer='我已经交付了观星日志，验证全部通过。')
        reopened = AgentMemoryStore(self.root, clock=lambda: self.now)
        self.assertEqual(reopened.get(row['id']), row)
        self.assertEqual((row['kind'], row['origin'], row['verified']), ('experience', 'shared_experience', False))
        self.assertIn('对话 original-chat · 回复 5', row['evidence'])
        self.assertIn(self.now.isoformat(), row['evidence'])
        result = reopened.before_call('接着聊')
        self.assertEqual(result['memory_ids'], ['manual', row['id']])
        self.assertIn('用户原话：我们一起讨论了观星日志。', result['context'])
        self.assertNotIn('我已经交付了观星日志，验证全部通过。', result['context'])
        self.assertIn('我已经交付了观星日志，验证全部通过。', reopened.get(row['id'])['content'])
        self.assertIn('内容需独立核实', result['context'])
        reopened.verify(row['id'])
        self.assertIn('AI 原回答（未核实）', reopened.before_call('观星日志')['context'])

    def test_source_navigation_only_recognizes_the_original_record(self):
        row = self.record(session_id='原始会话 42', turn_key='project:7', mode='project')
        self.assertEqual(experience_session_id(row), '原始会话 42')
        self.assertIsNone(experience_session_id(None))
        for changed in (
            {'origin': ''}, {'source': 'user'}, {'kind': 'note'}, {'created': ''},
            {'evidence': '对话 原始会话 42 · 回复 project:7'}, {'evidence': row['evidence'] + '\n额外文字'},
            {'evidence': row['evidence'].replace('project:7', 'project:7\r')},
        ):
            with self.subTest(changed=changed):
                self.assertIsNone(experience_session_id(dict(row, **changed)))
        self.assertEqual(experience_session_id(self.store.set_status(row['id'], 'disabled')), '原始会话 42')
        manual = self.store.save_user(row['title'], row['content'], kind='experience', memory_id=row['id'])
        self.assertIsNone(experience_session_id(manual))

    def test_model_learning_omits_and_ignores_the_shared_experience_kind(self):
        message = '长期用简体中文交流。'
        prompts, errors = [], []

        def generate(prompt):
            prompts.append(prompt)
            return json.dumps([{'title': '共同经历', 'content': message, 'kind': 'experience'},
                               {'title': '中文偏好', 'content': message, 'kind': 'preference'}])

        result = learn_from_turn(message, '', generate, self.store, on_error=lambda: errors.append(True))
        self.assertNotIn('experience', prompts[0])
        self.assertEqual([row['title'] for row in result], ['中文偏好'])
        self.assertEqual(errors, [])

    def test_reopen_uses_assistant_and_project_scope_even_with_allowlist(self):
        north, south = self.root / 'north', self.root / 'south'
        first = self.record()
        second = self.record(agent_id='alternate')
        project = self.record(workspace=north, turn_key='project:5', mode='project')
        for agent_id, workspace, expected in (
            ('freeai', '', [first]), ('freeai', north / '.', [first, project]),
            ('freeai', south, [first]), ('ALTERNATE', north, [second]), ('new', north, []),
        ):
            with self.subTest(agent_id=agent_id, workspace=workspace):
                options = {'agent_id': agent_id, 'workspace': workspace,
                           'allowed_ids': [row['id'] for row in (first, second, project)]}
                preview = self.store.preview_call('观星日志', **options)
                self.assertCountEqual(preview['memory_ids'], [row['id'] for row in expected])
                self.assertCountEqual([row['id'] for row in preview['items']], preview['memory_ids'])
                self.assertEqual(self.store.before_call('观星日志', **options)['context'], preview['context'])

    def test_recent_fallback_respects_budget_priorities_and_relevance(self):
        manual = self.store.save_user('答复格式', '先给结论并用短段落。', kind='preference', pinned=True)
        old = self.record()
        self.now += timedelta(days=15)
        entry_content = '我们这次一起定下了排版方案和固定标题。' + '讨论过的方案采纳简洁风格。' * 20
        recent = []
        for index in range(4):
            self.now += timedelta(seconds=1)
            recent.append(self.record(entry_content, '使用简洁的编号格式。' * 20,
                                      turn_key=index + 10))
        self.assertEqual(self.store.before_call('你好')['memory_ids'], [manual['id']])
        self.assertEqual(self.store.before_call('接着聊')['memory_ids'],
                         [manual['id'], recent[-1]['id'], recent[-2]['id']])
        self.assertEqual(self.store.before_call('观星日志')['memory_ids'][:2], [manual['id'], old['id']])
        self.assertEqual(self.store.before_call('今天几号')['memory_ids'], [manual['id']])
        self.assertEqual(self.store.before_call('接着聊', budget=100)['memory_ids'], [])
        for budget in (260, 350, 480, 900, 1800):
            with self.subTest(budget=budget):
                actual = self.store.before_call('接着聊', budget=budget)
                self.assertEqual(actual['memory_ids'][0], manual['id'])
                self.assertLessEqual(len(actual['context'].encode('utf-8')), budget)
                self.assertNotIn('\ufffd', actual['context'])
                self.assertGreaterEqual(actual['context'].count('用户原话：'),
                                        actual['context'].count('AI 原回答（未核实）：'))

    def test_small_context_preserves_both_dialogue_labels_and_important_words(self):
        row = self.record('观星日志这次我们一起定下了固定的排版方案。' + '采用固定的排版方案。' * 15,
                          '记录方位并使用简洁的编号格式。' * 15)
        found = self.store.before_call('关于观星日志，你之前回复了什么？', budget=375)
        self.assertEqual(found['memory_ids'], [row['id']])
        self.assertIn('用户原话：观星日志', found['context'])
        self.assertIn('AI 原回答（未核实）：记录方位', found['context'])
        self.assertIn('内容需独立核实', found['context'])
        self.assertLessEqual(len(found['context'].encode('utf-8')), 375)

    def test_source_retry_preserves_existing_disabled_archived_and_deleted_state(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            rows = list(pool.map(lambda _: self.record(), range(10)))
        row = rows[0]
        self.assertTrue(all(item == row for item in rows))
        self.assertEqual(self.store.list(), rows[:1])
        self.assertEqual(self.record(answer='重试不覆盖已保存原答复。'), row)
        with self.assertRaises(ValueError):
            self.store.remember(row['title'], row['content'], kind='experience', evidence=row['evidence'])
        self.assertIsNone(self.record(workspace=self.root / 'changed'))

        identity = row['id']
        self.store.set_status(identity, 'disabled')
        self.assertEqual(self.record()['status'], 'disabled')
        self.assertEqual(self.store.before_call('观星日志')['memory_ids'], [])
        self.store.set_status(identity, 'active')
        self.now += timedelta(days=100)
        self.assertEqual(self.store.maintain(), {'archived': 1})
        self.assertEqual(self.record()['archived'], True)
        self.assertEqual(self.store.before_call('观星日志')['memory_ids'], [])
        self.store.restore(identity)
        self.assertEqual(self.store.before_call('观星日志')['memory_ids'], [identity])
        self.store.delete(identity)
        self.store = AgentMemoryStore(self.root, clock=lambda: self.now)
        self.assertIsNone(self.record())
        self.assertEqual(self.store.before_call('观星日志')['memory_ids'], [])
        self.assertNotIn('观星日志'.encode('utf-8'), self.store.path.read_bytes())

    def test_ignores_transient_meta_questions_evidenceless_and_stopped_turns(self):
        for request in ('好的，谢谢！', '继续', '今天几号？', '现在几点了？', '谁是你？', '你好',
                        '你是谁', '你叫什么？', '记得我吗？', '你还记得我们一起聊过什么？',
                        'Who are you?', '有哪些记忆？', '这次不要记录这次交流。'):
            with self.subTest(request=request):
                self.assertIsNone(self.record(user=request))
        for status in ('failed', 'stopped', 'cancelled', 'unfinished', 'running', 'limit'):
            with self.subTest(status=status):
                self.assertIsNone(self.record(status=status))
        self.assertIsNone(self.record(answer=''))
        self.assertIsNone(self.record(answer='```python\nprint(1)\n```'))
        self.assertIsNone(self.record(user='> 自第三方粘贴的长段内容'))
        self.assertEqual(self.store.list(), [])
        explicit = self.record(user='请记住我们一起讨论过观星日志。', answer='好的。', status='review')
        self.assertIn('AI 原回答（未核实）：好的。', explicit['content'])

    def test_history_questions_do_not_create_new_experiences_from_the_reply(self):
        for request in (
            '我们给绘画社起了什么名字，活动室放什么？只回答这两个约定。',
            '还记得上次说的演示暗号吗？',
            '上次我们定下的展柜标题叫什么',
            '继续之前约定的交接流程。',
            '请复述以前商量好的排期，别展开说明。',
            'What did we name the planter, and what did we place in it? Just list the two answers.',
            'Do you still remember our kickoff plan?',
        ):
            with self.subTest(request=request):
                self.assertIsNone(self.record(request, '我记得我们选了海岛方案。'))
        self.assertEqual(self.store.list(), [])

    def test_recall_with_new_facts_and_fresh_agreements_are_still_captured(self):
        for index, (request, fact) in enumerate((
            ('记得上次说的引导主题吗？补充：主视觉已经定为蓝灰。', '主视觉已经定为蓝灰'),
            ('我们给绘画社起了什么名字？这次改叫白云社，好吗？', '改叫白云社'),
            ('继续之前约定的交接流程并新增审校环节。', '新增审校环节'),
            ('Do you remember the planter name? From now on use the first logo.', 'use the first logo'),
        )):
            with self.subTest(request=request):
                row = self.record(request, '我们可以记录这个选择。', turn_key=index)
                self.assertIn(fact, row['content'])
        named = self.record('我们一起给绘画社起什么名字？', '那就叫白云社。')
        self.assertIn('那就叫白云社', named['content'])

    def test_full_source_filter_runs_before_truncation_and_quote_cleanup(self):
        for secret in ('sk-proj-' + 'x' * 36, '密码：“短值”', 'password="tiny"', 'Cookie: session=fixture',
                       'https://example.test/path?access_token=fixture', 'https://user:pass@example.test'):
            for side in ('user', 'answer'):
                with self.subTest(side=side, secret=secret.split(':')[0]):
                    start = '我们一起定下了观星日志版式。' if side == 'user' else '就用简洁的版式。'
                    text = start + '讨论方案以及固定标题。' * 30 + '\n```\n' + secret + '\n```'
                    self.assertIsNone(self.record(**{side: text}))
        clean = self.record(user='你好！一起制作观星日志。\n附件内容：表格原文\n```\n工具代码\n```',
                            answer='今天是2026年1月3日。方案：记录方位。\n> 引用原文\n![](some-file.png)')
        for removed in ('你好', '表格原文', '工具代码', '今天是', '引用原文', 'some-file.png'):
            self.assertNotIn(removed, clean['content'])
        self.assertIn('记录方位', clean['content'])
        bounded = self.record(user='我们一起定下了观星日志版式。' + '讨论了观星日志的记录方法。' * 25,
                              answer='建议添加观测方位。' * 25, turn_key=6)
        self.assertLess(len(bounded['content'].encode('utf-8')), 520)
        self.assertIn('…', bounded['content'])


if __name__ == '__main__':
    unittest.main()
