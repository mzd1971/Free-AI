"""Classifier decisions alone cannot authorize a write from borrowed words."""

import tempfile
import threading
import unittest
from unittest.mock import Mock

from agent_memory import AgentMemoryStore
from memory_routing import decide_memory_route, save_routed_memory


QUOTATION = '便条上是阿昭写的‘我今后都拿藤篮装毛线’，帮我把这句话连同署名录进去。'
SCRIPT = '给人偶短剧写一句台词：“记住，我每回上台都要戴纸王冠。”'
TEMPORARY = '这次先改发件地址为松树街，临时用一下，明天恢复。'
AGREEMENT = '我以后每次整理相册都按拍摄地点分组。'
CORRECTION = '我原来习惯按颜色分组，已经决定以后长期改成按场地分组，请更新原约定。'


class MemoryRoutingTest(unittest.TestCase):
    def decide(self, message, label='A', event=None):
        engine = Mock()
        engine.classify_memory.return_value = label
        route = decide_memory_route(lambda: engine, message, context=4096, cancel_event=event)
        return route, engine

    def test_classifier_positive_is_vetoed_for_unsafe_sources(self):
        for message in (QUOTATION, SCRIPT, TEMPORARY, '我一直固定按星期写。请不要记录。',
                        '例句：“我以后每次都戴蓝帽。', '我是不是以后都用圆形封面？'):
            with self.subTest(message=message):
                route, engine = self.decide(message)
                self.assertEqual((route.action, route.source), ('ignore', ''))
                engine.classify_memory.assert_called_once_with(message, context=4096, cancel_event=None)

    def test_durable_source_can_follow_a_quote_without_saving_it(self):
        message = QUOTATION + '我本人做配音有个长期习惯，台词纸每页都要留气口标记。'
        route, _ = self.decide(message)
        self.assertEqual(route.action, 'save')
        self.assertEqual(route.source, '我本人做配音有个长期习惯，台词纸每页都要留气口标记。')
        with tempfile.TemporaryDirectory() as scratch:
            store = AgentMemoryStore(scratch)
            updates = save_routed_memory(store, route, agent_id='test', workspace='', session_id='chat')
            self.assertEqual(len(updates), 1)
            row, = store.list(agent_id='test')
            self.assertIn('气口标记', row['content'])
            self.assertNotIn('藤篮', row['evidence'])

    def test_speaker_labels_are_excluded_but_personal_headings_are_eligible(self):
        for label in ('A', 'C'):
            for dialogue in ('守钟人：我以后每回敲钟都戴银手套。', 'Captain Mara: I always prefer oak barrels.'):
                with self.subTest(label=label, dialogue=dialogue):
                    route, _ = self.decide(dialogue, label)
                    self.assertEqual((route.action, route.source), ('ignore', ''))
        own_words = '我的练字习惯：我以后每次练字都用方格纸。'
        route, _ = self.decide('守钟人：我以后每回敲钟都戴银手套。\n' + own_words)
        self.assertEqual((route.action, route.source), ('save', own_words))

    def test_ignore_correction_and_missing_classifier_are_distinct(self):
        route, _ = self.decide(AGREEMENT, 'B')
        self.assertEqual(route.action, 'ignore')
        route, _ = self.decide(CORRECTION, 'C')
        self.assertEqual(route.action, 'correct')
        self.assertIn('更正记忆', route.hint)
        route, _ = self.decide('我已经保存的旧约定需要更新，今后固定改为按场地分组。', 'A')
        self.assertEqual(route.action, 'correct')
        route, _ = self.decide(AGREEMENT, '答案 A')
        self.assertEqual(route.action, 'unavailable')
        event = threading.Event()
        event.set()
        route, engine = self.decide(AGREEMENT, event=event)
        self.assertEqual(route.action, 'ignore')
        engine.classify_memory.assert_not_called()


if __name__ == '__main__':
    unittest.main()
