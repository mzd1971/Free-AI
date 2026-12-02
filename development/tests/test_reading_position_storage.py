"""Persistent reading anchors follow the message within its own conversation."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app_state import Sessions


class ReadingPositionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_legacy_database_can_save_anchor_and_keep_it_as_the_ordinal_changes(self):
        db = sqlite3.connect(self.directory / 'conversations.sqlite3')
        try:
            db.executescript('''
                CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT, updated TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT);
                INSERT INTO sessions VALUES('old', '旧对话', '2026-01-01');
                INSERT INTO sessions VALUES('other', '其他对话', '2026-01-01');
                INSERT INTO messages VALUES(1, 'old', 'user', '问题');
                INSERT INTO messages VALUES(2, 'other', 'user', '另一位用户的问题');
                INSERT INTO messages VALUES(3, 'old', 'assistant', '原始回答');
            ''')
        finally:
            db.close()

        sessions = Sessions(self.directory)
        self.assertIsNone(sessions.reading_position('old'))
        sessions.save_reading_position('old', (1, 2))
        sessions.save_reading_position('old', (1, 2))
        sessions.save_reading_position('other', (0, 3))
        reopened = Sessions(self.directory)
        self.assertEqual(reopened.reading_position('old'), (1, 2))
        self.assertEqual(reopened.reading_position('other'), (0, 3))

        with reopened.connect() as db:
            db.execute('DELETE FROM messages WHERE id=1')
        self.assertEqual(reopened.reading_position('old'), (0, 2))
        with reopened.connect() as db:
            db.execute('DELETE FROM messages WHERE id=3')
        self.assertIsNone(reopened.reading_position('old'))
        reopened.append('old', 'user', '新问题')
        self.assertIsNone(reopened.reading_position('old'))
        self.assertEqual(reopened.reading_position('other'), (0, 3))

    def test_invalid_positions_do_not_overwrite_a_saved_anchor(self):
        sessions = Sessions(self.directory)
        chat = sessions.create()
        sessions.append(chat, 'user', '原始问题')
        sessions.save_reading_position(chat, (0, 1))
        sessions.save_reading_position(chat, (55, 0))
        sessions.save_reading_position('missing', (0, 0))
        self.assertIsNone(sessions.reading_position('missing'))
        for invalid in ((-1, 0), (0, -1), (0, 2 ** 63), (True, 1), [0, 0]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                sessions.save_reading_position(chat, invalid)
        self.assertEqual(sessions.reading_position(chat), (0, 1))

        sessions.save_reading_position(chat, (0, 2))
        self.assertEqual(sessions.reading_position(chat), (0, 2))
        sessions.save_reading_position(chat, None)
        self.assertIsNone(sessions.reading_position(chat))

    def test_removing_a_conversation_drops_its_reading_anchor(self):
        sessions = Sessions(self.directory)
        chat = sessions.create()
        sessions.append(chat, 'user', '原始问题')
        sessions.save_reading_position(chat, (0, 1))
        with sessions.connect() as db:
            db.execute('DELETE FROM sessions WHERE id=?', (chat,))
        sessions.save_reading_position(chat, (0, 1))
        self.assertIsNone(sessions.reading_position(chat))
