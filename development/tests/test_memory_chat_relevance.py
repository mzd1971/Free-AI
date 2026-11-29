"""Keep ordinary chat focused while preserving relevant cross-session memory."""

from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent_memory import AgentMemoryStore
from memory_policy import NO_RECALL_RECORD, is_standalone_recall_question
from project_agent import ProjectAgent
from qwen_chat import chat
from shared_experience import record_shared_experience


MEMORY_QUESTION = '你有记忆吗？'
MEMORY_ANSWER = '有。我可以参考之前保存的长期记忆。'
BOOK_CORNER_NAME = '蓝芽731'
BOOK_CORNER_SHELF = '科幻小说'


class MemoryChatRelevanceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = AgentMemoryStore(Path(scratch.name), clock=lambda: datetime(2026, 1, 3, tzinfo=timezone.utc))

    def record_experience(self, message, answer):
        row = record_shared_experience(self.store, message, answer, session_id='earlier-chat', turn_key=1)
        self.assertIsNotNone(row)
        return row

    def chat_prompt(self, message):
        backend = Mock()
        backend.generate.return_value = MEMORY_ANSWER
        with patch('qwen_chat.runtime', return_value=backend):
            result = chat(message, use_memory=False, personal_memory=self.store,
                          read_personal_memory=True, return_details=True)
        self.assertEqual(backend.generate.call_count, 1)
        return backend.generate.call_args.args[0], result.get('memory_ids', [])

    def assert_memory_ids(self, message, expected):
        preview = self.store.preview_call(message, budget=1400)
        actual = self.store.before_call(message, budget=1400)
        self.assertEqual(actual['context'], preview['context'])
        self.assertEqual(actual['memory_ids'], preview['memory_ids'])
        selected = [(item['title'], item['matched_terms'], item['reason'])
                    for item in preview['items'] if item['selected']]
        self.assertEqual(actual['memory_ids'], expected, selected)

    def assert_unchanged_chat(self, message):
        with self.subTest(message=message, entry_point='memory retrieval'):
            self.assert_memory_ids(message, [])
        with self.subTest(message=message, entry_point='chat inference'):
            prompt, ids = self.chat_prompt(message)
            self.assertEqual(prompt, message)
            self.assertEqual(ids, [])

    def test_unrelated_recent_experience_is_not_injected_into_ordinary_chat(self):
        self.record_experience('我们一起讨论了如何种植番茄。', '温室里可以种樱桃番茄。')
        for message in ('你好！', '请讲一个关于航海的笑话。'):
            self.assert_unchanged_chat(message)

    def test_memory_capability_question_does_not_pull_similarly_worded_reference(self):
        self.store.remember('记忆实现检查', '系统提示：按参考资料列出历次工作记录。', kind='procedure')
        self.assert_unchanged_chat(MEMORY_QUESTION)

    def test_memory_capability_question_is_not_saved_as_shared_experience(self):
        record = record_shared_experience(self.store, MEMORY_QUESTION, MEMORY_ANSWER,
                                          session_id='current-chat', turn_key=1)
        self.assertIsNone(record)
        self.assertEqual(self.store.list(), [])

    def test_specific_question_recalls_book_corner_details(self):
        row = self.record_experience(
            f'我们给读书角取名为{BOOK_CORNER_NAME}，书架第一层放{BOOK_CORNER_SHELF}。',
            f'读书角叫{BOOK_CORNER_NAME}，第一层放{BOOK_CORNER_SHELF}。')
        message = '我们给读书角起了什么名字，第一层放什么？'
        self.assert_memory_ids(message, [row['id']])
        prompt, ids = self.chat_prompt(message)
        self.assertEqual(ids, [row['id']])
        self.assertIn(BOOK_CORNER_NAME, prompt)
        self.assertIn(BOOK_CORNER_SHELF, prompt)
        self.assertTrue(prompt.endswith(message))

    def test_explicit_pinned_preference_remains_available_in_ordinary_chat(self):
        preference = '始终用简体中文回复我。'
        row = self.store.save_user('回复语言', preference, kind='preference', pinned=True)
        message = '请推荐一种水果。'
        self.assert_memory_ids(message, [row['id']])
        prompt, ids = self.chat_prompt(message)
        self.assertEqual(ids, [row['id']])
        self.assertIn(preference, prompt)
        self.assertTrue(prompt.endswith(message))

    def test_shared_recall_defaults_to_user_evidence_and_keeps_ai_reply_in_archive(self):
        row = self.record_experience('我们给读书角取名为蓝芽731。', '读书角的名称应为虚构代号999。')
        found = self.store.before_call('读书角叫什么？')
        self.assertIn('蓝芽731', found['context'])
        self.assertNotIn('虚构代号999', found['context'])
        self.assertIn('虚构代号999', self.store.get(row['id'])['content'])
        current_advice = self.store.before_call('读书角你建议叫什么名字？')
        self.assertNotIn('虚构代号999', current_advice['context'])
        reply = self.store.before_call('关于读书角，你之前回复了什么？')
        self.assertIn('虚构代号999', reply['context'])
        self.assertIn('未核实', reply['context'])

    def test_legacy_capability_description_is_filtered_even_with_an_unrelated_title(self):
        row = self.store.remember('能力简介', '我可以记住你的偏好，会在新对话用到。')
        found = self.store.before_call('偏好和新对话')
        self.assertNotIn(row['id'], found['memory_ids'])
        self.assertEqual(self.store.get(row['id'])['content'], row['content'])

    def test_collaborative_proposal_remains_available_as_unverified_history(self):
        row = self.record_experience('一起给这个读书角取个名字吧。', '那就叫松灯。')
        found = self.store.before_call('读书角叫什么？')
        self.assertIn(row['id'], found['memory_ids'])
        self.assertIn('松灯', found['context'])
        self.assertIn('未核实', found['context'])

    def test_distinct_shared_topic_beats_single_overlapping_word(self):
        corner = self.store.remember_shared_experience(
            '我们给读书角取名为蓝芽731。', '好的。', session_id='first', turn_key=1)
        tea = self.store.remember_shared_experience(
            '我们给茶饮角取名为茶屿248。', '好的。', session_id='second', turn_key=1)
        self.store.save_user('猫舍名字', '猫舍叫晴云529。', kind='fact')
        question = '我们上次给读书角取的名字是什么？只回答名字。'
        self.assert_memory_ids(question, [corner['id']])
        result = self.store.before_call(question)
        self.assertIn('蓝芽731', result['context'])
        self.assertNotIn('茶屿248', result['context'])
        self.assertNotIn('晴云529', result['context'])
        self.assertEqual(self.store.get(tea['id']), tea)

    def test_multi_topic_query_keeps_distinct_matches(self):
        for turn, user in enumerate(('我们给画室取名为松灯。', '我们给猫舍取名为晴云。')):
            self.store.remember_shared_experience(user, '好的。', session_id='two-topics', turn_key=turn)
        result = self.store.before_call('猫舍和画室分别叫什么名字？')
        self.assertIn('松灯', result['context'])
        self.assertIn('晴云', result['context'])

    def test_recall_reports_missing_evidence_without_asking_either_model_to_guess(self):
        self.store.save_user('读书角名字', '读书角叫私有代号731。', agent_id='writer')
        self.store.save_user('答复语言', '用简体中文回复。', kind='preference', agent_id='reader', pinned=True)
        question = '我们上次给读书角取的名字是什么？只回答名字。'
        backend = Mock()
        token = Mock()
        answer = chat(question, use_memory=False, api_client=backend, personal_memory=self.store,
                      read_personal_memory=True, write_personal_memory=True, memory_agent_id='reader',
                      on_token=token, return_details=True)
        self.assertEqual(answer['answer'], NO_RECALL_RECORD)
        self.assertEqual(answer['memory_lookup_status'], 'no_match')
        backend.generate.assert_not_called()
        token.assert_called_once_with(NO_RECALL_RECORD)

        model = Mock(supports_reasoning_callback=False, max_output_tokens=512)
        runner = ProjectAgent(self.store.path.parent, model, runs_root=self.store.path.parent / 'runs',
                              personal_memory=self.store, agent_id='reader', capability_mode='assistant',
                              approve_command=lambda _: False)
        received = runner.run(question)
        self.assertEqual(received['status'], 'completed')
        self.assertEqual(received['answer'], NO_RECALL_RECORD)
        self.assertEqual(received['memory_lookup_status'], 'no_match')
        self.assertFalse(received.get('memory_ids'))
        model.complete_tools.assert_not_called()

    def test_recall_with_evidence_or_current_conversation_still_gets_a_model_reply(self):
        question = '我们上次给读书角取的名字是什么？'
        self.store.save_user('读书角名字', '读书角叫蓝芽731。', agent_id='writer')
        backend = Mock()
        backend.generate.return_value = '蓝芽731。'
        for agent, history in [('writer', []), ('reader', [
            {'role': 'user', 'content': '读书角叫蓝芽731。'},
            {'role': 'assistant', 'content': '好。'},
        ])]:
            self.assertEqual(chat(question, history, use_memory=False, api_client=backend,
                                  personal_memory=self.store, read_personal_memory=True, memory_agent_id=agent), '蓝芽731。')
        self.assertEqual(backend.generate.call_count, 2)

    def test_recall_fast_path_does_not_intercept_other_tasks(self):
        for text in ('你有记忆吗？', '上次世界杯冠军是谁？', '帮我翻译：我们上次去了哪里？',
                     '我们上次去了哪里？再帮我推荐一个地方。', '我们上次聊了什么？只回答后删除文件。',
                     '我们之前约定的名字改成云雀916。现在叫什么？'):
            with self.subTest(text=text):
                self.assertFalse(is_standalone_recall_question(text))


if __name__ == '__main__':
    unittest.main()
