"""Single-AI bundle migration with disposable conversations and memory databases."""

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from agent_memory import AgentMemoryStore
from ai_migration import (bundle_summary, collect_bundle, existing_import, import_bundle,
                          read_bundle, write_bundle)
from app_state import DEFAULT_AI_ID, Sessions
from memory_correction import apply_correction, correction_candidates, parse_correction
from project_agent import ProjectAgent
from shared_experience import experience_session_id


class AIMigrationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.now = datetime(2025, 1, 1, tzinfo=timezone.utc)
        self.source_sessions, self.source_memory = self.make_installation('source')
        self.target_sessions, self.target_memory = self.make_installation('target')
        self.profile = self.source_sessions.create_ai('天文助手', '整理观星记录\n保留英文星名')
        self.agent_id = self.profile['id']
        with self.source_sessions.connect() as db:
            db.execute('UPDATE profiles SET created=?, updated=? WHERE id=?', (
                '2023-04-05T06:07:08+00:00', '2024-05-06T07:08:09+00:00', self.agent_id,
            ))
        self.profile = self.source_sessions.ai_profile(self.agent_id)

    def make_installation(self, name):
        root = self.root / name
        return Sessions(root), AgentMemoryStore(root / 'agent', clock=lambda: self.now)

    def save_correction(self, *, workspace=None):
        scope = {'scope': 'project', 'workspace': workspace} if workspace else {}
        seed = self.source_memory.remember(
            '读书角名字', '读书角叫蓝芽731。', kind='fact', agent_id=self.agent_id,
            evidence='第一场对话的原始记录', **scope,
        )
        self.now += timedelta(days=1)
        middle = self.source_memory.save_user(
            seed['title'], '读书角叫纸鹤482。', kind='fact', agent_id=self.agent_id,
            memory_id=seed['id'], **scope,
        )
        self.now += timedelta(days=1)
        current = self.source_memory.save_user(
            middle['title'], '读书角叫云雀916。', kind='fact', agent_id=self.agent_id,
            memory_id=seed['id'], pinned=True, **scope,
        )
        return current

    def collect(self):
        return collect_bundle(self.source_sessions, self.source_memory, self.agent_id)

    def test_optional_project_check_survives_migration_as_historical_evidence(self):
        source_folder = self.root / 'Source Project'
        target_folder = self.root / 'Target Project'
        source_folder.mkdir()
        target_folder.mkdir()
        chat = self.source_sessions.create(self.agent_id)
        self.source_sessions.append(chat, 'user', '修复计算结果并运行检查')
        check = {'status': 'passed', 'returncode': 0, 'current': True, 'argv': ['python', '-m', 'unittest'],
                 'fingerprint_before': 'same', 'fingerprint_after': 'same', 'output': 'Ran 2 tests\nOK'}
        index = self.source_sessions.append_project_reply(
            chat, dict(answer='检查已通过。', run_dir=str(source_folder / 'run'), acceptance=check), str(source_folder), '')
        reply = self.source_sessions.project_experience_source(chat, index, self.agent_id)['reply_id']
        experience, _ = self.source_memory.save_project_experience(
            '复查方法', '做法：运行单元测试。', agent_id=self.agent_id, workspace=str(source_folder),
            session_id=chat, reply_id=reply)
        self.assertNotIn('project_checks', self.collect())

        bundle = collect_bundle(self.source_sessions, self.source_memory, self.agent_id, include_checks=True)
        self.assertEqual(bundle['project_checks'], [dict(session=chat, reply=str(reply), command='python -m unittest',
                                                        returncode=0, output='Ran 2 tests\nOK')])
        path = self.root / 'with-evidence.freeai.json'
        write_bundle(path, bundle)
        bundle = read_bundle(path)
        bad = deepcopy(bundle)
        bad['project_checks'][0]['reply'] = str(reply + 1)
        with self.assertRaises(ValueError):
            import_bundle(self.target_sessions, self.target_memory, bad)
        imported = import_bundle(self.target_sessions, self.target_memory, bundle,
                                 project_folders={experience['workspace']: str(target_folder)})
        restored_chat, restored_ai = imported['session_id'], imported['ai_id']
        reexport = collect_bundle(self.target_sessions, self.target_memory, restored_ai, include_checks=True)
        receipt, = reexport['project_checks']
        self.assertEqual(receipt['session'], restored_chat)
        self.assertEqual(self.target_sessions.imported_project_check(restored_chat, int(receipt['reply']), restored_ai),
                         {'command': 'python -m unittest', 'output': 'Ran 2 tests\nOK'})
        self.assertIsNone(self.target_sessions.imported_project_check(restored_chat, int(receipt['reply']), DEFAULT_AI_ID))
        self.assertEqual(self.target_sessions.project_runs(restored_chat), [])

    def test_renamed_archived_chat_still_travels_with_identity(self):
        original = self.source_sessions.create(self.agent_id)
        self.source_sessions.append(original, 'user', '保留这条旧对话')
        self.source_sessions.rename_session(original, '观星复核记录', agent_id=self.agent_id)
        self.source_sessions.set_session_archived(original, True, agent_id=self.agent_id)

        result = import_bundle(self.target_sessions, self.target_memory, self.collect())
        restored, = self.target_sessions.recent(result['ai_id'])
        self.assertEqual(restored, (result['session_id'], '观星复核记录'))
        self.assertEqual(self.target_sessions.messages(restored[0]), self.source_sessions.messages(original))
        self.assertEqual(self.target_sessions.archived_rows(result['ai_id']), [])

    def target_rows(self):
        with self.target_sessions.connect() as sessions, closing(sqlite3.connect(self.target_memory.path)) as memory:
            conversation_tables = ('profiles', 'sessions', 'session_identity', 'messages', 'settings')
            memory_tables = ('memories', 'memory_revisions', 'memory_audit')
            return {
                table: db.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall()
                for db, tables in ((sessions, conversation_tables), (memory, memory_tables))
                for table in tables
            }

    def test_round_trip_preserves_selected_profile_chat_and_memory_history(self):
        first = self.source_sessions.create(self.agent_id)
        self.source_sessions.append(first, 'user', '我们一起讨论了观星日志。')
        reply = self.source_sessions.append(first, 'assistant', '可以用光谱区分目标。')
        latest = self.source_sessions.create(self.agent_id)
        self.source_sessions.append(latest, 'user', '整理周末星图')
        with self.source_sessions.connect() as db:
            db.execute('UPDATE sessions SET updated=? WHERE id=?', ('2025-01-01T00:00:00+00:00', first))
            db.execute('UPDATE sessions SET updated=? WHERE id=?', ('2025-01-02T00:00:00+00:00', latest))
        self.source_sessions.set('client_ai_session:' + self.agent_id, first)

        archived = self.source_memory.remember('过去的排列规则', '较早的档案项目。', agent_id=self.agent_id)
        self.now += timedelta(days=120)
        self.assertEqual(self.source_memory.maintain(agent_id=self.agent_id), {'archived': 1})
        disabled = self.source_memory.save_user('禁用的规则', '待检查的条目。', agent_id=self.agent_id)
        disabled = self.source_memory.set_status(disabled['id'], 'disabled')
        experience = self.source_memory.remember_shared_experience(
            '我们一起讨论了观星日志。', '可以用光谱区分目标。',
            agent_id=self.agent_id, session_id=first, turn_key=reply,
        )
        experience = self.source_memory.verify(experience['id'])
        current = self.save_correction()
        target_chat = self.target_sessions.create()
        for index in range(4):
            self.target_sessions.append(target_chat, 'user', f'目标端已有消息 {index}')

        path = self.root / 'profile.freeai'
        bundle = self.collect()
        write_bundle(path, bundle)
        bundle = read_bundle(path)
        self.assertEqual(bundle_summary(bundle), {
            'name': self.profile['name'], 'created': self.profile['created'],
            'chats': 2, 'messages': 3, 'memories': 4, 'experiences': 1, 'revisions': 2, 'projects': [],
        })
        self.assertIsNone(existing_import(self.target_sessions, bundle))

        result = import_bundle(self.target_sessions, self.target_memory, bundle)
        self.assertFalse(result['already_imported'])
        imported_id, imported_first = result['ai_id'], result['session_id']
        self.assertNotEqual(imported_first, first)
        sessions, memory = self.make_installation('target')
        self.assertEqual(sessions.ai_profile(imported_id), dict(self.profile, id=imported_id))
        self.assertEqual(sessions.get('client_ai_session:' + imported_id), imported_first)
        self.assertEqual(sessions.session_agent(imported_first), imported_id)
        self.assertEqual(sessions.messages(imported_first), self.source_sessions.messages(first))
        (imported_latest, latest_title), (last_selected, first_title) = sessions.recent(imported_id)
        self.assertEqual((latest_title, last_selected, first_title), ('整理周末星图', imported_first, '我们一起讨论了观星日志。'))
        self.assertNotEqual(imported_latest, latest)
        self.assertEqual(sessions.messages(imported_latest), self.source_sessions.messages(latest))

        by_title = {row['title']: row for row in memory.list(agent_id=imported_id)}
        self.assertCountEqual(by_title, [row['title'] for row in (archived, disabled, experience, current)])
        self.assertTrue(by_title[archived['title']]['archived'])
        self.assertEqual(by_title[disabled['title']]['status'], 'disabled')
        imported_experience = by_title[experience['title']]
        self.assertTrue(imported_experience['verified'])
        self.assertEqual(imported_experience['content'], experience['content'])
        self.assertEqual(imported_experience['created'], experience['created'])
        self.assertEqual(experience_session_id(imported_experience), imported_first)
        with sessions.connect() as db:
            imported_reply, = db.execute('SELECT id FROM messages WHERE session_id=? AND role=?',
                                         (imported_first, 'assistant')).fetchone()
        self.assertNotEqual(imported_reply, reply)
        self.assertIn(f' · 回复 {imported_reply}\n', imported_experience['evidence'])
        self.assertEqual(memory.remember_shared_experience(
            '我们一起讨论了观星日志。', '可以用光谱区分目标。', agent_id=imported_id,
            session_id=imported_first, turn_key=imported_reply,
        ), imported_experience)
        imported_current = by_title[current['title']]
        self.assertTrue(imported_current['pinned'])
        self.assertEqual(memory.revisions(imported_current['id'], agent_id=imported_id),
                         self.source_memory.revisions(current['id'], agent_id=self.agent_id))
        self.assertEqual(memory.revisions(imported_current['id'], agent_id=DEFAULT_AI_ID), [])
        recall = memory.preview_call('读书角名字是什么？', agent_id=imported_id)['context']
        self.assertIn('云雀916', recall)
        self.assertNotIn('蓝芽731', recall)
        self.assertNotIn('纸鹤482', recall)

        model = Mock(supports_reasoning_callback=False, max_output_tokens=512)
        model.complete_tools.return_value = {'role': 'assistant', 'content': '可以继续。', 'tool_calls': []}
        question = '我们现在怎么称呼读书角？'
        runner = ProjectAgent(self.root, model, runs_root=self.root / 'runs', capability_mode='assistant',
                              personal_memory=memory, agent_id=imported_id, ai_identity=sessions.ai_profile(imported_id),
                              write_memory=False, approve_command=lambda _: False)
        self.assertEqual(runner.run(question, history=sessions.messages(imported_first))['status'], 'completed')
        messages = model.complete_tools.call_args.args[0]
        self.assertEqual(messages[1:-1], self.source_sessions.messages(first))
        self.assertEqual(messages[-1], {'role': 'user', 'content': question})
        self.assertIn('云雀916', messages[0]['content'])
        self.assertNotIn('蓝芽731', messages[0]['content'])
        self.assertNotIn('纸鹤482', messages[0]['content'])

    def test_chat_corrected_experience_keeps_its_source_and_current_version_after_transfer(self):
        sessions, memory, agent_id = self.source_sessions, self.source_memory, self.agent_id
        original = '我们给读书角取名为蓝芽731。'
        answer = '好，定下来了。'
        first = sessions.create(agent_id)
        sessions.append(first, 'user', original)
        reply = sessions.append(first, 'assistant', answer)
        experience = memory.remember_shared_experience(original, answer, agent_id=agent_id,
                                                       session_id=first, turn_key=reply)
        # A different record may use the visible title chosen for the corrected experience.
        memory.save_user('读书角的名字', '这里存放读书角的候选清单。', agent_id=agent_id)
        message = '读书角现在叫云雀916，以后就这么叫。'
        correction = parse_correction(message)
        choices = correction_candidates(memory, correction, agent_id=agent_id)
        self.assertEqual(len(choices), 2)
        selected = next(row for row in choices if row['id'] == experience['id'])
        receipt = apply_correction(memory, correction, selected, agent_id=agent_id, message=message)
        self.assertNotIn('蓝芽731', receipt['after']['title'])
        sessions.append(first, 'user', message)
        sessions.append(first, 'assistant', receipt['after']['content'])
        sessions.set('client_ai_session:' + agent_id, first)
        existing = self.target_sessions.create()
        self.target_sessions.append(existing, 'user', '已有对话。')

        path = self.root / 'corrected.freeai.json'
        write_bundle(path, self.collect())
        imported = import_bundle(self.target_sessions, self.target_memory, read_bundle(path))
        sessions, memory, agent_id = self.target_sessions, self.target_memory, imported['ai_id']
        imported_chat = imported['session_id']
        self.assertNotEqual(imported_chat, first)
        migrated_source = next(row for row in memory.list(agent_id=agent_id) if '云雀916' in row['content'])
        history, = memory.revisions(migrated_source['id'], agent_id=agent_id)
        self.assertIn('蓝芽731', history['content'])
        # Replaying the source turn must not resurrect its outdated current content.
        source_reply = history['evidence'].split(' · 回复 ', 1)[1].split('\n', 1)[0]
        self.assertIn(imported_chat, history['evidence'])
        self.assertNotEqual(int(source_reply), reply)
        self.assertIsNone(memory.remember_shared_experience(original, answer, agent_id=agent_id,
                                                           session_id=imported_chat, turn_key=source_reply))
        new_chat = sessions.create(agent_id)
        question = '我们现在怎么称呼读书角？'
        model = Mock(supports_reasoning_callback=False, max_output_tokens=512)
        model.complete_tools.return_value = {'role': 'assistant', 'content': '云雀916。', 'tool_calls': []}
        runner = ProjectAgent(self.root, model, runs_root=self.root / 'runs', capability_mode='assistant',
                              personal_memory=memory, agent_id=agent_id, ai_identity=sessions.ai_profile(agent_id),
                              write_memory=False, approve_command=lambda _: False)
        self.assertEqual(runner.run(question, history=sessions.messages(new_chat))['status'], 'completed')
        messages = model.complete_tools.call_args.args[0]
        self.assertEqual(messages[1:], [{'role': 'user', 'content': question}])
        self.assertIn('云雀916', messages[0]['content'])
        self.assertNotIn('蓝芽731', messages[0]['content'])

    def test_unrelated_data_and_local_files_are_excluded(self):
        selected = self.source_sessions.create(self.agent_id)
        self.source_sessions.append(selected, 'user', '携带这条文本')
        self.source_sessions.append(selected, 'assistant', '携带这条回答')
        self.source_sessions.set('client_ai_session:' + self.agent_id, selected)
        other = self.source_sessions.create_ai('OTHER_PROFILE_MARKER')['id']
        other_chat = self.source_sessions.create(other)
        self.source_sessions.append(other_chat, 'user', 'OTHER_CHAT_MARKER')
        self.source_sessions.set('font', 'SOURCE_SETTING_MARKER')
        self.source_sessions.set('client_active_ai', other)
        self.source_memory.save_user('另一位的笔记', 'OTHER_MEMORY_MARKER', agent_id=other)
        self.source_memory.save_user('全局数据', 'GLOBAL_MEMORY_MARKER', scope='global')
        attachment = self.root / 'source' / 'LOCAL_ATTACHMENT_MARKER.png'
        attachment.write_bytes(b'BINARY_ATTACHMENT_MARKER')
        self.source_sessions.save_draft(selected, 'DRAFT_MARKER', str(attachment), agent_id=self.agent_id)
        self.source_sessions.set_project_settings(selected, {'enabled': True, 'workspace': str(attachment.parent)})
        self.source_sessions.save_project_run(
            selected, 1, {'status': 'completed', 'run_dir': 'RUN_DIR_MARKER', 'csv_attachment': True},
            str(attachment.parent), 'RUN_ACTIVITY_MARKER',
        )
        self.target_sessions.set('font', 'destination setting')
        self.target_sessions.set('client_active_ai', DEFAULT_AI_ID)
        existing = self.target_memory.save_user('目标已有记录', '保留目标端记录。', scope='global')

        path = self.root / 'exclusions.freeai'
        write_bundle(path, self.collect())
        bundle = read_bundle(path)
        serialized = json.dumps(bundle, ensure_ascii=False)
        for marker in ('OTHER_PROFILE_MARKER', 'OTHER_CHAT_MARKER', 'OTHER_MEMORY_MARKER', 'GLOBAL_MEMORY_MARKER',
                       'SOURCE_SETTING_MARKER', 'DRAFT_MARKER', 'LOCAL_ATTACHMENT_MARKER',
                       'BINARY_ATTACHMENT_MARKER', 'RUN_DIR_MARKER', 'RUN_ACTIVITY_MARKER'):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, serialized)
        result = import_bundle(self.target_sessions, self.target_memory, bundle)
        imported_id, imported_chat = result['ai_id'], result['session_id']
        self.assertEqual(self.target_sessions.messages(imported_chat), self.source_sessions.messages(selected))
        self.assertEqual(self.target_sessions.draft(imported_chat, agent_id=imported_id), ('', None, None, None))
        self.assertEqual(self.target_sessions.project_settings(imported_chat), {})
        self.assertEqual(self.target_sessions.project_runs(imported_chat), [])
        self.assertEqual(self.target_sessions.get('font'), 'destination setting')
        self.assertEqual(self.target_sessions.get('client_active_ai'), DEFAULT_AI_ID)
        self.assertEqual(self.target_memory.list(agent_id=imported_id), [existing])
        self.assertFalse((self.root / 'target' / attachment.name).exists())

    def test_project_mapping_requires_exact_keys_and_distinct_existing_folders(self):
        from_north = self.root / 'source-north'
        from_south = self.root / 'source-south'
        to_north = self.root / 'target-north'
        to_south = self.root / 'target-south'
        for folder in (from_north, from_south, to_north, to_south):
            folder.mkdir()
        project_memory = self.save_correction(workspace=from_north)
        moved = self.source_memory.save_user('原本私有的规则', 'PRIVATE_REVISION_MARKER', agent_id=self.agent_id)
        self.source_memory.save_user('迁移后的项目规则', '公开项目规则。', scope='project', agent_id=self.agent_id,
                                     workspace=from_south, memory_id=moved['id'])
        south_memory = self.source_memory.save_user('南区记录', '南区约定为绿色标签。', scope='project',
                                                    agent_id=self.agent_id, workspace=from_south)
        north_key, south_key = project_memory['workspace'], south_memory['workspace']
        bundle = self.collect()
        self.assertNotIn('PRIVATE_REVISION_MARKER', json.dumps(bundle))
        self.assertCountEqual(bundle_summary(bundle)['projects'], [north_key, south_key])
        file_path = self.root / 'ordinary-file.txt'
        file_path.write_text('file', encoding='utf-8')
        baseline = self.target_rows()
        invalid = (
            {}, {north_key: to_north}, {north_key + ' ': to_north, south_key: to_south},
            {north_key: to_north, south_key: self.root / 'missing'},
            {north_key: to_north, south_key: file_path}, {north_key: to_north, south_key: to_north},
        )
        for mapping in invalid:
            with self.subTest(mapping=mapping), self.assertRaises((ValueError, OSError)):
                import_bundle(self.target_sessions, self.target_memory, bundle, project_folders=mapping)
            self.assertEqual(self.target_rows(), baseline)
            self.assertIsNone(existing_import(self.target_sessions, bundle))

        result = import_bundle(self.target_sessions, self.target_memory, bundle,
                               project_folders={north_key: to_north, south_key: to_south})
        imported_id = result['ai_id']
        self.assertIsNone(result['session_id'])
        self.assertEqual(self.target_memory.list(agent_id=imported_id), [])
        self.assertEqual(self.target_memory.list(agent_id=imported_id, workspace=from_north), [])
        north, = self.target_memory.list(agent_id=imported_id, workspace=to_north)
        south_rows = {row['title']: row['content'] for row in self.target_memory.list(
            agent_id=imported_id, workspace=to_south,
        )}
        self.assertEqual(set(south_rows), {south_memory['title'], '迁移后的项目规则'})
        south = south_rows[south_memory['title']]
        self.assertEqual((north['content'], south), (project_memory['content'], south_memory['content']))
        self.assertEqual(self.target_memory.revisions(north['id'], agent_id=imported_id, workspace=to_north),
                         self.source_memory.revisions(project_memory['id'], agent_id=self.agent_id,
                                                      workspace=from_north))
        self.assertEqual(self.target_memory.revisions(north['id'], agent_id=imported_id, workspace=from_north), [])
        self.assertEqual(import_bundle(self.target_sessions, self.target_memory, bundle),
                         dict(result, already_imported=True))

    def test_repeat_import_is_idempotent_and_preserves_conflicting_identity(self):
        source_chat = self.source_sessions.create(self.agent_id)
        self.source_sessions.append(source_chat, 'user', '源端会话')
        self.save_correction()
        bundle = self.collect()
        with self.target_sessions.connect() as db:
            db.execute('INSERT INTO profiles VALUES(?,?,?,?,?)', (
                self.agent_id, '目标端已有身份', '保留目标端描述', self.profile['created'], self.profile['updated'],
            ))
        original = self.target_sessions.ai_profile(self.agent_id)
        original_chat = self.target_sessions.create(self.agent_id)
        self.target_sessions.append(original_chat, 'user', '目标端会话')
        original_memory = self.target_memory.save_user('读书角名字', '目标端既有记忆。', agent_id=self.agent_id)

        first = import_bundle(self.target_sessions, self.target_memory, bundle)
        self.assertNotEqual(first['ai_id'], self.agent_id)
        self.assertEqual(self.target_sessions.ai_profile(self.agent_id), original)
        self.assertEqual(self.target_sessions.recent(self.agent_id), [(original_chat, '目标端会话')])
        self.assertEqual(self.target_memory.list(agent_id=self.agent_id), [original_memory])
        self.assertEqual(self.target_sessions.messages(first['session_id']), self.source_sessions.messages(source_chat))
        stable = self.target_rows()
        sessions, memory = self.make_installation('target')
        found = existing_import(sessions, bundle)
        self.assertEqual(found, dict(first, already_imported=True))
        self.assertEqual(import_bundle(sessions, memory, bundle), found)
        self.assertEqual(self.target_rows(), stable)

    def test_corrupt_and_unsupported_files_are_rejected(self):
        path = self.root / 'invalid.freeai'
        bundle = self.collect()
        for name, data in (
            ('non-UTF-8', b'\xff'), ('truncated JSON', b'{"format":'), ('array', b'[]'),
            ('unsupported version', json.dumps(dict(bundle, version=999)).encode()),
            ('boolean version', json.dumps(dict(bundle, version=True)).encode()),
            ('duplicate field', b'{"version": 1, ' + json.dumps(bundle).encode()[1:]),
            ('extra field', json.dumps(dict(bundle, settings={})).encode()),
            ('malformed chats', json.dumps(dict(bundle, chats=[{'messages': 'wrong type'}])).encode()),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                path.write_bytes(data)
                read_bundle(path)

    def test_a_failed_revision_write_rolls_back_both_databases(self):
        chat = self.source_sessions.create(self.agent_id)
        self.source_sessions.append(chat, 'user', '要保留的对话')
        self.save_correction()
        bundle = self.collect()
        with closing(sqlite3.connect(self.target_memory.path)) as db, db:
            db.execute('''CREATE TRIGGER reject_imported_revision BEFORE INSERT ON memory_revisions
                          BEGIN SELECT RAISE(ABORT, 'injected revision write failure'); END''')
        baseline = self.target_rows()
        with self.assertRaises((sqlite3.DatabaseError, ValueError, OSError)):
            import_bundle(self.target_sessions, self.target_memory, bundle)
        self.assertEqual(self.target_rows(), baseline)
        self.assertIsNone(existing_import(self.target_sessions, bundle))
        with closing(sqlite3.connect(self.target_memory.path)) as db, db:
            db.execute('DROP TRIGGER reject_imported_revision')
        result = import_bundle(self.target_sessions, self.target_memory, bundle)
        self.assertFalse(result['already_imported'])
        self.assertEqual(self.target_sessions.messages(result['session_id']), self.source_sessions.messages(chat))


if __name__ == '__main__':
    unittest.main()
