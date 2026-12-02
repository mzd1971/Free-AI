"""Editing a local training sample updates one revision and keeps surrounding bytes."""
import codecs
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from training_desktop import FILES, add_training_sample, inspect_data, read_local_preview, read_training_sample
from training_desktop import update_training_sample


def row(identity, prompt, response, **extra):
    return json.dumps({'id': identity, 'prompt': prompt, 'response': response, **extra},
                      ensure_ascii=False).encode('utf-8')


class TrainingSampleEditTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.directory = Path(directory).resolve()
        self.train = self.directory / FILES[0]

    def handle(self, query=''):
        first = read_local_preview(self.directory, FILES[0], query, include_edit_handles=True)[0][0]
        return first['line_number'], first['revision']

    def test_handles_are_opt_in_for_training_rows_and_load_full_original_fields(self):
        question = ' 开头\n' + '很长😀' * 500 + '\n '
        original = row('long', question, ' 原文 ', provenance={'secret': 'not a preview field'})
        self.train.write_bytes(codecs.BOM_UTF8 + b'\r\n\n' + original + b'\r\n')
        holdout = self.directory / FILES[1]
        holdout.write_bytes(row('review', '独立问题', '独立回答'))
        default, _ = read_local_preview(self.directory, FILES[0])
        self.assertEqual(set(default[0]), {'id', 'prompt', 'response'})
        validation, _ = read_local_preview(self.directory, FILES[1], include_edit_handles=True)
        self.assertEqual(set(validation[0]), {'id', 'prompt', 'response'})
        number, revision = self.handle()
        self.assertEqual(number, 3)
        self.assertEqual(revision, hashlib.sha256(original + b'\r\n').hexdigest())
        self.assertEqual(read_training_sample(self.directory, number, revision),
                         {'id': 'long', 'prompt': question, 'response': ' 原文 '})

    def test_update_preserves_bom_line_endings_neighbouring_bytes_and_other_splits(self):
        question = ' 原问题保留空白 '
        before = codecs.BOM_UTF8 + row('stable', question, '原答案', extra={'keys': [1, '二']}) + b'\r\n'
        remaining = b' \t\n' + row('other', '同分区另一题', '答') + b'\r' + row('tail', '最后一题', '答')
        self.train.write_bytes(before + remaining)
        for index, filename in enumerate(FILES[1:]):
            (self.directory / filename).write_bytes(row(f'split-{index}', f'独立问题 {index}', '答') + b'\r\n')
        holdout = {filename: (self.directory / filename).read_bytes() for filename in FILES[1:]}
        number, revision = self.handle()
        self.assertEqual(number, 1)
        self.assertEqual(revision, hashlib.sha256(before).hexdigest())
        new_answer = '  新答案\n示例\u2028下一段😀  '
        returned = update_training_sample(self.directory, number, revision, question, new_answer)

        self.assertEqual(returned, self.train)
        modified = self.train.read_bytes()
        self.assertTrue(modified.startswith(codecs.BOM_UTF8))
        self.assertTrue(modified.endswith(b'\r\n' + remaining))
        payload = modified[len(codecs.BOM_UTF8):-len(b'\r\n' + remaining)]
        self.assertEqual(json.loads(payload),
                         {'id': 'stable', 'prompt': question, 'response': new_answer, 'extra': {'keys': [1, '二']}})
        self.assertEqual({filename: (self.directory / filename).read_bytes() for filename in FILES[1:]}, holdout)
        self.assertEqual(inspect_data(self.directory), dict(zip(FILES, (3, 1, 1, 1))))
        with self.assertRaisesRegex(ValueError, '刷新预览'):
            read_training_sample(self.directory, number, revision)

    def test_stale_or_shifted_line_handles_are_rejected_without_overwriting_external_values(self):
        initial = row('stable', '问题', '答案')
        self.train.write_bytes(initial + b'\n')
        number, revision = self.handle()
        for changed in (initial + b' \n', b'\n' + initial + b'\n', row('stable', '问题', '外部编辑')):
            with self.subTest(changed=changed):
                self.train.write_bytes(changed)
                with self.assertRaisesRegex(ValueError, '刷新预览'):
                    update_training_sample(self.directory, number, revision, '问题', '我的编辑')
                self.assertEqual(self.train.read_bytes(), changed)

    def test_new_question_must_be_unique_across_current_training_and_all_holdout_files(self):
        selected = row('stable', '选中的原问题', '答案')
        previous = selected + b'\n' + row('different', ' 同分区重复 ', '答')
        self.train.write_bytes(previous)
        for index, filename in enumerate(FILES[1:]):
            (self.directory / filename).write_bytes(row(f'review-{index}', f'检查重复 {index}', '答'))
        number, revision = self.handle()
        for duplicate in ('同分区重复', *(f'  检查重复 {index}  ' for index in range(3))):
            with self.subTest(duplicate=duplicate), self.assertRaisesRegex(ValueError, '这个问题已在'):
                update_training_sample(self.directory, number, revision, duplicate, '新答案')
        self.assertEqual(self.train.read_bytes(), previous)
        self.assertEqual(list(self.directory.glob('.sft-write-*')), [])

    def test_noop_leaves_raw_file_and_update_keeps_unrelated_changes_made_since_preview(self):
        selected = row('stable', '问题', '原答案') + b'\r\n'
        self.train.write_bytes(selected)
        number, revision = self.handle()
        with patch('training_desktop.os.replace', side_effect=AssertionError('no-op replaced file')):
            self.assertEqual(update_training_sample(self.directory, number, revision, '问题', '原答案'), self.train)
        self.assertEqual(self.train.read_bytes(), selected)
        appended = row('outside', '同时追加的另一题', '回覆')
        self.train.write_bytes(selected + appended)
        update_training_sample(self.directory, number, revision, '问题', '修改答案')
        self.assertTrue(self.train.read_bytes().endswith(b'\r\n' + appended))

    def test_failed_replace_keeps_original_bytes_and_the_existing_append_still_works(self):
        original = row('stable', '原问题', '原答案')
        self.train.write_bytes(original)
        number, revision = self.handle()
        with patch('training_desktop.os.replace', side_effect=PermissionError('fixture denied replace')):
            with self.assertRaisesRegex(PermissionError, 'denied replace'):
                update_training_sample(self.directory, number, revision, '原问题', '未能替换')
        self.assertEqual(self.train.read_bytes(), original)
        self.assertEqual(list(self.directory.glob('.sft-write-*')), [])
        self.assertEqual(add_training_sample(self.directory, ' 追加问题 ', '追加答案'), self.train)
        self.assertEqual([item['prompt'] for item in read_local_preview(self.directory, FILES[0])[0]],
                         ['原问题', '追加问题'])
