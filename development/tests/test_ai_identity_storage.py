"""AI profiles, migration of old conversations, and per-AI draft persistence."""

import sqlite3
import tempfile
from threading import Event
import unittest
from pathlib import Path
from uuid import UUID

from app_state import ACTIVE_DRAFT_SESSION, DEFAULT_AI_ID, Sessions


class AIIdentityStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_legacy_database_migrates_once_and_keeps_existing_content(self):
        db = sqlite3.connect(self.root / 'conversations.sqlite3')
        try:
            db.executescript('''
                CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT, updated TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT);
                CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE conversation_drafts(
                    draft_key TEXT PRIMARY KEY NOT NULL,
                    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
                    text TEXT NOT NULL, image_path TEXT, skill_file TEXT, skill_id TEXT);
                INSERT INTO sessions VALUES('old', '历史会话', '2026-01-01');
                INSERT INTO messages VALUES(7, 'old', 'user', '历史消息');
                INSERT INTO settings VALUES('font', '"大"');
                INSERT INTO conversation_drafts VALUES('', NULL, '新会话草稿', NULL, NULL, NULL);
                INSERT INTO conversation_drafts VALUES('old', 'old', '历史草稿', 'image.png', NULL, NULL);
            ''')
        finally:
            db.close()

        sessions = Sessions(self.root)
        default = sessions.ai_profile()
        self.assertEqual((default['id'], default['name'], default['description']), ('freeai', 'Free AI', ''))
        self.assertEqual(default['created'], default['updated'])
        self.assertEqual(sessions.session_agent('old'), DEFAULT_AI_ID)
        self.assertEqual(sessions.recent(DEFAULT_AI_ID), [('old', '历史会话')])
        self.assertEqual(sessions.sidebar_rows(DEFAULT_AI_ID), [('old', '历史会话', '', False)])
        self.assertEqual(sessions.activity_rows(DEFAULT_AI_ID), [('old', '历史会话', '', False, '2026-01-01', '历史消息')])
        self.assertEqual(sessions.messages('old'), [{'role': 'user', 'content': '历史消息'}])
        self.assertEqual(sessions.search_conversations(DEFAULT_AI_ID, '历史消息'), [{
            'session_id': 'old', 'title': '历史会话', 'workspace': '', 'message_index': 0,
            'role': 'user', 'excerpt': '历史消息', 'archived': False,
        }])
        self.assertEqual(sessions.get('font'), '大')
        self.assertEqual(sessions.draft(None), ('新会话草稿', None, None, None))
        self.assertEqual(sessions.draft('old'), ('历史草稿', 'image.png', None, None))

        extra = sessions.create_ai('写作')
        extra_session = sessions.create(extra['id'])
        reopened = Sessions(self.root)
        self.assertEqual(reopened.ai_profiles(), [default, extra])
        self.assertEqual(reopened.session_agent('old'), DEFAULT_AI_ID)
        self.assertEqual(reopened.session_agent(extra_session), extra['id'])
        self.assertEqual(reopened.append('old', 'assistant', '接续回复'), 8)
        reopened.rename_session('old', '旧对话改名')
        reopened.set_session_archived('old', True)
        self.assertEqual(sessions.archived_rows(DEFAULT_AI_ID), [('old', '旧对话改名', '', False)])
        self.assertEqual(sessions.draft('old'), ('历史草稿', 'image.png', None, None))

    def test_same_named_profiles_have_distinct_ids_and_filtered_conversations(self):
        sessions = Sessions(self.root)
        first = sessions.create_ai('研究助手', '查阅资料')
        second = sessions.create_ai('研究助手')
        self.assertEqual(UUID(first['id']).version, 4)
        self.assertNotEqual(first['id'], second['id'])

        default_chat = sessions.create()
        first_chat = sessions.create(first['id'])
        second_chat = sessions.create(second['id'])
        sessions.append(first_chat, 'user', '第一位的对话')
        sessions.append(second_chat, 'user', '第二位的对话')
        self.assertCountEqual(sessions.recent(), [
            (default_chat, '新的对话'), (first_chat, '第一位的对话'), (second_chat, '第二位的对话'),
        ])
        self.assertEqual(sessions.recent(first['id']), [(first_chat, '第一位的对话')])
        self.assertEqual(sessions.recent(second['id']), [(second_chat, '第二位的对话')])

        renamed = sessions.update_ai(first['id'], ' 资料整理 ', '整理笔记')
        updated_default = sessions.update_ai(DEFAULT_AI_ID, '自定义 Free AI', '')
        self.assertEqual(renamed['id'], first['id'])
        self.assertEqual(renamed['created'], first['created'])
        self.assertEqual((renamed['name'], renamed['description']), ('资料整理', '整理笔记'))
        reopened = Sessions(self.root)
        default, *profiles = reopened.ai_profiles()
        self.assertEqual(default, updated_default)
        self.assertCountEqual(profiles, [renamed, second])
        self.assertEqual(reopened.session_agent(first_chat), first['id'])
        self.assertEqual(reopened.session_agent(second_chat), second['id'])
        self.assertEqual(reopened.session_agent(default_chat), DEFAULT_AI_ID)

    def test_pinned_sidebar_keeps_older_chats_visible_for_their_owner(self):
        sessions = Sessions(self.root)
        owner = sessions.create_ai('写作')['id']
        older = sessions.create(owner)
        sessions.append(older, 'user', '初稿')
        sessions.set_project_settings(older, {'workspace': 'D:/初稿'})
        with sessions.connect() as db:
            db.execute('UPDATE sessions SET updated=? WHERE id=?', ('2026-01-01', older))
        for _ in range(50):
            sessions.create(owner)

        self.assertNotIn(older, [row[0] for row in sessions.sidebar_rows(owner)])
        self.assertEqual(sessions.sidebar_rows(owner, active_id=older)[-1], (older, '初稿', 'D:/初稿', False))
        active = sessions.activity_rows(owner, active_id=older)
        self.assertEqual([row[:4] for row in active], sessions.sidebar_rows(owner, active_id=older))
        self.assertEqual(active[-1], (older, '初稿', 'D:/初稿', False, '2026-01-01', '初稿'))
        self.assertNotIn(older, [row[0] for row in sessions.activity_rows(owner)])
        with self.assertRaises(ValueError):
            sessions.set_session_pinned(older, True)
        sessions.set_session_pinned(older, True, agent_id=owner)
        reopened = Sessions(self.root)
        self.assertEqual(reopened.sidebar_rows(owner)[-1], (older, '初稿', 'D:/初稿', True))
        self.assertEqual(reopened.activity_rows(owner)[-1], (older, '初稿', 'D:/初稿', True, '2026-01-01', '初稿'))
        self.assertEqual(reopened.sidebar_rows(DEFAULT_AI_ID, active_id=older), [])
        self.assertEqual(reopened.activity_rows(DEFAULT_AI_ID, active_id=older), [])

        reopened.set_session_pinned(older, False, agent_id=owner)
        self.assertNotIn(older, [row[0] for row in sessions.sidebar_rows(owner)])

    def test_activity_uses_the_latest_meaningful_sent_message(self):
        sessions = Sessions(self.root)
        chat, draft_only = sessions.create(), sessions.create()
        workspace = 'D:/查看活动'
        sessions.set_project_settings(chat, {'workspace': workspace})
        sessions.append(chat, 'user', '\u3000\t核对发布\r\n\t当前版本　 信息  ')
        sessions.rename_session(chat, '发布记录')

        def excerpt(identity):
            return next(row[-1] for row in sessions.activity_rows(DEFAULT_AI_ID) if row[0] == identity)

        for placeholder in ('任务执行中。', '项目任务执行中。'):
            index = sessions.append_project_reply(chat, {'status': 'running', 'answer': placeholder}, workspace, '')
            self.assertEqual(excerpt(chat), '核对发布 当前版本 信息')

        sessions.append(chat, 'assistant', '\r\n \u3000\t\u00a0')
        self.assertEqual(excerpt(chat), '核对发布 当前版本 信息')
        sessions.update_project_reply(chat, index, {'status': 'completed', 'answer': '  ' + '结果' * 200}, workspace, '')
        row = next(row for row in sessions.activity_rows(DEFAULT_AI_ID) if row[0] == chat)
        self.assertEqual(row[:4], (chat, '发布记录', workspace, False))
        self.assertTrue(row[4].endswith('+00:00'))
        self.assertEqual(row[5], '结果' * 79 + '结…')

        sessions.save_draft(draft_only, '尚在排队的补充')
        sessions.enqueue_followup(draft_only, '尚在排队的补充')
        sessions.save_draft(draft_only, '最新的输入草稿')
        self.assertEqual(excerpt(draft_only), '')
        sessions.append(chat, 'user', '任务执行中。')
        self.assertEqual(excerpt(chat), '任务执行中。')

    def test_archive_keeps_the_chat_draft_project_and_pin_for_its_owner(self):
        sessions = Sessions(self.root)
        owner = sessions.create_ai('资料整理')['id']
        chat = sessions.create(owner)
        sessions.append(chat, 'user', '查发布记录')
        sessions.append(chat, 'assistant', '原答案保留')
        sessions.set_project_settings(chat, {'workspace': 'D:/发布记录'})
        sessions.save_draft(chat, '未发送的补充', 'attachment.png', agent_id=owner)
        sessions.set_session_pinned(chat, True, agent_id=owner)

        for invalid in (True, False, 'true', 1):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                sessions.set_session_archived(chat, invalid)
        with self.assertRaises(ValueError):
            sessions.set_session_archived(chat, 1, agent_id=owner)
        sessions.set_session_archived(chat, True, agent_id=owner)
        reopened = Sessions(self.root)
        self.assertEqual(reopened.archived_rows(DEFAULT_AI_ID, active_id=chat), [])
        self.assertEqual(reopened.search_conversations(DEFAULT_AI_ID, '原答案'), [])
        self.assertEqual(reopened.sidebar_rows(owner, active_id=chat), [])
        self.assertEqual(reopened.activity_rows(owner, active_id=chat), [])
        self.assertEqual(reopened.recent(owner), [])
        self.assertEqual(reopened.recent(), [])
        self.assertEqual(reopened.archived_rows(owner), [(chat, '查发布记录', 'D:/发布记录', True)])
        result, = reopened.search_conversations(owner, '原答案')
        self.assertTrue(result['archived'])
        self.assertEqual(result['message_index'], 1)
        self.assertEqual(reopened.draft(chat, agent_id=owner), ('未发送的补充', 'attachment.png', None, None))
        reopened.set_session_archived(chat, False, agent_id=owner)
        self.assertEqual(reopened.archived_rows(owner), [])
        self.assertEqual(reopened.sidebar_rows(owner), [(chat, '查发布记录', 'D:/发布记录', True)])
        self.assertFalse(reopened.search_conversations(owner, '原答案')[0]['archived'])

    def test_restoring_an_old_chat_returns_it_to_the_recent_list(self):
        sessions = Sessions(self.root)
        older = sessions.create()
        sessions.append(older, 'user', '早期记录')
        sessions.set_session_archived(older, True)
        with sessions.connect() as db:
            earlier = '2000-01-01'
            db.execute('UPDATE sessions SET updated=? WHERE id=?', (earlier, older))
            db.execute('UPDATE session_archives SET archived=? WHERE session_id=?', (earlier, older))
        for _ in range(50):
            sessions.set_session_archived(sessions.create(), True)
            sessions.create()

        archives = sessions.archived_rows(DEFAULT_AI_ID)
        self.assertEqual(len(archives), 50)
        self.assertNotIn(older, [row[0] for row in archives])
        self.assertEqual(sessions.archived_rows(DEFAULT_AI_ID, active_id=older)[-1], (older, '早期记录', '', False))
        self.assertNotIn(older, [row[0] for row in sessions.sidebar_rows(DEFAULT_AI_ID)])
        sessions.set_session_archived(older, False)
        self.assertEqual(sessions.sidebar_rows(DEFAULT_AI_ID)[0], (older, '早期记录', '', False))
        self.assertNotIn(older, [row[0] for row in sessions.archived_rows(DEFAULT_AI_ID, active_id=older)])

    def test_rename_preserves_order_and_a_manual_placeholder_title(self):
        sessions = Sessions(self.root)
        owner = sessions.create_ai('写作')['id']
        older = sessions.create(owner)
        sessions.append(older, 'user', '已有会话')
        newest = sessions.create(owner)
        with sessions.connect() as db:
            db.execute('UPDATE sessions SET updated=? WHERE id=?', ('2000-01-01', older))
        for invalid in ('', '  ', '字' * 81, '标题\n', '标\x00题', '标\u2028题', None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                sessions.rename_session(older, invalid, agent_id=owner)
        with self.assertRaises(ValueError):
            sessions.rename_session(older, '其他 AI 的标题')
        sessions.rename_session(older, '  已重命名 📝  ', agent_id=owner)
        self.assertEqual(sessions.recent(owner)[-1], (older, '已重命名 📝'))
        self.assertEqual(sessions.recent(owner)[0][0], newest)
        sessions.rename_session(older, '新的对话', agent_id=owner)
        reopened = Sessions(self.root)
        reopened.append(older, 'user', '继续说话')
        self.assertEqual(reopened.recent(owner)[0], (older, '新的对话'))
        reopened.append(newest, 'user', '自动提取标题')
        self.assertEqual(reopened.recent(owner)[0], (newest, '自动提取标题'))

    def test_new_chat_drafts_are_isolated_and_cleared_when_sent(self):
        sessions = Sessions(self.root)
        first = sessions.create_ai('写作')['id']
        second = sessions.create_ai('审阅')['id']
        chat = sessions.create(first)
        sessions.save_draft(None, '默认草稿')
        sessions.save_draft(None, '写作草稿', 'image.png', agent_id=first)
        sessions.save_draft(None, '审阅草稿', agent_id=second)

        reopened = Sessions(self.root)
        self.assertEqual(reopened.draft(None, agent_id=first), ('写作草稿', 'image.png', None, None))
        with reopened.connect() as db:
            self.assertEqual(db.execute('SELECT session_id FROM conversation_drafts').fetchall(), [(None,)] * 3)
        reopened.append(chat, 'user', '写作消息', draft_from=None, draft_agent_id=first)
        self.assertEqual(sessions.draft(None, agent_id=first), ('', None, None, None))
        self.assertEqual(sessions.draft(None, agent_id=second)[0], '审阅草稿')
        self.assertEqual(sessions.draft(None)[0], '默认草稿')
        self.assertEqual(sessions.get(ACTIVE_DRAFT_SESSION), chat)

    def test_search_reaches_old_chats_and_keeps_match_indices_and_ai_scope(self):
        sessions = Sessions(self.root)
        owner = sessions.create_ai('写作')['id']
        older = sessions.create(owner)
        sessions.append(older, 'user', '记录评审')
        other = sessions.create()
        sessions.append(other, 'user', '测试_100%HTTP')
        sessions.append(older, 'assistant', '曾经的测试_100%HTTP')
        sessions.append(older, 'user', '前' * 200 + '\n当前测试_100%HTTP\n' + '后' * 200)
        sessions.append(older, 'assistant', '公开回答', reasoning='隐藏推理名字', memory_notice='隐藏记忆名字')
        sessions.set_project_settings(older, {'workspace': r'D:\工程\评审'})
        sessions.save_draft(older, '未发出草稿', agent_id=owner)
        with sessions.connect() as db:
            db.execute('UPDATE sessions SET updated=? WHERE id=?', ('2026-01-01', older))
        for _ in range(50):
            sessions.create(owner)
        self.assertNotIn(older, [row[0] for row in sessions.sidebar_rows(owner)])

        result, = sessions.search_conversations(owner, ' 测试_100%http ')
        self.assertEqual((result['session_id'], result['title'], result['workspace'], result['message_index'],
                          result['role']), (older, '记录评审', r'D:\工程\评审', 2, 'user'))
        self.assertIn('当前测试_100%HTTP', result['excerpt'])
        self.assertTrue(result['excerpt'].startswith('…') and result['excerpt'].endswith('…'))
        self.assertLessEqual(len(result['excerpt']), 162)
        self.assertEqual(sessions.search_conversations(DEFAULT_AI_ID, '测试_100%http')[0]['session_id'], other)
        for missing in ('测试X100Yhttp', '隐藏', '未发出草稿'):
            self.assertEqual(sessions.search_conversations(owner, missing), [])

    def test_search_prioritizes_title_then_project_and_limits_results(self):
        sessions = Sessions(self.root)
        titled, project, message = (sessions.create() for _ in range(3))
        sessions.append(titled, 'user', '排班表')
        sessions.set_project_settings(project, {'workspace': r'D:\班表\代码'})
        sessions.append(message, 'user', '收到')
        sessions.append(message, 'assistant', '值班表已更新')

        matches = sessions.search_conversations(DEFAULT_AI_ID, '班表')
        self.assertEqual([row['session_id'] for row in matches], [titled, project, message])
        self.assertEqual(matches[1], {'session_id': project, 'title': '新的对话', 'workspace': r'D:\班表\代码',
                                      'message_index': None, 'role': '', 'excerpt': '', 'archived': False})
        self.assertEqual(sessions.search_conversations(DEFAULT_AI_ID, '班表', limit=1), matches[:1])
        self.assertEqual(sessions.search_conversations(DEFAULT_AI_ID, ' '), [])
        for bad_limit in (0, 51, True):
            with self.assertRaises(ValueError):
                sessions.search_conversations(DEFAULT_AI_ID, '班表', limit=bad_limit)
        with self.assertRaises(ValueError):
            sessions.search_conversations('missing', '班表')

    def test_search_can_be_interrupted_without_changing_the_database(self):
        sessions = Sessions(self.root)
        chat = sessions.create()
        with sessions.connect() as db:
            db.executemany('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',
                           ((chat, 'user', '内容') for _ in range(200)))
        cancelled = Event()
        cancelled.set()
        self.assertEqual(sessions.search_conversations(DEFAULT_AI_ID, '内容', cancel_event=cancelled), [])

        class _CancelOnProgress:
            polls = 0

            def is_set(self):
                self.polls += 1
                return self.polls > 1

        running = _CancelOnProgress()
        self.assertEqual(sessions.search_conversations(DEFAULT_AI_ID, '无匹配', cancel_event=running), [])
        self.assertGreater(running.polls, 1)
        self.assertEqual(sessions.search_conversations(DEFAULT_AI_ID, '内容')[0]['message_index'], 199)

    def test_another_window_can_keep_a_newer_draft_for_the_same_ai(self):
        first = Sessions(self.root)
        agent_id = first.create_ai('写作')['id']
        chat = first.create(agent_id)
        second = Sessions(self.root)
        for owner in (None, chat):
            with self.subTest(owner=owner):
                first.save_draft(owner, '旧草稿', agent_id=agent_id)
                second.save_draft(owner, '新草稿', agent_id=agent_id)
                first.append(chat, 'user', '已发送', draft_from=owner, draft_agent_id=agent_id)
                self.assertEqual(second.draft(owner, agent_id=agent_id)[0], '新草稿')
                second.append(chat, 'user', '新草稿', draft_from=owner, draft_agent_id=agent_id)
                self.assertEqual(first.draft(owner, agent_id=agent_id)[0], '')

    def test_unknown_ai_and_mismatched_drafts_are_rejected(self):
        sessions = Sessions(self.root)
        agent_id = sessions.create_ai('写作')['id']
        chat = sessions.create(agent_id)
        sessions.save_draft(chat, '保留草稿', agent_id=agent_id)

        invalid_operations = (
            (sessions.ai_profile, ('missing',), {}),
            (sessions.update_ai, ('missing', '写作', ''), {}),
            (sessions.create, ('missing',), {}),
            (sessions.recent, ('missing',), {}),
            (sessions.session_agent, ('missing',), {}),
            (sessions.draft, ('missing',), {'agent_id': agent_id}),
            (sessions.draft, (None,), {'agent_id': 'missing'}),
            (sessions.draft, (chat,), {}),
            (sessions.save_draft, (None, '另存'), {'agent_id': 'missing'}),
            (sessions.save_draft, (chat, ''), {'agent_id': DEFAULT_AI_ID}),
            (sessions.append, (chat, 'user', '不发送'), {'draft_from': None}),
            (sessions.append, (chat, 'user', '不发送'), {'draft_from': chat}),
        )
        for operation, args, kwargs in invalid_operations:
            with self.subTest(operation=operation.__name__, args=args, kwargs=kwargs), self.assertRaises(ValueError):
                operation(*args, **kwargs)
        self.assertEqual(sessions.messages(chat), [])
        self.assertEqual(sessions.draft(chat, agent_id=agent_id)[0], '保留草稿')
        self.assertEqual(sessions.recent(), [(chat, '新的对话')])

    def test_profile_text_limits_and_control_characters(self):
        sessions = Sessions(self.root)
        for name, description in ((None, ''), ('  ', ''), ('名' * 41, ''), ('名称\t', ''), ('名称\n', ''),
                                  ('名称', None), ('名称', '一' * 1001), ('名称', 'a\x00b'),
                                  ('名称', 'a\x85b'), ('名称', 'a\rb'), ('名称', 'a\ud800b')):
            with self.subTest(name=name, description=description), self.assertRaises(ValueError):
                sessions.create_ai(name, description)

        profile = sessions.create_ai('名' * 40, '一' * 1000)
        with self.assertRaises(ValueError):
            sessions.update_ai(profile['id'], '改名', '控制\x1b字符')
        self.assertEqual(sessions.ai_profile(profile['id']), profile)

        multiline = sessions.create_ai('名称', '第一行\r\n\t第二行')
        self.assertEqual(Sessions(self.root).ai_profile(multiline['id'])['description'], '第一行\n\t第二行')

    def test_memory_notice_can_be_attached_to_a_persisted_assistant_reply(self):
        sessions = Sessions(self.root)
        first = sessions.create()
        second = sessions.create(sessions.create_ai('记录')['id'])
        user = sessions.append(first, 'user', '请记录')
        reply = sessions.append(first, 'assistant', '执行结果', reasoning='过程')
        sessions.append(second, 'assistant', '另一条回复')

        sessions.set_memory_notice(first, reply, '第一次提示')
        sessions.set_memory_notice(first, reply, '已记录')
        for session_id, message_id in ((second, reply), (first, user), (first, reply + 100)):
            with self.subTest(session_id=session_id, message_id=message_id), self.assertRaises(ValueError):
                sessions.set_memory_notice(session_id, message_id, '错误的提示')

        reopened = Sessions(self.root)
        self.assertEqual(reopened.memory_notices(first), {1: '已记录'})
        self.assertEqual(reopened.memory_notices(second), {})
        self.assertEqual(reopened.messages(first)[1], {'role': 'assistant', 'content': '执行结果'})
        self.assertEqual(reopened.reasoning(first), {1: '过程'})
