"""Markdown export keeps the confirmed destination intact until a complete save."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from conversation_export import conversation_filename, export_conversation_markdown


class ConversationExportTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]))
        self.directory = Path(directory)
        self.path = self.directory / 'chosen.markdown'

    def test_default_filenames_are_portable_and_keep_unicode(self):
        self.assertEqual(conversation_filename('　'), '对话记录.md')
        self.assertEqual(conversation_filename(' ... '), '对话记录.md')
        self.assertEqual(conversation_filename('方案.MD'), '方案.md')
        for title in ('CON', 'nul.记录', 'PRN .txt', 'Com¹', 'lPt9', 'CONOUT$'):
            with self.subTest(title=title):
                self.assertTrue(conversation_filename(title).startswith('_'))
        dangerous = conversation_filename('../草稿\\章节:设计<稿>?*|"\x01 ')
        self.assertFalse(set(dangerous).intersection('<>:"/\\|?*\x01'))
        self.assertIn('草稿', dangerous)
        long_name = conversation_filename('方案😀' * 200)
        self.assertTrue(long_name.endswith('.md'))
        self.assertNotIn('�', long_name)
        self.assertLessEqual(len(long_name.encode('utf-8')), 160)

    def test_exports_only_visible_saved_text_and_preserves_markdown(self):
        self.path.write_bytes(b'previous contents')
        body = '### 方案\r\n\r\n- 条目\r\n\r\n````md\r\n```\r\n保留内部围栏\r\n```\r\n````\r\n'
        destination = export_conversation_markdown(
            self.path, title='项目#\n[记录]', ai_name='助理*组', messages=[
                {'role': 'user', 'content': '问题😀  \n下一行', 'draft': '隐藏草稿'},
                {'role': 'assistant', 'content': body, 'reasoning': '隐藏推理', 'status': '隐藏状态'},
                {'role': 'tool', 'content': '隐藏工具正文'},
                {'role': 'assistant', 'content': ' \t\r\n'},
                {'role': 'user', 'content': '第二个问题'},
            ])
        self.assertEqual(destination, self.path)
        self.assertEqual(list(self.directory.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes().decode('utf-8'),
                         '# 项目\\# \\[记录\\]\n\n## 用户\n\n问题😀  \n下一行\n\n'
                         '## AI（助理\\*组）\n\n' + body.replace('\r\n', '\n') + '\n## 用户\n\n第二个问题\n')

    def test_unclosed_fences_are_repaired_without_rewriting_nested_or_closed_code(self):
        export_conversation_markdown(self.path, title='', ai_name=None, messages=[
            {'role': 'user', 'content': '```python\nprint("原样")'},
            {'role': 'assistant', 'content': '~~~~text\n~~~\n- 代码而非列表\n'},
            {'role': 'user', 'content': '- 项目\n  ```text\n  嵌套代码\n'},
            {'role': 'assistant', 'content': '```text\n关闭的代码\n  ```\n正常段落 `原样`'},
        ])
        self.assertEqual(self.path.read_text(encoding='utf-8'),
                         '# 对话记录\n\n## 用户\n\n```python\nprint("原样")\n```\n\n'
                         '## AI\n\n~~~~text\n~~~\n- 代码而非列表\n~~~~\n\n'
                         '## 用户\n\n- 项目\n  ```text\n  嵌套代码\n\n'
                         '## AI\n\n```text\n关闭的代码\n  ```\n正常段落 `原样`\n')

    def test_write_or_replace_failure_preserves_previous_file_and_removes_scratch(self):
        self.path.write_bytes(b'previous contents')
        with self.assertRaises(UnicodeEncodeError):
            export_conversation_markdown(self.path, title='有效标题', ai_name='助手', messages=[
                {'role': 'user', 'content': '写入一部分'}, {'role': 'assistant', 'content': '\ud800'},
            ])
        self.assertEqual(self.path.read_bytes(), b'previous contents')
        self.assertEqual(list(self.directory.iterdir()), [self.path])

        with patch('conversation_export.os.replace', side_effect=PermissionError('destination in use')) as replace:
            with self.assertRaisesRegex(PermissionError, 'destination in use'):
                export_conversation_markdown(self.path, title='对话', ai_name='助手', messages=[])
        temporary, destination = replace.call_args.args
        self.assertEqual(temporary.parent, self.path.parent)
        self.assertEqual(destination, self.path)
        self.assertEqual(self.path.read_bytes(), b'previous contents')
        self.assertEqual(list(self.directory.iterdir()), [self.path])
