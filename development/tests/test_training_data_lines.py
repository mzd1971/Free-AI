"""Original-line inspection for an unchanged local data audit."""
import codecs
import hashlib
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import training_desktop as training


def sample(identity, prompt='问题', response='回答'):
    return json.dumps({'id': identity, 'prompt': prompt, 'response': response}, ensure_ascii=False).encode('utf-8')


class TrainingDataLineTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.directory = Path(directory)
        self.train, self.validation, *_ = training.FILES
        self.train_path = self.directory / self.train

    def test_reads_malformed_utf8_without_edit_handles_and_keeps_inputs_unchanged(self):
        original = codecs.BOM_UTF8 + b'\xffbad\r\n\t{bad}\r\n' + sample('literal', '前\u2028后') + b'\n'
        self.train_path.write_bytes(original)
        report = training.audit_training_data(self.directory)
        stamps = report['stamps']
        self.assertEqual(tuple(stamps), training.FILES)
        self.assertEqual(stamps[self.train], training._split_stamp(self.train_path))
        self.assertTrue(all(stamps[name] is None for name in training.FILES[1:]))
        self.assertEqual(training.read_training_data_line(self.directory, self.train, 1, stamps[self.train]),
                         {'text': '�bad', 'truncated': False, 'revision': None})
        self.assertEqual(training.read_training_data_line(self.directory, self.train, 2, stamps[self.train]),
                         {'text': '\t{bad}', 'truncated': False, 'revision': None})
        self.assertIsNone(training.read_training_data_line(self.directory, self.train, 3, stamps[self.train])['revision'])
        self.assertEqual(self.train_path.read_bytes(), original)
        self.assertEqual(list(self.directory.iterdir()), [self.train_path])

    def test_only_valid_training_rows_provide_a_revision_with_full_editor_content(self):
        content = sample('train', '前😀', '需要完整保留的答案')
        raw = codecs.BOM_UTF8 + content + b'\r\n'
        self.train_path.write_bytes(raw)
        validation = self.directory / self.validation
        validation.write_bytes(sample('validation', '独立问题') + b'\n')
        stamps = training.audit_training_data(self.directory)['stamps']
        selected = training.read_training_data_line(self.directory, self.train, 1, stamps[self.train])
        self.assertEqual(selected, {'text': content.decode('utf-8'), 'truncated': False,
                                   'revision': hashlib.sha256(raw).hexdigest()})
        self.assertEqual(training.read_training_sample(self.directory, 1, selected['revision']), json.loads(content))
        read_only = training.read_training_data_line(self.directory, self.validation, 1, stamps[self.validation])
        self.assertIsNone(read_only['revision'])
        self.assertEqual(json.loads(read_only['text'])['id'], 'validation')

    def test_long_preceding_lines_do_not_shift_physical_location_and_selected_display_is_bounded(self):
        first = b'x' * (training._PREVIEW_LINE_LIMIT + 50)
        next_line = sample('second', '实际选中项', '完整回答')
        self.train_path.write_bytes(first + b'\r\n' + next_line + b'\r')
        stamp = training.audit_training_data(self.directory)['stamps'][self.train]
        long_line = training.read_training_data_line(self.directory, self.train, 1, stamp)
        self.assertEqual(long_line, {'text': 'x' * training._AUDIT_LINE_DISPLAY_LIMIT, 'truncated': True,
                                    'revision': None})
        second = training.read_training_data_line(self.directory, self.train, 2, stamp)
        self.assertEqual(second['text'], next_line.decode('utf-8'))
        self.assertEqual(training.read_training_sample(self.directory, 2, second['revision']), json.loads(next_line))
        with self.assertRaisesRegex(ValueError, '该行已不存在'):
            training.read_training_data_line(self.directory, self.train, 3, stamp)

    def test_counts_single_cr_and_split_crlf_and_retains_the_exact_endings_in_revision(self):
        body = sample('train', '边界测试')
        self.train_path.write_bytes(b'a\r\nb\rc\r\n\r\n' + body + b'\r\nlast')
        stamp = training.audit_training_data(self.directory)['stamps'][self.train]
        with patch('training_desktop._LINE_READ_CHUNK', 2):
            texts = [training.read_training_data_line(self.directory, self.train, number, stamp)['text']
                     for number in range(1, 7)]
        self.assertEqual(texts, ['a', 'b', 'c', '', body.decode('utf-8'), 'last'])
        with patch('training_desktop._LINE_READ_CHUNK', 1):
            row = training.read_training_data_line(self.directory, self.train, 5, stamp)
        self.assertEqual(row['revision'], hashlib.sha256(body + b'\r\n').hexdigest())

    def test_rejects_stale_reports_before_and_after_reading_or_if_scan_detected_a_change(self):
        self.train_path.write_bytes(sample('initial'))
        before = training.audit_training_data(self.directory)['stamps'][self.train]
        self.train_path.write_bytes(sample('external', '修改过'))
        with self.assertRaisesRegex(ValueError, '重新检查'):
            training.read_training_data_line(self.directory, self.train, 1, before)

        stable = training.audit_training_data(self.directory)['stamps'][self.train]
        changed = (*stable[:2], stable[2] + 1, *stable[3:])
        with (patch('training_desktop._audit_split_stamp', side_effect=[(stable, ''), (changed, '')]),
              self.assertRaisesRegex(ValueError, '重新检查')):
            training.read_training_data_line(self.directory, self.train, 1, stable)

        original_stamp = training._split_stamp
        calls = 0

        def stamp_during_audit(path):
            nonlocal calls
            if path == self.train_path:
                calls += 1
                if calls == 2:
                    return changed
            return original_stamp(path)

        with patch('training_desktop._split_stamp', side_effect=stamp_during_audit):
            report = training.audit_training_data(self.directory)
        self.assertIsNone(report['stamps'][self.train])
        with self.assertRaisesRegex(ValueError, '重新检查'):
            training.read_training_data_line(self.directory, self.train, 1, None)

    def test_validates_input_and_cancels_while_scanning_a_long_unselected_line(self):
        self.train_path.write_bytes(b'x' * 100 + b'\n' + sample('valid'))
        stamp = training.audit_training_data(self.directory)['stamps'][self.train]
        for filename, number in (('../' + self.train, 1), (str(self.train_path), 1), (self.train, 0), (self.train, True)):
            with self.subTest(filename=filename, number=number), self.assertRaises(ValueError):
                training.read_training_data_line(self.directory, filename, number, stamp)
        canceled = Event()
        canceled.set()
        with self.assertRaises(InterruptedError):
            training.read_training_data_line(self.directory, self.train, 2, stamp, cancel_event=canceled)

        class CancelAfterChunks:
            polls = 0

            def is_set(self):
                self.polls += 1
                return self.polls >= 5

        with patch('training_desktop._LINE_READ_CHUNK', 8), self.assertRaises(InterruptedError):
            training.read_training_data_line(self.directory, self.train, 2, stamp, cancel_event=CancelAfterChunks())
