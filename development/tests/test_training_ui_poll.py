"""Training event bursts leave time for Tk input and painting."""

from queue import Queue
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from trainer_app import TrainerApp


class TrainingPollTests(unittest.TestCase):
    def app(self):
        return SimpleNamespace(events=Queue(), root=SimpleNamespace(after=Mock(return_value='pending')),
                               poll=Mock(), poll_id='current', _disposed=False, _finish_task=Mock())

    def test_caps_event_count_without_reordering_completion(self):
        app = self.app()
        received = []
        for number in range(66):
            app.events.put(('update', received.append, number))
        app.events.put(('done', received.append, 'done'))
        app._finish_task.side_effect = lambda _, callback, value: callback(value)

        with patch('trainer_app.monotonic', return_value=0, create=True):
            TrainerApp.poll(app)
            self.assertEqual(received, list(range(64)))
            app.root.after.assert_called_once_with(8, app.poll)
            app._finish_task.assert_not_called()
            TrainerApp.poll(app)

        self.assertEqual(received, [*range(66), 'done'])
        app._finish_task.assert_called_once()
        self.assertEqual(app.root.after.call_args.args, (80, app.poll))
        self.assertEqual(app.poll_id, 'pending')

    def test_yields_when_processing_consumes_the_time_budget(self):
        app = self.app()
        received = []
        for number in range(4):
            app.events.put(('update', received.append, number))

        with patch('trainer_app.monotonic', side_effect=(0, .004, .009), create=True):
            TrainerApp.poll(app)

        self.assertEqual(received, [0, 1])
        self.assertEqual(app.events.qsize(), 2)
        app.root.after.assert_called_once_with(8, app.poll)
