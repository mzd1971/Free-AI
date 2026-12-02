"""Collect local training data issues while matching the training loader."""
import codecs
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import training_desktop as training


def sample(identity, prompt='问题', response='参考回答', *, escaped=True):
    return json.dumps({'id': identity, 'prompt': prompt, 'response': response},
                      ensure_ascii=escaped).encode('utf-8')


class TrainingDataAuditTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.directory = Path(directory)

    def seed_valid_splits(self):
        for index, filename in enumerate(training.FILES):
            (self.directory / filename).write_bytes(sample(f'split-{index}', f'独立问题 {index}'))

    def test_reports_multiple_line_and_file_problems_without_touching_data(self):
        train, validation, test, general = training.FILES
        (self.directory / train).write_bytes(codecs.BOM_UTF8 + sample('good') + b'\r\n\n{bad}\r\n\xff\n'
                                             + b'{"id":"missing","prompt":"x"}\n'
                                             + sample('unicode', '问题', '\ud800') + b'\n')
        (self.directory / validation).write_bytes(codecs.BOM_UTF8 + b' \r\n\t\n')
        (self.directory / general).write_bytes(sample('general', '另一个问题'))
        before = {file.name: file.read_bytes() for file in self.directory.iterdir()}

        report = training.audit_training_data(self.directory)
        self.assertEqual(tuple(report['splits']), training.FILES)
        self.assertEqual(report['splits'], {
            train: {'rows': 1, 'issue_count': 4}, validation: {'rows': 0, 'issue_count': 1},
            test: {'rows': 0, 'issue_count': 1}, general: {'rows': 1, 'issue_count': 0},
        })
        self.assertEqual(report['issue_count'], 6)
        self.assertEqual([(issue['filename'], issue['line']) for issue in report['issues']],
                         [(train, 3), (train, 4), (train, 5), (train, 6), (validation, None), (test, None)])
        for issue, expected in zip(report['issues'], ('JSON', 'UTF-8', '非空', 'Unicode', '没有样本', '缺少')):
            self.assertIn(expected, issue['message'])
        self.assertEqual({file.name: file.read_bytes() for file in self.directory.iterdir()}, before)

    def test_marks_the_first_location_of_each_duplicate_with_matching_training_rules(self):
        self.seed_valid_splits()
        train, validation, *_ = training.FILES
        (self.directory / train).write_bytes(b'\n' + b'\n'.join((sample('same', ' 原始题目 '),
            sample('same', '另外一题'), sample('other', '原始题目'), sample(' same ', '新题目'))))
        (self.directory / validation).write_bytes(sample('same', '原始题目'))
        report = training.audit_training_data(self.directory)
        self.assertEqual(report['issue_count'], 4)
        self.assertEqual(report['splits'][train], {'rows': 4, 'issue_count': 2})
        self.assertEqual(report['splits'][validation], {'rows': 1, 'issue_count': 2})
        self.assertEqual([(issue['filename'], issue['line'], issue['message']) for issue in report['issues']],
                         [(train, 3, '编号重复。'), (train, 4, '问题重复。'),
                          (validation, 1, '编号重复。'), (validation, 1, '问题重复。')])
        self.assertTrue(all((issue['other_filename'], issue['other_line']) == (train, 2) for issue in report['issues']))
        with self.assertRaisesRegex(ValueError, '重复'):
            training.inspect_data(self.directory)

    def test_literal_separators_inside_json_are_diagnosed_but_escaped_data_passes(self):
        self.seed_valid_splits()
        train = self.directory / training.FILES[0]
        unusual = ('\u0085', '\u2028', '\u2029')
        train.write_bytes(b'\n'.join(sample(f'id-{idx}', f'前{separator}后', escaped=False)
                                     for idx, separator in enumerate(unusual)))
        report = training.audit_training_data(self.directory)
        self.assertEqual([issue['line'] for issue in report['issues']], [1, 2, 3])
        self.assertTrue(all('未转义' in issue['message'] for issue in report['issues']))
        with self.assertRaises(ValueError):
            training.inspect_data(self.directory)

        # A literal separator between complete objects is still accepted by the
        # existing training loader, regardless of how the source is formatted.
        train.write_bytes('\u2028'.encode('utf-8').join(sample(f'id-{idx}', f'前{separator}后', escaped=True)
                                                        for idx, separator in enumerate(unusual)))
        report = training.audit_training_data(self.directory)
        self.assertEqual(report['issues'], [])
        self.assertEqual({filename: split['rows'] for filename, split in report['splits'].items()},
                         training.inspect_data(self.directory))

    def test_caps_visible_issues_without_capping_the_count_or_training_line_length(self):
        self.seed_valid_splits()
        train = self.directory / training.FILES[0]
        train.write_bytes(b'{bad}\n' * 127 + sample('long', '词' * (1024 * 1024 + 1), escaped=False))
        report = training.audit_training_data(self.directory)
        self.assertEqual(report['issue_count'], 127)
        self.assertEqual(report['splits'][train.name], {'rows': 1, 'issue_count': 127})
        self.assertEqual(len(report['issues']), 100)
        self.assertEqual(report['issues'][-1]['line'], 100)

    def test_checks_file_stability_at_the_end_of_the_report(self):
        self.seed_valid_splits()
        train = self.directory / training.FILES[0]
        stamp = training._split_stamp
        scans = 0

        def changing(path):
            nonlocal scans
            if path == train:
                scans += 1
                if scans == 2:
                    train.write_bytes(train.read_bytes() + b'\n' + sample('external', '外部写入'))
            return stamp(path)

        with patch('training_desktop._split_stamp', side_effect=changing):
            report = training.audit_training_data(self.directory)
        self.assertEqual(report['issue_count'], 1)
        self.assertEqual(report['issues'][0]['filename'], train.name)
        self.assertIsNone(report['issues'][0]['line'])
        self.assertIn('发生变化', report['issues'][0]['message'])
        self.assertEqual(training.audit_training_data(self.directory)['splits'][train.name]['rows'], 2)

    def test_cancellation_before_and_during_an_audit(self):
        self.seed_valid_splits()
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(InterruptedError):
            training.audit_training_data(self.directory, cancel_event=cancelled)

        class CancelDuringScan:
            polls = 0

            def is_set(self):
                self.polls += 1
                return self.polls >= 7

        with self.assertRaises(InterruptedError):
            training.audit_training_data(self.directory, cancel_event=CancelDuringScan())
