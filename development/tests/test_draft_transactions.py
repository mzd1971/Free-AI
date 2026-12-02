"""Exercise draft consumption across two clients sharing one SQLite database."""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app_state import ACTIVE_DRAFT_SESSION, EXCERPT_DRAFT_LIMIT, Sessions


class DraftTransactions(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(data.cleanup)
        self.first = Sessions(data.name)
        self.second = Sessions(data.name)
        self.chat = self.first.create()

    def send(self, owner, text='sent'):
        return self.first.append(self.chat, 'user', text, draft_from=owner)

    def test_later_draft_survives_send_for_new_and_existing_chat(self):
        for owner in (None, self.chat):
            with self.subTest(owner=owner):
                self.first.save_draft(owner, 'first')
                self.second.save_draft(owner, 'second')
                self.send(owner)
                self.assertEqual(self.second.draft(owner), ('second', None, None, None))

    def test_later_attachment_survives_even_if_text_matches(self):
        for changed in (('new.png', None, None), (None, 'a.csv', 'csv'), (None, 'b.csv', 'summary')):
            with self.subTest(attachments=changed):
                self.second.save_draft(self.chat, 'same', None, 'b.csv', 'csv')
                self.first.draft(self.chat)
                self.second.save_draft(self.chat, 'same', *changed)
                self.send(self.chat)
                self.assertEqual(self.second.draft(self.chat), ('same', *changed))

    def test_unknown_and_seen_empty_drafts_do_not_consume_another_windows_text(self):
        self.second.save_draft(None, 'unknown')
        self.send(None)
        self.assertEqual(self.second.draft(None)[0], 'unknown')
        self.assertEqual(self.first.draft(self.chat), ('', None, None, None))
        self.second.save_draft(self.chat, 'new')
        self.send(self.chat)
        self.assertEqual(self.second.draft(self.chat)[0], 'new')

    def test_send_consumes_known_draft_even_after_last_minute_edit(self):
        self.first.save_draft(None, 'saved', 'image.png')
        self.send(None, 'sent after edit')
        self.assertEqual(self.second.draft(None), ('', None, None, None))
        self.second.save_draft(self.chat, 'restored')
        self.first.draft(self.chat)
        self.send(self.chat, 'restored')
        self.assertEqual(self.second.draft(self.chat), ('', None, None, None))
        self.assertEqual([row['content'] for row in self.second.messages(self.chat)], ['sent after edit', 'restored'])
        self.assertEqual(self.second.get(ACTIVE_DRAFT_SESSION), self.chat)

    def test_rollback_preserves_message_transaction_and_allows_retry(self):
        self.first.save_draft(None, 'saved')
        with self.second.connect() as db:
            db.execute("""CREATE TRIGGER refuse_send BEFORE INSERT ON settings BEGIN
                          SELECT RAISE(ABORT, 'test write failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.send(None)
        self.assertEqual(self.second.messages(self.chat), [])
        self.assertIsNone(self.second.get(ACTIVE_DRAFT_SESSION))
        self.assertEqual(self.second.draft(None)[0], 'saved')
        with self.second.connect() as db:
            db.execute('DROP TRIGGER refuse_send')
        self.send(None)
        self.assertEqual(self.second.draft(None), ('', None, None, None))

    def test_failed_draft_save_preserves_previously_known_snapshot(self):
        self.first.save_draft(self.chat, 'saved')
        with self.second.connect() as db:
            db.execute("""CREATE TRIGGER refuse_save BEFORE INSERT ON conversation_drafts BEGIN
                          SELECT RAISE(ABORT, 'test write failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.first.save_draft(self.chat, 'new text')
        self.send(self.chat, 'new text')
        self.assertEqual(self.second.draft(self.chat), ('', None, None, None))

    def test_excerpt_conversation_reopens_with_its_draft_and_source_only(self):
        self.first.append(self.chat, 'user', '开始原来的任务')
        self.first.append_project_reply(self.chat, {'answer': '原任务的回答', 'status': 'completed'}, '/project', '')
        self.first.set_project_settings(self.chat, {'enabled': True, 'workspace': '/project'})
        self.first.save_draft(self.chat, '仍在队列里')
        queued = self.first.enqueue_followup(self.chat, '仍在队列里')
        self.first.save_draft(self.chat, '原对话草稿', 'figure.png', 'data.csv', 'csv_summary')
        history = self.first.messages(self.chat)

        quote = '> 对话节选\n> 原任务的回答\n\n'
        excerpt = self.first.create_excerpt_conversation('freeai', self.chat, quote)
        reopened = Sessions(self.first.path.parent)
        self.assertNotEqual(excerpt, self.chat)
        self.assertEqual(dict(reopened.recent())[excerpt], '引用追问')
        self.assertEqual(reopened.excerpt_conversation_source('freeai', excerpt), self.chat)
        self.assertEqual(reopened.draft(excerpt), (quote, None, None, 'general'))
        self.assertEqual(reopened.messages(excerpt), [])
        self.assertEqual(reopened.project_settings(excerpt), {})
        self.assertEqual(reopened.project_runs(excerpt), [])
        self.assertEqual(reopened.followups(excerpt), [])
        self.assertEqual(reopened.messages(self.chat), history)
        self.assertEqual(reopened.followups(self.chat), [queued])
        self.assertEqual(reopened.draft(self.chat), ('原对话草稿', 'figure.png', 'data.csv', 'csv_summary'))

    def test_excerpt_links_are_identity_scoped_and_cascade_without_removing_other_chats(self):
        other_ai = self.first.create_ai('另一位助手')['id']
        source = self.first.create(other_ai)
        excerpt = self.first.create_excerpt_conversation(other_ai, source, '引用的内容')
        self.assertEqual(self.second.excerpt_conversation_source(other_ai, excerpt), source)
        self.assertIsNone(self.second.excerpt_conversation_source('freeai', excerpt))
        self.assertIsNone(self.second.excerpt_conversation_source(other_ai, source))
        with self.assertRaises(ValueError):
            self.second.create_excerpt_conversation('freeai', source, '跨助手引用')

        other_excerpt = self.first.create_excerpt_conversation(other_ai, source, '一段独立草稿')
        with self.second.connect() as db:
            db.execute('DELETE FROM sessions WHERE id=?', (other_excerpt,))
        self.assertTrue(self.second.has_session(source))
        self.assertIsNone(self.second.excerpt_conversation_source(other_ai, other_excerpt))
        self.assertEqual(self.second.excerpt_conversation_source(other_ai, excerpt), source)
        with self.second.connect() as db:
            db.execute('DELETE FROM sessions WHERE id=?', (source,))
        self.assertTrue(self.second.has_session(excerpt))
        self.assertIsNone(self.second.excerpt_conversation_source(other_ai, excerpt))
        self.assertEqual(self.second.draft(excerpt, agent_id=other_ai)[0], '引用的内容')

    def test_excerpt_creation_rolls_back_and_checks_utf8_size_without_touching_source(self):
        self.first.save_draft(self.chat, '不覆盖原草稿', 'source.png')
        existing = self.first.recent()
        draft_at_limit = '文' * (EXCERPT_DRAFT_LIMIT // 3)
        self.assertEqual(len(draft_at_limit.encode('utf-8')), EXCERPT_DRAFT_LIMIT)
        for invalid in ('', '\n  ', None, b'not text', draft_at_limit + '多'):
            with self.subTest(kind=type(invalid)), self.assertRaises(ValueError):
                self.first.create_excerpt_conversation('freeai', self.chat, invalid)
        with self.second.connect() as db:
            db.execute('''CREATE TRIGGER refuse_excerpt BEFORE INSERT ON conversation_excerpt_sources BEGIN
                           SELECT RAISE(FAIL, 'test write failure'); END''')
        with self.assertRaises(sqlite3.IntegrityError):
            self.first.create_excerpt_conversation('freeai', self.chat, draft_at_limit)
        self.assertEqual(self.second.recent(), existing)
        self.assertEqual(self.second.draft(self.chat), ('不覆盖原草稿', 'source.png', None, None))
        with self.second.connect() as db:
            self.assertEqual(db.execute('SELECT session_id FROM conversation_drafts').fetchall(), [(self.chat,)])
            db.execute('DROP TRIGGER refuse_excerpt')
        excerpt = self.first.create_excerpt_conversation('freeai', self.chat, draft_at_limit)
        self.assertEqual(self.second.draft(excerpt)[0], draft_at_limit)

    def test_prioritized_followup_preserves_legacy_fifo_ids_and_survives_reopen(self):
        first, second, third = (4, '第一条'), (11, '第二条'), (18, ' 第三条\n')
        with self.first.connect() as db:
            db.execute('DROP TABLE conversation_followups')
            db.execute('''CREATE TABLE conversation_followups(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                text TEXT NOT NULL)''')
            db.executemany('INSERT INTO conversation_followups(id, session_id, text) VALUES(?,?,?)',
                           ((key, self.chat, text) for key, text in (third, first, second)))
        upgraded = Sessions(self.first.path.parent)
        self.assertEqual(upgraded.followups(self.chat), [first, second, third])
        self.assertEqual(upgraded.prioritize_followup(self.chat, third[0]), [third, first, second])
        self.assertEqual(upgraded.prioritize_followup(self.chat, third[0]), [third, first, second])

        reopened = Sessions(self.first.path.parent)
        self.assertEqual(reopened.followups(self.chat), [third, first, second])
        reopened.save_draft(self.chat, '新消息在队尾')
        tail = reopened.enqueue_followup(self.chat, '新消息在队尾')
        self.assertGreater(tail[0], third[0])
        self.assertEqual(reopened.followups(self.chat), [third, first, second, tail])
        self.assertEqual(reopened.prioritize_followup(self.chat, second[0]), [second, third, first, tail])

        upgraded.save_draft(self.chat, '仍在编写的草稿', image_path='example.png')
        with self.assertRaises(ValueError):
            upgraded.append(self.chat, 'user', third[1].strip(), followup_id=third[0])
        self.assertEqual(upgraded.followups(self.chat), [second, third, first, tail])
        self.assertEqual(upgraded.messages(self.chat), [])
        reopened.append(self.chat, 'user', second[1], followup_id=second[0])
        reopened.append(self.chat, 'user', third[1].strip(), followup_id=third[0])
        self.assertEqual(upgraded.followups(self.chat), [first, tail])
        self.assertEqual(upgraded.draft(self.chat), ('仍在编写的草稿', 'example.png', None, None))

    def test_prioritize_followup_is_scoped_and_rolls_back_all_rank_updates(self):
        def enqueue(text):
            self.first.save_draft(self.chat, text)
            return self.first.enqueue_followup(self.chat, text)

        first, second = enqueue('先前排队的消息'), enqueue('要移到队首的消息')
        other_ai = self.first.create_ai('另一个助手')['id']
        other_chat = self.first.create()
        with self.assertRaises(ValueError):
            self.second.prioritize_followup(self.chat, second[0], agent_id=other_ai)
        with self.assertRaises(ValueError):
            self.second.prioritize_followup(other_chat, second[0])
        self.assertEqual(self.second.followups(self.chat), [first, second])

        with self.second.connect() as db:
            db.execute(f'''CREATE TRIGGER refuse_reorder BEFORE UPDATE OF queue_rank ON conversation_followups
                           WHEN OLD.id={first[0]} BEGIN SELECT RAISE(FAIL, 'test write failure'); END''')
        with self.assertRaises(sqlite3.IntegrityError):
            self.first.prioritize_followup(self.chat, second[0])
        self.assertEqual(self.second.followups(self.chat), [first, second])
        with self.second.connect() as db:
            db.execute('DROP TRIGGER refuse_reorder')
        self.assertEqual(self.first.prioritize_followup(self.chat, second[0]), [second, first])
