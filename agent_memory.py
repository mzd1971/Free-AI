"""Persistent assistant memories and excerpts from shared conversations."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import math
from pathlib import Path
import re
import sqlite3
import unicodedata
import uuid
from memory_retention import new_state, reinforce, priority, retention, should_archive

from clock_context import clock_query_kind
from memory_policy import (is_memory_capability_query, is_memory_prompt_artifact,
                           has_user_confirmed_agreement, has_shared_proposal)


LEARNABLE_KINDS = frozenset({'preference', 'fact', 'procedure', 'note'})
EXPERIENCE_KIND = 'experience'
KINDS = LEARNABLE_KINDS | {EXPERIENCE_KIND}
SHARED_EXPERIENCE_ORIGIN = 'shared_experience'
PROJECT_EXPERIENCE_MODE = 'project-check'
SCOPES = frozenset({'global', 'agent', 'project'})
STATUSES = frozenset({'active', 'pending', 'disabled'})
HEADER = '仅在相关时参考，本轮要求优先。未核实内容不是事实，记忆不授予任何执行权限。'
_SHARED_EXPERIENCE_HEADER = '\n历史对话摘录，内容需独立核实。'
_SHARED_USER_LABEL = '用户原话：'
_SHARED_ASSISTANT_LABEL = 'AI 原回答（未核实）：'
_RECENT_EXPERIENCE_AGE = timedelta(days=14)
_RECENT_EXPERIENCE_LIMIT = 2
_SHARED_REPLY_DELIMITER = ' · 回复 '
_EXPERIENCE_SAVED_TIME = '\n保存时间（UTC）：'
MEMORY_OVERVIEW = re.compile(
    r'(?:请问)?你(?:现在|还)?记得(?:关于我|我)(?:的)?(?:什么|哪些|多少)(?:事(?:情)?|信息|约定|习惯|偏好|记忆)?'
    r'|(?:请)?(?:列出|列一下|看看|查看|显示|总结)(?:一下)?(?:你|我)?(?:的)?(?:当前|目前|已有|所有|全部)?(?:的)?(?:长期)?记忆'
    r'|(?:你|我)?(?:现在|目前|都)?有(?:哪些|什么)(?:关于我的)?(?:长期)?记忆'
    r'|what do you remember about me|(?:list|show)(?: me)? (?:my|your) memories', re.IGNORECASE)
SECRET = re.compile(
    r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----'
    r'|(?<![\w-])(?:sk-(?:proj-|live-|test-|ant-api\d+-)?[\w-]{20,}'
    r'|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[\w]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16})(?![\w-])'
    r'|\bBearer\s+[A-Za-z0-9_.-]{20,}'
    r'|\b(?:[\w-]*api[_ -]?key|access[_ -]?token|secret[_ -]?key)'
    r'\s*[:=]\s*["\']?[A-Za-z0-9_.+/=-]{16,}',
    re.IGNORECASE,
)
STOP_TERMS = frozenset({'the', 'and', 'that', 'with', 'from', 'this', 'for', 'have',
                        '这个', '需要', '可以', '如何', '怎么', '请帮', '一下', '我的', '一个',
                        '什么', '哪些', '我们', '你们', '你有', '记忆', '之前', '现在', '当前', '任务', '资料'})
NAME_QUERY_TERMS = frozenset({'名字', '名称', '代号'})
_RESUME_CHAT = re.compile(r'(?:请)?(?:接着聊|继续聊|继续(?:我们)?(?:上次|之前|刚才)的?话题|'
                          r'接着(?:我们)?(?:上次|之前|刚才)(?:的?话题|聊))|'
                          r'(?:continue our last conversation|pick up where we left off)', re.IGNORECASE)
_RESPONSE_PREFERENCE = re.compile(r'(?:回答|回复|答复|输出|正文|表达|书写|语言|交流|沟通|解释|称呼).{0,40}(?:中文|英文|简体|繁体|简洁|简短|详细|结论|语气|称呼|叫我|短段落|表述|例子)'
                                  r'|(?:中文|英文|简体|繁体|简洁|简短|详细).{0,12}(?:回答|回复|交流|解释)'
                                  r'|(?:reply|respond|answer).{0,35}(?:english|chinese|brief|concise|detail)', re.IGNORECASE)
_ACKNOWLEDGMENT = re.compile(
    r'(?:好[的呀啊吧]?|嗯+|收到|明白了?|知道了|了解了?|继续|谢谢(?:你)?|多谢|你好|再见'
    r'|ok(?:ay)?|yes|sure|got it|understood|continue|go on|thanks|thank you|hi|hello|bye)'
)
_TURN_LABEL = re.compile(
    r'(?:本轮|当前)?用户(?:原话|消息|输入|提问|问题|请求)|本轮(?:消息|对话|提问)'
    r'|(?:the )?user(?:\'s)? (?:message|input|query|question|request)'
)
_CLOCK_LABEL = re.compile(
    r'(?:今天|今日|明天|昨日|昨天|当前|现在|目前|本地|系统)(?:的)?(?:日期|时间|时刻|星期|星期几|星期[一二三四五六日天])'
    r'|(?:today\'s|tomorrow\'s|yesterday\'s|current|local|system) (?:date|time|day)(?: of the week)?'
)
_WEEKDAY = r'(?:星期|周|礼拜)[一二三四五六日天]|(?:mon|tues|wednes|thurs|fri|satur|sun)day'
_CLOCK_VALUE = (
    r'(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*[日号]'
    r'|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}'
    r'|(?:january|february|march|april|may|june|july|august|september|october|november|december) \d{1,2},? \d{4}'
    r'|\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?'
    r'|\d{1,2}点(?:\d{1,2}分?)?'
    rf'|{_WEEKDAY}'
)
_CLOCK_ONLY = re.compile(rf'(?:{_CLOCK_VALUE})(?:[\s,、]+(?:{_CLOCK_VALUE})|\s*\((?:{_WEEKDAY})\))*')
_CLOCK_STATEMENT = re.compile(
    r'(?:今天|今日|明天|昨日|昨天|当前|现在|目前|本地|系统)(?:的)?(?:日期|时间|时刻)?\s*(?:是|为|:)\s*'
    r'|(?:today(?:\'s (?:date|day))?|tomorrow|yesterday|(?:current|local|system) (?:date|time))\s*(?:is|:)\s*'
)


def _normalized_label(value):
    normalized = unicodedata.normalize('NFKC', value).casefold().replace('’', "'")
    return ' '.join(normalized.split()).strip(' !?。,.，:：')


def is_transient_turn(value):
    """Recognize simple clock queries and stand-alone conversational acknowledgments."""
    if clock_query_kind(value):
        return True
    parts = [part.strip() for part in re.split(r'[,、。!?;]+', _normalized_label(value)) if part.strip()]
    return bool(parts) and all(_ACKNOWLEDGMENT.fullmatch(part) for part in parts)


def is_turn_label(value):
    return bool(_TURN_LABEL.fullmatch(_normalized_label(value)))


def is_clock_snapshot(title, content):
    """Recognize a relative date or clock reading recorded as a fact."""
    content = _normalized_label(content)
    opening = _CLOCK_STATEMENT.match(content)
    if opening and _CLOCK_ONLY.fullmatch(content[opening.end():]):
        return True
    return bool(_CLOCK_LABEL.fullmatch(_normalized_label(title)) and _CLOCK_ONLY.fullmatch(content))


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(value, field, limit, *, required=True):
    if not isinstance(value, str) or len(value) > limit or '\x00' in value:
        raise ValueError(f'{field}必须是长度不超过 {limit} 字符的文本。')
    value = value.strip()
    if required and not value:
        raise ValueError(f'{field}不能为空。')
    try:
        value.encode('utf-8')
    except UnicodeError as exc:
        raise ValueError(f'{field}含有无效字符。') from exc
    if SECRET.search(value):
        raise ValueError('记忆中不能保存 API 密钥、访问令牌或私钥。')
    return value


def _agent(value):
    value = _text(value, '助手标识', 100)
    return unicodedata.normalize('NFKC', value).casefold()


def _workspace(value):
    value = _text(os.fspath(value) if isinstance(value, os.PathLike) else value,
                  '项目路径', 4096, required=False)
    if not value:
        return ''
    try:
        return os.path.normcase(str(Path(value).expanduser().resolve()))
    except (OSError, RuntimeError) as exc:
        raise ValueError('无法规范化项目路径。') from exc


def _project_experience_source(agent_id, session_id, reply_id):
    session_id = _text(session_id, '对话标识', 160)
    if not session_id.isprintable() or _SHARED_REPLY_DELIMITER in session_id or type(reply_id) is not int or reply_id < 1:
        raise ValueError('项目经验的对话来源无效。')
    owner = _agent(agent_id)
    key = json.dumps([owner, session_id, str(reply_id)], ensure_ascii=False)
    identity = hashlib.sha256(key.encode('utf-8')).hexdigest()
    evidence = f'对话 {session_id}{_SHARED_REPLY_DELIMITER}{reply_id}\n模式：{PROJECT_EXPERIENCE_MODE}'
    return owner, identity, evidence


def _terms(value):
    text = unicodedata.normalize('NFKC', value).casefold()
    result = set(re.findall(r'[a-z0-9_]{2,}', text))
    for block in re.findall(r'[\u3400-\u9fff]+', text):
        result.update(block[index:index + 2] for index in range(len(block) - 1))
    return result - STOP_TERMS


def _snippet(value, limit):
    if len(value.encode('utf-8')) <= limit:
        return value
    mark = '…'
    prefix = value.encode('utf-8')[:limit - len(mark.encode('utf-8'))]
    return prefix.decode('utf-8', errors='ignore').rstrip() + mark


def _shared_excerpts(content):
    user, _, answer = content.partition('\n')
    return user.removeprefix(_SHARED_USER_LABEL), answer.removeprefix(_SHARED_ASSISTANT_LABEL)


def _shared_fragment(content, budget, *, include_reply=True):
    if not include_reply:
        user, _ = _shared_excerpts(content)
        available = budget - len(_SHARED_USER_LABEL.encode('utf-8'))
        return _SHARED_USER_LABEL + _snippet(user, available) if available >= 16 else ''
    available = budget - len(f'{_SHARED_USER_LABEL} {_SHARED_ASSISTANT_LABEL}'.encode('utf-8'))
    if available < 32:
        return ''
    user, answer = _shared_excerpts(content)
    user_budget = min(len(user.encode('utf-8')), max(available // 2, available - len(answer.encode('utf-8'))))
    return (f'{_SHARED_USER_LABEL}{_snippet(user, user_budget)} '
            f'{_SHARED_ASSISTANT_LABEL}{_snippet(answer, available - user_budget)}')


def _public(row):
    record = dict(row)
    record.pop('title_key', None)
    record['verified'] = bool(record['verified'])
    record['pinned'] = bool(record['pinned'])
    record['archived'] = bool(record['archived'])
    return record


def _matches_correction_snapshot(current, expected):
    return all(current[field] == expected.get(field) for field in current
               if field not in ('access_count', 'last_access'))


class AgentMemoryStore:
    """Store durable preferences and observations for an assistant."""

    def __init__(self, root=None, *, clock=None):
        self._clock = clock
        if root is None:
            from paths import ARTIFACTS

            root = ARTIFACTS / 'agent'
        directory = Path(root)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'memory.sqlite3'
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL, title_key TEXT NOT NULL,
                    content TEXT NOT NULL, kind TEXT NOT NULL,
                    scope TEXT NOT NULL, agent_id TEXT NOT NULL, workspace TEXT NOT NULL,
                    source TEXT NOT NULL, status TEXT NOT NULL,
                    created TEXT NOT NULL, updated TEXT NOT NULL, evidence TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0, pinned INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(title_key, scope, agent_id, workspace)
                );
                CREATE INDEX IF NOT EXISTS memories_scope
                    ON memories (scope, agent_id, workspace, status);
                CREATE TABLE IF NOT EXISTS memory_audit (
                    id INTEGER PRIMARY KEY, memory_id TEXT NOT NULL,
                    action TEXT NOT NULL, source TEXT NOT NULL, created TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS memory_audit_identity ON memory_audit (memory_id, action);
                CREATE TABLE IF NOT EXISTS memory_revisions (
                    id INTEGER PRIMARY KEY, memory_id TEXT NOT NULL,
                    title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL,
                    scope TEXT NOT NULL, agent_id TEXT NOT NULL, workspace TEXT NOT NULL,
                    source TEXT NOT NULL, evidence TEXT NOT NULL, replaced_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS memory_revision_identity ON memory_revisions (memory_id);
            """)
            # Lock before inspecting the old schema: two windows can start together.
            db.execute('BEGIN IMMEDIATE')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(memories)')}
            if 'verified' not in columns:
                db.execute('ALTER TABLE memories ADD COLUMN verified INTEGER NOT NULL DEFAULT 0')
                db.execute("UPDATE memories SET verified=1 WHERE source='user'")
            if 'pinned' not in columns:
                db.execute('ALTER TABLE memories ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0')
            for name, definition in (
                ('importance', 'REAL NOT NULL DEFAULT 0.5'),
                ('archived', 'INTEGER NOT NULL DEFAULT 0'),
                ('access_count', 'INTEGER NOT NULL DEFAULT 0'),
                ('last_access', "TEXT NOT NULL DEFAULT ''"),
                ('retention_state', "TEXT NOT NULL DEFAULT ''"),
                ('origin', "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in columns:
                    db.execute(f'ALTER TABLE memories ADD COLUMN {name} {definition}')
            for row in db.execute("SELECT id,updated FROM memories WHERE retention_state='' ").fetchall():
                try:
                    timestamp = datetime.fromisoformat(row['updated']).astimezone(timezone.utc)
                except (TypeError, ValueError):
                    timestamp = self._time()
                db.execute('UPDATE memories SET retention_state=? WHERE id=?',
                           (new_state(timestamp), row['id']))

    def _time(self):
        value = self._clock() if self._clock else datetime.fromisoformat(_now())
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise ValueError('记忆时钟必须包含时区。')
        return value.astimezone(timezone.utc)

    @staticmethod
    def _importance(value):
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('保留优先级必须在 0 到 1 之间。')
        return float(value)

    @contextmanager
    def _connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    db.execute('PRAGMA secure_delete=ON')
                    db.execute('BEGIN IMMEDIATE')
                yield db
        finally:
            db.close()

    @staticmethod
    def _record(db, memory_id):
        row = db.execute('SELECT * FROM memories WHERE id=?', (memory_id,)).fetchone()
        if row is None:
            raise ValueError('长期记忆不存在。')
        return row

    @staticmethod
    def _audit(db, memory_id, action, source, timestamp):
        return db.execute(
            'INSERT INTO memory_audit(memory_id, action, source, created) VALUES (?, ?, ?, ?)',
            (memory_id, action, source, timestamp),
        ).lastrowid

    @staticmethod
    def _record_revision(db, memory_id, timestamp):
        db.execute("""
            INSERT INTO memory_revisions(memory_id,title,content,kind,scope,agent_id,workspace,
                                         source,evidence,replaced_at)
            SELECT id,title,content,kind,scope,agent_id,workspace,source,evidence,?
            FROM memories WHERE id=?
        """, (timestamp, memory_id))

    @staticmethod
    def _correction_record(db, memory_id, agent_id):
        row = db.execute("""
            SELECT * FROM memories
            WHERE id=? AND scope='agent' AND agent_id=? AND workspace='' AND status='active'
                AND archived=0 AND origin!='training'
        """, (memory_id, agent_id)).fetchone()
        if row is None:
            raise ValueError('这条记忆已不可用，请重新查找。')
        return _public(row)

    def _apply_correction(self, expected, *, title, content, evidence, agent_id):
        agent_id = _agent(agent_id)
        title = _text(title, '标题', 100)
        content = _text(content, '内容', 2000)
        evidence = _text(evidence, '来源记录', 1000)
        memory_id = expected['id']
        with self._connect(write=True) as db:
            before = self._correction_record(db, memory_id, agent_id)
            if (before['source'] == 'user' and before['verified'] and
                    (before['title'], before['content']) == (title, content)):
                return {'before': before, 'after': before, 'changed': False}
            if not _matches_correction_snapshot(before, expected):
                raise ValueError('这条记忆已更改，请重新选择。')
            kind = 'fact' if before['origin'] == SHARED_EXPERIENCE_ORIGIN else before['kind']
            instant = self._time()
            now = instant.isoformat()
            self._record_revision(db, memory_id, now)
            db.execute("""
                UPDATE memories SET title=?,content=?,kind=?,source='user',verified=1,updated=?,
                    evidence=?,origin='',retention_state=? WHERE id=?
            """, (title, content, kind, now, evidence, new_state(instant), memory_id))
            audit_id = self._audit(db, memory_id, 'corrected', 'user', now)
            after = _public(self._record(db, memory_id))
            return {'before': before, 'after': after, 'changed': True, '_audit_id': audit_id}

    def _undo_correction(self, receipt, *, agent_id):
        if not receipt.get('changed'):
            raise ValueError('这次没有可撤销的记忆纠正。')
        agent_id = _agent(agent_id)
        before, after = receipt['before'], receipt['after']
        memory_id = after['id']
        with self._connect(write=True) as db:
            current = self._correction_record(db, memory_id, agent_id)
            latest = db.execute(
                'SELECT id,action FROM memory_audit WHERE memory_id=? ORDER BY id DESC LIMIT 1',
                (memory_id,),
            ).fetchone()
            if (latest is None or latest['id'] != receipt.get('_audit_id') or
                    latest['action'] != 'corrected' or not _matches_correction_snapshot(current, after)):
                raise ValueError('这条记忆已更改，无法撤销这次纠正。')
            now = self._time().isoformat()
            self._record_revision(db, memory_id, now)
            db.execute("""
                UPDATE memories SET title=?,content=?,kind=?,source=?,verified=?,evidence=?,origin=?,
                    retention_state=?,updated=? WHERE id=?
            """, (before['title'], before['content'], before['kind'], before['source'], before['verified'],
                  before['evidence'], before['origin'], before['retention_state'], now, memory_id))
            self._audit(db, memory_id, 'correction_undone', 'user', now)
            return _public(self._record(db, memory_id))

    def save_user(self, title, content, *, kind='note', scope='agent', agent_id='freeai',
                  workspace='', memory_id=None, pinned=None, importance=None):
        if pinned is not None and type(pinned) is not bool:
            raise ValueError('置顶必须是布尔值。')
        row, _ = self._save(title, content, kind, scope, agent_id, workspace,
                            source='user', evidence='', status='active', memory_id=memory_id, pinned=pinned,
                            importance=importance)
        return row

    def remember(self, title, content, *, kind='note', scope='agent', agent_id='freeai',
                 workspace='', evidence='', pending=False, return_changed=False, importance=None):
        if type(pending) is not bool:
            raise ValueError('pending 必须是布尔值。')
        row, changed = self._save(title, content, kind, scope, agent_id, workspace, source='agent',
                                  evidence=evidence, status='pending' if pending else 'active', importance=importance)
        return (row, changed) if return_changed else row

    def remember_training(self, title, content, *, evidence, importance=0.6):
        """Trusted local worker entry point; never exposed as a model tool."""
        row, _ = self._save(title, content, 'note', 'agent', 'freeai', '', source='agent',
                            evidence=evidence, status='active', importance=importance, origin='training')
        return row

    def remember_shared_experience(self, user_excerpt, answer_excerpt, *, agent_id='freeai',
                                   session_id, turn_key, workspace='', mode='chat'):
        """Save an excerpt from an already persisted reply using its local source identity."""
        user_excerpt = ' '.join(_text(user_excerpt, '用户原话摘录', 220).split())
        answer_excerpt = ' '.join(_text(answer_excerpt, 'AI 原回答摘录', 240).split())
        session_id = _text(session_id, '对话标识', 160)
        turn_key = _text(str(turn_key) if type(turn_key) is int else turn_key, '回复标识', 160)
        mode = _text(mode, '对话模式', 40)
        if (any(not value.isprintable() for value in (session_id, turn_key, mode))
                or _SHARED_REPLY_DELIMITER in session_id):
            raise ValueError('对话来源标识必须为单行文本。')
        # Keep the source id stable across retries, workspace changes and manual edits.
        source = json.dumps([_agent(agent_id), session_id, turn_key], ensure_ascii=False)
        identity = hashlib.sha256(source.encode('utf-8')).hexdigest()
        title = _snippet(' '.join(user_excerpt.split()), 84)
        content = f'{_SHARED_USER_LABEL}{user_excerpt}\n{_SHARED_ASSISTANT_LABEL}{answer_excerpt}'
        evidence = f'对话 {session_id}{_SHARED_REPLY_DELIMITER}{turn_key}\n模式：{mode}'
        row, _ = self._save(title, content, EXPERIENCE_KIND, 'project' if workspace else 'agent',
                            agent_id, workspace, source='agent', evidence=evidence, status='active',
                            origin=SHARED_EXPERIENCE_ORIGIN, shared_identity=identity)
        return row

    def save_project_experience(self, title, content, *, agent_id, workspace, session_id, reply_id):
        """Record a user-confirmed note tied to the persisted reply that holds its check."""
        _, identity, evidence = _project_experience_source(agent_id, session_id, reply_id)
        return self._save(title, content, EXPERIENCE_KIND, 'project', agent_id, workspace,
                          source='user', evidence=evidence, status='active', shared_identity=identity)

    def project_experience(self, *, agent_id, workspace, session_id, reply_id):
        """Look up the verified project experience saved for this exact reply."""
        try:
            owner, identity, evidence = _project_experience_source(agent_id, session_id, reply_id)
            workspace = _workspace(workspace)
        except ValueError:
            return None
        if not workspace:
            return None
        with self._connect() as db:
            row = db.execute("""SELECT * FROM memories WHERE id=? AND scope='project' AND agent_id=?
                AND workspace=? AND kind=? AND source='user' AND verified=1""",
                (identity, owner, workspace, EXPERIENCE_KIND)).fetchone()
        if (row is None or not isinstance(row['evidence'], str)
                or row['evidence'].partition(_EXPERIENCE_SAVED_TIME)[0] != evidence):
            return None
        return _public(row)

    def _save(self, title, content, kind, scope, agent_id, workspace, *, source, evidence,
              status, memory_id=None, pinned=None, importance=None, origin='', shared_identity=None):
        if importance is not None:
            importance = self._importance(importance)
        if (not isinstance(kind, str) or kind not in KINDS
                or (kind == EXPERIENCE_KIND and source == 'agent' and not shared_identity)):
            raise ValueError('未知的记忆类型。')
        if not isinstance(scope, str) or scope not in SCOPES or (source == 'agent' and scope == 'global'):
            raise ValueError('AI 只能在助手或项目范围保存记忆。' if source == 'agent' else '未知的记忆范围。')
        title = _text(title, '标题', 100)
        content = _text(content, '内容', 2000)
        evidence = _text(evidence, '来源记录', 1000, required=False)
        title_key = (f'@experience:{shared_identity}' if shared_identity else
                     ' '.join(unicodedata.normalize('NFKC', title).casefold().split()))
        if not shared_identity and title_key.startswith('@experience:'):
            raise ValueError('请选择其他记忆标题。')
        agent_id = 'freeai' if scope == 'global' else _agent(agent_id)
        workspace = _workspace(workspace) if scope == 'project' else ''
        if scope == 'project' and not workspace:
            raise ValueError('保存项目记忆前请选择项目文件夹。')
        key = (title_key, scope, agent_id, workspace)
        with self._connect(write=True) as db:
            if shared_identity:
                saved = db.execute('SELECT * FROM memories WHERE id=?', (shared_identity,)).fetchone()
                if saved is not None:
                    same_origin = (saved['origin'] == origin
                                   and (saved['scope'], saved['agent_id'], saved['workspace']) == key[1:])
                    return (_public(saved) if same_origin else None), False
                # A deleted excerpt leaves only its opaque memory id in the existing audit log.
                deleted = db.execute("SELECT 1 FROM memory_audit WHERE memory_id=? AND action='deleted' LIMIT 1",
                                     (shared_identity,)).fetchone()
                if deleted and source == 'agent':
                    return None, False
            existing = db.execute(
                'SELECT * FROM memories WHERE title_key=? AND scope=? AND agent_id=? AND workspace=?',
                key,
            ).fetchone()
            if memory_id is not None:
                row = self._record(db, memory_id)
                if (source == 'user' and row['source'] == 'user' and row['title_key'].startswith('@experience:')
                        and f'\n模式：{PROJECT_EXPERIENCE_MODE}\n' in row['evidence']):
                    if kind != EXPERIENCE_KIND or (row['scope'], row['agent_id'], row['workspace']) != key[1:]:
                        raise ValueError('项目经验需要保留原来的 AI、项目范围和来源。')
                    title_key, evidence = row['title_key'], row['evidence']
                elif existing is not None and existing['id'] != row['id']:
                    raise ValueError('该范围已有相同标题的记忆。')
            else:
                row = existing
            if source == 'agent' and not shared_identity:
                if row is not None and (row['source'] == 'user' or row['verified'] or row['status'] == 'disabled'
                                        or row['archived'] or (row['origin'] and row['origin'] != origin)):
                    return _public(row), False
                if origin != 'training':
                    corrected = db.execute("""
                        SELECT m.* FROM memory_revisions r JOIN memories m ON m.id = r.memory_id
                        WHERE r.scope=? AND r.agent_id=? AND r.workspace=? AND r.content=? AND r.kind=?
                          AND m.scope=r.scope AND m.agent_id=r.agent_id AND m.workspace=r.workspace
                        ORDER BY r.id DESC LIMIT 1
                    """, (scope, agent_id, workspace, content, kind)).fetchone()
                    if corrected is not None:
                        return _public(corrected), False
                duplicate = db.execute("""
                    SELECT * FROM memories
                    WHERE scope=? AND agent_id=? AND workspace=? AND content=? AND kind=?
                      AND title_key!=?
                    ORDER BY (source='user') DESC, (status='disabled') DESC, created, id
                    LIMIT 1
                """, (scope, agent_id, workspace, content, kind, title_key)).fetchone()
                if duplicate is not None:
                    return _public(duplicate), False
            if row is not None and source == 'agent':
                if all(row[name] == value for name, value in (
                    ('title', title), ('content', content), ('kind', kind), ('status', status), ('origin', origin),
                )):
                    return _public(row), False
            instant = self._time()
            now = instant.isoformat()
            if row is None:
                memory_id = shared_identity or uuid.uuid4().hex
                if shared_identity:
                    evidence += _EXPERIENCE_SAVED_TIME + now
                db.execute("""
                    INSERT INTO memories(id,title,title_key,content,kind,scope,agent_id,workspace,
                                         source,status,created,updated,evidence,verified,pinned)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (memory_id, title, title_key, content, kind, scope, agent_id, workspace,
                      source, status, now, now, evidence, source == 'user', bool(pinned)))
                action = 'created'
            else:
                memory_id = row['id']
                if source == 'user' and any(row[field] != value for field, value in
                                            (('title', title), ('content', content), ('kind', kind))):
                    self._record_revision(db, memory_id, now)
                if source == 'user' and row['source'] == 'user':
                    status = row['status']
                db.execute("""
                    UPDATE memories SET title=?,title_key=?,content=?,kind=?,scope=?,agent_id=?,
                                        workspace=?,source=?,status=?,updated=?,evidence=?,verified=?,
                                        pinned=COALESCE(?,pinned) WHERE id=?
                """, (title, title_key, content, kind, scope, agent_id, workspace, source, status,
                      now, evidence, source == 'user', pinned, memory_id))
                action = 'updated'
            weight = importance if importance is not None else (row['importance'] if row is not None
                     else 0.75 if kind in ('preference', 'procedure') else 0.5)
            db.execute('UPDATE memories SET importance=?,archived=0,retention_state=?,origin=? WHERE id=?',
                       (weight, new_state(instant), origin, memory_id))
            self._audit(db, memory_id, action, source, now)
            return _public(self._record(db, memory_id)), True

    def get(self, memory_id):
        with self._connect() as db:
            return _public(self._record(db, memory_id))

    def revisions(self, memory_id, *, agent_id='freeai', workspace=''):
        """Show previous versions that belong to the entry's current scope."""
        with self._connect() as db:
            history = db.execute("""
                SELECT r.title,r.content,r.kind,r.source,r.evidence,r.replaced_at
                FROM memory_revisions r JOIN memories m ON m.id = r.memory_id
                WHERE m.id=? AND m.scope=r.scope AND m.agent_id=r.agent_id AND m.workspace=r.workspace
                  AND ((m.scope='global' AND m.source='user') OR
                       (m.agent_id=? AND (m.scope='agent' OR (m.scope='project' AND m.workspace=?))))
                ORDER BY r.id DESC
            """, (memory_id, _agent(agent_id), _workspace(workspace))).fetchall()
            return [dict(revision) for revision in history]

    def list(self, *, agent_id='freeai', workspace='', include_disabled=True, include_archived=True):
        filters = ("((scope='global' AND source='user') OR (agent_id=? AND "
                   "(scope='agent' OR (scope='project' AND workspace=?))))")
        if not include_disabled:
            filters += " AND status!='disabled'"
        if not include_archived:
            filters += ' AND archived=0'
        with self._connect() as db:
            rows = db.execute('SELECT * FROM memories WHERE ' + filters + ' ORDER BY updated DESC, id',
                              (_agent(agent_id), _workspace(workspace))).fetchall()
        return [_public(row) for row in rows]

    def set_status(self, memory_id, status):
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError('未知的记忆状态。')
        with self._connect(write=True) as db:
            row = self._record(db, memory_id)
            if row['status'] != status:
                now = self._time().isoformat()
                db.execute('UPDATE memories SET status=?, updated=? WHERE id=?', (status, now, memory_id))
                self._audit(db, memory_id, 'status_' + status, 'user', now)
            return _public(self._record(db, memory_id))

    def set_pinned(self, memory_id, pinned):
        if type(pinned) is not bool:
            raise ValueError('置顶必须是布尔值。')
        with self._connect(write=True) as db:
            row = self._record(db, memory_id)
            if bool(row['pinned']) != pinned:
                now = self._time().isoformat()
                db.execute('UPDATE memories SET pinned=?, updated=? WHERE id=?', (pinned, now, memory_id))
                if pinned:
                    db.execute('UPDATE memories SET archived=0 WHERE id=?', (memory_id,))
                self._audit(db, memory_id, 'pinned' if pinned else 'unpinned', 'user', now)
            return _public(self._record(db, memory_id))

    def verify(self, memory_id):
        with self._connect(write=True) as db:
            row = self._record(db, memory_id)
            if not row['verified']:
                instant = self._time()
                now = instant.isoformat()
                db.execute('UPDATE memories SET verified=1, updated=? WHERE id=?', (now, memory_id))
                db.execute('UPDATE memories SET archived=0,retention_state=? WHERE id=?',
                           (reinforce(row['retention_state'], instant), memory_id))
                self._audit(db, memory_id, 'verified', 'user', now)
            return _public(self._record(db, memory_id))

    def delete(self, memory_id):
        with self._connect(write=True) as db:
            self._record(db, memory_id)
            db.execute('DELETE FROM memory_revisions WHERE memory_id=?', (memory_id,))
            db.execute('DELETE FROM memories WHERE id=?', (memory_id,))
            self._audit(db, memory_id, 'deleted', 'user', self._time().isoformat())

    def set_importance(self, memory_id, importance):
        importance = self._importance(importance)
        with self._connect(write=True) as db:
            row = self._record(db, memory_id)
            if row['importance'] != importance:
                now = self._time().isoformat()
                db.execute('UPDATE memories SET importance=?,updated=? WHERE id=?',
                           (importance, now, memory_id))
                self._audit(db, memory_id, 'importance', 'user', now)
            return _public(self._record(db, memory_id))

    def restore(self, memory_id):
        with self._connect(write=True) as db:
            row = self._record(db, memory_id)
            if row['archived']:
                instant = self._time()
                db.execute('UPDATE memories SET archived=0,updated=?,retention_state=? WHERE id=?',
                           (instant.isoformat(), reinforce(row['retention_state'], instant), memory_id))
                self._audit(db, memory_id, 'restored', 'user', instant.isoformat())
            return _public(self._record(db, memory_id))

    def maintain(self, *, agent_id='freeai', workspace=''):
        instant = self._time()
        candidates = self.list(agent_id=agent_id, workspace=workspace,
                               include_disabled=False, include_archived=False)
        archived = 0
        with self._connect(write=True) as db:
            for candidate in candidates:
                # Re-read under the write lock: a second window may have verified it.
                row = db.execute('SELECT * FROM memories WHERE id=?', (candidate['id'],)).fetchone()
                if row is None or row['archived'] or not should_archive(dict(row), instant):
                    continue
                db.execute('UPDATE memories SET archived=1 WHERE id=?', (row['id'],))
                self._audit(db, row['id'], 'archived', 'system', instant.isoformat())
                archived += 1
        return {'archived': archived}

    def mark_used(self, memory_ids):
        """Log actual context use, without treating retrieval as proof or rehearsal."""
        if not isinstance(memory_ids, (list, tuple, set)) or len(memory_ids) > 100:
            raise ValueError('记忆引用列表无效。')
        with self._connect(write=True) as db:
            now = self._time().isoformat()
            for identity in set(memory_ids):
                db.execute("UPDATE memories SET access_count=access_count+1,last_access=? "
                           "WHERE id=? AND status='active' AND archived=0", (now, identity))

    def before_call(self, query, *, agent_id='freeai', workspace='', budget=1800, allowed_ids=None):
        """Build the actual context using the same selector as the read-only test."""
        self._validate_retrieval(query, budget, allowed_ids, None, 1)
        if budget < len(HEADER.encode('utf-8')) + 40:
            return {'context': '', 'memory_ids': [], 'has_topic_match': False}
        self.maintain(agent_id=agent_id, workspace=workspace)
        result = self._retrieve(query, agent_id=agent_id, workspace=workspace, budget=budget,
                                allowed_ids=allowed_ids, max_items=None, minimum_match=1)
        return {name: result[name] for name in ('context', 'memory_ids', 'has_topic_match')}

    def preview_call(self, query, *, agent_id='freeai', workspace='', budget=1800, allowed_ids=None,
                     max_items=None, minimum_match=1):
        """Explain retrieval without writes, remote calls or persistent test settings."""
        self._validate_retrieval(query, budget, allowed_ids, max_items, minimum_match)
        return self._retrieve(query, agent_id=agent_id, workspace=workspace, budget=budget,
                              allowed_ids=allowed_ids, max_items=max_items, minimum_match=minimum_match)

    @staticmethod
    def _validate_retrieval(query, budget, allowed_ids, max_items, minimum_match):
        if not isinstance(query, str) or type(budget) is not int or budget < 0:
            raise ValueError('长期记忆检索参数无效。')
        if allowed_ids is not None and not isinstance(allowed_ids, (list, tuple, set, frozenset)):
            raise ValueError('记忆范围无效。')
        if max_items is not None and (type(max_items) is not int or not 1 <= max_items <= 100):
            raise ValueError('最多条数应为 1 到 100，或使用默认。')
        if type(minimum_match) is not int or not 1 <= minimum_match <= 100:
            raise ValueError('匹配下限应为 1 到 100 的整数。')

    def _retrieve(self, query, *, agent_id, workspace, budget, allowed_ids, max_items, minimum_match):
        instant = self._time()
        query_terms = _terms(query)
        clock_query = clock_query_kind(query)
        normalized = unicodedata.normalize('NFKC', query).strip().rstrip('?!。！').strip()
        overview = MEMORY_OVERVIEW.fullmatch(normalized)
        capability_query = is_memory_capability_query(query)
        resume_chat = _RESUME_CHAT.fullmatch(normalized)
        recall_reply = bool(re.search(r'你(?:上次|之前|当时|刚才|曾经).{0,8}(?:说|回复|回答|建议|提议)|'
                                      r'你.{0,4}(?:说过|回复过|回答过|建议过)|'
                                      r'(?:AI|助手).{0,8}(?:原话|回复|回答)|what (?:did )?you (?:say|suggest)',
                                      query, re.IGNORECASE))
        ranked, excluded, recent = [], [], []
        recent_cutoff = (instant - _RECENT_EXPERIENCE_AGE).isoformat()
        for item in self.list(agent_id=agent_id, workspace=workspace):
            if allowed_ids is not None and item['id'] not in allowed_ids:
                continue
            user = item['source'] == 'user'
            shared = item['origin'] == SHARED_EXPERIENCE_ORIGIN
            title_terms = query_terms & _terms(item['title'])
            include_reply = recall_reply or item['verified']
            if shared:
                excerpts = _shared_excerpts(item['content'])
                include_reply = include_reply or (not has_user_confirmed_agreement(excerpts[0])
                                                   and has_shared_proposal(*excerpts))
                body = ' '.join(excerpts) if include_reply else excerpts[0]
            else:
                body = item['content']
            body_terms = query_terms & _terms(body)
            match_score = len(title_terms) * 3 + len(body_terms)
            result = dict(item, selected=False, reason_code='', reason='', rank=None, fragment='',
                          match_score=match_score, matched_terms=sorted(title_terms | body_terms),
                          retention_score=retention(item.get('retention_state'), instant))
            code, reason = '', ''
            if item['status'] == 'disabled':
                code, reason = 'disabled', '你已停用这条记忆。'
            elif item['status'] != 'active':
                code, reason = 'pending', '这条记忆仍待确认。'
            elif item['archived']:
                code, reason = 'archived', '已经归档，恢复后才能自动读取。'
            elif should_archive(item, instant):
                code, reason = 'expired', '已达到归档条件；本次测试仅预览，不更改记录。'
            elif capability_query:
                code, reason = 'not_needed', '这次是在询问记忆功能，不需要带入以前的私人内容。'
            elif not user and any(is_memory_prompt_artifact(part) for part in
                                 (item['title'], *(excerpts if shared and include_reply else body.splitlines()))):
                code, reason = 'not_personal', '旧记录含功能说明或提示词，不作为与你有关的长期记忆。'
            elif (clock_query or not user) and is_clock_snapshot(item['title'], item['content']):
                code, reason = 'transient', '日期或时间快照可能过时，不作为长期依据。'
            elif (not user and is_transient_turn(item['content'])
                    and (is_turn_label(item['title']) or is_transient_turn(item['title']))):
                code, reason = 'transient', '临时问候、确认或查询不作为长期依据。'
            elif not (item['pinned'] or overview or
                      (item['kind'] == 'preference' and _RESPONSE_PREFERENCE.search(item['title'] + ' ' + item['content']))):
                if match_score == 0:
                    code, reason = 'no_match', '没有找到与问题匹配的关键词。'
                elif match_score < minimum_match:
                    code, reason = 'match_threshold', '匹配程度未达到本次测试设置。'
            if code:
                result.update(reason_code=code, reason=reason)
                if (shared and code == 'no_match' and not clock_query and resume_chat
                        and item['created'] >= recent_cutoff):
                    recent.append(result)
                else:
                    excluded.append(result)
            else:
                ranked.append(((user, item['pinned'], match_score, priority(item, instant)), result))
        ranked.sort(key=lambda match: match[0], reverse=True)
        strong_shared_terms = {
            term for _, item in ranked
            if item['origin'] == SHARED_EXPERIENCE_ORIGIN and len(item['matched_terms']) >= 2
            for term in item['matched_terms']
        }
        has_specific_name_match = bool(query_terms & NAME_QUERY_TERMS) and any(
            len(set(item['matched_terms']) - NAME_QUERY_TERMS) >= 2 for _, item in ranked)
        relevant = []
        for rank_key, item in ranked:
            terms = item['matched_terms']
            # A shared title often repeats the wording of the original turn. One
            # overlapping bigram adds no new topic when another match covers it.
            shared_overlap = (item['origin'] == SHARED_EXPERIENCE_ORIGIN and len(terms) == 1
                              and terms[0] in strong_shared_terms)
            generic_name = (has_specific_name_match and item['kind'] in ('fact', EXPERIENCE_KIND)
                            and bool(terms) and NAME_QUERY_TERMS.issuperset(terms))
            if not (item['pinned'] or overview or resume_chat) and (shared_overlap or generic_name):
                item.update(reason_code='weaker_match', reason='只匹配通用词，已有更贴合当前话题的记忆。')
                excluded.append(item)
            else:
                relevant.append((rank_key, item))
        ranked = relevant
        recent.sort(key=lambda item: (item['created'], item['id']), reverse=True)
        recent_ids = {item['id'] for item in recent[:_RECENT_EXPERIENCE_LIMIT]}
        ranked.extend((None, item) for item in recent[:_RECENT_EXPERIENCE_LIMIT])
        excluded.extend(recent[_RECENT_EXPERIENCE_LIMIT:])
        context = HEADER
        memory_ids = []
        shared_header_added = False
        remaining = budget - len(context.encode('utf-8'))
        labels = {'global': '全局', 'agent': '助手', 'project': '项目'}
        for rank, (_, item) in enumerate(ranked, start=1):
            item['rank'] = rank
            if max_items is not None and len(memory_ids) >= max_items:
                item.update(reason_code='item_limit', reason='超过本次测试的最多条数。')
                continue
            if budget < len(HEADER.encode('utf-8')) + 40:
                item.update(reason_code='budget', reason='当前上下文容量不足，未加入。')
                continue
            provenance = '用户' if item['source'] == 'user' else ('AI，用户已核实' if item['verified'] else 'AI，未核实')
            shared = item['origin'] == SHARED_EXPERIENCE_ORIGIN
            scope = labels[item['scope']]
            if shared:
                prefix = '' if shared_header_added else _SHARED_EXPERIENCE_HEADER
                label = f'{prefix}\n- [共同经历 · {scope} · {item["created"][:10]} UTC] '
            else:
                label = f'\n- [{provenance} · {scope}] '
            available = remaining - len(label.encode('utf-8'))
            if available < 16:
                item.update(reason_code='budget', reason='当前上下文容量不足，未加入。')
                continue
            title, content = item['title'].replace('\n', ' '), item['content'].replace('\n', ' ')
            if shared:
                excerpts = _shared_excerpts(item['content'])
                include_reply = (recall_reply or item['verified'] or
                                 (not has_user_confirmed_agreement(excerpts[0]) and has_shared_proposal(*excerpts)))
                fragment = _shared_fragment(item['content'], min(650, available),
                                            include_reply=include_reply)
                if not fragment:
                    item.update(reason_code='budget', reason='当前上下文容量不足，未加入。')
                    continue
                line = label + fragment
                expected = (content if include_reply
                            else _SHARED_USER_LABEL + _shared_excerpts(item['content'])[0])
                clipped = fragment != expected
                shared_header_added = True
            else:
                short_title = _snippet(title, min(160, available // 3))
                line = f'{label}{short_title}：'
                content_budget = remaining - len(line.encode('utf-8'))
                if content_budget < 4:
                    item.update(reason_code='budget', reason='当前上下文容量不足，未加入。')
                    continue
                line += _snippet(content, min(650, content_budget))
                clipped = short_title != title or not line.endswith(content)
            context += line
            remaining -= len(line.encode('utf-8'))
            memory_ids.append(item['id'])
            reasons = ['已加入预览']
            if item['source'] == 'user':
                reasons.append('人工记忆优先')
            if item['pinned']:
                reasons.append('已置顶')
            if item['match_score']:
                reasons.append('与问题关键词匹配')
            elif item['id'] in recent_ids:
                reasons.append('补充近期共同经历')
            elif item['kind'] == 'preference':
                reasons.append('默认参考已保存的偏好')
            elif overview:
                reasons.append('问题是在查看已有记忆')
            if clipped:
                reasons.append('内容已按容量截短')
            item.update(selected=True, reason_code='included', reason='；'.join(reasons) + '。', fragment=line)
        final_context = context if memory_ids else ''
        return {'context': final_context, 'memory_ids': memory_ids,
                'has_topic_match': any(item['selected'] and item['match_score'] for _, item in ranked),
                'items': [item for _, item in ranked] + excluded,
                'budget': budget, 'used_bytes': len(final_context.encode('utf-8')),
                'max_items': max_items, 'minimum_match': minimum_match}
