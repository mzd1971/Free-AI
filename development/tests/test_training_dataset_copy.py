"""Local dataset copies preserve raw split bytes and never overwrite a path."""
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import training_desktop as training


class TrainingDatasetCopyTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.root = Path(directory).resolve()
        self.source = self.root / '原数据'
        self.destination = self.root / '备份'
        self.source.mkdir()
        self.destination.mkdir()

    def test_preserves_only_existing_split_bytes_and_copies_into_unique_folders(self):
        contents = {training.FILES[0]: b'\xef\xbb\xbfnot JSON\r\n\xff', training.FILES[2]: b''}
        for filename, data in contents.items():
            (self.source / filename).write_bytes(data)
        (self.source / 'readme.txt').write_text('不属于训练分区', encoding='utf-8')
        (self.source / 'nested').mkdir()
        (self.source / 'nested' / training.FILES[1]).write_bytes(b'subdirectory data')
        collision = self.destination / f'{self.source.name}-副本-existing'
        collision.mkdir()
        (collision / 'marker').write_bytes(b'untouched')

        with patch('training_desktop.tempfile._get_candidate_names', return_value=iter(('existing', 'new'))):
            first = training.copy_training_dataset(self.source, self.destination)
        second = training.copy_training_dataset(self.source, self.destination)
        self.assertEqual(first.name, f'{self.source.name}-副本-new')
        self.assertNotEqual(first, second)
        for copy in (first, second):
            self.assertEqual(copy.parent, self.destination)
            self.assertEqual({file.name: file.read_bytes() for file in copy.iterdir()}, contents)
        (second / training.FILES[0]).write_bytes(b'edited copy')
        self.assertEqual((first / training.FILES[0]).read_bytes(), contents[training.FILES[0]])
        self.assertEqual((self.source / training.FILES[0]).read_bytes(), contents[training.FILES[0]])
        self.assertEqual((collision / 'marker').read_bytes(), b'untouched')
        self.assertFalse((self.source / '.sft-write.lock').exists())

    def test_allows_the_source_or_its_existing_descendant_as_destination_parent(self):
        (self.source / training.FILES[0]).write_bytes(b'train')
        existing = self.source / 'my copies'
        existing.mkdir()
        for destination in (self.source, existing):
            with self.subTest(destination=destination):
                copied = training.copy_training_dataset(self.source, destination)
                self.assertEqual(copied.parent, destination)
                self.assertEqual(list(copied.iterdir()), [copied / training.FILES[0]])
                self.assertEqual((copied / training.FILES[0]).read_bytes(), b'train')
        self.assertFalse((self.source / '.sft-write.lock').exists())

    def test_empty_sources_and_nonexistent_or_non_directory_destinations_are_rejected(self):
        (self.source / 'readme.txt').write_bytes(b'data but not a training split')
        with self.assertRaisesRegex(ValueError, '没有可另存'):
            training.copy_training_dataset(self.source, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])
        (self.source / training.FILES[0]).write_bytes(b'train')
        invalid = self.root / 'missing'
        with self.assertRaisesRegex(ValueError, '已有的目标'):
            training.copy_training_dataset(self.source, invalid)
        self.assertFalse(invalid.exists())
        invalid.write_bytes(b'my file')
        with self.assertRaisesRegex(ValueError, '已有的目标'):
            training.copy_training_dataset(self.source, invalid)
        self.assertEqual(invalid.read_bytes(), b'my file')

    def test_cancels_before_creating_a_child_and_cleans_up_if_copy_already_started(self):
        (self.source / training.FILES[0]).write_bytes(b'x' * 50)
        cancel = Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            training.copy_training_dataset(self.source, self.destination, cancel_event=cancel)
        self.assertEqual(list(self.destination.iterdir()), [])

        class CancelDuringCopy:
            polls = 0

            def is_set(self):
                self.polls += 1
                return self.polls >= 6

        with patch('training_desktop._DATASET_COPY_CHUNK', 4), self.assertRaises(InterruptedError):
            training.copy_training_dataset(self.source, self.destination, cancel_event=CancelDuringCopy())
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual((self.source / training.FILES[0]).read_bytes(), b'x' * 50)

    def test_refuses_a_changed_source_and_a_new_split_appearing_during_copy(self):
        train = self.source / training.FILES[0]
        train.write_bytes(b'original')
        stamp = training._copy_source_stamps

        def change_after_stamp(directory):
            original = stamp(directory)
            train.write_bytes(b'changed while beginning copy')
            return original

        with (patch('training_desktop._copy_source_stamps', side_effect=change_after_stamp),
              self.assertRaisesRegex(ValueError, '发生变化')):
            training.copy_training_dataset(self.source, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(train.read_bytes(), b'changed while beginning copy')

        flush = training.os.fsync
        introduced = self.source / training.FILES[1]

        def add_source_split(descriptor):
            flush(descriptor)
            introduced.write_bytes(b'new validation')

        with patch('training_desktop.os.fsync', side_effect=add_source_split), self.assertRaisesRegex(ValueError, '发生变化'):
            training.copy_training_dataset(self.source, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(introduced.read_bytes(), b'new validation')

    def test_write_failure_cleans_owned_files_without_removing_unowned_files(self):
        (self.source / training.FILES[0]).write_bytes(b'train')
        (self.source / training.FILES[1]).write_bytes(b'validation')
        with patch('training_desktop.os.fsync', side_effect=PermissionError('fixture write failed')):
            with self.assertRaisesRegex(PermissionError, 'fixture write failed'):
                training.copy_training_dataset(self.source, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])

        def unowned_file_before_failure(_descriptor):
            copy, = self.destination.iterdir()
            (copy / 'unowned.txt').write_bytes(b'unrelated')
            raise PermissionError('fixture write failed')

        with patch('training_desktop.os.fsync', side_effect=unowned_file_before_failure):
            with self.assertRaisesRegex(PermissionError, 'fixture write failed'):
                training.copy_training_dataset(self.source, self.destination)
        remaining, = self.destination.iterdir()
        self.assertEqual({path.name: path.read_bytes() for path in remaining.iterdir()}, {'unowned.txt': b'unrelated'})
