"""Verify default Office authoring by reopening real Office files."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_project_ui import BUNDLED_PYTHON, ROOT


WORD = '# 项目会议纪要\n\n复核实验结果。\n\n| 项目 | 状态 |\n| --- | --- |\n| 文件读取 | 已核对 |'
EXCEL = json.dumps({'sheets': [{'name': '采购明细', 'rows': [
    ['事项', '金额'], ['材料', 16], ['耗材', 25], ['合计', {'formula': 'SUM(B2:B3)'}],
    ['文字', '=SUM(B2:B3)'], ['编号', '001'],
]}]}, ensure_ascii=False)
PPT = '## 项目说明\n- 中文标题与短要点\n- 检查文档内容\n\n## 实验结果\n- 将资料整理为可编辑文件\n- 保留原始材料'


class OfficeDocumentsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='office-测试-', dir=ROOT / 'development')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_real_word_excel_and_powerpoint_roundtrip(self):
        from office_documents import read_office, save_office

        word = save_office(self.root / '会议纪要.docx', WORD)
        excel = save_office(self.root / '采购明细.xlsx', EXCEL)
        ppt = save_office(self.root / '项目说明.pptx', PPT)
        from docx import Document
        from openpyxl import load_workbook
        from pptx import Presentation

        document = Document(word)
        self.assertEqual(document.paragraphs[0].text, '项目会议纪要')
        self.assertEqual(document.paragraphs[0].style.name, 'Heading 1')
        self.assertEqual(document.tables[0].cell(1, 1).text, '已核对')
        self.assertIn('文件读取 | 已核对', read_office(word)['text'])

        book = load_workbook(excel)
        self.addCleanup(book.close)
        cache = load_workbook(excel, data_only=True)
        self.addCleanup(cache.close)
        sheet = book['采购明细']
        self.assertEqual(sheet['B2'].value, 16)
        self.assertEqual(sheet['B4'].value, '=SUM(B2:B3)')
        self.assertEqual(sheet['B4'].data_type, 'f')
        self.assertIsNone(cache['采购明细']['B4'].value)
        self.assertEqual(sheet['B5'].data_type, 's')
        self.assertEqual(sheet['B6'].value, '001')
        self.assertIn('合计 | =SUM(B2:B3)', read_office(excel)['text'])

        self.assertEqual([s.shapes.title.text for s in Presentation(ppt).slides], ['项目说明', '实验结果'])
        self.assertIn('中文标题与短要点', read_office(ppt)['text'])
        original = word.read_bytes()
        with self.assertRaisesRegex(ValueError, '该文件已存在'):
            save_office(word, '其他内容')
        self.assertEqual(word.read_bytes(), original)

    def test_native_office_entries_write_and_attach(self):
        code = ('import sys; from pathlib import Path; sys.path.insert(0, str(Path("development/tests").resolve())); '
                'from test_office_documents import native_ui; native_ui()')
        environment = dict(os.environ, AI_TRAINING_DATA=str(self.root))
        simulated = subprocess.run([str(BUNDLED_PYTHON if BUNDLED_PYTHON.is_file() else sys.executable), '-E', '-s', '-B',
                                    '-X', 'utf8', '-c', code], cwd=ROOT, env=environment,
                                   capture_output=True, text=True, encoding='utf-8', timeout=40,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(simulated.returncode, 0, simulated.stdout + simulated.stderr)


def native_ui():
    from conversation_popovers import answer_options
    from paths import ARTIFACTS
    from test_ai_identity_ui import NativeAIIdentityScenario
    from office_documents import read_office

    scenario = NativeAIIdentityScenario()
    scenario.setUp()
    try:
        app = scenario.app
        for extension, answer, expected in (('docx', WORD, '会议纪要'), ('xlsx', EXCEL, '=SUM(B2:B3)'),
                                             ('pptx', PPT, '中文标题与短要点')):
            output = ARTIFACTS / ('成果.' + extension)
            app.last_answer = answer
            with patch('office_panel.filedialog.asksaveasfilename', return_value=str(output)):
                next(row for _, group in answer_options(app) for row in group if row.key == 'export-office').command()
            scenario.wait_for(lambda: not app.busy)
            assert output.is_file(), app.status.get()
            assert expected in read_office(output)['text']
            app.input.delete('1.0', 'end')
            with patch('client_app.filedialog.askopenfilename', return_value=str(output)):
                panel = app.attachment_menu().rows['file'].invoke()
            scenario.wait_for(lambda: panel.insert_button is not None)
            assert scenario.draft() == ''
            panel.insert_button.invoke()
            assert expected in scenario.draft(), app.status.get()

        from PIL import Image

        app.root.geometry('700x600+0+0')
        scenario.update()
        photo = ARTIFACTS / '图像.webp'
        Image.new('RGB', (820, 520), '#4068c0').save(photo)
        before = scenario.draft()
        with patch('client_app.filedialog.askopenfilename', return_value=str(photo)):
            panel = app.attachment_menu().rows['file'].invoke()
        scenario.wait_for(lambda: panel.insert_button is not None)
        assert panel._photo and panel._photo.width() <= panel.winfo_width()
        assert scenario.draft() == before and app.image_path is None
        panel.insert_button.invoke()
        assert app.image_path == str(photo)
        assert scenario.draft() == before
        panel = app.preview_attachments_button.invoke()
        scenario.wait_for(lambda: panel._photo is not None)
        assert panel.insert_button is None
        app.new_conversation()
        assert not panel.opened
    finally:
        scenario.doCleanups()
