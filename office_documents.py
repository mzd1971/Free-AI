"""Local Office authoring using the same OOXML libraries as DSH Office skills."""
import csv
from io import BytesIO, StringIO
import json
import math
import os
from pathlib import Path
import re
import tempfile
from zipfile import BadZipFile, ZipFile


FORMATS = {'.docx': 'Word', '.xlsx': 'Excel', '.pptx': 'PowerPoint'}
MAIN_PARTS = {'.docx': 'word/document.xml', '.xlsx': 'xl/workbook.xml', '.pptx': 'ppt/presentation.xml'}
MAX_FILE = 32 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
MAX_TEXT = 128_000
_HEADING = re.compile(r'^(#{1,6})\s+(.+)$')
_LIST = re.compile(r'^(?:[-*+]\s+|\d+\.\s+)')
_RULE = re.compile(r'^:?-{2,}:?$')
_FONT = 'Microsoft YaHei'


def _format(suffix):
    suffix = suffix.lower()
    if suffix not in FORMATS:
        raise ValueError('请选择 .docx、.xlsx 或 .pptx。旧版 Office 文件可用转换插件另存为新格式。')
    return suffix


def _load():
    from office_runtime import load

    load()


def _validate_archive(source, suffix):
    with ZipFile(source) as archive:
        files = archive.infolist()
        names = {file.filename for file in files}
        if (len(files) > 6000 or sum(file.file_size for file in files) > MAX_EXPANDED or len(names) != len(files)
                or any(file.flag_bits & 1 for file in files)):
            raise ValueError('Office 文件已加密、结构异常或展开体积过大。')
        if not {'[Content_Types].xml', MAIN_PARTS[suffix]} <= names:
            raise ValueError('文件内容与 Office 扩展名不匹配。')
        if any(name.casefold().endswith('vbaproject.bin') for name in names):
            raise ValueError('这份文件包含宏。请另存为普通 Office 文件后再读取。')


def _row_text(values):
    return ' | '.join('' if cell is None else str(cell).replace('\r', ' ').replace('\n', ' ') for cell in values)


def _word_text(source):
    from docx import Document

    def blocks(container):
        for block in container.iter_inner_content():
            if hasattr(block, 'rows'):
                for row in block.rows:
                    yield _row_text(cell.text for cell in row.cells)
            elif block.text.strip():
                yield block.text

    yield from blocks(Document(str(source)))


def _excel_text(source):
    from openpyxl import load_workbook

    book = load_workbook(str(source), read_only=True, data_only=False, keep_links=False)
    try:
        for sheet in book.worksheets:
            yield f'工作表：{sheet.title}'
            sheet.reset_dimensions()
            for index, row in enumerate(sheet.values, 1):
                if index > 2000 or len(row) > 256:
                    yield '〔此工作表超出读取范围，请把需要的单元格另存为小表。〕'
                    break
                values = list(row)
                while values and values[-1] is None:
                    values.pop()
                if values:
                    yield f'第 {index} 行 · ' + _row_text(values)
    finally:
        book.close()


def _slide_text(source):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def shape_text(shapes):
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from shape_text(shape.shapes)
            elif shape.has_table:
                for row in shape.table.rows:
                    yield _row_text(cell.text for cell in row.cells)
            elif shape.has_text_frame and shape.text.strip():
                yield shape.text.replace('\v', '\n')

    for index, slide in enumerate(Presentation(str(source)).slides, 1):
        yield f'第 {index} 页'
        yield from shape_text(slide.shapes)


def read_office(source, *, max_chars=16_000):
    source = Path(source)
    suffix = _format(source.suffix)
    if type(max_chars) is not int or not 256 <= max_chars <= MAX_TEXT:
        raise ValueError('Office 读取长度无效。')
    if not source.is_file() or source.stat().st_size > MAX_FILE:
        raise ValueError('找不到 Office 文件，或文件超过 32 MiB。')
    reader = {'.docx': _word_text, '.xlsx': _excel_text, '.pptx': _slide_text}[suffix]
    lines, used, truncated = [], 0, False
    try:
        _validate_archive(source, suffix)
    except BadZipFile as error:
        raise ValueError('无法读取这份 Office 文件，请检查格式和完整性。') from error
    _load()
    try:
        chunks = reader(source)
        try:
            for line in chunks:
                if used + len(line) + 1 > max_chars:
                    lines.append(line[:max(0, max_chars - used - 1)])
                    truncated = True
                    break
                lines.append(line)
                used += len(line) + 1
        finally:
            chunks.close()
    except (BadZipFile, KeyError, RuntimeError, SyntaxError, TypeError) as error:
        raise ValueError('无法读取这份 Office 文件，请检查格式和完整性。') from error
    note = {'xlsx': '公式按原式显示。', 'pptx': '读取幻灯片中的文字和表格。'}.get(suffix[1:], '')
    return {'format': FORMATS[suffix], 'text': '\n'.join(lines).strip(), 'truncated': truncated, 'note': note}


