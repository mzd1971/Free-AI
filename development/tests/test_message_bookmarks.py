"""Persistence, ownership and search checks for conversation message bookmarks."""
from pathlib import Path
import tempfile
from threading import Event
import unittest

from app_state import CONVERSATION_QUERY_LIMIT, DEFAULT_AI_ID, Sessions


class MessageBookmarkTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.sessions = Sessions(directory)
        self.owner = self.sessions.create_ai('书签测试')['id']
        self.session = self.sessions.create(self.owner)

    def test_message_action_state_uses_saved_order_and_current_bookmark(self):
        self.sessions.append(self.session, 'user', '相同的文字')
        with self.sessions.connect() as db:
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)', (self.session, 'tool', '隐藏'))
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)', (self.session, 'assistant', b'bytes'))
        self.sessions.append(self.session, 'assistant', '相同的文字')
        reopened = Sessions(self.sessions.path.parent)
        reopened.set_message_bookmarked(self.owner, self.session, 3, bookmarked=True)

        def state(index):
            return self.sessions.message_action_state(self.owner, self.session, index, message_count=4)

        self.assertEqual(state(0), ('user', '相同的文字', False))
        self.assertIsNone(state(1))
        self.assertIsNone(state(2))
        self.assertEqual(state(3), ('assistant', '相同的文字', True))
        self.assertIs(state(3)[2], True)
        reopened.set_message_bookmarked(self.owner, self.session, 3, bookmarked=False)
        self.assertEqual(state(3), ('assistant', '相同的文字', False))

    def test_message_action_state_rejects_unsaved_stale_foreign_and_invalid_rows(self):
        self.sessions.append(self.session, 'user', '已保存的提问')
        state = self.sessions.message_action_state
        self.assertEqual(state(self.owner, self.session, 0, message_count=1), ('user', '已保存的提问', False))
        self.assertIsNone(state(self.owner, self.session, 0, message_count=2))
        self.assertIsNone(state(self.owner, self.session, 1, message_count=2))
        reopened = Sessions(self.sessions.path.parent)
        reopened.append(self.session, 'assistant', '另一进程保存的回答')
        self.assertIsNone(state(self.owner, self.session, 0, message_count=1))
        self.assertEqual(state(self.owner, self.session, 1, message_count=2), ('assistant', '另一进程保存的回答', False))
        for agent, session, index, count in (
            (DEFAULT_AI_ID, self.session, 0, 2), (self.owner, 'missing', 0, 2),
            ('', self.session, 0, 2), (self.owner, None, 0, 2), (self.owner, '\ud800', 0, 2),
            (self.owner, self.session, True, 2), (self.owner, self.session, -1, 2),
            (self.owner, self.session, 2, 2), (self.owner, self.session, 0, True),
            (self.owner, self.session, 0, 0), (self.owner, self.session, 0, 2 ** 63),
        ):
            with self.subTest(agent=agent, session=session, index=index, count=count):
                self.assertIsNone(state(agent, session, index, message_count=count))

    def test_bookmarks_persist_and_follow_message_order_within_each_session(self):
        self.sessions.append(self.session, 'user', '第一个消息')
        with self.sessions.connect() as db:
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)', (self.session, 'tool', '隐藏'))
        self.sessions.append(self.session, 'assistant', '第二个可见消息')
        project = self.sessions.create(self.owner)
        self.sessions.set_project_settings(project, {'workspace': 'D:/独立项目'})
        self.sessions.append(project, 'user', '项目中的消息')
        unrelated = self.sessions.create()
        self.sessions.append(unrelated, 'user', '其他 AI 的消息')

        for agent, chat, index in ((self.owner, project, 0), (self.owner, self.session, 2),
                                   (DEFAULT_AI_ID, unrelated, 0), (self.owner, self.session, 0),
                                   (self.owner, self.session, 2)):
            self.sessions.set_message_bookmarked(agent, chat, index, bookmarked=True)
        self.sessions.set_session_archived(self.session, True, agent_id=self.owner)

        reopened = Sessions(self.sessions.path.parent)
        results = reopened.message_bookmarks(self.owner)
        self.assertEqual([(row['session_id'], row['message_index'], row['archived']) for row in results],
                         [(self.session, 0, True), (self.session, 2, True), (project, 0, False)])
        self.assertEqual(reopened.message_bookmarks(self.owner, limit=1), results[:1])
        self.assertEqual(reopened.bookmarked_message_indices(self.owner, self.session), {0, 2})
        self.assertEqual(reopened.bookmarked_message_indices(self.owner, project), {0})
        self.assertEqual(len(reopened.message_bookmarks(DEFAULT_AI_ID)), 1)
        self.assertEqual(reopened.message_bookmarks(self.owner, '独立项目'), [])

        fork = reopened.fork_conversation(self.owner, self.session, message_index=2)
        self.assertEqual(reopened.bookmarked_message_indices(self.owner, fork), set())
        for marked in (False, False, True):
            reopened.set_message_bookmarked(self.owner, self.session, 2, bookmarked=marked)
        self.assertEqual(reopened.message_bookmarks(self.owner)[0]['message_index'], 2)

    def test_search_matches_titles_or_literal_message_text_and_keeps_long_hits(self):
        needle = ('CASE_100%标记' * 30)[:CONVERSATION_QUERY_LIMIT]
        self.sessions.append(self.session, 'user', '第一个消息')
        self.sessions.append(self.session, 'assistant', '头' * 800 + needle + '尾' * 800)
        self.sessions.rename_session(self.session, '方案时间线', agent_id=self.owner)
        self.sessions.set_message_bookmarked(self.owner, self.session, 0, bookmarked=True)
        self.sessions.set_message_bookmarked(self.owner, self.session, 1, bookmarked=True)

        result, = self.sessions.message_bookmarks(self.owner, '  ' + needle.lower() + '  ')
        self.assertEqual(result, {'session_id': self.session, 'title': '方案时间线', 'message_index': 1,
                                  'role': 'assistant', 'excerpt': '…' + needle + '…', 'archived': False})
        self.assertEqual([row['message_index'] for row in self.sessions.message_bookmarks(self.owner, '时间线')], [1, 0])
        self.assertEqual(self.sessions.message_bookmarks(self.owner, 'CASE?100%'), [])

    def test_owner_validation_invalid_messages_and_deleted_message_cleanup(self):
        self.sessions.append(self.session, 'user', '有效消息')
        with self.sessions.connect() as db:
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)', (self.session, 'system', '隐藏'))
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)', (self.session, 'assistant', None))
        for agent, chat, index, marked in (
            (DEFAULT_AI_ID, self.session, 0, True), (self.owner, 'missing', 0, True),
            (self.owner, self.session, True, True), (self.owner, self.session, -1, True),
            (self.owner, self.session, 1, True), (self.owner, self.session, 2, True),
            (self.owner, self.session, 3, True), (self.owner, self.session, 2 ** 63, True),
            (self.owner, self.session, 0, 1),
        ):
            with self.subTest(agent=agent, chat=chat, index=index, marked=marked), self.assertRaises(ValueError):
                self.sessions.set_message_bookmarked(agent, chat, index, bookmarked=marked)
        with self.assertRaises(ValueError):
            self.sessions.bookmarked_message_indices(DEFAULT_AI_ID, self.session)
        with self.assertRaises(ValueError):
            self.sessions.message_bookmarks('missing')
        for query, limit in ((None, 24), ('字' * (CONVERSATION_QUERY_LIMIT + 1), 24), ('', 0), ('', True), ('', 51)):
            with self.subTest(query=query, limit=limit), self.assertRaises(ValueError):
                self.sessions.message_bookmarks(self.owner, query, limit=limit)
        self.sessions.set_message_bookmarked(self.owner, self.session, 0, bookmarked=True)
        with self.sessions.connect() as db:
            db.execute("DELETE FROM messages WHERE session_id=? AND role='user'", (self.session,))
            self.assertEqual(db.execute('SELECT count(*) FROM message_bookmarks').fetchone()[0], 0)
        self.assertEqual(self.sessions.bookmarked_message_indices(self.owner, self.session), set())

    def test_bookmark_search_can_be_cancelled_before_or_during_the_query(self):
        with self.sessions.connect() as db:
            db.executemany('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',
                           ((self.session, 'user', '可搜索') for _ in range(300)))
            db.execute('INSERT INTO message_bookmarks(message_id) SELECT id FROM messages WHERE session_id=?',
                       (self.session,))
        cancelled = Event()
        cancelled.set()
        self.assertEqual(self.sessions.message_bookmarks(self.owner, cancel_event=cancelled), [])

        class CancelDuringQuery:
            polls = 0

            def is_set(self):
                self.polls += 1
                return self.polls > 1

        running = CancelDuringQuery()
        self.assertEqual(self.sessions.message_bookmarks(self.owner, '没有匹配', cancel_event=running), [])
        self.assertEqual(running.polls, 3)
        self.assertEqual(self.sessions.message_bookmarks(self.owner, '可搜索')[0]['message_index'], 299)
