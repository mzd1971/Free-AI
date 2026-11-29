"""Bounded file receipts for work produced in conversation or in a project."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import stat
from zipfile import BadZipFile, ZipFile

from project_agent import _checked_stat, _path_parts, _pinned, _read_bytes, _target, _workspace


DOCUMENT_PARTS = {'.docx': 'word/document.xml', '.xlsx': 'xl/workbook.xml', '.pptx': 'ppt/presentation.xml'}
BINARY_FORMATS = {*DOCUMENT_PARTS, '.pdf'}
DIRECT_OPEN_FORMATS = BINARY_FORMATS | {'.txt', '.md', '.png', '.jpg', '.jpeg'}
FILE_LIMIT = 50 * 1024 * 1024
TOTAL_LIMIT = 128 * 1024 * 1024
MAX_ENTRIES = 4000
MAX_FILES = 24
TEXT_PREVIEW_LIMIT = 256 * 1024


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _validate(stream, suffix):
    if suffix == '.pdf':
        return 'valid' if stream.read(5) == b'%PDF-' else 'invalid'
    if suffix not in DOCUMENT_PARTS:
        return 'unverified'
    try:
        with ZipFile(stream) as package:
            names = package.namelist()
            return 'valid' if (len(names) <= 6000 and len(set(names)) == len(names)
                 and {'[Content_Types].xml', DOCUMENT_PARTS[suffix]} <= set(names)
                 and not any(name.casefold().endswith('vbaproject.bin') for name in names)) else 'invalid'
    except BadZipFile:
        return 'invalid'


def inspect_file(path, *, workspace=None, cancel_event=None):
    path = Path(path)
    if workspace is not None:
        root = _workspace(workspace)
        parts = _path_parts(os.fspath(path))
    else:
        if not path.is_absolute() or '..' in path.parts or ':' in path.name:
            raise ValueError('交付文件需要明确的本机文件路径。')
        root = _workspace(path.parent)
        parts = (path.name,)
    with _pinned(root, parts):
        path = _target(root, parts)
        original = _checked_stat(path)
        if original is None or not stat.S_ISREG(original.st_mode) or original.st_size > FILE_LIMIT:
            raise ValueError('交付文件不存在或超过 50 MiB。')
        digest = hashlib.sha256()
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            if _signature(os.fstat(stream.fileno())) != _signature(original):
                raise ValueError('交付文件正在改动。')
            structure = _validate(stream, path.suffix.lower())
            stream.seek(0)
            read = 0
            while chunk := stream.read(256 * 1024):
                read += len(chunk)
                if read > original.st_size or (cancel_event is not None and cancel_event.is_set()):
                    raise ValueError('交付文件正在改动或任务已停止。')
                digest.update(chunk)
            if read != original.st_size or _signature(os.fstat(stream.fileno())) != _signature(original):
                raise ValueError('交付文件正在改动。')
        current = _checked_stat(path)
        if current is None or _signature(current) != _signature(original):
            raise ValueError('交付文件正在改动。')
    return {'path': '/'.join(parts) if workspace is not None else str(path), 'name': path.name,
            'size': original.st_size, 'sha256': digest.hexdigest(), 'structure': structure}


def delivered_text(record):
    """Only display the exact recorded version of a UTF-8 project text file."""
    workspace = _workspace(record['workspace'])
    parts = _path_parts(record['path'])
    with _pinned(workspace, parts):
        data = _read_bytes(_target(workspace, parts), limit=TEXT_PREVIEW_LIMIT)
    if data is None or hashlib.sha256(data).hexdigest() != record['sha256'] or b'\x00' in data:
        raise ValueError('无法读取交付时的文件版本。')
    return data.decode('utf-8')


def _git_workspace(root):
    for ancestor in (root, *root.parents):
        marker = _checked_stat(ancestor / '.git')
        if marker is not None:
            return stat.S_ISDIR(marker.st_mode) or stat.S_ISREG(marker.st_mode)
    return False


def capture(workspace, cancel_event=None):
    """Read fingerprints of eligible binary outputs for a Git workspace."""
    from project_snapshot import _excluded

    root = _workspace(workspace)
    if not _git_workspace(root):
        return None
    rows, directories = {}, [root]
    entries = size = 0
    complete = True
    while directories:
        try:
            with os.scandir(directories.pop()) as children:
                for entry in children:
                    entries += 1
                    if entries > MAX_ENTRIES or size >= TOTAL_LIMIT or (
                            cancel_event is not None and cancel_event.is_set()):
                        return rows, False
                    path = Path(entry.path)
                    try:
                        info = _checked_stat(path)
                        if info is None:
                            complete = False
                        elif stat.S_ISDIR(info.st_mode) and not _excluded(entry.name):
                            directories.append(path)
                        elif path.suffix.lower() in BINARY_FORMATS:
                            if size + info.st_size > TOTAL_LIMIT:
                                return rows, False
                            receipt = inspect_file(path.relative_to(root).as_posix(), workspace=root,
                                                   cancel_event=cancel_event)
                            rows[os.path.normcase(receipt['path'])] = receipt
                            size += receipt['size']
                    except (OSError, ValueError):
                        complete = False
        except OSError:
            complete = False
    return rows, complete


def collect(workspace, result, *, baseline=None, cancel_event=None, snapshots_root=None):
    """Prefer verified tool-written paths, then observable changes during a Git task."""
    root = _workspace(workspace)
    changes = result.get('changes') or []
    last_writes = {os.path.normcase(change['path']): change for change in changes
                   if isinstance(change, dict) and isinstance(change.get('path'), str)
                   and change.get('applied') is True and isinstance(change.get('after_sha256'), str)}
    records = {}
    recorded_at = datetime.now(timezone.utc).isoformat()

    def add(relative, source, expected=None):
        try:
            receipt = inspect_file(relative, workspace=root, cancel_event=cancel_event)
        except (OSError, ValueError):
            return
        if expected is None or receipt['sha256'] == expected:
            records.setdefault(os.path.normcase(receipt['path']), dict(receipt, origin=source, recorded_at=recorded_at))

    for change in last_writes.values():
        if len(records) >= MAX_FILES:
            break
        add(change['path'], 'file_tool', change['after_sha256'])
    if baseline is not None and len(records) < MAX_FILES:
        try:
            after = capture(root, cancel_event=cancel_event)
        except (OSError, ValueError, RuntimeError):
            after = None
        if after is None:
            return list(records.values())
        before, complete = baseline
        for key, receipt in sorted(after[0].items()):
            if len(records) >= MAX_FILES:
                break
            if key not in records and (key in before or complete) and (
                    before.get(key, {}).get('sha256') != receipt['sha256']):
                records[key] = dict(receipt, origin='workspace', recorded_at=recorded_at)
        if result.get('snapshot_dir') and len(records) < MAX_FILES and not (
                cancel_event is not None and cancel_event.is_set()):
            from paths import ARTIFACTS
            from project_snapshot import changed_versions

            try:
                versions = changed_versions(snapshots_root or ARTIFACTS / 'project_snapshots', result['snapshot_dir'], root)
            except (OSError, ValueError, RuntimeError):
                versions = {}
            for relative, expected in versions.items():
                if len(records) >= MAX_FILES or (cancel_event is not None and cancel_event.is_set()):
                    break
                add(relative, 'workspace', expected)
    return list(records.values())


def _office_table(db):
    db.execute('''CREATE TABLE IF NOT EXISTS office_deliverables(
        id INTEGER PRIMARY KEY,
        agent_id TEXT NOT NULL REFERENCES profiles(id),
        session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
        assistant_index INTEGER,
        record_json TEXT NOT NULL)''')
    db.execute('''CREATE INDEX IF NOT EXISTS office_deliverables_owner
                  ON office_deliverables(agent_id, session_id, id)''')


def store_office(sessions, agent_id, path, *, session_id=None, assistant_index=None, source='', cancel_event=None):
    data = inspect_file(path, cancel_event=cancel_event)
    body = dict(data, origin='office', source=source[:260], recorded_at=sessions.now())
    with sessions.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _office_table(db)
        if session_id is not None and sessions._session_agent(db, session_id) != agent_id:
            raise ValueError('交付文件的原对话不属于当前 AI。')
        if assistant_index is not None:
            reply = db.execute('SELECT role FROM messages WHERE session_id=? ORDER BY id LIMIT 1 OFFSET ?',
                               (session_id, assistant_index)).fetchone()
            if reply != ('assistant',):
                raise ValueError('找不到交付文件的原回答。')
        db.execute('''INSERT INTO office_deliverables(agent_id, session_id, assistant_index, record_json)
                      VALUES (?, ?, ?, ?)''', (agent_id, session_id, assistant_index,
                                               json.dumps(body, ensure_ascii=False)))
    return dict(body, session_id=session_id, assistant_index=assistant_index)


def office_records(sessions, agent_id, *, session_id=None):
    with sessions.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='office_deliverables'").fetchone():
            return []
        if session_id is None:
            rows = db.execute('''SELECT session_id, assistant_index, record_json FROM office_deliverables
                                 WHERE agent_id=? ORDER BY id DESC LIMIT 100''', (agent_id,)).fetchall()
        else:
            rows = db.execute('''SELECT session_id, assistant_index, record_json FROM office_deliverables
                                 WHERE agent_id=? AND session_id=? ORDER BY id DESC LIMIT 100''',
                              (agent_id, session_id)).fetchall()
    return [dict(json.loads(body), session_id=session, assistant_index=index) for session, index, body in rows]


def task_check(result):
    for check in (result.get('fixed_check'), result.get('acceptance')):
        if check and not check.get('stale'):
            return check
    verification = (result.get('task_state') or {}).get('verification') or {}
    checks = verification.get('checks') or []
    if checks:
        return {'status': verification.get('status'), 'returncode': checks[-1].get('returncode')}
    return result.get('fixed_check') or result.get('acceptance')


def recent_deliverables(sessions, agent_id):
    rows = office_records(sessions, agent_id)
    with sessions.connect() as db:
        project_rows = db.execute('''SELECT runs.session_id, runs.assistant_index, runs.workspace, runs.result_json
              FROM session_project_runs runs JOIN session_identity owner ON owner.session_id=runs.session_id
              JOIN sessions ON sessions.id=runs.session_id
              WHERE owner.agent_id=? AND json_type(runs.result_json, '$.deliverables') = 'array'
              ORDER BY sessions.updated DESC, runs.assistant_index DESC LIMIT 50''', (agent_id,)).fetchall()
    for session, index, workspace, data in project_rows:
        result = json.loads(data)
        rows.extend(dict(receipt, workspace=workspace, session_id=session,
                         assistant_index=index, project_result=task_check(result))
                    for receipt in result.get('deliverables', ()))
    return sorted(rows, key=lambda row: row.get('recorded_at', ''), reverse=True)[:100]
