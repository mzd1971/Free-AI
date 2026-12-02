"""Bounded, local inspection of files selected in the chat composer."""

import base64
import codecs
from dataclasses import dataclass
from io import BytesIO
from itertools import islice
import mimetypes
from pathlib import Path
import stat
import sys
from zipfile import BadZipFile, ZipFile

from delimited_preview import DelimitedTable, read_table
from office_documents import FORMATS, read_office
from video_recognition import MAX_FILE_BYTES, VIDEO_SUFFIXES, is_video_path, preview_video


ALL_FILE_FILTER = ('所有文件', '*.*')
OFFICE_FILE_FILTER = ('办公文档', '*.pdf *.docx *.xlsx *.pptx *.doc *.xls *.ppt')
IMAGE_FILE_FILTER = ('图片', '*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff *.ico *.avif')
FILE_FILTERS = [
    ALL_FILE_FILTER,
    IMAGE_FILE_FILTER,
    ('视频', ' '.join('*' + suffix for suffix in sorted(VIDEO_SUFFIXES))),
    OFFICE_FILE_FILTER,
    ('文字和数据', '*.txt *.md *.csv *.tsv *.json *.jsonl *.xml *.yaml *.yml *.log'),
]
MAX_TEXT = 10_000
MAX_HEADER = 64 * 1024
MAX_DOCUMENT = 16 * 1024 * 1024
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
PDF_WHEEL = Path(__file__).resolve().parent / 'third_party' / 'pdf' / 'pypdf-7.2.0-py3-none-any.whl'
TEXT_SUFFIXES = frozenset('txt md markdown rst csv tsv json jsonl ndjson yaml yml toml ini cfg conf log '
                          'xml html htm svg srt vtt sql py pyi js jsx ts tsx css scss c cpp h hpp cs '
                          'java kt go rs rb php lua sh bash ps1 bat cmd vue swift tex gitignore env'.split())
OFFICE_LEGACY = {'.doc': '旧版 Word', '.xls': '旧版 Excel', '.ppt': '旧版 PowerPoint'}
VISION_SUFFIXES = {'PNG': ('.png',), 'JPEG': ('.jpg', '.jpeg'), 'BMP': ('.bmp',)}
CONVERTED_IMAGES = {'.gif': 'GIF', '.webp': 'WEBP', '.tif': 'TIFF', '.tiff': 'TIFF', '.ico': 'ICO', '.avif': 'AVIF'}


@dataclass(frozen=True)
class FilePreview:
    path: Path
    kind: str
    size: int
    text: str = ''
    note: str = ''
    truncated: bool = False
    png: bytes = b''
    can_attach_image: bool = False
    can_insert_text: bool = False
    table: DelimitedTable | None = None
    can_attach_video: bool = False

    def draft_text(self):
        scope = '（节选）' if self.truncated else ''
        return f'参考文件《{self.path.name}》{scope}\n--- 文件内容开始 ---\n{self.text}\n--- 文件内容结束 ---'


def _image_format(header):
    for magic, name in (
        (b'\x89PNG\r\n\x1a\n', 'PNG'), (b'\xff\xd8\xff', 'JPEG'),
        (b'GIF87a', 'GIF'), (b'GIF89a', 'GIF'),
        (b'II*\x00', 'TIFF'), (b'MM\x00*', 'TIFF'), (b'\x00\x00\x01\x00', 'ICO'),
    ):
        if header.startswith(magic):
            return name
    if header.startswith(b'BM') and header[6:10] == b'\x00' * 4:
        return 'BMP'
    if header.startswith(b'RIFF') and header[8:12] == b'WEBP':
        return 'WEBP'
    if header[4:8] == b'ftyp' and header[8:12] in (b'avif', b'avis'):
        return 'AVIF'
    return None


def _pillow():
    from office_runtime import load

    load()
    from PIL import Image, ImageOps

    return Image, ImageOps


def _image_preview(path, size, kind, image_box):
    if size > MAX_DOCUMENT:
        return FilePreview(path, kind, size, note='图片超过 16 MiB，缩小后即可预览。')
    Image, ImageOps = _pillow()
    with Image.open(path, formats=[kind]) as image:
        if image.width * image.height > MAX_IMAGE_PIXELS:
            return FilePreview(path, kind, size, note='图片超过 2400 万像素，缩小后即可预览。')
        width, height = image.size
        multiple_frames = getattr(image, 'is_animated', False)
        image.draft('RGB', image_box)
        thumbnail = ImageOps.exif_transpose(image)
        thumbnail.thumbnail(image_box, Image.Resampling.LANCZOS)
        with BytesIO() as buffer:
            thumbnail.convert('RGBA').save(buffer, format='PNG')
            png = buffer.getvalue()
    suffix = path.suffix.lower()
    compatible = (suffix in VISION_SUFFIXES.get(kind, ()) or CONVERTED_IMAGES.get(suffix) == kind) and size <= MAX_IMAGE_BYTES
    note = f'{width} × {height}' + (' · 预览首帧' if multiple_frames else '')
    if not compatible:
        note += ('\n模型看图支持 15 MB 以内的文件。' if size > MAX_IMAGE_BYTES else
                 '\n文件后缀与实际图片格式不一致，请修正后再添加。')
    return FilePreview(path, kind + ' 图片', size, note=note, png=png, can_attach_image=compatible)


