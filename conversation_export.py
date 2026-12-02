"""Export saved conversation text as a UTF-8 Markdown file."""
from collections.abc import Mapping
from contextlib import contextmanager
import os
from pathlib import Path
import re
import tempfile
import unicodedata


_EXTENSION = '.md'
_FILENAME_BYTES = 160
_FILENAME_FORBIDDEN = frozenset('<>:"/\\|?*')
_FILENAME_EDGE = re.compile(r'^[.\s]+|[.\s]+$')
_CONTROLS = frozenset({'Cc', 'Cs', 'Zl', 'Zp'})
_WINDOWS_DEVICES = {
    'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$',
    *(f'{prefix}{digit}' for prefix in ('COM', 'LPT') for digit in '123456789¹²³'),
}
_HEADING_MARKUP = re.compile(r'([\\`*_{}\[\]#<>&!~])')
_FENCE_LINE = re.compile(r'^([ ]{0,3})(`{3,}|~{3,})([^\n]*)$', re.MULTILINE)


def conversation_filename(title):
    """Suggest a short portable filename; the save dialog still chooses the path."""
    title = title if isinstance(title, str) else ''
    stem = ''.join('_' if char in _FILENAME_FORBIDDEN or unicodedata.category(char) in _CONTROLS else char
                   for char in title)
    stem = _FILENAME_EDGE.sub('', stem)
    if stem.lower().endswith(_EXTENSION):
        stem = _FILENAME_EDGE.sub('', stem[:-len(_EXTENSION)])
    if stem.partition('.')[0].rstrip(' ').upper() in _WINDOWS_DEVICES:
        stem = '_' + stem
    stem = stem.encode('utf-8')[:_FILENAME_BYTES - len(_EXTENSION)].decode('utf-8', errors='ignore')
    return (_FILENAME_EDGE.sub('', stem) or '对话记录') + _EXTENSION


def _plain_heading(value):
    if not isinstance(value, str):
        return ''
    one_line = ''.join(' ' if unicodedata.category(char) in _CONTROLS else char for char in value)
    return _HEADING_MARKUP.sub(r'\\\1', ' '.join(one_line.split()))


def _unfinished_fence(body):
    opening = ''
    for match in _FENCE_LINE.finditer(body):
        indent, fence, rest = match.groups()
        if opening:
            if fence[0] == opening[0] and len(fence) >= len(opening) and not rest.strip(' \t'):
                opening = ''
        elif not indent and (fence[0] == '~' or '`' not in rest):
            # Repair column-zero fences only; indented ones may belong to a list item.
            opening = fence
    return opening


@contextmanager
def _atomic_markdown_writer(destination, *, prefix='.freeai-chat-'):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=destination.parent,
                                         prefix=prefix, suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    except BaseException as error:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as cleanup_error:
                error.add_note(f'无法移除临时导出文件：{cleanup_error}')
        raise


def export_conversation_markdown(path, *, title, ai_name, messages):
    """Write saved user and assistant bodies to the exact, user-selected path."""
    destination = Path(path)
    heading = _plain_heading(title) or '对话记录'
    ai_heading = _plain_heading(ai_name)
    labels = {'user': '用户', 'assistant': f'AI（{ai_heading}）' if ai_heading else 'AI'}
    with _atomic_markdown_writer(destination) as stream:
        stream.write(f'# {heading}\n')
        for message in messages:
            if not isinstance(message, Mapping):
                continue
            role, content = message.get('role'), message.get('content')
            if role not in ('user', 'assistant') or not isinstance(content, str) or not content.strip():
                continue
            body = content.replace('\r\n', '\n').replace('\r', '\n')
            stream.write(f'\n## {labels[role]}\n\n')
            stream.write(body)
            if not body.endswith('\n'):
                stream.write('\n')
            if fence := _unfinished_fence(body):
                stream.write(f'{fence}\n')
    return destination
