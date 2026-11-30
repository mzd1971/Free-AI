"""Exercise file results and reference formatting against a real workspace."""

import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import project_file_picker as picker


class ProjectFilePickerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / 'workspace'
        self.root.mkdir()

    def write(self, name):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b'contents are never part of the picker results')
        return path

    def test_ranks_exact_paths_and_names_before_partial_matches(self):
        for name in ('client_app.py', 'src/client_app.py', 'src/client_app_tests.py', '资料/功能 说明.md'):
            self.write(name)
        self.assertEqual(picker.find_project_files(self.root, 'CLIENT_APP.PY'),
                         ['client_app.py', 'src/client_app.py', 'src/client_app_tests.py'])
        self.assertEqual(picker.find_project_files(self.root, 'SRC\\client_app.py', limit=1),
                         ['src/client_app.py'])
        self.assertEqual(picker.find_project_files(self.root, '客户端'), [])
        self.assertEqual(picker.find_project_files(self.root, '＠"资料＼功能 说明.md"'), ['资料/功能 说明.md'])
        self.assertEqual(picker.find_project_files(self.root, '说明 资料'), ['资料/功能 说明.md'])
        self.assertEqual(picker.find_project_files(self.root, 'clapp', limit=1), ['client_app.py'])

    def test_omits_private_names_ignored_folders_binary_and_hardlinks(self):
        for name in ('README.md', '表格.xlsx', '.git/config', '.env.local', 'private.pem',
                     'secrets/credentials.txt', 'node_modules/library.txt', 'model.gguf', '.freeai-backup'):
            self.write(name)
        original = self.root.parent / 'outside.txt'
        original.write_text('out of workspace', encoding='utf-8')
        os.link(original, self.root / 'hardlink.txt')
        self.assertEqual(picker.find_project_files(self.root), ['README.md', '表格.xlsx'])
        with self.assertRaises(ValueError):
            picker.find_project_files('')
        with self.assertRaises(ValueError):
            picker.find_project_files(self.root / 'does-not-exist')

    def test_outside_links_are_omitted(self):
        outside = self.root.parent / 'outside'
        outside.mkdir()
        (outside / 'outside.txt').touch()
        link = self.root / 'linked'
        if os.name == 'nt':
            result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(outside)],
                                    cwd=self.root.parent, capture_output=True)
            if result.returncode:
                self.skipTest('Windows junction unavailable')
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(outside, target_is_directory=True)
            self.addCleanup(link.unlink)
        self.assertEqual(picker.find_project_files(self.root), [])
        with self.assertRaises(ValueError):
            picker.find_project_files(link)

    def test_entry_budget_and_cancelled_traversal(self):
        self.write('first.txt')
        self.write('second.txt')
        with patch.object(picker, 'ENTRY_LIMIT', 1):
            self.assertEqual(len(picker.find_project_files(self.root)), 1)
        cancelled = Event()
        cancelled.set()
        self.assertEqual(picker.find_project_files(self.root / 'missing', cancel_event=cancelled), [])
        cancelled.clear()
        rank = picker._rank

        def cancel_on_entry(*args):
            cancelled.set()
            return rank(*args)

        with patch.object(picker, '_rank', side_effect=cancel_on_entry) as searched:
            self.assertEqual(picker.find_project_files(self.root, cancel_event=cancelled), [])
        searched.assert_called_once()

    def test_references_keep_unicode_and_quote_spaces_or_delimiters(self):
        self.assertEqual(picker.file_reference('docs\\设计.md'), '@docs/设计.md')
        self.assertEqual(picker.file_reference('资料/功能 说明.md'), '@"资料/功能 说明.md"')
        self.assertEqual(picker.file_reference('docs/@note#1.md'), '@"docs/@note#1.md"')
        with self.assertRaises(ValueError):
            picker.file_reference('../outside.txt')
