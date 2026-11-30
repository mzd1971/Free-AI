"""Check that the learned conclusion follows the evidence rather than the scenario."""
import unittest
from unittest.mock import patch

from light_experiment import LightDay
from light_inquiry import SensorCase, infer, plan_probe


class LightInquiryTest(unittest.TestCase):
    def test_same_reading_with_different_history_requires_revision(self):
        cases = [SensorCase(1, False, False), SensorCase(10, False, True),
                 SensorCase(7, True, True), SensorCase(3, True, False)]
        original = infer(cases, 20)
        self.assertEqual(original['single'], [4, 7])
        self.assertEqual(plan_probe(cases, original)['raw'], 7)

        cases.append(SensorCase(7, False, False))
        revised = infer(cases, 20)
        self.assertIsNone(revised['single'])
        self.assertEqual(revised['by_state'], {'start': [8, 10], 'keep': [4, 7]})

        # The same reading and same prior state with opposite output defeats both forms.
        cases.append(SensorCase(7, False, True))
        self.assertIsNone(infer(cases, 20)['preferred'])

    def test_a_probe_that_confirms_the_prediction_does_not_retract(self):
        with patch('light_experiment._START_AT', 330), patch('light_experiment._KEEP_AT', 330):
            day = LightDay('test')
            while not day.finished:
                day.advance()
            self.assertEqual(len(day.observations), 96)
            self.assertIsNone(day.revision)
            revision = day.challenge()
        self.assertFalse(revision['contradicted'])
        self.assertEqual(revision['fit']['preferred'], 'single')
        self.assertIsNone(day.challenge())
