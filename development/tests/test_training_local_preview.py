"""Read-only paging and diagnostics for the local training data preview."""
import codecs
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from training_desktop import FILES, read_local_preview


class LocalTrainingPreviewTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.directory = Path(directory)
        self.filename = FILES[0]
        self.path = self.directory / self.filename

    def write(self, *samples, filename=None, newline='\n', bom=False):
        encoded = newline.join(json.dumps(sample, ensure_ascii=False) for sample in samples).encode('utf-8')
        (self.directory / (filename or self.filename)).write_bytes((codecs.BOM_UTF8 if bom else b'') + encoded)

    @staticmethod
    def sample(identity, prompt='问题', response='回答', **extra):
        return {'id': identity, 'prompt': prompt, 'response': response, **extra}

    def test_searches_all_visible_fields_and_paginates_matching_samples_in_file_order(self):
        self.write(self.sample('other'), self.sample('Straße-01', '  保留空格\n及换行  ', metadata='内部'),
                   self.sample('second', '请说明 STRASSE 的原理'), self.sample('ignored-again'),
                   self.sample('third', response='保留 Straße 的写法'), newline='\r\n', bom=True)
        old = self.path.read_bytes()
        page, has_more = read_local_preview(self.directory, self.filename, 'strasse', limit=2)
        self.assertTrue(has_more)
        self.assertEqual(page, [self.sample('Straße-01', '  保留空格\n及换行  '),
                                self.sample('second', '请说明 STRASSE 的原理')])
        self.assertEqual(read_local_preview(self.directory, self.filename, 'STRASSE', offset=2, limit=2),
                         ([self.sample('third', response='保留 Straße 的写法')], False))
        self.assertEqual(read_local_preview(self.directory, self.filename, 'strasse', offset=3), ([], False))
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(list(self.directory.iterdir()), [self.path])

    def test_accepts_known_splits_and_legacy_carriage_returns_without_creating_files(self):
        for filename in FILES:
            with self.subTest(filename=filename):
                self.write(self.sample('A_%[1]'), self.sample('B'), filename=filename, newline='\r')
                self.assertEqual(read_local_preview(self.directory, filename, '_%['),
                                 ([self.sample('A_%[1]')], False))
                self.assertEqual([row['id'] for row in read_local_preview(self.directory, filename)[0]], ['A_%[1]', 'B'])
        with self.assertRaises(ValueError):
            read_local_preview(self.directory, '../sft_train.jsonl')
        with self.assertRaises(FileNotFoundError):
            read_local_preview(self.directory / 'missing', self.filename)

    def test_bounds_every_display_field_and_preserves_a_deep_unicode_casefold_hit(self):
        self.write(self.sample('I' * 400, '词' * 2000, 'ß' * 1300 + 'Straße 记录🎉' + '尾' * 1300))
        rows, has_more = read_local_preview(self.directory, self.filename, 'STRASSE')
        self.assertFalse(has_more)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertLessEqual(len(row['id']), 200)
        self.assertLessEqual(len(row['prompt']), 1200)
        self.assertLessEqual(len(row['response']), 1200)
        self.assertTrue(row['id'].endswith('…') and row['prompt'].endswith('…'))
        self.assertIn('Straße 记录🎉', row['response'])
        self.assertTrue(row['response'].startswith('…') and row['response'].endswith('…'))

    def test_only_reads_one_additional_match_and_reports_the_exact_bad_line_when_reached(self):
        self.write(self.sample('first'), self.sample('second'))
        with self.path.open('ab') as stream:
            stream.write(b'\n\ninvalid UTF-8: \xff\n')
        self.assertEqual(read_local_preview(self.directory, self.filename, limit=1), ([self.sample('first')], True))
        with self.assertRaisesRegex(ValueError, r'sft_train\.jsonl 第 4 行.*UTF-8'):
            read_local_preview(self.directory, self.filename, offset=1, limit=1)

    def test_rejects_malformed_and_overlong_rows_and_invalid_search_parameters(self):
        for sample, detail in ((None, '编号'), (self.sample('ok', '   '), '编号'),
                               (self.sample('ok', response='\ud800'), 'Unicode')):
            with self.subTest(detail=detail):
                self.path.write_text('\n' + json.dumps(sample) + '\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, f'第 2 行.*{detail}'):
                    read_local_preview(self.directory, self.filename)
        self.path.write_text('\n{"unfinished":}\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '第 2 行.*JSON'):
            read_local_preview(self.directory, self.filename)
        self.path.write_text('x' * 80, encoding='utf-8')
        with patch('training_desktop._PREVIEW_LINE_LIMIT', 20), self.assertRaisesRegex(ValueError, '第 1 行过长'):
            read_local_preview(self.directory, self.filename)
        for options in ({'offset': -1}, {'offset': True}, {'limit': 0}, {'limit': 51}, {'query': '词' * 161}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                read_local_preview(self.directory, self.filename, **options)

    def test_cancellation_is_reported_before_opening_or_during_a_scan(self):
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(InterruptedError):
            read_local_preview(self.directory, self.filename, cancel_event=cancelled)
        self.write(*(self.sample(str(index)) for index in range(6)))

        class CancelBetweenLines:
            polls = 0

            def is_set(self):
                self.polls += 1
                return self.polls > 3

        running = CancelBetweenLines()
        with self.assertRaises(InterruptedError):
            read_local_preview(self.directory, self.filename, '查找不存在的题目', cancel_event=running)
        self.assertEqual(running.polls, 4)