def _table(text):
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith('```')]
    pipes = [line for line in lines if line.startswith('|') and line.endswith('|')]
    if pipes:
        rows = ([cell.strip() for cell in re.split(r'(?<!\\)\|', line[1:-1])] for line in pipes)
        return [[cell.replace('\\|', '|') for cell in row] for row in rows
                if not all(_RULE.fullmatch(cell) for cell in row)]
    if not lines:
        return []
    first = lines[0]
    separator = '\t' if '\t' in first else ',' if ',' in first else None
    if separator is not None:
        return list(csv.reader(StringIO('\n'.join(lines)), delimiter=separator, strict=True))
    return [[line] for line in lines]


def _spreadsheet_value(value):
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r'-?(?:0|[1-9]\d{0,13})(?:\.\d{1,8})?', text) and len(text) <= 15:
            return float(text) if '.' in text else int(text)
        return value
    if value is None or type(value) in (bool, int, float) and math.isfinite(value):
        return str(value) if type(value) is int and len(str(value)) > 15 else value
    raise ValueError('表格单元格应为文字、数值、布尔值或空值。')


def _cell_formula(value):
    formula = value.get('formula')
    if set(value) != {'formula'} or not isinstance(formula, str):
        raise ValueError('公式单元格需要一条公式。')
    formula = formula.strip(' \t')
    if not formula.startswith('='):
        formula = '=' + formula
    if (not 2 <= len(formula) <= 1024 or re.search(r'[\[\]|\x00\r\n]', formula)
            or re.search(r'\b(?:WEBSERVICE|HYPERLINK|RTD|IMAGE|STOCKHISTORY|CALL|REGISTER\.ID)\s*\(', formula, re.I)):
        raise ValueError('请使用 =SUM(B2:B4) 这样的工作簿内公式。')
    return formula


def _excel(text, target):
    from openpyxl import Workbook

    book = Workbook()
    if text.startswith('```') and text.endswith('```'):
        text = text.split('\n', 1)[-1].removesuffix('```').strip()
    if text.startswith('{'):
        try:
            spec = json.loads(text)
        except json.JSONDecodeError:
            raise ValueError('这次的表格格式不完整。请用「做 Excel 表格」重新生成后再导出。') from None
        sheets = spec.get('sheets')
        if not isinstance(sheets, list) or not 1 <= len(sheets) <= 20:
            raise ValueError('Excel JSON 应包含 1–20 份 sheets。')
    else:
        sheets = [{'name': '工作表', 'rows': _table(text)}]
    known = set()
    for index, spec in enumerate(sheets):
        if not isinstance(spec, dict):
            raise ValueError('每个工作表需要 name 和 rows。')
        name, rows = spec.get('name'), spec.get('rows')
        if (not isinstance(name, str) or not name.strip() or len(name) > 31 or name.casefold() in known
                or re.search(r'[\\/*?:\[\]]', name) or not isinstance(rows, list) or len(rows) > 2000):
            raise ValueError('工作表名称或行数无效。名称不可重复，每张表最多 2000 行。')
        known.add(name.casefold())
        sheet = book.active if index == 0 else book.create_sheet()
        sheet.title = name
        for row_number, row in enumerate(rows, 1):
            if not isinstance(row, list) or len(row) > 256:
                raise ValueError('表格每行应是一个数组，最多 256 列。')
            for column, original in enumerate(row, 1):
                if isinstance(original, dict):
                    sheet.cell(row_number, column, _cell_formula(original))
                    continue
                if isinstance(original, str) and len(original) > 32767:
                    raise ValueError('有单元格的文字超过 Excel 支持的长度。')
                value = _spreadsheet_value(original)
                cell = sheet.cell(row_number, column, value)
                if isinstance(value, str):
                    cell.data_type = 's'
        if rows:
            sheet.freeze_panes = 'A2'
    book.save(target)


