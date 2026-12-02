"""Storage checks for starting an independent conversation at a sent message."""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app_state import ACTIVE_DRAFT_SESSION, CONVERSATION_TITLE_LIMIT, DEFAULT_AI_ID, Sessions


class ConversationForkTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.sessions = Sessions(directory)
        self.owner = self.sessions.create_ai('分支测试')['id']
        self.source = self.sessions.create(self.owner)

    def test_archived_source_copies_the_inclusive_visible_prefix_without_session_state(self):
        self.sessions.append(self.source, 'user', '原始问题\n保留换行')
        other = self.sessions.create()
        self.sessions.append(other, 'assistant', '独立会话内容')
        with self.sessions.connect() as db:
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',
                       (self.source, 'tool', '旧格式的工具输出'))
        assistant = self.sessions.append(self.source, 'assistant', '可见答案', reasoning='隐含思考',
                                         memory_notice='记忆详情')
        self.sessions.append(self.source, 'user', '后续内容')
        with self.sessions.connect() as db:
            db.execute('INSERT INTO imported_project_checks(message_id,command,output) VALUES(?,?,?)',
                       (assistant, 'check', '原始证明'))
        self.sessions.save_project_run(self.source, 2, {'status': 'completed', 'answer': '可见答案'},
                                       'D:/project', '检查通过')
        self.sessions.set_project_settings(self.source, {'workspace': 'D:/project', 'permission_mode': 'automatic'})
        self.sessions.save_draft(self.source, '排队', agent_id=self.owner)
        self.sessions.enqueue_followup(self.source, '排队', agent_id=self.owner)
        self.sessions.save_draft(self.source, '未发送草稿', 'path.png', agent_id=self.owner)
        self.sessions.rename_session(self.source, '长' * CONVERSATION_TITLE_LIMIT, agent_id=self.owner)
        self.sessions.set_session_pinned(self.source, True, agent_id=self.owner)
        self.sessions.set_session_archived(self.source, True, agent_id=self.owner)

        match, = self.sessions.search_conversations(self.owner, '可见答案')
        self.assertEqual(match['message_index'], 2)
        fork = self.sessions.fork_conversation(self.owner, self.source, message_index=match['message_index'])
        reopened = Sessions(self.sessions.path.parent)
        expected_title = '长' * (CONVERSATION_TITLE_LIMIT - len('（分支）')) + '（分支）'
        self.assertNotEqual(fork, self.source)
        self.assertEqual(reopened.session_agent(fork), self.owner)
        self.assertEqual(reopened.sidebar_rows(self.owner), [(fork, expected_title, '', False)])
        self.assertEqual([row[0] for row in reopened.archived_rows(self.owner)], [self.source])
        self.assertEqual(reopened.messages(fork), [
            {'role': 'user', 'content': '原始问题\n保留换行'}, {'role': 'assistant', 'content': '可见答案'},
        ])
        self.assertEqual(reopened.reasoning(fork), {})
        self.assertEqual(reopened.memory_notices(fork), {})
        self.assertEqual(reopened.project_settings(fork), {})
        self.assertEqual(reopened.project_runs(fork), [])
        self.assertEqual(reopened.draft(fork, agent_id=self.owner), ('', None, None, None))
        self.assertEqual(reopened.followups(fork, agent_id=self.owner), [])
        with reopened.connect() as db:
            evidence = db.execute('''SELECT m.session_id FROM imported_project_checks c
                JOIN messages m ON m.id=c.message_id''').fetchall()
        self.assertEqual(evidence, [(self.source,)])
        self.assertEqual(reopened.messages(self.source)[-1]['content'], '后续内容')
        self.assertEqual(reopened.draft(self.source, agent_id=self.owner)[0], '未发送草稿')

    def test_rejects_cross_ai_or_invalid_anchors_and_accepts_first_message(self):
        self.sessions.append(self.source, 'user', '首条消息')
        with self.sessions.connect() as db:
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)', (self.source, 'system', '隐藏'))
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)', (self.source, 'assistant', None))
        for agent_id, source, index in (
            (DEFAULT_AI_ID, self.source, 0), (self.owner, 'missing', 0), (None, self.source, 0),
            (self.owner, self.source, True), (self.owner, self.source, '0'), (self.owner, self.source, -1),
            (self.owner, self.source, 1), (self.owner, self.source, 2), (self.owner, self.source, 3),
            (self.owner, self.source, 2 ** 63),
        ):
            with self.subTest(agent_id=agent_id, source=source, index=index), self.assertRaises(ValueError):
                self.sessions.fork_conversation(agent_id, source, message_index=index)
        self.assertEqual(len(self.sessions.sidebar_rows(self.owner)), 1)
        fork = self.sessions.fork_conversation(self.owner, self.source, message_index=0)
        self.assertEqual(self.sessions.messages(fork), [{'role': 'user', 'content': '首条消息'}])

    def test_failure_during_message_copy_rolls_back_the_new_chat(self):
        self.sessions.append(self.source, 'user', '第一条')
        self.sessions.append(self.source, 'assistant', '第二条失败')
        with self.sessions.connect() as db:
            db.execute('''CREATE TRIGGER fail_fork BEFORE INSERT ON messages
                WHEN NEW.content='第二条失败'
                BEGIN SELECT RAISE(ABORT, 'fixture refused the second copy'); END''')
        with self.assertRaisesRegex(ValueError, '创建对话分支失败') as failure:
            self.sessions.fork_conversation(self.owner, self.source, message_index=1)
        self.assertIsInstance(failure.exception.__cause__, sqlite3.IntegrityError)
        with self.sessions.connect() as db:
            identities = db.execute('SELECT session_id FROM session_identity').fetchall()
            messages = db.execute('SELECT session_id,content FROM messages ORDER BY id').fetchall()
        self.assertEqual(identities, [(self.source,)])
        self.assertEqual(messages, [(self.source, '第一条'), (self.source, '第二条失败')])
        self.assertEqual([row[0] for row in self.sessions.sidebar_rows(self.owner)], [self.source])

    def test_edit_prompt_preserves_the_full_question_as_a_draft_with_only_earlier_history(self):
        self.sessions.append(self.source, 'user', '早先问题')
        self.sessions.append(self.source, 'assistant', '早先答案', reasoning='原始思考')
        question = '  历史问题\n' + '中文😀' * 4000 + '\n  '
        self.sessions.append(self.source, 'user', question)
        self.sessions.append(self.source, 'assistant', '原来的答案')
        self.sessions.set_project_settings(self.source, {'workspace': 'D:/project', 'permission_mode': 'automatic'})
        self.sessions.save_draft(self.source, '队列内容', agent_id=self.owner)
        queued = self.sessions.enqueue_followup(self.source, '队列内容', agent_id=self.owner)
        self.sessions.save_draft(self.source, '原会话草稿', 'old.png', agent_id=self.owner)
        self.sessions.set(ACTIVE_DRAFT_SESSION, self.source)
        self.sessions.set_session_archived(self.source, True, agent_id=self.owner)
        source_messages = self.sessions.messages(self.source)

        branch = self.sessions.fork_conversation(self.owner, self.source, message_index=2, edit_prompt=True)
        reopened = Sessions(self.sessions.path.parent)
        self.assertEqual(reopened.messages(branch), source_messages[:2])
        self.assertEqual(reopened.draft(branch, agent_id=self.owner), (question, None, None, None))
        self.assertEqual(reopened.session_agent(branch), self.owner)
        self.assertEqual(reopened.reasoning(branch), {})
        self.assertEqual(reopened.project_settings(branch), {})
        self.assertEqual(reopened.followups(branch, agent_id=self.owner), [])
        self.assertEqual(reopened.get(ACTIVE_DRAFT_SESSION), self.source)
        self.assertEqual(reopened.messages(self.source), source_messages)
        self.assertEqual(reopened.draft(self.source, agent_id=self.owner), ('原会话草稿', 'old.png', None, None))
        self.assertEqual(reopened.followups(self.source, agent_id=self.owner), [queued])
        self.assertEqual(reopened.project_settings(self.source)['workspace'], 'D:/project')

    def test_edit_prompt_requires_a_nonempty_user_message_and_first_prompt_leaves_no_history(self):
        self.sessions.append(self.source, 'user', '首条问题')
        self.sessions.append(self.source, 'assistant', '已回答')
        self.sessions.append(self.source, 'user', ' \n\t　')
        for owner, index, edit in ((self.owner, 1, True), (self.owner, 2, True),
                                   (DEFAULT_AI_ID, 0, True), (self.owner, 0, 1)):
            with self.subTest(owner=owner, index=index, edit=edit), self.assertRaises(ValueError):
                self.sessions.fork_conversation(owner, self.source, message_index=index, edit_prompt=edit)
        self.assertEqual(len(self.sessions.sidebar_rows(self.owner)), 1)
        branch = self.sessions.fork_conversation(self.owner, self.source, message_index=0, edit_prompt=True)
        self.assertEqual(self.sessions.messages(branch), [])
        self.assertEqual(Sessions(self.sessions.path.parent).draft(branch, agent_id=self.owner),
                         ('首条问题', None, None, None))
        self.sessions.append(branch, 'user', '确认后发送的新问题', draft_from=branch, draft_agent_id=self.owner)
        self.assertEqual(self.sessions.messages(branch), [{'role': 'user', 'content': '确认后发送的新问题'}])
        self.assertEqual(self.sessions.draft(branch, agent_id=self.owner), ('', None, None, None))

    def test_failure_writing_the_edited_prompt_draft_rolls_back_copied_history(self):
        self.sessions.append(self.source, 'user', '早先问题')
        self.sessions.append(self.source, 'assistant', '早先答案')
        self.sessions.append(self.source, 'user', '需要另存')
        self.sessions.save_draft(self.source, '原草稿', agent_id=self.owner)
        with self.sessions.connect() as db:
            db.execute('''CREATE TRIGGER fail_edited_prompt BEFORE INSERT ON conversation_drafts
                WHEN NEW.text='需要另存'
                BEGIN SELECT RAISE(ABORT, 'fixture refused the copied draft'); END''')

        with self.assertRaisesRegex(ValueError, '创建对话分支失败') as failure:
            self.sessions.fork_conversation(self.owner, self.source, message_index=2, edit_prompt=True)
        self.assertIsInstance(failure.exception.__cause__, sqlite3.IntegrityError)
        with self.sessions.connect() as db:
            self.assertEqual(db.execute('SELECT id FROM sessions').fetchall(), [(self.source,)])
            self.assertEqual(db.execute('SELECT DISTINCT session_id FROM messages').fetchall(), [(self.source,)])
            self.assertEqual(db.execute('SELECT session_id,text FROM conversation_drafts').fetchall(),
                             [(self.source, '原草稿')])