def _vision_png(raw, kind):
    """Convert an additional supported image format using its first frame."""
    Image, ImageOps = _pillow()
    try:
        with Image.open(BytesIO(raw), formats=[kind]) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise ValueError('图片超过 2400 万像素，请缩小后再试。')
            converted = ImageOps.exif_transpose(image)
            converted.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            with BytesIO() as buffer:
                converted.convert('RGBA').save(buffer, format='PNG')
                return buffer.getvalue()
    except OSError as error:
        raise ValueError('无法载入图片，请确认格式和文件完整性。') from error


def vision_image_content(image_path, *, allow_bmp=True):
    path = Path(image_path)
    suffix = path.suffix.lower()
    allowed = CONVERTED_IMAGES.get(suffix) or next(
        (kind for kind, suffixes in VISION_SUFFIXES.items() if suffix in suffixes), None)
    if allowed is None:
        raise ValueError('请选择 PNG、JPG、BMP、GIF、WebP、TIFF、ICO 或 AVIF 图片。')
    if not path.is_file():
        raise ValueError('选择的图片不存在，请重新选择。')
    with path.open('rb') as stream:
        raw = stream.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError('图片超过 15 MiB，请缩小图片后再试。')
    kind = _image_format(raw[:16])
    if kind != allowed:
        raise ValueError('图片的实际格式与文件名不符，请重新选择。')
    mime = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'BMP': 'image/bmp'}.get(kind)
    if mime is None or (kind == 'BMP' and not allow_bmp):
        raw, mime = _vision_png(raw, kind), 'image/png'
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError('图片超过 15 MiB，请缩小图片后再试。')
    encoded = base64.b64encode(raw).decode('ascii')
    return {'type': 'image_url', 'image_url': {'url': f'data:{mime};base64,{encoded}'}}


def _pdf_preview(path, size):
    if size > MAX_DOCUMENT:
        return FilePreview(path, 'PDF', size, note='请先拆分超过 16 MiB 的 PDF。')
    if not PDF_WHEEL.is_file():
        return FilePreview(path, 'PDF', size, note='缺少随 Free AI 提供的 PDF 阅读组件。')
    wheel = str(PDF_WHEEL)
    if wheel not in sys.path:
        sys.path.append(wheel)
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    with path.open('rb') as stream:
        try:
            reader = PdfReader(stream, xref_stream_maximum_entries=100_000, xref_rebuild_maximum_entries=100_000)
            return _pdf_pages(path, size, reader)
        except PyPdfError as error:
            raise ValueError('请确认 PDF 的格式和完整性。') from error


def _pdf_pages(path, size, reader):
    if reader.is_encrypted:
        return FilePreview(path, 'PDF', size, note='PDF 已加密，可解密后再预览。')
    page_count = len(reader.pages)
    parts = []
    remaining = MAX_TEXT
    truncated = page_count > 8
    for number, page in enumerate(islice(reader.pages, 8), 1):
        contents = page.get_contents()
        if contents is not None and len(contents.get_data()) > 512 * 1024:
            truncated = True
            continue
        page_text = page.extract_text().strip()
        if page_text:
            part = f'第 {number} 页\n{page_text}'
            parts.append(part[:remaining])
            remaining -= len(part) + 2
            if remaining <= 0:
                truncated = truncated or remaining < -2 or number < page_count
                break
    text = '\n\n'.join(parts)
    note = f'{page_count} 页' if text else f'{page_count} 页 · 预览范围内没有读到文字。扫描件需要 OCR。'
    return FilePreview(path, 'PDF', size, text=text, note=note, truncated=truncated, can_insert_text=bool(text))


def _zip_preview(path, size):
    if size > MAX_DOCUMENT:
        return FilePreview(path, 'ZIP 压缩包', size, note='超过 16 MiB，已显示文件信息。')
    with ZipFile(path) as archive:
        entries = archive.infolist()
        names = '\n'.join(info.filename.replace('\r', ' ').replace('\n', ' ')[:260] for info in entries[:35])
    return FilePreview(path, 'ZIP 压缩包', size, text=names, note=f'{len(entries)} 个条目',
                       truncated=len(entries) > 35)


