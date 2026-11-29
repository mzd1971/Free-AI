"""Exercise idle scoring without Tk windows, real time or local model processes."""

import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from memory_algorithm_auto import AUTO_SETTING, MODEL_SETTING, MemoryAlgorithmAutomation
from memory_algorithm_runtime import DEFAULT_MODEL_ID


class FakeRoot:
    def __init__(self):
        self.now = 0
        self.next_id = 0
        self.timers = {}
        self.bindings = {}

    def _identity(self):
        self.next_id += 1
        return self.next_id

    def after(self, milliseconds, callback):
        identity = self._identity()
        self.timers[identity] = (self.now + milliseconds / 1000, callback)
        return identity

    def after_cancel(self, identity):
        self.timers.pop(identity)

    def bind(self, sequence, callback, add=None):
        identity = self._identity()
        if add != '+':
            self.bindings[sequence] = {}
        self.bindings.setdefault(sequence, {})[identity] = callback
        return identity

    def unbind(self, sequence, identity):
        del self.bindings[sequence][identity]

    def emit(self, sequence, widget=None):
        event = SimpleNamespace(widget=self if widget is None else widget)
        for callback in tuple(self.bindings[sequence].values()):
            callback(event)

    def advance(self, seconds):
        end = self.now + seconds
        while self.timers:
            identity = min(self.timers, key=lambda key: self.timers[key][0])
            due, callback = self.timers[identity]
            if due > end:
                break
            self.now = due
            del self.timers[identity]
            callback()
        self.now = end


class FakeHost:
    def __init__(self, root, *, client=True):
        self.root = root
        self.busy, self.downloading = False, None
        self.events = queue.Queue()
        self.knowledge = object()
        self.status = Mock()
        self.manager = Mock(catalog={DEFAULT_MODEL_ID: {'kind': 'model'}, 'second-model': {'kind': 'model'}})
        self.manager.ready.return_value = True
        self.saved = {'client_model': 'existing-chat-selection'}
        self.stop = threading.Event()
        if client:
            self.sessions = self.saved
            self.generation_cancel = self.stop
        else:
            self.settings = self.saved
            self.cancel_event = self.stop
        self.jobs = []
        self.job_kind = None

    def submit(self, title, work, done, *, cancellable=False, kind='task'):
        self.busy = True
        self.stop.clear()
        self.job_kind = kind
        self.jobs.append((title, work, done, cancellable))

    def deliver(self):
        while not self.events.empty():
            kind, callback, result = self.events.get_nowait()
            if kind == 'done':
                self.busy = False
            callback(result)

    def execute(self):
        _, work, done, _ = self.jobs[-1]
        self.events.put(('done', done, work()))


