"""Verify explicit local Markdown skill import with the bundled YAML parser."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app_skills import apply_skill, execute_skill, get_skill, search_skills, skill_catalog
from skill_import import MAX_SKILL_BYTES, get_imported_skill, import_skill, read_skill, remove_imported_skill


class SkillImportTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.folder = directory / 'writing'
        self.folder.mkdir()
        self.source = self.folder / 'SKILL.md'
        self.data = directory / 'local-data'
        self.enterContext(patch('skill_import.ARTIFACTS', self.data))

    def write_skill(self, metadata, body='# 方法\n\n保留原材料中的证据。'):
        self.source.write_text(f'---\n{metadata}\n---\n{body}\n', encoding='utf-8-sig')

    def test_read_reviewed_snapshot_without_source_or_sibling_access(self):
        self.write_skill('name: writing\n'
                         'description: >-\n  可审计的\n  文字整理\n'
                         'license: MIT\ncompatibility: Supports text\n'
                         'metadata:\n  author: local\n  version: 1.0\n'
                         'allowed-tools: Bash Read')
        resources = self.folder / 'references'
        resources.mkdir()
        (resources / 'never-read.md').write_text('adjacent data', encoding='utf-8')
        open_file = Path.open

        def open_selected(path, *args, **kwargs):
            self.assertEqual(path, self.source)
            return open_file(path, *args, **kwargs)

        with patch.object(Path, 'open', open_selected):
            skill = read_skill(self.source)
        self.assertFalse(self.data.exists())
        self.assertEqual(skill.description, '可审计的 文字整理')
        self.assertEqual(skill.license, 'MIT')
        self.assertTrue(skill.body.startswith('# 方法'))

        self.write_skill('name: writing\ndescription: Changed', body='new source')
        identity = import_skill(skill)
        self.assertEqual(identity, 'imported:writing')
        self.assertEqual(get_imported_skill(identity), skill)
        self.assertEqual([entry['id'] for entry in search_skills('可审计 Markdown')], [identity])
        self.assertEqual(get_skill(identity)['kind'], 'prompt')
        self.assertNotEqual(get_skill(identity)['title'], get_skill('writing')['title'])
        self.assertNotIn('body', next(entry for entry in skill_catalog() if entry['id'] == identity))
        prompt = apply_skill(identity, '请整理我的笔记。')
        self.assertIn('保留原材料中的证据', prompt)
        self.assertIn('请整理我的笔记', prompt)
        for excluded in ('new source', 'adjacent data', 'Bash Read', 'Supports text'):
            self.assertNotIn(excluded, prompt)
        self.assertFalse(execute_skill(identity, 'example')['ok'])
        with self.assertRaisesRegex(ValueError, '同名'):
            import_skill(read_skill(self.source))
        self.assertEqual(get_imported_skill(identity), skill)
        self.assertTrue(remove_imported_skill(identity))
        self.assertFalse(remove_imported_skill('writing'))
        with self.assertRaisesRegex(ValueError, '没有这个技能'):
            apply_skill(identity, '请整理我的笔记。')
        self.assertIn('new source', read_skill(self.source).body)

    def test_invalid_name_description_and_lengths(self):
        for front, error in (
                ('name: WRITING\ndescription: works', 'name'),
                ('name: wrong--name\ndescription: works', 'name'),
                ('name: wrong-name\ndescription: works', '同名'),
                ('name: writing\ndescription: ""', 'description'),
                ('name: writing\ndescription: ' + 'x' * 1025, 'description'),
                ('name: writing\ndescription: works\ncompatibility: ""', 'compatibility')):
            with self.subTest(front=front[:80]):
                self.write_skill(front)
                with self.assertRaisesRegex(ValueError, error):
                    read_skill(self.source)
        self.source.write_bytes(b'x' * (MAX_SKILL_BYTES + 1))
        with self.assertRaisesRegex(ValueError, '64 KiB'):
            read_skill(self.source)

    def test_yaml_refuses_tags_aliases_duplicate_and_non_scalar_fields(self):
        for extra, error in (
                ('name: writing\ndescription: !tag local', '标签'),
                ('name: writing\ndescription: &anchor local\nlicense: *anchor', '锚点'),
                ('name: writing\ndescription: *missing', '别名'),
                ('name: writing\nname: other\ndescription: local', '重复'),
                ('name: writing\ndescription: local\n<<: value', '合并'),
                ('name: writing\ndescription: [one, two]', '必须是文本'),
                ('name: writing\ndescription: "abc\\x00"', '控制字符')):
            with self.subTest(front=extra):
                self.write_skill(extra)
                with self.assertRaisesRegex(ValueError, error):
                    read_skill(self.source)
        self.assertFalse(self.data.exists())
