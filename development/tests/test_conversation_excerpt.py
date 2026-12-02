"""Conversation references stay within the active AI and a bounded excerpt."""

from pathlib import Path
import tempfile
import unittest

from app_state import DEFAULT_AI_ID, Sessions


class ConversationExcerptTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.sessions = Sessions(directory)
        self.owner = self.sessions.create_ai('引用测试')['id']
        self.source = self.sessions.create(self.owner)
        self.sessions.rename_session(self.source, '来源对话', agent_id=self.owner)

    def test_only_non_archived_conversations_of_the_current_ai_can_be_referenced(self):
        other = self.sessions.create()
        other_message = self.sessions.append(other, 'assistant', '私人记录')
        self.assertIsNone(self.sessions.conversation_excerpt(self.owner, self.source))
        target = self.sessions.append(self.source, 'user', '可引用')
        self.assertEqual(self.sessions.conversation_excerpt(self.owner, self.source),
                         ('来源对话', [{'role': 'user', 'content': '可引用'}]))
        for owner, source, options in (
            (DEFAULT_AI_ID, self.source, {}),
            (self.owner, other, {}),
            (self.owner, 'missing', {}),
            (self.owner, self.source, {'exclude_session_id': self.source}),
            (self.owner, self.source, {'message_id': other_message}),
            (self.owner, self.source, {'message_id': str(target)}),
            (self.owner, self.source, {'message_id': 2 ** 63}),
        ):
            with self.subTest(owner=owner, source=source, options=options):
                self.assertIsNone(self.sessions.conversation_excerpt(owner, source, **options))
        self.sessions.set_session_archived(self.source, True, agent_id=self.owner)
        self.assertIsNone(self.sessions.conversation_excerpt(self.owner, self.source, message_id=target))

    def test_search_reference_selects_the_older_turn_and_keeps_a_deep_literal_match(self):
        self.sessions.append(self.source, 'user', '早先的提问')
        needle = 'Run_100%标记'
        anchor = self.sessions.append(self.source, 'assistant', '甲' * 1500 + needle + '乙' * 1500,
                                      reasoning='内部思考', memory_notice='内部提示')
        self.sessions.append(self.source, 'assistant', '同轮补充')
        self.sessions.append(self.source, 'user', '随后提问')
        self.sessions.append(self.source, 'assistant', '最后回答')

        hit, = self.sessions.search_conversations(self.owner, needle.lower(), include_message_id=True)
        self.assertEqual(hit['message_id'], anchor)
        self.assertEqual(hit['message_index'], 1)
        title, messages = self.sessions.conversation_excerpt(
            self.owner, hit['session_id'], message_id=hit['message_id'], query=needle.lower())
        self.assertEqual(title, '来源对话')
        self.assertEqual(messages[0], {'role': 'user', 'content': '早先的提问'})
        self.assertEqual(messages[2:], [{'role': 'assistant', 'content': '同轮补充'}])
        excerpt = messages[1]['content']
        self.assertIn(needle, excerpt)
        self.assertTrue(excerpt.startswith('…') and excerpt.endswith('…'))
        self.assertEqual(len(excerpt), 1000)
        self.assertNotIn('内部', excerpt)

    def test_recent_excerpt_is_chronological_and_bounded_and_ignores_other_roles(self):
        for index in range(6):
            role = 'user' if index % 2 == 0 else 'assistant'
            self.sessions.append(self.source, role, f'{index}😀' + '词' * 1200)
        with self.sessions.connect() as db:
            internal = db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',
                                  (self.source, 'tool', '隐藏工具结果')).lastrowid
        _, messages = self.sessions.conversation_excerpt(self.owner, self.source)
        self.assertEqual([row['role'] for row in messages], ['user', 'assistant', 'user', 'assistant'])
        self.assertEqual([row['content'][:2] for row in messages], [f'{index}😀' for index in range(2, 6)])
        self.assertTrue(all(len(row['content']) == 1000 and row['content'].endswith('…') for row in messages))
        self.assertIsNone(self.sessions.conversation_excerpt(self.owner, self.source, message_id=internal))

    def test_picker_filters_current_and_archived_chats_before_applying_the_limit(self):
        self.sessions.append(self.source, 'user', '测算')
        current, archived = self.sessions.create(self.owner), self.sessions.create(self.owner)
        self.sessions.rename_session(current, '测算', agent_id=self.owner)
        self.sessions.rename_session(archived, '测算', agent_id=self.owner)
        self.sessions.set_session_archived(archived, True, agent_id=self.owner)

        results = self.sessions.search_conversations(self.owner, '测算', limit=1, exclude_session_id=current,
                                                    include_archived=False, include_message_id=True)
        self.assertEqual([row['session_id'] for row in results], [self.source])
        defaults = self.sessions.search_conversations(self.owner, '测算')
        self.assertEqual({row['session_id'] for row in defaults}, {current, archived, self.source})
        self.assertNotIn('message_id', defaults[0])
