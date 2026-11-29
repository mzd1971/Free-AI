import unittest

from project_long_task import finish_round, next_round, recoverable, start_goal


def checked(status='failed', fingerprint='current'):
    code = 0 if status == 'passed' else 1
    return {'fixed_check': {'status': status, 'returncode': code,
                            'fingerprint_after': fingerprint, 'current': True}}


class ProjectLongTaskTests(unittest.TestCase):
    def test_changed_files_can_retry_until_the_captured_budget(self):
        goal = start_goal('python -m unittest', 1, permission_mode='standard')
        first = finish_round(goal, checked())
        self.assertEqual(first['status'], 'ready')
        self.assertTrue(recoverable(first))
        running = next_round(first)
        self.assertEqual((running['id'], running['round']), (first['id'], 2))
        at_limit = finish_round(running, checked(fingerprint='better'))
        self.assertEqual(at_limit['status'], 'budget')
        self.assertFalse(recoverable(at_limit))
        self.assertEqual(finish_round(running, checked('passed'))['status'], 'verified')

    def test_only_current_evidence_marks_a_goal_verified(self):
        goal = start_goal('python -m unittest', 2, permission_mode='automatic')
        result = checked('passed')
        self.assertEqual(finish_round(goal, result, denied=True)['status'], 'blocked')
        self.assertEqual(finish_round(goal, result, stopped=True)['status'], 'paused')
        self.assertEqual(finish_round(goal, {**result, 'task_state': {'uncertain': True}})['status'], 'blocked')
        result['fixed_check']['stale'] = True
        self.assertEqual(finish_round(goal, result)['status'], 'blocked')
