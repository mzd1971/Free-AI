"""Portable, per-identity text snapshots. Import treats the file as data only."""

from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata
from uuid import uuid4

from agent_memory import (AgentMemoryStore, EXPERIENCE_KIND, KINDS, PROJECT_EXPERIENCE_MODE, SHARED_EXPERIENCE_ORIGIN,
                          STATUSES, _text, _workspace)
from app_state import _profile_details
from memory_correction import CORRECTION_EVIDENCE_PREFIX
from shared_experience import _SOURCE, _has_credentials, experience_session_id, experience_source


FORMAT = 'free-ai-identity'
VERSION = 1
CHECKS_VERSION = 2
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
_ROOT = ('format', 'version', 'profile', 'active_session', 'chats', 'memories')
_PROFILE = ('id', 'name', 'description', 'created', 'updated')
_CHAT = ('id', 'title', 'updated', 'messages')
_MESSAGE = ('id', 'role', 'content')
_CHECK = ('session', 'reply', 'command', 'returncode', 'output')
_COMMAND_LIMIT = 320
_OUTPUT_LIMIT = 1200
_MEMORY = ('title', 'content', 'kind', 'scope', 'workspace', 'source', 'status', 'created', 'updated',
           'evidence', 'verified', 'pinned', 'importance', 'archived', 'access_count', 'last_access',
           'retention_state', 'origin')
_REVISION = ('title', 'content', 'kind', 'source', 'evidence', 'replaced_at')
_FLAGS = ('verified', 'pinned', 'archived')
_ID = re.compile(r'[a-z0-9_-]{1,100}')
_SOURCE_TYPES = ('user', 'agent')


def _invalid():
    return ValueError('迁移包包含无效或不完整的资料。')