def _word(text, target):
    from docx import Document
    from docx.oxml.ns import qn

    document = Document()
    for name in ('Normal', 'List Bullet', *(f'Heading {i}' for i in range(1, 7))):
        style = document.styles[name]
        style.font.name = _FONT
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), _FONT)
    pending = []

    def flush_table():
        if not pending:
            return
        rows = _table('\n'.join(pending))
        if rows:
            table = document.add_table(rows=0, cols=max(map(len, rows)), style='Table Grid')
            for values in rows:
                for cell, value in zip(table.add_row().cells, values):
                    cell.text = value
        pending.clear()

    for line in text.splitlines():
        line = line.strip()
        if line.startswith('|') and line.endswith('|'):
            pending.append(line)
            continue
        flush_table()
        if heading := _HEADING.fullmatch(line):
            document.add_heading(heading[2], level=len(heading[1]))
        elif _LIST.match(line):
            document.add_paragraph(_LIST.sub('', line), style='List Bullet')
        elif line and not line.startswith('```'):
            document.add_paragraph(line)
    flush_table()
    document.save(target)


def _powerpoint(text, target):
    from pptx import Presentation
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt

    deck = Presentation()
    slides, title, body = [], '', []
    for line in text.splitlines():
        line = line.strip()
        if heading := _HEADING.fullmatch(line):
            if title or body:
                slides.append((title, body))
            title, body = heading[2], []
        elif line and not line.startswith('```'):
            value = _LIST.sub('', line)
            body.extend(value[i:i + 66] for i in range(0, len(value), 66))
    if title or body:
        slides.append((title, body))
    if not slides or sum(max(1, (len(rows) + 6) // 7) for _, rows in slides) > 150:
        raise ValueError('演示文稿需要文字内容，请把超过 150 页的内容拆成多份。')

    def font(paragraph, size):
        paragraph.font.name = _FONT
        paragraph.font.size = Pt(size)
        properties = paragraph._p.get_or_add_pPr().get_or_add_defRPr()
        east_asian = OxmlElement('a:ea')
        east_asian.set('typeface', _FONT)
        properties.append(east_asian)

    for heading, lines in slides:
        for offset in range(0, max(1, len(lines)), 7):
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = (heading or f'第 {len(deck.slides)} 页') + ('（续）' if offset else '')
            font(slide.shapes.title.text_frame.paragraphs[0], 30)
            frame = slide.placeholders[1].text_frame
            frame.word_wrap = True
            for index, line in enumerate(lines[offset:offset + 7]):
                part = frame.add_paragraph() if index else frame.paragraphs[0]
                part.text = line
                font(part, 19)
    deck.save(target)


def office_bytes(suffix, text):
    suffix = _format(suffix)
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or '\x00' in text:
        raise ValueError('请输入要生成的内容，每份最多 128,000 字。')
    _load()
    buffer = BytesIO()
    builder = {'.docx': _word, '.xlsx': _excel, '.pptx': _powerpoint}[suffix]
    try:
        builder(text.strip(), buffer)
        _validate_archive(buffer, suffix)
    except (csv.Error, BadZipFile, TypeError, OverflowError, RecursionError, NotImplementedError) as error:
        raise ValueError('无法生成 Office 文件，请检查文本或表格格式。') from error
    return buffer.getvalue()


def save_office(destination, text):
    destination = Path(destination)
    if destination.exists():
        raise ValueError('该文件已存在，请为新文件选择其他名称。')
    data = office_bytes(destination.suffix, text)
    scratch = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.freeai-office-', suffix='.tmp', dir=destination.parent,
                                         delete=False) as stream:
            scratch = Path(stream.name)
            stream.write(data)
        if os.name == 'nt':
            scratch.rename(destination)
        else:
            os.link(scratch, destination)
    except FileExistsError:
        raise ValueError('该文件已存在，请为新文件选择其他名称。') from None
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
    return destination
