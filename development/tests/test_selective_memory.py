"""Exercise selective writes through the real memory store without a model."""

import json
import tempfile
import unittest
from unittest.mock import Mock

from agent_memory import AgentMemoryStore
from memory_learning import learn_from_turn
from shared_experience import record_shared_experience


class SelectiveMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = AgentMemoryStore(temporary.name)

    def learn(self, user, entries, answer='好的。', **options):
        generator = Mock(return_value=json.dumps(entries, ensure_ascii=False))
        result = learn_from_turn(user, answer, generator, self.store, **options)
        return result, generator

    def record(self, user, answer, **options):
        return record_shared_experience(self.store, user, answer, session_id='selective',
                                        turn_key=1, **options)

    def test_ordinary_turns_skip_both_writes_even_with_a_substantive_answer(self):
        for message in ('你好！', '折射望远镜适合观测什么？', '给我写一段排序代码。',
                        '我喜欢的书是什么？', '我的项目怎么用 pytest 检查',
                        '翻译这句话：我平常喜欢喝咖啡。', '给这些标题统一用宋体。',
                        '你有记忆吗？', '你好，你有记忆吗', '支持跨会话记忆吗？',
                        '你会记录这次返修吗？', '列出你的长期记忆。',
                        '你能保存跨会话的记忆吗？', 'How does your memory work?',
                        'Can you remember things between conversations?',
                        'Remember how we previously named the project?'):
            with self.subTest(message=message):
                answer = '以后请用英文回答。你的项目代号是蓝杉。'
                result, generator = self.learn(message, [
                    {'title': '项目名称', 'content': answer, 'kind': 'fact'},
                ], answer)
                self.assertEqual(result, [])
                generator.assert_not_called()
                self.assertIsNone(self.record(message, answer))
        self.assertEqual(self.store.list(), [])

    def test_mixed_turn_only_offers_stable_user_text_for_extraction(self):
        preference = '以后请用简体中文回答。'
        question = '你有跨会话记忆吗？'
        pasted = '我喜欢使用纯英文。'
        artifact = '本次用户指令优先，其次是人工记忆，再其次是 AI 记忆。'
        entries = [
            {'title': '语言偏好', 'content': preference, 'kind': 'preference', 'evidence_quote': preference},
            {'title': '英文偏好', 'content': pasted, 'kind': 'preference', 'evidence_quote': pasted},
        ]
        result, generator = self.learn(f'{question}\n{preference}\n> {pasted}\n{artifact}', entries)
        self.assertEqual([row['title'] for row in result], ['语言偏好'])
        self.assertEqual(json.loads(generator.call_args.args[0].splitlines()[-1]), {'用户消息': preference})
        self.assertEqual(self.store.get(result[0]['id'])['evidence'], '用户原话：' + preference)

    def test_assistant_explanation_and_prompt_artifacts_do_not_become_user_facts(self):
        message = '我平常喜欢把手稿写在纸上。'
        answer = '你的账号已经开启跨会话记忆。'
        result, _ = self.learn(message, [
            {'title': '记忆设置', 'content': answer, 'kind': 'fact', 'evidence_quote': message},
            {'title': '长期偏好', 'content': '每项包含 title、kind、content 三个字符串字段，可另加 evidence_quote 来源摘录。',
             'kind': 'preference', 'evidence_quote': message},
        ], answer)
        self.assertEqual(result, [])
        self.assertEqual(self.store.list(), [])
        pasted = '下面是助手回答：\n我的生日是五月三日。\n我平常喜欢收集邮票。'
        result, generator = self.learn(pasted, [])
        self.assertEqual(result, [])
        generator.assert_not_called()

    def test_stable_fact_and_explicit_note_remain_automatic(self):
        for title, message in (('地址', '我住在杭州。'), ('展品编号', '请记住：第六号展品叫白桦。')):
            with self.subTest(message=message):
                result, generator = self.learn(message, [
                    {'title': title, 'content': message, 'kind': 'fact', 'evidence_quote': message},
                ], agent_id='other')
                generator.assert_called_once()
                self.assertEqual(self.store.get(result[0]['id'])['evidence'], '用户原话：' + message)
        self.assertEqual(self.store.list(), [])

    def test_collaboration_requires_a_new_agreement_or_shared_event(self):
        for user, answer in (
            ('我们上次给画册定的名字是什么？', '之前叫白桦。'),
            ('我们一起讨论一下常见的笔记方法。', '可以用纸质笔记。'),
            ('我们一起给这些读书笔记起个名字吧。', '可以继续想几个备选。'),
            ('我们一起定下的纸质笔记真好用。', '是的。'),
            ('新增预约功能。', '预约功能开发完成。'),
        ):
            with self.subTest(user=user):
                self.assertIsNone(self.record(user, answer))
        row = self.record('一起给这个读书角取个名字吧。', '那就叫松灯。', agent_id='other')
        self.assertIn('那就叫松灯', row['content'])
        self.assertEqual(self.store.list(), [])
        self.store.delete(row['id'])
        self.assertIsNone(self.record('一起给这个读书角取个名字吧。', '那就叫松灯。', agent_id='other'))

    def test_confirmed_shared_decision_is_saved_with_source(self):
        user = '我们给一起设计的读书角取名为白栀，第一层书架用于摆绘本。'
        row = self.record(user, '白栀读书角的第一层用来摆绘本。')
        self.assertIn('用户原话：' + user, row['content'])
        self.assertIn('对话 selective · 回复 1', row['evidence'])


if __name__ == '__main__':
    unittest.main()
