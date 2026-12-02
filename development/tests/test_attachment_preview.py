import base64
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

from attachment_preview import MAX_HEADER, MAX_TEXT, PDF_WHEEL, inspect_file
from delimited_preview import MAX_CELL_CHARS, MAX_COLUMNS, MAX_ROWS, read_table
from local_runtime import LocalRuntime


class AttachmentPreviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_text_encodings_and_preview_length(self):
        for name, encoding in [('资料.md', 'utf-8-sig'), ('笔记.txt', 'utf-16'), ('数据.csv', 'gb18030')]:
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes('标题,内容\r\n示例,简体中文'.encode(encoding))
                preview = inspect_file(path)
                self.assertTrue(preview.can_insert_text)
                self.assertEqual(preview.text, '标题,内容\n示例,简体中文')
        path = self.root / '日志.log'
        path.write_text('内容' * MAX_TEXT, encoding='utf-8')
        preview = inspect_file(path)
        self.assertTrue(preview.truncated)
        self.assertEqual(len(preview.text), MAX_TEXT)
        self.assertIn('（节选）', preview.draft_text())

    def test_file_signature_overrides_name_and_archive_is_preview_only(self):
        path = self.root / '伪装文本.txt'
        path.write_bytes(b'MZ\x00\x00')
        self.assertEqual(inspect_file(path).kind, 'Windows 程序')
        self.assertFalse(inspect_file(path).can_insert_text)
        with ZipFile(path, 'w') as archive:
            archive.writestr('folder/示例.txt', 'archive content')
        preview = inspect_file(path)
        self.assertIn('folder/示例.txt', preview.text)
        self.assertNotIn('archive content', preview.text)
        self.assertFalse(preview.can_insert_text)

    def test_table_preview_preserves_quoted_and_ragged_rows(self):
        path = self.root / '报价.csv'
        content = '商品,数量,备注\n"文件,整理",2,"第一行\n第二行"\n未填写,3\n'
        path.write_bytes(content.encode('gb18030'))
        preview = inspect_file(path)
        self.assertEqual(preview.text, content)
        self.assertEqual(preview.table.rows, (('商品', '数量', '备注'), ('文件,整理', '2', '第一行 ⏎ 第二行'),
                                              ('未填写', '3')))
        self.assertFalse(preview.table.partial)
        self.assertIn(content, preview.draft_text())
        tsv = self.root / '清单.TSV'
        tsv.write_bytes('项目\t备注\n图片\t"大号\t蓝色"'.encode('utf-16'))
        self.assertEqual(inspect_file(tsv).table.rows, (('项目', '备注'), ('图片', '大号 ⇥ 蓝色')))

    def test_table_limit_and_incomplete_record(self):
        text = ','.join(['x' * (MAX_CELL_CHARS + 1)] * (MAX_COLUMNS + 1)) + '\n'
        table = read_table(text + 'a,b\n' * MAX_ROWS, '.csv')
        self.assertEqual(len(table.rows), MAX_ROWS)
        self.assertEqual(len(table.rows[0]), MAX_COLUMNS)
        self.assertEqual(len(table.rows[0][0]), MAX_CELL_CHARS)
        self.assertTrue(table.partial)
        self.assertIsNone(read_table('name,note\na,"unfinished', '.csv'))

        path = self.root / '长记录.csv'
        path.write_text('name,note\nshort,ok\nlong,"' + 'x' * MAX_HEADER + '\nend"', encoding='utf-8')
        preview = inspect_file(path)
        self.assertTrue(preview.table.partial)
        self.assertEqual(preview.table.rows, (('name', 'note'), ('short', 'ok')))

    def test_video_can_be_added_before_the_decoder_is_installed(self):
        path = self.root / '短片.MP4'
        path.write_bytes(b'\x00\x00\x00\x18ftypisom' + b'\x00' * 12)
        preview = inspect_file(path)
        self.assertTrue(preview.can_attach_video)
        self.assertFalse(preview.can_attach_image)
        self.assertFalse(preview.can_insert_text)
        self.assertIn('视频识别解码器', preview.note)
        path.write_bytes(b'MZ\x00\x00')
        self.assertFalse(inspect_file(path).can_attach_video)

    def test_pdf_text_and_encryption(self):
        sys.path.append(str(PDF_WHEEL))
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        page = writer.add_blank_page(320, 200)
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): DictionaryObject({
                NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'),
                NameObject('/BaseFont'): NameObject('/Helvetica'),
            })}),
        })
        content = DecodedStreamObject()
        content.set_data(b'BT /F1 14 Tf 20 100 Td (Attachment test) Tj ET')
        page[NameObject('/Contents')] = writer._add_object(content)
        path = self.root / '文档.pdf'
        writer.write(path)
        preview = inspect_file(path)
        self.assertIn('Attachment test', preview.text)
        self.assertTrue(preview.can_insert_text)
        writer.encrypt('fixture')
        writer.write(path)
        preview = inspect_file(path)
        self.assertIn('已加密', preview.note)
        self.assertFalse(preview.can_insert_text)

    def test_animated_gif_preview_and_model_use_first_frame(self):
        from office_runtime import load

        load()
        from PIL import Image

        path = self.root / '动态图.gif'
        first = Image.new('RGB', (100, 50), 'blue')
        first.save(path, save_all=True, append_images=[Image.new('RGB', first.size, 'red')], duration=100)
        preview = inspect_file(path, (40, 30))
        self.assertTrue(preview.can_attach_image)
        self.assertIn('首帧', preview.note)
        with Image.open(BytesIO(preview.png)) as thumbnail:
            self.assertEqual(thumbnail.size, (40, 20))
        content = LocalRuntime._image_content(path)
        mime, payload = content['image_url']['url'].split(',', 1)
        self.assertEqual(mime, 'data:image/png;base64')
        with Image.open(BytesIO(base64.b64decode(payload))) as converted:
            self.assertEqual(converted.getpixel((0, 0)), (0, 0, 255, 255))
