"""Verify queued messages and independent editor drafts commit consistently."""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app_state import FOLLOWUP_LIMIT, Sessions


class FollowupQueueStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(directory.cleanup)
        self.sessions = Sessions(directory.name)
        self.reopened = Sessions(directory.name)
        self.chat = self.sessions.create()

    def queue(self, text, *, identity=None, **options):
        identity = identity or self.chat
        self.sessions.save_draft(identity, text, **options)
        return self.sessions.enqueue_followup(identity, text, **options)

    def test_queue_is_durable_editable_and_sent_in_order(self):
        first, second, third = [self.queue(text) for text in ('读文件', '跑测试', '总结结果')]
        self.assertEqual(self.reopened.followups(self.chat), [first, second, third])
        self.assertEqual(self.reopened.draft(self.chat), ('', None, None, None))
        self.assertEqual(self.reopened.messages(self.chat), [])
        self.reopened.edit_followup(self.chat, first[0], ' 读项目文件\n')
        self.reopened.remove_followup(self.chat, second[0])
        self.reopened.save_draft(self.chat, '新的草稿', 'image.png')
        for invalid_id, invalid_text in ((third[0], third[1]), first):
            with self.assertRaises(ValueError):
                self.sessions.append(self.chat, 'user', invalid_text, followup_id=invalid_id)
        self.sessions.append(self.chat, 'user', '读项目文件', followup_id=first[0])
        self.assertEqual(self.reopened.followups(self.chat), [third])
        self.assertEqual(self.reopened.messages(self.chat), [{'role': 'user', 'content': '读项目文件'}])
        self.assertEqual(self.reopened.draft(self.chat), ('新的草稿', 'image.png', None, None))

    def test_enqueue_preserves_newer_editor_snapshot_from_another_window(self):
        self.sessions.save_draft(self.chat, '同样的文字', skill_id='general')
        self.reopened.save_draft(self.chat, '同样的文字', 'image.png', skill_id='general')
        queued = self.sessions.enqueue_followup(self.chat, '同样的文字')
        self.assertEqual(self.reopened.followups(self.chat), [queued])
        self.assertEqual(self.reopened.draft(self.chat), ('同样的文字', 'image.png', None, 'general'))

    def test_enqueue_and_dispatch_roll_back_on_write_failure(self):
        self.sessions.save_draft(self.chat, '排队内容')
        with self.reopened.connect() as db:
            db.execute("""CREATE TRIGGER refuse_consume BEFORE DELETE ON conversation_drafts BEGIN
                          SELECT RAISE(ABORT, 'test write failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.sessions.enqueue_followup(self.chat, '排队内容')
        self.assertEqual(self.reopened.followups(self.chat), [])
        self.assertEqual(self.reopened.draft(self.chat)[0], '排队内容')
        with self.reopened.connect() as db:
            db.execute('DROP TRIGGER refuse_consume')
            db.execute("""CREATE TRIGGER refuse_send BEFORE INSERT ON messages BEGIN
                          SELECT RAISE(ABORT, 'test write failure'); END""")
        row = self.sessions.enqueue_followup(self.chat, '排队内容')
        with self.assertRaises(sqlite3.IntegrityError):
            self.sessions.append(self.chat, 'user', row[1], followup_id=row[0])
        self.assertEqual(self.reopened.followups(self.chat), [row])
        self.assertEqual(self.reopened.messages(self.chat), [])

    def test_queue_is_scoped_to_chat_and_ai_and_cascades_on_removal(self):
        ai = self.sessions.create_ai('校对助手')['id']
        other = self.sessions.create(ai)
        row = self.queue('检查格式', identity=other, agent_id=ai)
        with self.assertRaises(ValueError):
            self.reopened.followups(other)
        with self.assertRaises(ValueError):
            self.reopened.edit_followup(other, row[0], '其他内容')
        with self.assertRaises(ValueError):
            self.reopened.remove_followup(self.chat, row[0])
        with self.assertRaises(ValueError):
            self.reopened.append(self.chat, 'user', row[1], followup_id=row[0])
        self.assertEqual(self.reopened.followups(other, agent_id=ai), [row])
        with self.sessions.connect() as db:
            db.execute('DELETE FROM sessions WHERE id=?', (other,))
            self.assertEqual(db.execute('SELECT id FROM conversation_followups').fetchall(), [])
        replacement = self.queue('另一条文字')
        self.assertGreater(replacement[0], row[0])

    def test_queue_limit_and_invalid_input_preserve_the_current_draft(self):
        self.sessions.save_draft(self.chat, '有附件', image_path='example.png')
        with self.assertRaises(ValueError):
            self.sessions.enqueue_followup(self.chat, '有附件')
        self.assertEqual(self.reopened.draft(self.chat)[1], 'example.png')
        rows = [self.queue(f'补充 {number}') for number in range(FOLLOWUP_LIMIT)]
        with self.assertRaises(ValueError):
            self.queue('完整草稿')
        self.assertEqual(self.reopened.followups(self.chat), rows)
        self.assertEqual(self.reopened.draft(self.chat)[0], '完整草稿')
        with self.assertRaises(ValueError):
            self.sessions.append(self.chat, 'user', rows[0][1], draft_from=self.chat, followup_id=rows[0][0])


if __name__ == '__main__':
    unittest.main()
