"""Ensure experience judging remains local, scoped and cancellable."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from epistemology import KnowledgeStore
from experience_judge import JudgeStore
from memory_algorithm_runtime import DEFAULT_MODEL_ID, SCORE_SCHEMA, evaluate


class MemoryAlgorithmRuntimeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(scratch.cleanup)
        self.knowledge = KnowledgeStore(Path(scratch.name) / 'knowledge.sqlite3')
        self.identity = self.knowledge.record('某个有用的做法', '需要更多证据确认')
        manager = SimpleNamespace(catalog={DEFAULT_MODEL_ID: {'kind':'model'}}, ready=Mock(return_value=True))
        self.app = SimpleNamespace(knowledge=self.knowledge, manager=manager)
        self.cancel = threading.Event()
        self.runtime = SimpleNamespace(last_reasoning='previous', last_usage={'previous':True},
                                       last_context_notice='', generate=Mock(return_value=json.dumps({
            'rationality':70,'correctness':None,'objectivity':70,'confidence':60,
            'recommendation':'review','reasons':['需要核实'],'evidence_gaps':['缺少证据']})))

    def test_local_generation_uses_no_history_and_does_not_record_another_experience(self):
        original = self.knowledge.episode(self.identity)
        with patch('memory_algorithm_runtime.compute_busy_reason', return_value=''), patch(
                'qwen_chat.runtime', return_value=self.runtime), patch('qwen_chat.chat') as chat:
            result = evaluate(self.app, DEFAULT_MODEL_ID, cancel_event=self.cancel)
        self.assertEqual(result['reviewed'], 1)
        chat.assert_not_called()
        options = self.runtime.generate.call_args.kwargs
        self.assertEqual(options['history'], [])
        self.assertEqual(options['response_schema'], SCORE_SCHEMA)
        self.assertEqual(options['model_id'], DEFAULT_MODEL_ID)
        self.assertIs(options['cancel_event'], self.cancel)
        self.assertEqual(self.knowledge.episode(self.identity), original)
        self.assertEqual(len(self.knowledge.recent()), 1)
        self.assertEqual(self.runtime.last_reasoning, 'previous')

    def test_missing_model_never_loads_or_downloads(self):
        self.app.manager.ready.return_value = False
        with patch('qwen_chat.runtime') as runtime:
            with self.assertRaises(ValueError):
                evaluate(self.app, DEFAULT_MODEL_ID, cancel_event=self.cancel)
        runtime.assert_not_called()

    def test_other_process_busy_does_not_store_a_permanent_scoring_failure(self):
        with patch('memory_algorithm_runtime.compute_busy_reason', return_value='占用中'), patch('qwen_chat.runtime') as runtime:
            with self.assertRaises(RuntimeError):
                evaluate(self.app, DEFAULT_MODEL_ID, cancel_event=self.cancel)
        runtime.assert_not_called()
        self.assertEqual(JudgeStore(self.knowledge).history('episode', self.identity), [])

    def test_cancellation_discards_partial_score_and_restores_chat_metadata(self):
        def cancelled(*args, **kwargs):
            self.runtime.last_reasoning = 'incomplete judging'
            self.cancel.set()
            raise RuntimeError('cancelled')
        self.runtime.generate.side_effect = cancelled
        with patch('memory_algorithm_runtime.compute_busy_reason', return_value=''), patch(
                'qwen_chat.runtime', return_value=self.runtime):
            result = evaluate(self.app, DEFAULT_MODEL_ID, cancel_event=self.cancel)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['failed'], 0)
        self.assertEqual(JudgeStore(self.knowledge).history('episode', self.identity), [])
        self.assertEqual(self.runtime.last_reasoning, 'previous')
