"""AI profiles, migration of old conversations, and per-AI draft persistence."""

import sqlite3
import tempfile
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
        self.assertEqual(sessions.messages('old'), [{'role': 'user', 'content': '历史消息'}])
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
