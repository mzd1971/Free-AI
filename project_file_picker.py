"""Find names of project files without opening their contents."""

from collections import deque
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import unicodedata

from project_agent import ToolError, _checked_stat, _limit, _path_parts, _pinned, _target, _workspace
from project_snapshot import ENTRY_LIMIT, _excluded


@contextmanager
def _scan(root, parts, identity):
    if os.name == 'nt':
        with _pinned(root, parts, directory=True):
            info = root.stat()
            if identity != (info.st_dev, info.st_ino):
                raise ToolError('工作区已移动或替换。')
            with os.scandir(_target(root, parts, directory=True)) as entries:
                yield entries
        return

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        info = os.fstat(fd)
        if identity != (info.st_dev, info.st_ino):
            raise ToolError('工作区已移动或替换。')
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.scandir(fd) as entries:
            yield entries
    finally:
        os.close(fd)


def _fold(value):
    return unicodedata.normalize('NFKC', value).casefold().replace('\\', '/')


def _rank(path, query, words):
    if not query or path == query:
        return 0
    name = path.rsplit('/', 1)[-1]
    if name == query:
        return 1
    if name.startswith(query) or path.startswith(query):
        return 2
    if query in path:
        return 3
    if len(words) > 1 and all(word in path for word in words):
        return 4
    # Match abbreviations like "cpapp" against "client_app.py".
    offset = 0
    for character in query:
        match = name.find(character, offset)
        if match < 0:
            return None
        offset = match + 1
    return 5


def find_project_files(workspace, query='', *, limit=30, cancel_event=None):
    """Return ordered project-relative paths, or an empty list when cancelled."""
    if not isinstance(workspace, (str, Path)) or not str(workspace).strip():
        raise ValueError('尚未选择项目文件夹。')
    if not isinstance(query, str) or len(query) > 1024:
        raise ValueError('文件搜索词最多 1024 个字符。')
    maximum = _limit(limit, 1, 150, '文件数量')
    cancelled = cancel_event.is_set if cancel_event is not None else lambda: False
    if cancelled():
        return []
    normalized = _fold(query).strip().removeprefix('@').strip().strip('"')
    words = normalized.split()
    root = _workspace(workspace)
    info = _checked_stat(root)
    if info is None:
        raise ToolError('工作区已移除。')
    identity = (info.st_dev, info.st_ino)
    pending = deque([()])
    results = []
    scanned = 0
    while pending and scanned < ENTRY_LIMIT and not cancelled():
        parts = pending.popleft()
        if not normalized and len(results) >= maximum and len(parts) > results[-1][1]:
            # Blank queries rank shallower files first. Once that level has
            # enough results, deeper directories cannot improve the page.
            break
        try:
            with _scan(root, parts, identity) as entries:
                for entry in entries:
                    if scanned >= ENTRY_LIMIT or cancelled():
                        break
                    scanned += 1
                    name = entry.name
                    lowered = name.casefold()
                    if (_excluded(name) or lowered.endswith(('.dpapi', '.secret', '.freeai.json'))
                            or lowered == 'api_connection.json'):
                        continue
                    relative = '/'.join((*parts, name))
                    if len(relative) > 1024 or len(parts) >= 64:
                        continue
                    try:
                        name.encode('utf-8')
                        if _path_parts(name) != (name,):
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            pending.append((*parts, name))
                            continue
                        if stat.S_ISREG(info.st_mode):
                            folded_path = _fold(relative)
                            score = _rank(folded_path, normalized, words)
                            if score is not None:
                                # On Windows, DirEntry.stat omits the hard-link count.
                                if os.name == 'nt':
                                    info = os.lstat(entry.path)
                                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                                    if not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                                        results.append((score, len(parts), folded_path, relative))
                    except (OSError, ToolError, UnicodeError):
                        continue
        except (OSError, ToolError):
            if not parts:
                raise
    if cancelled():
        return []
    return [relative for _, _, _, relative in sorted(results)[:maximum]]


def file_reference(path):
    """Format a relative name for insertion in the message composer."""
    relative = '/'.join(_path_parts(path))
    if all(character.isalnum() or character in '/._-' for character in relative):
        return '@' + relative
    return '@' + json.dumps(relative, ensure_ascii=False)