def _object(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise _invalid()


def _array(value):
    if not isinstance(value, list):
        raise _invalid()
    return value


def _plain(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise _invalid()
    try:
        value.encode('utf-8')
    except UnicodeError as exc:
        raise _invalid() from exc
    return value


def _stamp(value):
    try:
        if datetime.fromisoformat(_plain(value, 64)).utcoffset() is None:
            raise _invalid()
    except (ValueError, OverflowError) as exc:
        raise _invalid() from exc


def _memory_text(row):
    for field, limit in (('title', 100), ('content', 2000), ('evidence', 1000)):
        if _text(row[field], field, limit, required=field != 'evidence') != row[field]:
            raise _invalid()
    if not isinstance(row['kind'], str) or row['kind'] not in KINDS or row['source'] not in _SOURCE_TYPES:
        raise _invalid()


def _title_key(title):
    return ' '.join(unicodedata.normalize('NFKC', title).casefold().split())


def _memory_experience_source(row):
    if source := experience_source(row):
        return source
    if row['source'] != 'user' or not row['evidence'].startswith(CORRECTION_EVIDENCE_PREFIX):
        return None
    # Chat corrections retain the original reply's identity in the previous version.
    for revision in row['revisions']:
        if revision['kind'] == EXPERIENCE_KIND and revision['source'] == 'agent':
            source = _SOURCE.fullmatch(revision['evidence'])
            if source:
                return source
    return None


def _validate(bundle):
    version = bundle.get('version') if isinstance(bundle, dict) else None
    if type(version) is not int or version not in (VERSION, CHECKS_VERSION):
        raise ValueError('不支持这个迁移包版本。请检查应用版本和文件格式。')
    _object(bundle, (*_ROOT, 'project_checks') if version == CHECKS_VERSION else _ROOT)
    if bundle['format'] != FORMAT:
        raise ValueError('不支持这个迁移包版本。请检查应用版本和文件格式。')
    profile = bundle['profile']
    _object(profile, _PROFILE)
    if not _ID.fullmatch(_plain(profile['id'], 100)):
        raise _invalid()
    if _profile_details(profile['name'], profile['description']) != (profile['name'], profile['description']):
        raise _invalid()
    _stamp(profile['created'])
    _stamp(profile['updated'])
    chat_ids = set()
    message_ids = set()
    assistant_replies = set()
    for chat in _array(bundle['chats']):
        _object(chat, _CHAT)
        if not _ID.fullmatch(_plain(chat['id'], 100)) or chat['id'] in chat_ids:
            raise _invalid()
        chat_ids.add(chat['id'])
        _plain(chat['title'], 250)
        _stamp(chat['updated'])
        for message in _array(chat['messages']):
            _object(message, _MESSAGE)
            message_id = message['id']
            if (message['role'] not in ('user', 'assistant') or type(message_id) is not int
                    or not 1 <= message_id < 2**63 or message_id in message_ids):
                raise _invalid()
            message_ids.add(message_id)
            if version == CHECKS_VERSION and message['role'] == 'assistant':
                assistant_replies.add((chat['id'], str(message_id)))
            _plain(message['content'], MAX_BUNDLE_BYTES)
    active = bundle['active_session']
    if active is not None and _plain(active, 100) not in chat_ids:
        raise _invalid()

    keys = set()
    project_sources = set()
    for row in _array(bundle['memories']):
        _object(row, (*_MEMORY, 'revisions'))
        _memory_text(row)
        workspace = _text(row['workspace'], '原项目路径', 4096, required=False)
        if row['scope'] not in ('agent', 'project') or workspace != row['workspace'] or (
                row['scope'] == 'project') != bool(workspace):
            raise _invalid()
        if not isinstance(row['status'], str) or row['status'] not in STATUSES:
            raise _invalid()
        if any(type(row[field]) is not bool for field in _FLAGS):
            raise _invalid()
        AgentMemoryStore._importance(row['importance'])
        if type(row['access_count']) is not int or not 0 <= row['access_count'] < 2**63 - 1:
            raise _invalid()
        _plain(row['retention_state'], 4096)
        for field in ('created', 'updated', 'last_access'):
            if field != 'last_access' or row[field] != '':
                _stamp(row[field])
        for revision in _array(row['revisions']):
            _object(revision, _REVISION)
            _memory_text(revision)
            _stamp(revision['replaced_at'])
        if row['origin'] == SHARED_EXPERIENCE_ORIGIN:
            if not experience_session_id(row):
                raise _invalid()
        elif row['origin'] != '' or _title_key(row['title']).startswith('@experience:'):
            raise _invalid()
        source = _memory_experience_source(row)
        if source and source['mode'] == PROJECT_EXPERIENCE_MODE and row['scope'] == 'project':
            project_sources.add((source['session'], source['reply']))
        key = (('experience', source['session'], source['reply']) if source
               else (row['scope'], workspace, _title_key(row['title'])))
        if key in keys:
            raise _invalid()
        keys.add(key)
    if version == CHECKS_VERSION:
        _validate_checks(bundle['project_checks'], assistant_replies & project_sources)
    return bundle


def _validate_checks(checks, valid_sources):
    seen = set()
    for check in _array(checks):
        _object(check, _CHECK)
        source = (_plain(check['session'], 100), _plain(check['reply'], 19))
        command = _plain(check['command'], _COMMAND_LIMIT)
        output = _plain(check['output'], _OUTPUT_LIMIT)
        if (source not in valid_sources or source in seen or type(check['returncode']) is not int
                or check['returncode'] != 0 or not command.strip() or _has_credentials(command + '\n' + output)):
            raise _invalid()
        seen.add(source)


def _collect_checks(db, chats, memories):
    from project_experience import passed_check

    sources = {}
    for row in memories:
        source = _memory_experience_source(row)
        if row['scope'] == 'project' and source and source['mode'] == PROJECT_EXPERIENCE_MODE:
            sources[(source['session'], source['reply'])] = row['workspace']
    receipts = []
    for session in dict.fromkeys(session for session, _reply in sources):
        if session not in chats:
            continue
        messages = chats[session]['messages']
        runs = {row['assistant_index']: row for row in db.execute('''SELECT assistant_index,result_json,workspace
            FROM session_project_runs WHERE session_id=?''', (session,))}
        imported = {row['message_id']: row for row in db.execute('''SELECT receipt.* FROM imported_project_checks receipt
            JOIN messages m ON m.id=receipt.message_id WHERE m.session_id=?''', (session,))}
        for index, message in enumerate(messages):
            reply = str(message['id'])
            workspace = sources.get((session, reply))
            if not workspace or message['role'] != 'assistant':
                continue
            run = runs.get(index)
            check = passed_check(json.loads(run['result_json'])) if run and _workspace(run['workspace']) == workspace else None
            if check:
                argv = check['argv']
                full_command = ' '.join(argv)
                command = ('项目检查（命令含敏感内容）' if _has_credentials(full_command) else
                           ' '.join([Path(argv[0]).name, *argv[1:]])[:_COMMAND_LIMIT])
                output = str(check.get('output') or '')
                output = ('（输出含敏感内容）' if _has_credentials(output) else output[:_OUTPUT_LIMIT])
            elif (receipt := imported.get(message['id'])) is not None:
                command, output = receipt['command'], receipt['output']
            else:
                continue
            receipts.append(dict(session=session, reply=reply, command=command, returncode=0, output=output))
    return receipts


def _encode(bundle):
    try:
        data = json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError, RecursionError) as exc:
        raise _invalid() from exc
    if len(data) > MAX_BUNDLE_BYTES:
        raise ValueError('迁移包超过 64 MB。')
    return data


@contextmanager
def _connected(sessions, store, *, write=False):
    with sessions.connect() as db:
        db.row_factory = sqlite3.Row
        db.execute('ATTACH DATABASE ? AS personal', (str(store.path),))
        if write:
            # One rollback journal transaction spans both application databases.
            for database in ('main', 'personal'):
                mode = db.execute(f'PRAGMA {database}.journal_mode').fetchone()[0]
                if mode not in ('delete', 'truncate', 'persist'):
                    raise ValueError('当前数据库模式不支持一次写入完整迁移，请联系维护人员。')
                db.execute(f'PRAGMA {database}.synchronous=FULL')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield db


def collect_bundle(sessions, memory_store, agent_id, *, include_checks=False):
    """Snapshot only this AI's visible data from the two local stores."""
    with _connected(sessions, memory_store) as db:
        profile = sessions._ai_profile(db, agent_id)
        chats = {row['id']: dict(row, messages=[]) for row in db.execute('''
            SELECT s.id,s.title,s.updated FROM sessions s JOIN session_identity i ON i.session_id=s.id
            WHERE i.agent_id=? ORDER BY s.updated DESC,s.id''', (agent_id,))}
        for row in db.execute('''SELECT m.id,m.session_id,m.role,m.content FROM messages m
            JOIN session_identity i ON i.session_id=m.session_id WHERE i.agent_id=? ORDER BY m.id''', (agent_id,)):
            chats[row['session_id']]['messages'].append({field: row[field] for field in _MESSAGE})
        saved = db.execute('SELECT value FROM settings WHERE key=?', ('client_ai_session:' + agent_id,)).fetchone()
        active = json.loads(saved[0]) if saved else None
        memories = {}
        fields = ','.join(_MEMORY)
        for row in db.execute(f'''SELECT id,{fields} FROM personal.memories
            WHERE agent_id=? AND scope IN ('agent','project') AND origin!='training' ORDER BY id''', (agent_id,)):
            memory = {field: bool(row[field]) if field in _FLAGS else row[field] for field in _MEMORY}
            memories[row['id']] = dict(memory, revisions=[])
        revision_fields = ','.join('r.' + field for field in _REVISION)
        for row in db.execute(f'''SELECT r.memory_id,{revision_fields} FROM personal.memory_revisions r
            JOIN personal.memories m ON m.id=r.memory_id AND m.scope=r.scope AND m.agent_id=r.agent_id
                AND m.workspace=r.workspace
            WHERE m.agent_id=? AND m.scope IN ('agent','project') AND m.origin!='training' ORDER BY r.id''', (agent_id,)):
            memories[row['memory_id']]['revisions'].append({field: row[field] for field in _REVISION})
        checks = _collect_checks(db, chats, memories.values()) if include_checks else []
    bundle = {'format': FORMAT, 'version': VERSION, 'profile': profile,
              'active_session': active if isinstance(active, str) and active in chats else next(iter(chats), None),
              'chats': list(chats.values()), 'memories': list(memories.values())}
    if checks:
        bundle.update(version=CHECKS_VERSION, project_checks=checks)
    return _validate(bundle)


def _unique_object(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise _invalid()
    return obj


def read_bundle(path):
    with Path(path).open('rb') as stream:
        data = stream.read(MAX_BUNDLE_BYTES + 1)
    if len(data) > MAX_BUNDLE_BYTES:
        raise ValueError('迁移包超过 64 MB。')
    try:
        bundle = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as exc:
        raise ValueError('无法读取此迁移包，请选择完整的 Free AI 导出文件。') from exc
    return _validate(bundle)


def write_bundle(path, bundle):
    data = _encode(_validate(bundle))
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.freeai-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def bundle_summary(bundle):
    memories = bundle['memories']
    return {'name': bundle['profile']['name'], 'created': bundle['profile']['created'],
            'chats': len(bundle['chats']), 'messages': sum(len(chat['messages']) for chat in bundle['chats']),
            'memories': len(memories), 'experiences': sum(row['kind'] == 'experience' for row in memories),
            'revisions': sum(len(row['revisions']) for row in memories),
            'projects': sorted({row['workspace'] for row in memories if row['scope'] == 'project'})}


def _existing(db, fingerprint):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='identity_imports' AND type='table'").fetchone() is None:
        return None
    row = db.execute('SELECT i.agent_id,i.session_id FROM identity_imports i JOIN profiles p ON p.id=i.agent_id '
                     'WHERE i.fingerprint=?', (fingerprint,)).fetchone()
    if row is None:
        return None
    return {'ai_id': row[0], 'session_id': row[1], 'already_imported': True}


def existing_import(sessions, bundle):
    fingerprint = hashlib.sha256(_encode(_validate(bundle))).hexdigest()
    with sessions.connect() as db:
        return _existing(db, fingerprint)


def _target_folders(bundle, project_folders):
    if project_folders is None:
        project_folders = {}
    if not isinstance(project_folders, dict) or set(project_folders) != set(bundle_summary(bundle)['projects']):
        raise ValueError('请为每个原项目选择这台电脑上的对应文件夹。')
    folders = {old: _workspace(new) for old, new in project_folders.items()}
    if any(not new or not Path(new).is_dir() for new in folders.values()):
        raise ValueError('项目位置必须是这台电脑上已有的文件夹。')
    if len(set(folders.values())) != len(folders):
        raise ValueError('不同原项目请分别选择不同的文件夹。')
    return folders


def _remap_evidence(evidence, chat_ids, reply_ids):
    source = _SOURCE.fullmatch(evidence)
    if source and source['session'] in chat_ids:
        start, end = source.span('session')
        reply_start, reply_end = source.span('reply')
        reply = reply_ids.get((source['session'], source['reply']), source['reply'])
        return evidence[:start] + chat_ids[source['session']] + evidence[end:reply_start] + reply + evidence[reply_end:]
    return evidence


def _insert_memory(db, row, agent_id, chat_ids, reply_ids, folders):
    source = _memory_experience_source(row)
    row = dict(row, evidence=_remap_evidence(row['evidence'], chat_ids, reply_ids),
               workspace=folders.get(row['workspace'], ''))
    if source:
        session, reply = source['session'], source['reply']
        key = json.dumps([agent_id, chat_ids.get(session, session), reply_ids.get((session, reply), reply)],
                         ensure_ascii=False)
        memory_id = hashlib.sha256(key.encode('utf-8')).hexdigest()
        title_key = '@experience:' + memory_id
    else:
        memory_id, title_key = uuid4().hex, _title_key(row['title'])
    columns = ('id', 'title_key', 'agent_id', *_MEMORY)
    db.execute(f"INSERT INTO personal.memories({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
               (memory_id, title_key, agent_id, *(row[field] for field in _MEMORY)))
    columns = ('memory_id', 'scope', 'agent_id', 'workspace', *_REVISION)
    revisions = (dict(revision, evidence=_remap_evidence(revision['evidence'], chat_ids, reply_ids))
                 for revision in row['revisions'])
    db.executemany(f"INSERT INTO personal.memory_revisions({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                   ((memory_id, row['scope'], agent_id, row['workspace'], *(r[field] for field in _REVISION))
                    for r in revisions))


def import_bundle(sessions, memory_store, bundle, *, project_folders=None):
    """Restore a complete snapshot or leave both databases unchanged on failure."""
    fingerprint = hashlib.sha256(_encode(_validate(bundle))).hexdigest()
    with _connected(sessions, memory_store, write=True) as db:
        seen = _existing(db, fingerprint)
        if seen is not None:
            return seen
        folders = _target_folders(bundle, project_folders)
        profile = bundle['profile']
        agent_id = profile['id']
        if db.execute('SELECT id FROM profiles WHERE id=? UNION ALL SELECT id FROM personal.memories WHERE agent_id=?',
                      (agent_id, agent_id)).fetchone() is not None:
            agent_id = uuid4().hex
        db.execute('INSERT INTO profiles(id,name,description,created,updated) VALUES(?,?,?,?,?)',
                   (agent_id, *(profile[field] for field in _PROFILE[1:])))
        chat_ids = {chat['id']: uuid4().hex for chat in bundle['chats']}
        reply_ids = {}
        for chat in bundle['chats']:
            identity = chat_ids[chat['id']]
            db.execute('INSERT INTO sessions(id,title,updated) VALUES(?,?,?)', (identity, chat['title'], chat['updated']))
            db.execute('INSERT INTO session_identity(session_id,agent_id) VALUES(?,?)', (identity, agent_id))
            for msg in chat['messages']:
                cursor = db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',
                                    (identity, msg['role'], msg['content']))
                if msg['role'] == 'assistant':
                    reply_ids[(chat['id'], str(msg['id']))] = str(cursor.lastrowid)
        for row in bundle['memories']:
            _insert_memory(db, row, agent_id, chat_ids, reply_ids, folders)
        db.executemany('INSERT INTO imported_project_checks(message_id,command,output) VALUES(?,?,?)',
                       ((int(reply_ids[(check['session'], check['reply'])]), check['command'], check['output'])
                        for check in bundle.get('project_checks', ())))
        active = chat_ids.get(bundle['active_session'])
        if active:
            db.execute('INSERT INTO settings(key,value) VALUES(?,?)', ('client_ai_session:' + agent_id, json.dumps(active)))
        db.execute('''CREATE TABLE IF NOT EXISTS identity_imports (
            fingerprint TEXT PRIMARY KEY, agent_id TEXT NOT NULL REFERENCES profiles(id),
            session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL)''')
        db.execute('INSERT INTO identity_imports(fingerprint,agent_id,session_id) VALUES(?,?,?)',
                   (fingerprint, agent_id, active))
        return {'ai_id': agent_id, 'session_id': active, 'already_imported': False}