class MemoryAlgorithmAutomationTests(unittest.TestCase):
    def setUp(self):
        self.root = FakeRoot()
        self.probes = []
        self.store = Mock()
        self.store.pending.return_value = [object()]
        self.enterContext(patch('memory_algorithm_auto.JudgeStore', return_value=self.store))
        self.compute_busy = self.enterContext(patch('memory_algorithm_auto.compute_busy_reason', return_value=''))
        self.evaluate = self.enterContext(patch('memory_algorithm_auto.evaluate',
                                                return_value={'reviewed': 1, 'remaining': 2}))
        self.enterContext(patch('memory_algorithm_auto.threading.Thread', side_effect=self.defer_thread))

    def defer_thread(self, *, target, args, name, daemon):
        self.assertTrue(daemon)
        self.assertEqual(name, 'freeai-memory-check')
        return SimpleNamespace(start=lambda: self.probes.append((target, args)))

    def setup_automation(self, *, client=True):
        self.host = FakeHost(self.root, client=client)
        self.auto = MemoryAlgorithmAutomation(self.host, clock=lambda: self.root.now)
        self.addCleanup(self.auto.dispose)

    def complete_probe(self, deliver=True):
        target, args = self.probes.pop(0)
        target(*args)
        if deliver:
            self.host.deliver()

    def test_idle_then_runs_one_item_at_a_time_using_current_client_lock(self):
        self.setup_automation()
        self.root.advance(14)
        self.root.emit('<KeyPress>')
        self.root.advance(16)
        self.assertFalse(self.probes)
        self.root.advance(1)
        self.assertEqual(len(self.probes), 1)
        self.complete_probe(deliver=False)
        self.assertFalse(self.host.jobs)
        self.host.deliver()
        self.assertTrue(self.auto.running)
        self.assertTrue(self.host.jobs[0][3])
        self.root.advance(8)
        self.assertFalse(self.probes)
        self.host.execute()
        self.host.deliver()
        self.evaluate.assert_called_once_with(self.host, DEFAULT_MODEL_ID, cancel_event=self.host.stop, limit=1)
        self.host.status.set.assert_called_once_with('记忆算法 · 本批已评 1 条，待评 2 条')
        self.assertEqual(self.host.saved, {'client_model': 'existing-chat-selection'})
        self.assertFalse(self.auto.running)
        self.root.advance(8)
        self.complete_probe()
        self.assertEqual(len(self.host.jobs), 2)

    def test_off_unavailable_or_empty_does_not_submit_a_scoring_task(self):
        self.setup_automation()
        self.host.saved.update({AUTO_SETTING: '0', MODEL_SETTING: 'second-model'})
        self.root.advance(15)
        self.assertFalse(self.probes)
        self.host.saved[AUTO_SETTING] = '1'
        self.host.manager.ready.return_value = False
        self.root.advance(8)
        self.complete_probe()
        self.host.manager.ready.assert_called_once_with('second-model')
        self.store.pending.assert_not_called()
        self.host.manager.ready.return_value = True
        self.store.pending.return_value = []
        self.root.advance(8)
        self.complete_probe()
        self.store.pending.assert_called_once_with('second-model')
        self.compute_busy.assert_not_called()
        self.assertFalse(self.host.jobs)
        self.host.manager.install.assert_not_called()
        self.evaluate.assert_not_called()

    def test_rechecks_download_activity_and_model_choice_before_submission(self):
        self.setup_automation()
        self.host.busy = True
        self.root.advance(15)
        self.assertFalse(self.probes)
        self.host.busy = False
        self.host.downloading = 'package'
        self.root.advance(8)
        self.assertFalse(self.probes)
        self.host.downloading = None
        self.root.advance(8)
        self.complete_probe(deliver=False)
        self.root.emit('<ButtonPress>')
        self.host.deliver()
        self.assertFalse(self.host.jobs)
        self.root.advance(16)
        self.complete_probe(deliver=False)
        self.host.saved[MODEL_SETTING] = 'second-model'
        self.host.deliver()
        self.assertFalse(self.host.jobs)
        self.root.advance(8)
        self.complete_probe()
        self.host.execute()
        self.host.deliver()
        self.evaluate.assert_called_once_with(self.host, 'second-model', cancel_event=self.host.stop, limit=1)

    def test_standalone_cancel_delays_restart_and_refreshes_panel(self):
        self.setup_automation(client=False)
        self.host.memory_algorithm = Mock()
        self.root.advance(15)
        self.complete_probe()
        self.assertEqual(self.host.job_kind, 'memory-judge')
        self.host.cancel_event.set()
        self.host.execute()
        self.host.deliver()
        self.evaluate.assert_not_called()
        self.host.memory_algorithm.refresh.assert_called_once_with()
        self.assertFalse(self.auto.running)
        self.root.advance(59)
        self.assertFalse(self.probes)
        self.root.advance(5)
        self.complete_probe()
        self.assertEqual(len(self.host.jobs), 2)

    def test_compute_contention_and_evaluation_failure_back_off(self):
        self.setup_automation()
        self.compute_busy.return_value = 'another worker'
        self.root.advance(15)
        self.complete_probe()
        self.assertFalse(self.host.jobs)
        self.host.status.set.assert_not_called()
        self.root.advance(59)
        self.assertFalse(self.probes)
        self.compute_busy.return_value = ''
        self.root.advance(5)
        self.complete_probe()
        self.evaluate.return_value = {'failed': 1}
        self.host.trainer = SimpleNamespace(memory_algorithm=Mock())
        self.host.execute()
        self.host.deliver()
        self.host.trainer.memory_algorithm.refresh.assert_called_once_with()
        self.root.advance(59)
        self.assertFalse(self.probes)
        self.root.advance(5)
        self.complete_probe()
        self.assertEqual(len(self.host.jobs), 2)

    def test_dispose_clears_only_its_bindings_and_discards_pending_callback(self):
        other = Mock()
        self.root.bind('<KeyPress>', other)
        self.setup_automation()
        self.root.advance(15)
        self.complete_probe(deliver=False)
        self.root.emit('<Destroy>', widget=object())
        self.assertTrue(self.root.timers)
        self.root.emit('<Destroy>')
        self.assertFalse(self.root.timers)
        self.root.emit('<KeyPress>')
        other.assert_called_once()
        self.host.deliver()
        self.assertFalse(self.host.jobs)
        self.assertFalse(self.host.stop.is_set())

    def test_dispose_cancels_its_running_job_without_refreshing_destroyed_ui(self):
        self.setup_automation()
        self.host.memory_algorithm = Mock()
        self.root.advance(15)
        self.complete_probe()
        self.auto.dispose()
        self.assertTrue(self.host.stop.is_set())
        self.assertFalse(self.auto.running)
        self.host.execute()
        self.host.deliver()
        self.host.memory_algorithm.refresh.assert_not_called()
        self.evaluate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
