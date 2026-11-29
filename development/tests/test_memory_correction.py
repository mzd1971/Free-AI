"""Exercise chat corrections and guarded undo against the real memory store."""

from datetime import datetime, timezone
import tempfile
import unittest

from agent_memory import AgentMemoryStore
from memory_correction import apply_correction, correction_candidates, parse_correction, undo_correction
from shared_experience import experience_session_id


class MemoryCorrectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.instant = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.store = AgentMemoryStore(directory.name, clock=lambda: self.instant)

    def candidates(self, message, *, agent_id='freeai'):
        return correction_candidates(self.store, parse_correction(message), agent_id=agent_id)

    def apply(self, message, row, *, agent_id='freeai'):
        return apply_correction(self.store, parse_correction(message), row, agent_id=agent_id, message=message)

    def test_only_whole_user_lines_with_explicit_intent(self):
        correction = parse_correction('纠正记忆：语言偏好 = 使用英文。')
        self.assertEqual((correction.target, correction.content), ('语言偏好', '使用英文。'))
        self.assertEqual(parse_correction('更正记忆：语言偏好 = 使用英文。'), correction)
        for message in (
            '读书角现在叫云雀，以后就这么叫',
            '读书角现在叫「云雀」，以后就这么叫',
            '读书角现在叫云雀。今后都这样叫！',
            '读书角现在叫云雀 从今天起就这么叫',
        ):
            self.assertEqual(parse_correction(message).content, '读书角叫云雀。')
        for message in (
            '读书角现在叫什么？', '读书角现在叫云雀吗，以后就这么叫？',
            '读书角现在叫云雀。', '读书角现在叫云雀还是山雀，以后就这么叫',
            '读书角现在叫云雀，以后就这么叫，顺便画个图',
            '> 纠正记忆：语言偏好 = 英文', '\x60\x60\x60\n纠正记忆：语言偏好 = 英文\n\x60\x60\x60',
            '“读书角现在叫云雀，以后就这么叫”', '    纠正记忆：语言偏好 = 英文',
            '助手说：纠正记忆：语言偏好 = 英文',
            '下面是助手回答：\n纠正记忆：语言偏好 = 英文',
            '纠正记忆：语言偏好 = 英文\n顺便写句英文',
            '纠正记忆：语言偏好 = 英文，然后帮我写代码',
        ):
            with self.subTest(message=message):
                self.assertIsNone(parse_correction(message))

    def test_candidates_are_exact_and_current_active_personal_records(self):
        message = '纠正记忆：名称 = 云雀'
        personal = self.store.save_user('名称', '原值', agent_id='me')
        self.store.save_user('名称', '全局条目', scope='global')
        self.store.save_user('名称', '项目条目', scope='project', workspace='.', agent_id='me')
        self.store.save_user('名称', '其他助手条目', agent_id='other')
        self.store.remember_training('名称', '训练条目', evidence='训练记录')
        self.store.save_user('关于名称的说明', '模糊匹配', agent_id='me')
        self.assertEqual(self.candidates(message, agent_id='ME'), [personal])
        self.assertEqual(self.candidates(message), [])
        with self.assertRaises(ValueError):
            self.apply(message, personal)
        self.store.set_status(personal['id'], 'pending')
        self.assertEqual(self.candidates(message, agent_id='me'), [])
        self.store.set_status(personal['id'], 'disabled')
        self.assertEqual(self.candidates(message, agent_id='me'), [])
        self.store.set_status(personal['id'], 'active')
        with self.store._connect(write=True) as db:
            db.execute('UPDATE memories SET archived=1 WHERE id=?', (personal['id'],))
        self.assertEqual(self.candidates(message, agent_id='me'), [])

    def test_multiple_matching_names_do_not_merge_and_shared_source_is_user_only(self):
        message = '读书角现在叫云雀，以后就这么叫'
        personal = self.store.save_user('读书角的名字', '甲')
        self.store.save_user('读书角', '维护书单，每周更换。')
        selected = self.store.remember_shared_experience(
            '我们给一起设计的读书角取名为松灯。', '读书角的新名字是松灯。', session_id='chat', turn_key=1,
        )
        self.store.remember_shared_experience(
            '我们一起给读书角取名吧。', '那就叫月桂。', session_id='chat', turn_key=2,
        )
        self.store.remember_shared_experience(
            '读书角', '读书角叫松灯。', session_id='chat', turn_key=3,
        )
        self.assertCountEqual(self.candidates(message), [personal, selected])
        receipt = self.apply(message, selected)
        after = receipt['after']
        self.assertTrue(receipt['changed'])
        self.assertEqual(after['id'], selected['id'])
        self.assertEqual(after['title'], '读书角的名字')
        self.assertEqual(after['content'], '读书角叫云雀。')
        self.assertEqual(after['evidence'], '用户原话：' + message)
        self.assertTrue(after['verified'])
        self.assertEqual(after['source'], 'user')
        self.assertEqual(after['kind'], 'fact')
        self.assertEqual(self.store.get(personal['id']), personal)
        context = self.store.before_call('读书角的名字是什么？', allowed_ids=[selected['id']])['context']
        self.assertIn('云雀', context)
        self.assertNotIn('松灯', context)
        self.assertIsNone(self.store.remember_shared_experience(
            '我们给一起设计的读书角取名为松灯。', '读书角的新名字是松灯。', session_id='chat', turn_key=1,
        ))
        self.assertFalse(self.apply(message, selected)['changed'])
        self.assertEqual(len(self.store.revisions(selected['id'])), 1)
        self.store.mark_used([selected['id']])
        restored = undo_correction(self.store, receipt, agent_id='freeai')
        self.assertEqual(experience_session_id(restored), 'chat')
        for field in ('title', 'content', 'kind', 'source', 'verified', 'evidence', 'origin', 'retention_state'):
            self.assertEqual(restored[field], selected[field], field)
        self.assertEqual(restored['access_count'], 1)
        self.assertTrue(restored['last_access'])
        self.assertEqual(
            [row['content'] for row in self.store.revisions(selected['id'])],
            [after['content'], selected['content']],
        )
        with self.assertRaises(ValueError):
            undo_correction(self.store, receipt, agent_id='freeai')

    def test_explicit_shared_correction_replaces_the_old_excerpt_title(self):
        selected = self.store.remember_shared_experience(
            '读书角的名字是松灯。', '收到了，以后叫松灯。', session_id='chat', turn_key=1,
        )
        message = '纠正记忆：读书角的名字是松灯。 = 读书角的名字是云雀。'
        self.assertEqual(self.candidates(message), [selected])
        receipt = self.apply(message, selected)
        context = self.store.before_call('读书角叫什么？')['context']
        self.assertIn('云雀', context)
        self.assertNotIn('松灯', context)
        self.assertEqual(self.candidates(message), [])
        self.assertFalse(self.apply(message, selected)['changed'])
        self.assertEqual(undo_correction(self.store, receipt, agent_id='freeai')['title'], selected['title'])

    def test_concurrent_update_rejects_candidate_and_stale_undo_with_fixed_clock(self):
        first = '纠正记忆：名称 = 云雀'
        second = '纠正记忆：名称 = 山雀'
        original = self.store.remember('名称', '松灯', evidence='用户原话：松灯')
        receipt = self.apply(first, original)
        with self.assertRaises(ValueError):
            self.apply(second, original)
        second_receipt = self.apply(second, receipt['after'])
        self.apply(first, second_receipt['after'])
        with self.assertRaises(ValueError):
            undo_correction(self.store, receipt, agent_id='freeai')
        self.assertEqual(self.store.get(original['id'])['content'], '云雀')

    def test_credentials_and_invalid_text_do_not_change_memory(self):
        original = self.store.save_user('名称', '松灯')
        for value in ('密码是示例密码', 'password = example-secret', '含有\x00文本', '\ud800'):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                self.apply('纠正记忆：名称 = ' + value, original)
        self.assertEqual(self.store.get(original['id']), original)
        self.assertEqual(self.store.revisions(original['id']), [])


if __name__ == '__main__':
    unittest.main()
