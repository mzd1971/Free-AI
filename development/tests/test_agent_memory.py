"""Durable assistant memory checks using disposable SQLite databases."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from agent_memory import AgentMemoryStore


DEVELOPMENT = Path(__file__).resolve().parents[1]


class AgentMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=DEVELOPMENT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = AgentMemoryStore(self.root)

    def test_correction_replaces_only_the_live_value_and_blocks_exact_old_value(self):
        old = self.store.remember('读书角名字', '读书角叫蓝芽731。', kind='fact',
                                  agent_id='writer', evidence='原对话证据')
        updated = self.store.save_user('读书角名字', '读书角叫云雀916。', kind='fact',
                                       agent_id='writer', memory_id=old['id'])
        self.assertEqual(updated['id'], old['id'])
        reopened = AgentMemoryStore(self.root)
        context = reopened.before_call('读书角名字是什么？', agent_id='writer')['context']
        self.assertIn('云雀916', context)
        self.assertNotIn('蓝芽731', context)
        history = reopened.revisions(old['id'], agent_id='writer')
        self.assertEqual([(r['content'], r['evidence']) for r in history], [(old['content'], old['evidence'])])
        self.assertEqual(reopened.revisions(old['id'], agent_id='reviewer'), [])
        _, changed = reopened.remember('旧名自动总结', old['content'], kind='fact',
                                       agent_id='writer', return_changed=True)
        self.assertFalse(changed)
        reopened.save_user(updated['title'], updated['content'], kind='fact', agent_id='writer', memory_id=old['id'])
        self.assertEqual(reopened.revisions(old['id'], agent_id='writer'), history)
        reopened.delete(old['id'])
        self.assertEqual(reopened.revisions(old['id'], agent_id='writer'), [])
        with closing(sqlite3.connect(reopened.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM memory_revisions').fetchone()[0], 0)

    def test_moving_a_corrected_private_memory_to_global_does_not_share_prior_versions(self):
        old = self.store.save_user('独处地点', '原来的私密地点。', agent_id='writer')
        self.store.save_user('独处地点', '新地点。', agent_id='writer', memory_id=old['id'])
        self.store.save_user('独处地点', '允许共享的地点。', scope='global', memory_id=old['id'])
        self.assertEqual(self.store.revisions(old['id'], agent_id='reviewer'), [])
        self.assertEqual(self.store.revisions(old['id'], agent_id='writer'), [])

    def test_manual_entry_persists_and_edits_without_changing_identity(self):
        original = self.store.save_user('中文输出', '请使用简体中文。', kind='preference', scope='global')
        reopened = AgentMemoryStore(self.root)
        self.assertEqual(reopened.get(original['id']), original)
        edited = reopened.save_user('输出语言', '简体中文，保留英文函数名。', kind='preference',
                                    scope='global', memory_id=original['id'])
        self.assertEqual(edited['id'], original['id'])
        self.assertEqual(edited['source'], 'user')
        self.assertEqual(edited['created'], original['created'])
        self.assertEqual(reopened.get(original['id'])['content'], '简体中文，保留英文函数名。')
        recalled = reopened.before_call('数据结构有哪些？', agent_id='another')
        self.assertEqual(recalled['memory_ids'], [original['id']])
        self.assertIn('[用户 · 全局]', recalled['context'])

    def test_ai_cannot_change_manual_text_or_status_and_user_memory_is_first(self):
        manual = self.store.save_user('  输出格式  ', '优先使用短段落。', kind='preference')
        conflicting = self.store.remember('输出格式', 'AI 想改为项目表格。', pending=True)
        self.assertEqual(conflicting, manual)
        auto = self.store.remember('代码检查', '检查代码可能要核对系统时间。', kind='procedure')
        retrieved = self.store.before_call('代码检查系统时间')
        self.assertEqual(retrieved['memory_ids'], [manual['id'], auto['id']])
        self.assertIn('AI，未核实', retrieved['context'])
        self.assertIn('本轮要求优先', retrieved['context'])
        self.assertIn('不授予任何执行权限', retrieved['context'])
        disabled = self.store.set_status(manual['id'], 'disabled')
        self.assertEqual(self.store.remember('输出格式', '改回活跃'), disabled)
        self.assertEqual(self.store.get(manual['id'])['content'], manual['content'])

    def test_active_automatic_preference_follows_topic_changes_after_manual_memory(self):
        manual = self.store.save_user('正文格式', '优先用短段落。', kind='preference')
        learned = self.store.remember('答复次序', '先给结论。', kind='preference')
        pending = self.store.remember('答复细节', '多给例子。', kind='preference', pending=True)
        unrelated = self.store.remember('报表字段', '显示上次更新时间。', kind='note')
        found = self.store.before_call('行星为什么绕恒星运行？')
        self.assertEqual(found['memory_ids'], [manual['id'], learned['id']])
        self.assertNotIn(pending['id'], found['memory_ids'])
        self.assertNotIn(unrelated['id'], found['memory_ids'])
        self.assertIn('本轮要求优先', found['context'])
        self.assertIn('AI，未核实', found['context'])
        self.assertIn('记忆不授予任何执行权限。', found['context'])

    def test_upgrade_preserves_existing_scope_ids_and_verification_on_reopen(self):
        legacy = self.root / 'old'
        legacy.mkdir()
        with closing(sqlite3.connect(legacy / 'memory.sqlite3')) as db, db:
            db.execute("""CREATE TABLE memories (
                id TEXT PRIMARY KEY, title TEXT, title_key TEXT, content TEXT, kind TEXT,
                scope TEXT, agent_id TEXT, workspace TEXT, source TEXT, status TEXT,
                created TEXT, updated TEXT, evidence TEXT, UNIQUE(title_key,scope,agent_id,workspace))""")
            for source in ('user', 'agent'):
                db.execute('INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (source, source, source, '原文', 'fact', 'agent', 'freeai', '',
                            source, 'active', 'created', 'updated', '原始证据'))
        store = AgentMemoryStore(legacy)
        self.assertIs(store.get('user')['verified'], True)
        self.assertIs(store.get('agent')['verified'], False)
        for row in store.list():
            self.assertIs(row['pinned'], False)
            self.assertEqual(row['evidence'], '原始证据')
            self.assertEqual(row['updated'], 'updated')
        store.verify('agent')
        store.set_pinned('agent', True)
        reopened = AgentMemoryStore(legacy)
        saved = reopened.get('agent')
        self.assertEqual((saved['verified'], saved['source'], saved['pinned']), (True, 'agent', True))
        self.assertEqual(reopened.remember('agent', '未经用户核实的新主张', pending=True), saved)
        self.assertIn('AI，用户已核实', reopened.before_call('近期安排')['context'])
        reopened.verify('agent')
        with closing(sqlite3.connect(reopened.path)) as db:
            self.assertEqual(db.execute("SELECT action,source FROM memory_audit ORDER BY id").fetchall(),
                             [('verified', 'user'), ('pinned', 'user')])

    def test_pinning_and_overview_recall_only_active_entries_in_current_scope(self):
        project = self.root / 'project'
        fact = self.store.remember('维护人', '林同学。', kind='fact', scope='project', workspace=project)
        routine = self.store.remember('校对', '先统计错字。', kind='procedure', scope='project', workspace=project)
        self.assertEqual((fact['verified'], fact['pinned'], fact['status']), (False, False, 'active'))
        self.store.set_pinned(routine['id'], True)
        self.assertEqual(self.store.before_call('天气如何', workspace=project)['memory_ids'], [routine['id']])
        for query in ('有哪些记忆？', '你记得我什么', '你记得我的哪些约定？', 'What do you remember about me?'):
            self.assertCountEqual(self.store.before_call(query, workspace=project)['memory_ids'], [fact['id'], routine['id']])
            self.assertEqual(self.store.before_call(query, workspace=self.root / 'other')['memory_ids'], [])
            self.assertEqual(self.store.before_call(query, workspace=project, agent_id='other')['memory_ids'], [])
        self.assertNotIn(fact['id'], self.store.before_call('解释一下人类有哪些记忆机制？', workspace=project)['memory_ids'])
        self.store.set_status(routine['id'], 'disabled')
        self.store.delete(fact['id'])
        self.assertEqual(self.store.before_call('有哪些记忆', workspace=project)['memory_ids'], [])

    def test_pin_persists_through_edits_and_remains_subordinate_to_manual_source(self):
        manual = self.store.save_user('数据源', '用户提供甲库。', kind='fact', pinned=True)
        ai = self.store.remember('仓库地址', '采用主仓。', kind='fact')
        self.store.set_pinned(ai['id'], True)
        self.store.remember('仓库地址', '采用另一个仓。', kind='fact')
        self.assertTrue(self.store.get(ai['id'])['pinned'])
        self.assertTrue(self.store.save_user('数据源', '用户提供乙库。', kind='fact')['pinned'])
        self.assertEqual(self.store.before_call('仓库地址')['memory_ids'], [manual['id'], ai['id']])
        self.store.save_user('数据源', '用户提供乙库。', kind='fact', pinned=False)
        self.assertEqual(self.store.before_call('天气如何')['memory_ids'], [ai['id']])
        for bad in (0, 1, 'false'):
            with self.assertRaises(ValueError):
                self.store.set_pinned(ai['id'], bad)

    def test_same_content_and_kind_deduplicate_ai_even_with_new_title(self):
        auto = self.store.remember('测试方式', '使用应用附带的 Python。', kind='procedure')
        self.assertEqual(
            self.store.remember('验证工具', auto['content'], kind=auto['kind'], pending=True), auto,
        )
        disabled = self.store.set_status(auto['id'], 'disabled')
        self.assertEqual(self.store.remember('验证方法', auto['content'], kind=auto['kind']), disabled)
        self.assertEqual(self.store.before_call('测试方式')['memory_ids'], [])
        manual = self.store.save_user('报告格式', '用表格。', kind='preference')
        self.assertEqual(
            self.store.remember('表格样式', manual['content'], kind=manual['kind']), manual,
        )
        edited = self.store.save_user('更新报告格式', '用列表。', kind='preference', memory_id=manual['id'])
        self.assertEqual(edited['id'], manual['id'])
        self.assertEqual(edited['content'], '用列表。')
        project = self.store.remember('项目测试', auto['content'], kind=auto['kind'],
                                      scope='project', workspace=self.root)
        self.assertNotEqual(project['id'], auto['id'])
        other_kind = self.store.remember('测试笔记', auto['content'], kind='note')
        self.assertNotEqual(other_kind['id'], auto['id'])
        self.assertCountEqual([item['id'] for item in self.store.list(workspace=self.root)],
                              [auto['id'], manual['id'], project['id'], other_kind['id']])

    def test_project_scope_uses_canonical_path_and_agent_id(self):
        first, second = self.root / 'first', self.root / 'second'
        first.mkdir()
        second.mkdir()
        home = self.store.save_user('构建状态', '甲项目的构建命令。', scope='project', workspace=first)
        other = self.store.remember('构建状态', '乙项目的构建命令。', scope='project', workspace=second)
        separate = self.store.remember('构建状态', '另一个助手的构建命令。', agent_id='other')
        for workspace, expected in ((first / '.', [home['id']]), (second, [other['id']]), ('', [])):
            with self.subTest(workspace=workspace):
                self.assertEqual(self.store.before_call('构建', workspace=workspace)['memory_ids'], expected)
                self.assertEqual([item['id'] for item in self.store.list(workspace=workspace)], expected)
        self.assertEqual(self.store.before_call('构建', agent_id='OTHER', workspace=first)['memory_ids'],
                         [separate['id']])
        with self.assertRaises(ValueError):
            self.store.remember('不能全局化', '尝试跨助手。', scope='global')
        with self.assertRaises(ValueError):
            self.store.remember('缺少项目', '没有工作区。', scope='project')

    def test_project_experience_lookup_matches_the_exact_verified_source_and_workspace(self):
        first, second = self.root / 'first', self.root / 'second'
        first.mkdir()
        second.mkdir()
        source = {'agent_id': 'Writer', 'workspace': first, 'session_id': 'session', 'reply_id': 7}
        original, saved = self.store.save_project_experience('同名做法', '更早核验的原记录。', **source)
        self.assertTrue(saved)
        self.assertEqual(original['id'], hashlib.sha256(b'["writer", "session", "7"]').hexdigest())
        later_source = {**source, 'reply_id': 8}
        later, saved = self.store.save_project_experience('同名做法', '后来核验的独立记录。', **later_source)
        self.assertTrue(saved)
        shared = self.store.remember_shared_experience('原话', '一般回答', agent_id='writer',
                                                     session_id='session', turn_key=9, workspace=first)
        self.assertEqual(shared['kind'], 'experience')

        reopened = AgentMemoryStore(self.root)
        self.assertEqual(reopened.project_experience(**{**source, 'agent_id': 'WRITER', 'workspace': first / '.'}),
                         original)
        self.assertEqual(reopened.project_experience(**later_source), later)
        for changes in ({'workspace': second}, {'workspace': ''}, {'agent_id': 'reviewer'},
                        {'session_id': 'different'}, {'reply_id': 9}, {'reply_id': True}):
            with self.subTest(changes=changes):
                self.assertIsNone(reopened.project_experience(**{**source, **changes}))

        legacy = original['evidence'].split('\n保存时间（UTC）：', 1)[0]
        with closing(sqlite3.connect(reopened.path)) as db, db:
            db.execute('UPDATE memories SET evidence=? WHERE id=?', (legacy, original['id']))
        self.assertEqual(reopened.project_experience(**source)['evidence'], legacy)
        with closing(sqlite3.connect(reopened.path)) as db, db:
            db.execute('UPDATE memories SET evidence=? WHERE id=?', (legacy + '-mismatched', original['id']))
        self.assertIsNone(reopened.project_experience(**source))
        self.assertEqual(reopened.project_experience(**later_source), later)

    def test_pending_disabled_and_deleted_entries_are_not_retrieved(self):
        phrase = '留给删除核对的独特原文'
        pending = self.store.remember('测试流程', phrase, pending=True, evidence='chat-1 / run-2')
        identity = pending['id']
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(pending['evidence'], 'chat-1 / run-2')
        self.assertEqual(self.store.before_call('测试流程')['memory_ids'], [])
        self.store.set_status(identity, 'active')
        self.assertEqual(self.store.before_call('测试流程')['memory_ids'], [identity])
        self.store.set_status(identity, 'disabled')
        self.assertEqual(self.store.list(include_disabled=False), [])
        self.assertEqual(self.store.remember('测试流程', '自动重新开启')['status'], 'disabled')
        self.assertEqual(self.store.before_call('测试流程')['memory_ids'], [])
        self.store.delete(identity)
        self.assertEqual(self.store.list(), [])
        with self.assertRaises(ValueError):
            self.store.get(identity)
        self.assertNotIn(phrase.encode('utf-8'), self.store.path.read_bytes())
        db = sqlite3.connect(self.store.path)
        try:
            dump = '\n'.join(db.iterdump())
        finally:
            db.close()
        self.assertIn('deleted', dump)
        self.assertNotIn('测试流程', dump)
        self.assertNotIn('chat-1 / run-2', dump)

    def test_context_uses_utf8_budget_without_splitting_characters(self):
        for index in range(5):
            self.store.save_user(f'喜欢的语言 {index}', '优先用简体中文表达。' * 100, kind='preference')
        for budget in (0, 64, 201, 301, 1000, 1800):
            with self.subTest(budget=budget):
                result = self.store.before_call('你好', budget=budget)
                self.assertLessEqual(len(result['context'].encode('utf-8')), budget)
                self.assertNotIn('\ufffd', result['context'])
                if budget >= 201:
                    self.assertTrue(result['memory_ids'])

    def test_automatic_entries_deduplicate_under_concurrent_writes(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            records = list(pool.map(
                lambda index: self.store.remember('ＢＵＩＬＤ  日志', f'构建结果 {index}', evidence=f'run-{index}'),
                range(24),
            ))
        ids = {row['id'] for row in records}
        self.assertEqual(len(ids), 1)
        saved = self.store.list()
        self.assertEqual(len(saved), 1)
        repeated = self.store.remember('build 日志', saved[0]['content'])
        self.assertEqual(repeated['id'], saved[0]['id'])
        self.assertEqual(len(self.store.list()), 1)

    def test_rejects_obvious_credentials_without_blocking_normal_preferences(self):
        for sensitive in ('sk-proj-' + 'z' * 30, 'ghp_' + 'a' * 30,
                          '-----BEGIN OPENSSH PRIVATE KEY-----',
                          'OPENAI_API_KEY=' + 'b' * 32,
                          'Authorization: Bearer ' + 'c' * 32):
            with self.subTest(sensitive=sensitive), self.assertRaises(ValueError):
                self.store.save_user('配置习惯', sensitive)
        with self.assertRaises(ValueError):
            self.store.remember('记录', '正常文本', evidence='secret_key: ' + 'd' * 40)
        lone = self.store.save_user('保护密钥', '不要把 API 密钥发到项目聊天室。', kind='preference')
        self.assertEqual(self.store.before_call('聊天')['memory_ids'], [lone['id']])


if __name__ == '__main__':
    unittest.main()
