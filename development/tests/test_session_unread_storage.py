"""Durable unread session marks stay scoped to their AI and out of archives."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app_state import DEFAULT_AI_ID, Sessions


class SessionUnreadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_old_database_migrates_and_persists_scoped_mark_order(self):
        connection = sqlite3.connect(self.directory / 'conversations.sqlite3')
        try:
            connection.executescript('''
                CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT, updated TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT);
                INSERT INTO sessions VALUES('older-mark', '旧对话', '2026-01-01');
                INSERT INTO sessions VALUES('tie-b', '同一标记时间乙', '2026-01-02');
                INSERT INTO sessions VALUES('tie-a', '同一标记时间甲', '2026-01-03');
            ''')
        finally:
            connection.close()
        sessions = Sessions(self.directory)
        self.assertEqual(sessions.unread_sessions(DEFAULT_AI_ID), ())
        other = sessions.create_ai('星火')['id']
        foreign_chat = sessions.create(other)
        with patch.object(sessions, 'now', return_value='2026-12-02T00:00:00+00:00'):
            sessions.set_session_unread('older-mark', True)
        with patch.object(sessions, 'now', return_value='2026-12-02T00:01:00+00:00'):
            sessions.set_session_unread('tie-b', True)
            sessions.set_session_unread('tie-a', True)
            sessions.set_session_unread('older-mark', True)
        sessions.set_session_unread(foreign_chat, True, agent_id=other)

        reopened = Sessions(self.directory)
        self.assertEqual(reopened.unread_sessions(DEFAULT_AI_ID), ('older-mark', 'tie-a', 'tie-b'))
        self.assertEqual(reopened.unread_sessions(other), (foreign_chat,))
        for unread in (False, True):
            with self.assertRaises(ValueError):
                reopened.set_session_unread('older-mark', unread, agent_id=other)
        with self.assertRaises(ValueError):
            reopened.set_session_unread('older-mark', 1)
        with self.assertRaises(ValueError):
            reopened.set_session_unread('missing', False)

        reopened.set_session_unread('tie-a', False)
        reopened.set_session_unread('tie-a', False)
        self.assertEqual(reopened.unread_sessions(DEFAULT_AI_ID), ('older-mark', 'tie-b'))

    def test_old_unread_conversation_appears_in_views_at_its_original_recency(self):
        sessions = Sessions(self.directory)
        old = sessions.create()
        sessions.append(old, 'user', '旧消息')
        newer = [sessions.create() for _ in range(50)]
        with sessions.connect() as db:
            db.execute('UPDATE sessions SET updated=? WHERE id=?', ('2026-01-01', old))
        sidebar = sessions.sidebar_rows(DEFAULT_AI_ID)
        activity = sessions.activity_rows(DEFAULT_AI_ID)
        self.assertCountEqual([row[0] for row in sidebar], newer)
        self.assertNotIn(old, [identity for identity, _ in sessions.recent()])
        sessions.set_session_unread(old, True)
        self.assertEqual(sessions.sidebar_rows(DEFAULT_AI_ID), sidebar + [(old, '旧消息', '', False)])
        self.assertEqual(sessions.activity_rows(DEFAULT_AI_ID), activity + [
            (old, '旧消息', '', False, '2026-01-01', '旧消息'),
        ])
        self.assertNotIn(old, [identity for identity, _ in sessions.recent()])
        sessions.set_session_unread(old, False)
        self.assertEqual(sessions.sidebar_rows(DEFAULT_AI_ID), sidebar)

    def test_archiving_and_clearing_unread_commit_together(self):
        sessions = Sessions(self.directory)
        chat = sessions.create()
        sessions.set_session_unread(chat, True)
        with sessions.connect() as db:
            db.execute('''CREATE TRIGGER fail_unread_clear BEFORE DELETE ON session_unread BEGIN
                            SELECT RAISE(ABORT, 'test failure'); END''')
        with self.assertRaises(sqlite3.IntegrityError):
            sessions.set_session_archived(chat, True)
        self.assertEqual(sessions.unread_sessions(DEFAULT_AI_ID), (chat,))
        self.assertEqual(sessions.archived_rows(DEFAULT_AI_ID), [])
        with sessions.connect() as db:
            db.execute('DROP TRIGGER fail_unread_clear')

        sessions.set_session_archived(chat, True)
        self.assertEqual(sessions.unread_sessions(DEFAULT_AI_ID), ())
        with self.assertRaises(ValueError):
            sessions.set_session_unread(chat, True)
        sessions.set_session_archived(chat, False)
        self.assertEqual(sessions.unread_sessions(DEFAULT_AI_ID), ())

        sessions.set_session_unread(chat, True)
        with sessions.connect() as db:
            db.execute('DELETE FROM sessions WHERE id=?', (chat,))
            self.assertEqual(db.execute('SELECT session_id FROM session_unread').fetchall(), [])