def _text_preview(path, size, header):
    suffix = path.suffix.lower().removeprefix('.')
    bom = next((name for marker, name in (
        (codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'),
        (codecs.BOM_UTF16_LE, 'utf-16'), (codecs.BOM_UTF16_BE, 'utf-16'),
        (codecs.BOM_UTF8, 'utf-8-sig'),
    ) if header.startswith(marker)), None)
    encodings = (bom,) if bom else ('utf-8', 'gb18030', 'cp1252') if suffix in TEXT_SUFFIXES else ('utf-8',)
    for name in encodings:
        try:
            text = codecs.getincrementaldecoder(name)().decode(header, final=size <= len(header))
        except UnicodeError:
            continue
        if any((ord(char) < 32 and char not in '\t\r\n\f') or 127 <= ord(char) < 160 for char in text):
            continue
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        kind = {'csv': 'CSV 表格', 'tsv': 'TSV 表格', 'md': 'Markdown'}.get(suffix)
        kind = kind or (suffix.upper() + ' 文本' if suffix in TEXT_SUFFIXES else '纯文本')
        return FilePreview(path, kind, size, text=text[:MAX_TEXT],
                           note=name.upper() if text.strip() else '文件中没有可加入的文字。',
                           truncated=len(text) > MAX_TEXT or size > len(header), can_insert_text=bool(text.strip()),
                           table=read_table(text, path.suffix.lower(), incomplete=size > len(header)))
    return None


def _binary_kind(path, header):
    for magic, kind in (
        (b'7z\xbc\xaf\x27\x1c', '7z 压缩包'), (b'Rar!\x1a\x07', 'RAR 压缩包'),
        (b'\x1f\x8b', 'GZIP 压缩包'), (b'ID3', 'MP3 音频'), (b'fLaC', 'FLAC 音频'),
        (b'OggS', 'Ogg 媒体'), (b'\x1a\x45\xdf\xa3', 'WebM / Matroska 媒体'),
        (b'{\\rtf', 'RTF 文档'),
    ):
        if header.startswith(magic):
            return kind
    if header.startswith(b'MZ') and b'\x00' in header[:64]:
        return 'Windows 程序'
    if header.startswith(b'RIFF'):
        return {b'WAVE': 'WAV 音频', b'AVI ': 'AVI 视频'}.get(header[8:12])
    if header[4:8] == b'ftyp':
        return {'m4a': 'M4A 音频', 'heic': 'HEIC 图片', 'heif': 'HEIF 图片',
                'avif': 'AVIF 图片'}.get(path.suffix.lower().lstrip('.'), 'MP4 / QuickTime 媒体')
    return None


def inspect_file(path, image_box=(800, 500), *, manager=None):
    path = Path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('请选择普通文件。')
    size = info.st_size
    suffix = path.suffix.lower()
    with path.open('rb') as stream:
        header = stream.read(MAX_HEADER)
    try:
        image_format = _image_format(header)
        if image_format:
            return _image_preview(path, size, image_format, image_box)
        if header.lstrip().startswith(b'%PDF-'):
            return _pdf_preview(path, size)
        if header.startswith(b'PK\x03\x04') and suffix in FORMATS:
            result = read_office(path, max_chars=MAX_TEXT)
            note = result['note'] or ('文档中没有读到文字。' if not result['text'] else '')
            return FilePreview(path, result['format'], size, text=result['text'], note=note,
                               truncated=result['truncated'], can_insert_text=bool(result['text'].strip()))
        if header.startswith((b'PK\x03\x04', b'PK\x05\x06')):
            return _zip_preview(path, size)
        if header.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1') and suffix in OFFICE_LEGACY:
            return FilePreview(path, OFFICE_LEGACY[suffix], size, note='请在 Office 转换插件中转换为新版格式。')
        if is_video_path(path) and size and not header.startswith(b'MZ'):
            if size > MAX_FILE_BYTES:
                raise ValueError('单次识别最多支持 2 GiB。请先截成较短片段。')
            png, note = preview_video(path, manager, image_box=image_box)
            return FilePreview(path, suffix[1:].upper() + ' 视频', size, note=note, png=png, can_attach_video=True)
    except (BadZipFile, ImportError, OSError, RuntimeError, ValueError) as error:
        return FilePreview(path, suffix.lstrip('.').upper() or '文件', size,
                           note='无法读取预览。' + (str(error) if isinstance(error, ValueError) else '文件可能已损坏或缺少读取组件。'))
    kind = _binary_kind(path, header)
    if not kind:
        preview = _text_preview(path, size, header)
        if preview is not None:
            return preview
    media_type, _ = mimetypes.guess_type(path.name)
    return FilePreview(path, kind or media_type or '未知格式', size, note='此格式可查看文件信息。')
