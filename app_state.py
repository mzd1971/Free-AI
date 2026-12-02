"""Persistent conversations and preferences, independent of training artifacts."""
import json
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager

PROJECT_PERMISSION_MODES = frozenset({'standard', 'readonly', 'automatic'})
PROJECT_SETTING_TYPES = {'enabled': bool, 'workspace': str, 'allow_write': bool, 'use_memory': bool,
                         'permission_mode': str, 'allow_web': bool, 'assistant_enabled': bool}
REASONING_LIMIT = 24_000
CONVERSATION_QUERY_LIMIT = 160
CONVERSATION_TITLE_LIMIT = 80
CONVERSATION_EXCERPT_MESSAGES = 4
CONVERSATION_EXCERPT_CHARS = 1000
EXCERPT_DRAFT_LIMIT = 6 * 1024
_ACTIVITY_EXCERPT_LIMIT = 160
# Match the Unicode whitespace collapsed by str.split() in excerpts.
_ACTIVITY_WHITESPACE = (' \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004'
                        '\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000')
FOLLOWUP_LIMIT = 30
PROJECT_RESULT_FIELDS = ('status', 'answer', 'reasoning', 'memory_notice', 'run_dir', 'changes', 'episode_id', 'memory_updates', 'memory_ids', 'engine',
                         'task_state', 'continuation_available', 'permission_mode', 'plan_only',
                         'snapshot_dir', 'snapshot', 'acceptance', 'fixed_check', 'allow_web', 'web_sources',
                         'capability_mode', 'csv_attachment', 'answer_review', 'goal', 'context_usage',
                         'model_usage', 'deliverables', 'team_reviews', 'native_delegations', 'tool_activity')
PROJECT_RECORD_LIMIT = 512 * 1024
PROJECT_STATE_FIELDS = ('task', 'status', 'phase', 'parent_run', 'uncertain')

CONTEXTS = {'日常聊天 · 4K': 4096, '阅读长文 · 16K': 16384, '深入讨论 · 32K': 32768}
DEFAULT_AI_ID = 'freeai'
ACTIVE_DRAFT_SESSION = 'client_active_session'
_AI_PROFILE_FIELDS = ('id', 'name', 'description', 'created', 'updated')
_KEEP_DRAFT = object()
_EMPTY_DRAFT = ('', None, None, None)
_FOLLOWUP_ROWS = ('SELECT id,text FROM conversation_followups WHERE session_id=? '
                  'ORDER BY queue_rank,id')


def _message_search_excerpt(snippet, start):
    if not snippet:
        return ''
    body = ' '.join(snippet[:160].split())
    return ('…' if start > 1 else '') + body + ('…' if len(snippet) > 160 else '')


def _profile_details(name, description):
    if not isinstance(name, str) or any(unicodedata.category(char) in ('Cc', 'Cs') for char in name):
        raise ValueError('AI 名称无效。')
    name = name.strip()
    if not 1 <= len(name) <= 40:
        raise ValueError('AI 名称须为 1 至 40 个字符。')
    if not isinstance(description, str):
        raise ValueError('AI 描述须为 1000 个字符以内的有效文本。')
    description = description.replace('\r\n', '\n')
    if len(description) > 1000 or any(char not in '\n\t' and unicodedata.category(char) in ('Cc', 'Cs')
                                      for char in description):
        raise ValueError('AI 描述须为 1000 个字符以内的有效文本。')
    return name, description


def _draft_key(identity, agent_id):
    if identity is None:
        return '' if agent_id == DEFAULT_AI_ID else f'new-ai:{agent_id}'
    if not isinstance(identity, str) or not identity:
        raise ValueError('草稿会话无效。')
    return identity


def _bounded_reasoning(text):
    if not isinstance(text, str):
        raise ValueError('模型思考必须为文本。')
    text = text[:REASONING_LIMIT]
    return text if text.strip() else ''


def _fit_project_reasoning(text, available_bytes):
    def fits(length):
        field = json.dumps({'reasoning': text[:length]}, ensure_ascii=False)
        return len(field.encode('utf-8')) - 2 <= available_bytes  # Exclude the surrounding braces.

    if fits(len(text)):
        return text
    low, high = 0, len(text) - 1
    while low < high:
        length = (low + high + 1) // 2
        if fits(length):
            low = length
        else:
            high = length - 1
    return _bounded_reasoning(text[:low])


class Sessions:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'conversations.sqlite3'
        self._known_drafts = {}
        with self.connect() as db:
            db.executescript('''BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS sessions(
                    id TEXT PRIMARY KEY, title TEXT, updated TEXT);
                CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT);
                CREATE INDEX IF NOT EXISTS messages_by_session ON messages(session_id, id);
                CREATE TABLE IF NOT EXISTS messages_reasoning(
                    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                    text TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS messages_memory_notices(
                    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                    text TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS message_bookmarks(
                    id INTEGER PRIMARY KEY,
                    message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS conversation_reading_positions(
                    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
                    character_offset INTEGER NOT NULL CHECK(character_offset >= 0));
                CREATE TABLE IF NOT EXISTS imported_project_checks(
                    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                    command TEXT NOT NULL, output TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS conversation_drafts(
                    draft_key TEXT PRIMARY KEY NOT NULL,
                    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
                    text TEXT NOT NULL, image_path TEXT, skill_file TEXT, skill_id TEXT);
                CREATE TABLE IF NOT EXISTS conversation_excerpt_sources(
                    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    source_session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE);
                CREATE INDEX IF NOT EXISTS conversation_excerpt_by_source
                    ON conversation_excerpt_sources(source_session_id);
                CREATE TABLE IF NOT EXISTS conversation_followups(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    text TEXT NOT NULL, queue_rank INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS conversation_followups_by_session ON conversation_followups(session_id, id);
                CREATE TABLE IF NOT EXISTS session_project(
                    session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                    settings_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS session_project_runs(
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    assistant_index INTEGER NOT NULL, result_json TEXT NOT NULL,
                    workspace TEXT NOT NULL, activity TEXT NOT NULL,
                    PRIMARY KEY(session_id, assistant_index));
                CREATE TABLE IF NOT EXISTS profiles(
                    id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL,
                    created TEXT NOT NULL, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS session_identity(
                    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    agent_id TEXT NOT NULL REFERENCES profiles(id));
                CREATE TABLE IF NOT EXISTS session_pins(
                    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS session_archives(
                    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    archived TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS session_unread(
                    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    marked TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS session_manual_titles(
                    session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id) ON DELETE CASCADE);
                CREATE INDEX IF NOT EXISTS session_identity_agent ON session_identity(agent_id);''')
            if 'queue_rank' not in {column[1] for column in db.execute('PRAGMA table_info(conversation_followups)')}:
                db.execute('ALTER TABLE conversation_followups ADD COLUMN queue_rank INTEGER NOT NULL DEFAULT 0')
            now = self.now()
            db.execute('INSERT OR IGNORE INTO profiles VALUES(?,?,?,?,?)',
                       (DEFAULT_AI_ID, 'Free AI', '', now, now))
            db.execute('''INSERT INTO session_identity(session_id,agent_id)
                          SELECT id, ? FROM sessions
                          WHERE NOT EXISTS (SELECT 1 FROM session_identity WHERE session_id=sessions.id)''',
                       (DEFAULT_AI_ID,))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _ai_profile(db, agent_id):
        if not isinstance(agent_id, str) or not agent_id:
            raise ValueError('AI 身份无效。')
        row = db.execute('SELECT id,name,description,created,updated FROM profiles WHERE id=?', (agent_id,)).fetchone()
        if row is None:
            raise ValueError('AI 身份不存在。')
        return dict(zip(_AI_PROFILE_FIELDS, row))

    def ai_profiles(self):
        with self.connect() as db:
            rows = db.execute('SELECT id,name,description,created,updated FROM profiles ORDER BY id != ?, created, id',
                              (DEFAULT_AI_ID,)).fetchall()
        return [dict(zip(_AI_PROFILE_FIELDS, row)) for row in rows]

    def ai_profile(self, agent_id=DEFAULT_AI_ID):
        with self.connect() as db:
            return self._ai_profile(db, agent_id)

    def create_ai(self, name, description=''):
        name, description = _profile_details(name, description)
        now = self.now()
        row = (uuid.uuid4().hex, name, description, now, now)
        with self.connect() as db:
            db.execute('INSERT INTO profiles VALUES(?,?,?,?,?)', row)
        return dict(zip(_AI_PROFILE_FIELDS, row))

    def update_ai(self, agent_id, name, description):
        name, description = _profile_details(name, description)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            profile = self._ai_profile(db, agent_id)
            now = self.now()
            db.execute('UPDATE profiles SET name=?, description=?, updated=? WHERE id=?',
                       (name, description, now, agent_id))
        return dict(profile, name=name, description=description, updated=now)

    @staticmethod
    def _session_agent(db, identity):
        if not isinstance(identity, str) or not identity:
            raise ValueError('会话无效。')
        row = db.execute('SELECT agent_id FROM session_identity WHERE session_id=?', (identity,)).fetchone()
        if row is None:
            raise ValueError('会话不存在。')
        return row[0]

    def session_agent(self, session_id):
        with self.connect() as db:
            return self._session_agent(db, session_id)

    def create(self, agent_id=DEFAULT_AI_ID):
        with self.connect() as db:
            self._ai_profile(db, agent_id)
            return self._create_session(db, agent_id, '新的对话')

    def _create_session(self, db, agent_id, title):
        identity = uuid.uuid4().hex
        db.execute('INSERT INTO sessions VALUES(?,?,?)', (identity, title, self.now()))
        db.execute('INSERT INTO session_identity VALUES(?,?)', (identity, agent_id))
        return identity

    def create_excerpt_conversation(self, agent_id, source_session_id, draft_text):
        """Create an independent conversation with a text draft and a link to its source."""
        if not isinstance(draft_text, str) or not draft_text.strip():
            raise ValueError('请选择要追问的正文。')
        if len(draft_text.encode('utf-8')) > EXCERPT_DRAFT_LIMIT:
            raise ValueError('追问草稿超过 6 KiB，请选择更短的正文。')
        draft = (draft_text, None, None, 'general')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._session_agent(db, source_session_id) != agent_id:
                raise ValueError('只能引用当前 AI 的对话。')
            identity = self._create_session(db, agent_id, '引用追问')
            draft_key = _draft_key(identity, agent_id)
            self._write_draft(db, draft_key, identity, draft)
            db.execute('INSERT INTO conversation_excerpt_sources VALUES(?,?)', (identity, source_session_id))
        self._known_drafts[draft_key] = draft
        return identity

    def excerpt_conversation_source(self, agent_id, session_id):
        if not isinstance(agent_id, str) or not isinstance(session_id, str):
            return None
        with self.connect() as db:
            row = db.execute('''SELECT source.source_session_id FROM conversation_excerpt_sources source
                JOIN session_identity child ON child.session_id=source.session_id
                JOIN session_identity parent ON parent.session_id=source.source_session_id
                WHERE source.session_id=? AND child.agent_id=? AND parent.agent_id=?''',
                             (session_id, agent_id, agent_id)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _visible_message_id(db, session_id, message_index):
        row = db.execute('''SELECT id,role,typeof(content) FROM messages WHERE session_id=?
            ORDER BY id LIMIT 1 OFFSET ?''', (session_id, message_index)).fetchone()
        if row is None or row[1] not in ('user', 'assistant') or row[2] != 'text':
            return None
        return row[0]

    def fork_conversation(self, agent_id, session_id, *, message_index, edit_prompt=False):
        """Copy a transcript prefix, optionally placing the selected question in a new draft."""
        if not isinstance(agent_id, str) or not agent_id or not isinstance(session_id, str) or not session_id:
            raise ValueError('请选择当前 AI 的来源对话。')
        if type(message_index) is not int or not 0 <= message_index < 2 ** 63:
            raise ValueError('请选择一条有效的已发送消息。')
        if type(edit_prompt) is not bool:
            raise ValueError('对话分支方式无效。')

        try:
            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                source = db.execute('''SELECT CASE WHEN typeof(s.title)='text' THEN substr(s.title, 1, ?) END
                    FROM sessions s JOIN session_identity i ON i.session_id=s.id
                    WHERE s.id=? AND i.agent_id=?''', (CONVERSATION_TITLE_LIMIT, session_id, agent_id)).fetchone()
                if source is None:
                    raise ValueError('来源对话不属于当前 AI，或已不存在。')
                anchor = self._visible_message_id(db, session_id, message_index)
                if anchor is None:
                    raise ValueError('这条消息已不存在，或无法创建对话分支。')
                if edit_prompt:
                    question = db.execute("SELECT content FROM messages WHERE id=? AND role='user'", (anchor,)).fetchone()
                    if question is None or not question[0].strip():
                        raise ValueError('只能编辑已有的非空提问。')

                suffix = '（分支）'
                title = ''.join(' ' if unicodedata.category(char) in ('Cc', 'Cs', 'Zl', 'Zp') else char
                                for char in (source[0] or ''))
                title = (title.strip() or '对话')[:CONVERSATION_TITLE_LIMIT - len(suffix)].rstrip() + suffix
                identity = self._create_session(db, agent_id, title)
                db.execute('''INSERT INTO messages(session_id,role,content)
                    SELECT :target,role,content FROM messages WHERE session_id=:source AND id<=:anchor
                      AND (:include_anchor OR id<:anchor) AND role IN ('user', 'assistant') AND typeof(content)='text'
                    ORDER BY id''', {'target': identity, 'source': session_id, 'anchor': anchor,
                                     'include_anchor': not edit_prompt})
                if edit_prompt:
                    draft_key = _draft_key(identity, agent_id)
                    draft = (question[0], None, None, None)
                    self._write_draft(db, draft_key, identity, draft)
        except sqlite3.Error as error:
            raise ValueError('创建对话分支失败，请重试。') from error
        if edit_prompt:
            self._known_drafts[draft_key] = draft
        return identity

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()
    def recent(self, agent_id=None):
        with self.connect() as db:
            if agent_id is not None:
                self._ai_profile(db, agent_id)
                return db.execute('''SELECT s.id, s.title FROM sessions s
                                     JOIN session_identity i ON i.session_id=s.id
                                     WHERE i.agent_id=? AND NOT EXISTS (
                                         SELECT 1 FROM session_archives a WHERE a.session_id=s.id)
                                     ORDER BY s.updated DESC LIMIT 50''', (agent_id,)).fetchall()
            return db.execute('''SELECT s.id, s.title FROM sessions s
                                 WHERE NOT EXISTS (SELECT 1 FROM session_archives a WHERE a.session_id=s.id)
                                 ORDER BY s.updated DESC LIMIT 50''').fetchall()

    def sidebar_rows(self, agent_id, *, active_id=None):
        """Load the recent, pinned, unread and active chats for one AI."""
        return self._visible_sessions(agent_id, active_id)

    def activity_rows(self, agent_id, *, active_id=None):
        """Extend the sidebar rows with their last update and a sent-message excerpt."""
        rows = []
        for identity, title, workspace, pinned, updated, preview in self._visible_sessions(
                agent_id, active_id, include_activity=True):
            preview = preview or ''
            if len(preview) > _ACTIVITY_EXCERPT_LIMIT:
                excerpt = ' '.join(preview[:_ACTIVITY_EXCERPT_LIMIT - 1].split()) + '…'
            else:
                excerpt = ' '.join(preview.split())
            rows.append((identity, title, workspace, pinned, updated, excerpt))
        return rows

    def _visible_sessions(self, agent_id, active_id, *, include_activity=False):
        columns = ''
        params = {'agent': agent_id, 'active': active_id}
        if include_activity:
            columns = ''', s.updated, (
                    SELECT substr(trim(m.content, :whitespace), 1, :excerpt_length)
                    FROM messages m WHERE m.session_id=s.id AND m.role IN ('user', 'assistant')
                        AND trim(m.content, :whitespace) <> ''
                        AND (m.role='user' OR m.content NOT IN ('任务执行中。', '项目任务执行中。'))
                    ORDER BY m.id DESC LIMIT 1
                )'''
            params.update(whitespace=_ACTIVITY_WHITESPACE, excerpt_length=_ACTIVITY_EXCERPT_LIMIT + 1)
        with self.connect() as db:
            self._ai_profile(db, agent_id)
            rows = db.execute(f'''WITH recent AS (
                    SELECT s.id FROM session_identity i JOIN sessions s ON s.id=i.session_id
                    WHERE i.agent_id=:agent AND NOT EXISTS (
                        SELECT 1 FROM session_archives a WHERE a.session_id=s.id)
                    ORDER BY s.updated DESC, s.id LIMIT 50
                )
                SELECT s.id, s.title, p.settings_json, pin.session_id IS NOT NULL{columns}
                FROM session_identity i JOIN sessions s ON s.id=i.session_id
                LEFT JOIN session_pins pin ON pin.session_id=s.id
                LEFT JOIN session_unread unread ON unread.session_id=s.id
                LEFT JOIN session_project p ON p.session_id=s.id
                WHERE i.agent_id=:agent AND NOT EXISTS (SELECT 1 FROM session_archives a WHERE a.session_id=s.id)
                    AND (pin.session_id IS NOT NULL OR unread.session_id IS NOT NULL OR s.id=:active OR s.id IN recent)
                ORDER BY s.updated DESC, s.id''', params).fetchall()
        return [(identity, title, json.loads(settings).get('workspace', '') if settings else '', bool(pinned), *activity)
                for identity, title, settings, pinned, *activity in rows]

    def archived_rows(self, agent_id, *, active_id=None):
        """Load the latest archived chats and retain a directly opened older archive."""
        with self.connect() as db:
            self._ai_profile(db, agent_id)
            rows = db.execute('''WITH latest AS (
                    SELECT a.session_id FROM session_archives a
                    JOIN session_identity i ON i.session_id=a.session_id
                    WHERE i.agent_id=:agent ORDER BY a.archived DESC, a.session_id LIMIT 50
                )
                SELECT s.id, s.title, p.settings_json, pin.session_id IS NOT NULL
                FROM session_archives a JOIN sessions s ON s.id=a.session_id
                JOIN session_identity i ON i.session_id=s.id
                LEFT JOIN session_pins pin ON pin.session_id=s.id
                LEFT JOIN session_project p ON p.session_id=s.id
                WHERE i.agent_id=:agent AND (s.id=:active OR s.id IN latest)
                ORDER BY a.archived DESC, s.id''', {'agent': agent_id, 'active': active_id}).fetchall()
        return [(identity, title, json.loads(settings).get('workspace', '') if settings else '', bool(pinned))
                for identity, title, settings, pinned in rows]

    def rename_session(self, session_id, title, *, agent_id=DEFAULT_AI_ID):
        if not isinstance(title, str) or any(unicodedata.category(char) in ('Cc', 'Cs', 'Zl', 'Zp') for char in title):
            raise ValueError('标题只能填写一行文字。')
        title = title.strip()
        if not 1 <= len(title) <= CONVERSATION_TITLE_LIMIT:
            raise ValueError(f'标题须为 1 至 {CONVERSATION_TITLE_LIMIT} 个字符。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._session_agent(db, session_id) != agent_id:
                raise ValueError('只能重命名当前 AI 的对话。')
            db.execute('UPDATE sessions SET title=? WHERE id=?', (title, session_id))
            db.execute('INSERT OR IGNORE INTO session_manual_titles(session_id) VALUES(?)', (session_id,))

    def set_session_archived(self, session_id, archived, *, agent_id=DEFAULT_AI_ID):
        if type(archived) is not bool:
            raise ValueError('归档状态无效。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._session_agent(db, session_id) != agent_id:
                raise ValueError('只能整理当前 AI 的对话。')
            if archived:
                db.execute('INSERT OR IGNORE INTO session_archives(session_id, archived) VALUES(?,?)',
                           (session_id, self.now()))
                db.execute('DELETE FROM session_unread WHERE session_id=?', (session_id,))
            elif db.execute('DELETE FROM session_archives WHERE session_id=?', (session_id,)).rowcount:
                db.execute('UPDATE sessions SET updated=? WHERE id=?', (self.now(), session_id))

    def set_session_pinned(self, session_id, pinned, *, agent_id=DEFAULT_AI_ID):
        if type(pinned) is not bool:
            raise ValueError('置顶状态无效。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._session_agent(db, session_id) != agent_id:
                raise ValueError('只能置顶当前 AI 的对话。')
            if pinned:
                db.execute('INSERT OR IGNORE INTO session_pins(session_id) VALUES(?)', (session_id,))
            else:
                db.execute('DELETE FROM session_pins WHERE session_id=?', (session_id,))

    def unread_sessions(self, agent_id):
        """Return this AI's unarchived unread conversations in mark order."""
        with self.connect() as db:
            self._ai_profile(db, agent_id)
            rows = db.execute('''SELECT unread.session_id FROM session_unread unread
                JOIN session_identity owner ON owner.session_id=unread.session_id
                WHERE owner.agent_id=? AND NOT EXISTS (
                    SELECT 1 FROM session_archives archive WHERE archive.session_id=unread.session_id)
                ORDER BY unread.marked, unread.session_id''', (agent_id,)).fetchall()
        return tuple(identity for identity, in rows)

    def set_session_unread(self, identity, unread, *, agent_id=DEFAULT_AI_ID):
        if type(unread) is not bool:
            raise ValueError('未读状态无效。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._session_agent(db, identity) != agent_id:
                raise ValueError('只能更改当前 AI 对话的未读状态。')
            if unread:
                if db.execute('SELECT 1 FROM session_archives WHERE session_id=?', (identity,)).fetchone():
                    raise ValueError('已归档的对话不能标为未读。')
                db.execute('INSERT OR IGNORE INTO session_unread(session_id, marked) VALUES(?,?)',
                           (identity, self.now()))
            else:
                db.execute('DELETE FROM session_unread WHERE session_id=?', (identity,))

    def message_action_state(self, agent_id, session_id, message_index, *, message_count):
        """Read a saved row and its bookmark state only for the expected transcript size."""
        if (not isinstance(agent_id, str) or not agent_id or not isinstance(session_id, str) or not session_id
                or type(message_index) is not int or type(message_count) is not int
                or not 0 <= message_index < message_count < 2 ** 63):
            return None
        with self.connect() as db:
            db.execute('BEGIN')
            try:
                if self._session_agent(db, session_id) != agent_id:
                    return None
            except ValueError:
                return None
            count, = db.execute('SELECT count(*) FROM messages WHERE session_id=?', (session_id,)).fetchone()
            if count != message_count:
                return None
            row = db.execute('''SELECT m.role, m.content, b.message_id IS NOT NULL
                FROM messages m LEFT JOIN message_bookmarks b ON b.message_id=m.id
                WHERE m.session_id=? ORDER BY m.id LIMIT 1 OFFSET ?''', (session_id, message_index)).fetchone()
        if row is None or row[0] not in ('user', 'assistant') or not isinstance(row[1], str):
            return None
        return row[0], row[1], bool(row[2])

    def set_message_bookmarked(self, agent_id, session_id, message_index, *, bookmarked):
        if type(bookmarked) is not bool:
            raise ValueError('书签状态无效。')
        if type(message_index) is not int or not 0 <= message_index < 2 ** 63:
            raise ValueError('请选择一条有效的已发送消息。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self._session_agent(db, session_id) != agent_id:
                raise ValueError('只能修改当前 AI 对话的书签。')
            message_id = self._visible_message_id(db, session_id, message_index)
            if message_id is None:
                raise ValueError('这条消息已不存在，或无法添加书签。')
            if bookmarked:
                db.execute('INSERT OR IGNORE INTO message_bookmarks(message_id) VALUES(?)', (message_id,))
            else:
                db.execute('DELETE FROM message_bookmarks WHERE message_id=?', (message_id,))

    def bookmarked_message_indices(self, agent_id, session_id):
        with self.connect() as db:
            db.execute('BEGIN')
            if self._session_agent(db, session_id) != agent_id:
                raise ValueError('只能查看当前 AI 对话的书签。')
            rows = db.execute('''WITH indexed AS (
                SELECT id, role, typeof(content) AS content_type, row_number() OVER (ORDER BY id) - 1 AS message_index
                FROM messages WHERE session_id=?
            ) SELECT message_index FROM indexed JOIN message_bookmarks b ON b.message_id=indexed.id
              WHERE role IN ('user', 'assistant') AND content_type='text' ''', (session_id,))
            return {row[0] for row in rows}

    def message_bookmarks(self, agent_id, query='', *, limit=24, cancel_event=None):
        """Read the latest matching bookmarks across the AI's chats, including archives."""
        query = query.strip() if isinstance(query, str) else None
        if query is None or len(query) > CONVERSATION_QUERY_LIMIT:
            raise ValueError(f'请输入不超过 {CONVERSATION_QUERY_LIMIT} 字的搜索内容。')
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('一次可显示 1 至 50 条书签。')
        if cancel_event is not None and cancel_event.is_set():
            return []

        with self.connect() as db:
            self._ai_profile(db, agent_id)
            if cancel_event is not None:
                db.set_progress_handler(cancel_event.is_set, 1000)
            try:
                rows = db.execute('''WITH chosen AS (
                    SELECT b.id AS bookmark_id, m.id AS message_id, s.id AS session_id,
                           COALESCE(NULLIF(s.title, ''), '新的对话') AS title,
                           m.role, m.content, a.session_id IS NOT NULL AS archived,
                           max(1, instr(lower(m.content), lower(:query)) - :lead) AS excerpt_start
                    FROM message_bookmarks b JOIN messages m ON m.id=b.message_id
                    JOIN sessions s ON s.id=m.session_id JOIN session_identity i ON i.session_id=s.id
                    LEFT JOIN session_archives a ON a.session_id=s.id
                    WHERE i.agent_id=:agent AND m.role IN ('user', 'assistant') AND typeof(m.content)='text'
                      AND (:query='' OR instr(lower(s.title), lower(:query)) OR instr(lower(m.content), lower(:query)))
                    ORDER BY b.id DESC LIMIT :limit
                ) SELECT session_id, substr(title, 1, :title_limit), role, archived,
                         (SELECT count(*) FROM messages preceding WHERE preceding.session_id=chosen.session_id
                          AND preceding.id<chosen.message_id) AS message_index,
                         substr(content, excerpt_start, 161), excerpt_start
                  FROM chosen ORDER BY bookmark_id DESC''',
                    {'agent': agent_id, 'query': query, 'lead': max(0, min(40, 160 - len(query))),
                     'limit': limit, 'title_limit': CONVERSATION_TITLE_LIMIT}).fetchall()
            except sqlite3.OperationalError as error:
                if (cancel_event is not None and cancel_event.is_set()
                        and getattr(error, 'sqlite_errorcode', None) == sqlite3.SQLITE_INTERRUPT):
                    return []
                raise

        if cancel_event is not None and cancel_event.is_set():
            return []
        return [{'session_id': identity, 'title': title, 'message_index': index, 'role': role,
                 'excerpt': _message_search_excerpt(snippet, start), 'archived': bool(archived)}
                for identity, title, role, archived, index, snippet, start in rows]

    def search_conversations(self, agent_id, query, *, limit=24, cancel_event=None,
                             exclude_session_id=None, include_archived=True, include_message_id=False):
        """Find owned chats by title, project folder or a literal message excerpt."""
        query = query.strip() if isinstance(query, str) else None
        if query is None or len(query) > CONVERSATION_QUERY_LIMIT:
            raise ValueError(f'请输入不超过 {CONVERSATION_QUERY_LIMIT} 字的搜索内容。')
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('一次可显示 1 至 50 条对话。')
        if not query or (cancel_event is not None and cancel_event.is_set()):
            return []

        with self.connect() as db:
            self._ai_profile(db, agent_id)
            if cancel_event is not None:
                db.set_progress_handler(cancel_event.is_set, 1000)
            try:
                matches = db.execute('''WITH owned AS (
                    SELECT s.id, COALESCE(s.title, '新的对话') AS title, s.updated,
                           CASE WHEN json_valid(p.settings_json) THEN
                               COALESCE(CAST(json_extract(p.settings_json, '$.workspace') AS TEXT), '')
                               ELSE '' END AS workspace,
                           a.session_id IS NOT NULL AS archived
                    FROM session_identity i JOIN sessions s ON s.id=i.session_id
                    LEFT JOIN session_project p ON p.session_id=s.id
                    LEFT JOIN session_archives a ON a.session_id=s.id
                    WHERE i.agent_id=:agent AND s.id IS NOT :exclude_session
                      AND (:include_archived OR a.session_id IS NULL)
                ), hits AS MATERIALIZED (
                    SELECT owned.*,
                           CASE WHEN instr(lower(title), lower(:query)) THEN 0
                                WHEN instr(lower(workspace), lower(:query)) THEN 1 ELSE 2 END AS priority,
                           (SELECT m.id FROM messages m WHERE m.session_id=owned.id
                            AND m.role IN ('user', 'assistant') AND instr(lower(m.content), lower(:query))
                            ORDER BY m.id DESC LIMIT 1) AS hit_id
                    FROM owned
                ), chosen AS (
                    SELECT * FROM hits WHERE priority < 2 OR hit_id IS NOT NULL
                    ORDER BY priority, updated DESC, id LIMIT :limit
                ), excerpts AS (
                    SELECT chosen.*,
                           CASE WHEN m.id IS NOT NULL THEN (SELECT count(*) FROM messages preceding
                               WHERE preceding.session_id=chosen.id AND preceding.id < m.id) END AS message_index,
                           m.role, m.content, max(1, instr(lower(m.content), lower(:query)) - 40) AS excerpt_start
                    FROM chosen LEFT JOIN messages m ON chosen.hit_id=m.id
                )
                SELECT id, title, workspace, archived, message_index, role, hit_id,
                       substr(content, excerpt_start, 161), excerpt_start
                FROM excerpts ORDER BY priority, updated DESC, id''',
                    {'agent': agent_id, 'query': query, 'limit': limit, 'exclude_session': exclude_session_id,
                     'include_archived': include_archived}).fetchall()
            except sqlite3.OperationalError as error:
                if (cancel_event is not None and cancel_event.is_set()
                        and getattr(error, 'sqlite_errorcode', None) == sqlite3.SQLITE_INTERRUPT):
                    return []
                raise

        if cancel_event is not None and cancel_event.is_set():
            return []

        results = []
        for identity, title, workspace, archived, index, role, message_id, snippet, start in matches:
            match = {'session_id': identity, 'title': title, 'workspace': workspace,
                     'archived': bool(archived), 'message_index': index, 'role': role or '',
                     'excerpt': _message_search_excerpt(snippet, start)}
            if include_message_id:
                match['message_id'] = message_id
            results.append(match)
        return results

    def conversation_excerpt(self, agent_id, session_id, *, message_id=None, exclude_session_id=None, query=None):
        """Return bounded, visible chat text from the requested AI's active chats."""
        if (not isinstance(agent_id, str) or not agent_id or not isinstance(session_id, str) or not session_id
                or session_id == exclude_session_id):
            return None
        if message_id is not None and (type(message_id) is not int or not -(2 ** 63) <= message_id < 2 ** 63):
            return None

        params = {'session': session_id, 'agent': agent_id, 'title_limit': CONVERSATION_TITLE_LIMIT,
                  'message': message_id, 'count': CONVERSATION_EXCERPT_MESSAGES,
                  'window': CONVERSATION_EXCERPT_CHARS + 1, 'lead': CONVERSATION_EXCERPT_CHARS // 3,
                  'query': query.strip()[:CONVERSATION_QUERY_LIMIT] if isinstance(query, str) else ''}
        with self.connect() as db:
            # Ownership, archive state and message rows must share the same read snapshot.
            db.execute('BEGIN')
            source = db.execute('''SELECT COALESCE(NULLIF(substr(s.title, 1, :title_limit), ''), '新的对话')
                FROM sessions s JOIN session_identity i ON i.session_id=s.id
                WHERE s.id=:session AND i.agent_id=:agent AND NOT EXISTS (
                    SELECT 1 FROM session_archives a WHERE a.session_id=s.id)''', params).fetchone()
            if source is None:
                return None
            if message_id is None:
                recent = db.execute('''SELECT role, substr(content, 1, :window), 1 FROM messages
                    WHERE session_id=:session AND role IN ('user', 'assistant')
                      AND typeof(content)='text' AND length(content)>0
                    ORDER BY id DESC LIMIT :count''', params).fetchall()
                rows = list(reversed(recent))
            else:
                anchor = db.execute('''SELECT role, substr(content, start, :window), start FROM (
                    SELECT role, content, max(1, instr(lower(content), lower(:query)) - :lead) AS start
                    FROM messages WHERE session_id=:session AND id=:message
                      AND role IN ('user', 'assistant') AND typeof(content)='text' AND length(content)>0
                )''', params).fetchone()
                if anchor is None:
                    return None
                rows = []
                if anchor[0] == 'assistant':
                    question = db.execute('''SELECT role, substr(content, 1, :window), 1 FROM messages
                        WHERE session_id=:session AND id<:message AND role='user'
                        ORDER BY id DESC LIMIT 1''', params).fetchone()
                    if question is not None:
                        rows.append(question)
                rows.append(anchor)
                following = db.execute('''SELECT role, substr(content, 1, :window), 1 FROM messages
                    WHERE session_id=:session AND id>:message AND role='assistant'
                      AND typeof(content)='text' AND length(content)>0
                      AND id <= COALESCE((SELECT id FROM messages
                          WHERE session_id=:session AND id>:message AND role='user'
                          ORDER BY id LIMIT 1), 9223372036854775807)
                    ORDER BY id LIMIT :count''', {**params, 'count': CONVERSATION_EXCERPT_MESSAGES - len(rows)})
                rows.extend(following)

        messages = []
        for role, text, start in rows:
            if not isinstance(text, str) or not text.strip():
                continue
            prefix = '…' if start > 1 else ''
            remaining = CONVERSATION_EXCERPT_CHARS - len(prefix)
            content = text if len(text) <= remaining else text[:remaining - 1] + '…'
            messages.append({'role': role, 'content': prefix + content})
        return (source[0], messages) if messages else None

    def messages(self, identity):
        with self.connect() as db:
            rows = db.execute('SELECT role,content FROM messages WHERE session_id=? ORDER BY id', (identity,)).fetchall()
        return [{'role': role, 'content': content} for role, content in rows]

    def reading_position(self, identity):
        """Return the current transcript index and rendered character offset of the anchor."""
        if not isinstance(identity, str) or not identity:
            return None
        with self.connect() as db:
            return db.execute('''SELECT (SELECT count(*) FROM messages prior
                    WHERE prior.session_id=anchor.session_id AND prior.id<anchor.id), position.character_offset
                FROM conversation_reading_positions position
                JOIN messages anchor ON anchor.id=position.message_id AND anchor.session_id=position.session_id
                WHERE position.session_id=?''', (identity,)).fetchone()

    def save_reading_position(self, identity, position):
        """Store the message anchor for a view above the latest reply, or clear it."""
        if not isinstance(identity, str) or not identity:
            return
        if position is not None and (not isinstance(position, tuple) or len(position) != 2
                or any(type(value) is not int or not 0 <= value < 2 ** 63 for value in position)):
            raise ValueError('阅读位置无效。')
        with self.connect() as db:
            if position is None:
                db.execute('DELETE FROM conversation_reading_positions WHERE session_id=?', (identity,))
                return
            message_index, character_offset = position
            db.execute('BEGIN IMMEDIATE')
            message_id = self._visible_message_id(db, identity, message_index)
            if message_id is not None:
                db.execute('''INSERT INTO conversation_reading_positions(session_id,message_id,character_offset)
                    SELECT id,?,? FROM sessions WHERE id=?
                    ON CONFLICT(session_id) DO UPDATE SET
                        message_id=excluded.message_id, character_offset=excluded.character_offset
                    WHERE message_id!=excluded.message_id OR character_offset!=excluded.character_offset''',
                           (message_id, character_offset, identity))

    def reasoning(self, identity):
        with self.connect() as db:
            rows = db.execute('''WITH indexed_messages AS (
                SELECT id, role, row_number() OVER (ORDER BY id) - 1 AS message_index
                FROM messages WHERE session_id=?
            ) SELECT message_index, text FROM indexed_messages
              JOIN messages_reasoning ON messages_reasoning.message_id=indexed_messages.id
              WHERE role='assistant' ORDER BY message_index''', (identity,)).fetchall()
        return dict(rows)

    def memory_notices(self, identity):
        with self.connect() as db:
            rows = db.execute('''WITH indexed_messages AS (
                SELECT id, row_number() OVER (ORDER BY id) - 1 AS message_index
                FROM messages WHERE session_id=?
            ) SELECT message_index, text FROM indexed_messages
              JOIN messages_memory_notices ON messages_memory_notices.message_id=indexed_messages.id
              ORDER BY message_index''', (identity,)).fetchall()
        return dict(rows)

    def set_memory_notice(self, session_id, message_id, text):
        if (not isinstance(session_id, str) or not session_id or type(message_id) is not int
                or not -(2 ** 63) <= message_id < 2 ** 63 or not isinstance(text, str)):
            raise ValueError('长期记忆提示无效。')
        with self.connect() as db:
            written = db.execute("""INSERT OR REPLACE INTO messages_memory_notices(message_id,text)
                SELECT messages.id, ? FROM messages JOIN sessions ON messages.session_id=sessions.id
                WHERE messages.id=? AND sessions.id=? AND messages.role='assistant'""", (text, message_id, session_id))
            if written.rowcount != 1:
                raise ValueError('长期记忆提示必须关联本会话的助手消息。')

    def has_session(self, identity):
        with self.connect() as db:
            return db.execute('SELECT 1 FROM sessions WHERE id=?', (identity,)).fetchone() is not None

    def _check_draft_agent(self, db, identity, agent_id):
        if identity is None:
            self._ai_profile(db, agent_id)
        elif self._session_agent(db, identity) != agent_id:
            raise ValueError('草稿的 AI 身份与会话不同。')

    def draft(self, identity, *, agent_id=DEFAULT_AI_ID):
        key = _draft_key(identity, agent_id)
        with self.connect() as db:
            self._check_draft_agent(db, identity, agent_id)
            row = db.execute('SELECT text,image_path,skill_file,skill_id FROM conversation_drafts WHERE draft_key=?',
                             (key,)).fetchone()
        self._known_drafts[key] = row or _EMPTY_DRAFT
        return self._known_drafts[key]

    def save_draft(self, identity, text, image_path=None, skill_file=None, skill_id=None, *, agent_id=DEFAULT_AI_ID):
        key = _draft_key(identity, agent_id)
        if not isinstance(text, str) or any(value is not None and not isinstance(value, str)
                                           for value in (image_path, skill_file, skill_id)):
            raise ValueError('草稿格式无效。')
        with self.connect() as db:
            self._check_draft_agent(db, identity, agent_id)
            if text or image_path or skill_file:
                snapshot = (text, image_path, skill_file, skill_id)
                self._write_draft(db, key, identity, snapshot)
            else:
                snapshot = _EMPTY_DRAFT
                db.execute('DELETE FROM conversation_drafts WHERE draft_key=?', (key,))
        self._known_drafts[key] = snapshot

    @staticmethod
    def _write_draft(db, key, identity, snapshot):
        db.execute('INSERT OR REPLACE INTO conversation_drafts VALUES(?,?,?,?,?,?)', (key, identity, *snapshot))

    def _consume_saved_draft(self, db, key):
        # Another window may have autosaved after this client last saw the draft.
        snapshot = self._known_drafts.get(key, _EMPTY_DRAFT)
        if snapshot != _EMPTY_DRAFT:
            db.execute('DELETE FROM conversation_drafts WHERE draft_key=? AND text=? '
                       'AND image_path IS ? AND skill_file IS ? AND skill_id IS ?', (key, *snapshot))

    def followups(self, identity, *, agent_id=DEFAULT_AI_ID):
        if identity is None:
            return []
        with self.connect() as db:
            self._check_draft_agent(db, identity, agent_id)
            return db.execute(_FOLLOWUP_ROWS, (identity,)).fetchall()

    def enqueue_followup(self, identity, text, *, agent_id=DEFAULT_AI_ID):
        if identity is None or not isinstance(text, str) or not text.strip():
            raise ValueError('请选择一个对话并输入排队消息。')
        key = _draft_key(identity, agent_id)
        saved_text, image_path, skill_file, _ = self._known_drafts.get(key, _EMPTY_DRAFT)
        if saved_text != text or image_path is not None or skill_file is not None:
            raise ValueError('请先保存文字草稿。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._check_draft_agent(db, identity, agent_id)
            count = db.execute('SELECT count(*) FROM conversation_followups WHERE session_id=?', (identity,)).fetchone()[0]
            if count >= FOLLOWUP_LIMIT:
                raise ValueError(f'排队消息已达 {FOLLOWUP_LIMIT} 条。')
            row = db.execute('INSERT INTO conversation_followups(session_id,text) VALUES(?,?)', (identity, text))
            self._consume_saved_draft(db, key)
        self._known_drafts.pop(key, None)
        return row.lastrowid, text

    def prioritize_followup(self, identity, followup_id, *, agent_id=DEFAULT_AI_ID):
        return self.move_followup(identity, followup_id, agent_id=agent_id)

    def move_followup(self, identity, followup_id, target_id=None, *, after=False, agent_id=DEFAULT_AI_ID):
        """Move a queued message next to another one, or to the front if no target is given."""
        if (identity is None or type(followup_id) is not int or followup_id < 1
                or (target_id is not None and (type(target_id) is not int or target_id < 1))):
            raise ValueError('排队消息不存在。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._check_draft_agent(db, identity, agent_id)
            rows = db.execute(_FOLLOWUP_ROWS, (identity,)).fetchall()
            positions = {key: index for index, (key, _) in enumerate(rows)}
            position = positions.get(followup_id)
            target = positions.get(target_id) if target_id is not None else 0
            if position is None or target is None:
                raise ValueError('排队消息不存在。')
            if target_id == followup_id:
                return rows
            destination = target + int(after) - int(position < target)
            if destination != position:
                rows.insert(destination, rows.pop(position))
                # Keep ranks bounded and reserve the default zero for items added at the tail.
                db.executemany('UPDATE conversation_followups SET queue_rank=? WHERE session_id=? AND id=?',
                               ((rank, identity, item[0]) for rank, item in enumerate(rows, start=-len(rows))))
            return rows

    def edit_followup(self, identity, followup_id, text, *, agent_id=DEFAULT_AI_ID):
        if not isinstance(text, str) or not text.strip():
            raise ValueError('排队消息不能为空。')
        with self.connect() as db:
            self._check_draft_agent(db, identity, agent_id)
            changed = db.execute('UPDATE conversation_followups SET text=? WHERE session_id=? AND id=?',
                                 (text, identity, followup_id))
            if changed.rowcount != 1:
                raise ValueError('排队消息不存在。')

    def remove_followup(self, identity, followup_id, *, agent_id=DEFAULT_AI_ID):
        with self.connect() as db:
            self._check_draft_agent(db, identity, agent_id)
            removed = db.execute('DELETE FROM conversation_followups WHERE session_id=? AND id=?',
                                 (identity, followup_id))
            if removed.rowcount != 1:
                raise ValueError('排队消息不存在。')

    def append(self, identity, role, content, *, draft_from=_KEEP_DRAFT, draft_agent_id=DEFAULT_AI_ID,
               reasoning=None, memory_notice=None, followup_id=None):
        if role not in ('user', 'assistant') or not isinstance(content, str):
            raise ValueError('Invalid conversation message')
        if reasoning is not None:
            if role != 'assistant':
                raise ValueError('模型思考只能随助手消息保存。')
            reasoning = _bounded_reasoning(reasoning)
        if memory_notice is not None and (role != 'assistant' or not isinstance(memory_notice, str)):
            raise ValueError('长期记忆提示只能随助手消息保存。')
        if draft_from is not _KEEP_DRAFT and (role != 'user' or draft_from not in (None, identity)):
            raise ValueError('只能随发送的用户消息清除对应草稿。')
        if followup_id is not None and (role != 'user' or draft_from is not _KEEP_DRAFT):
            raise ValueError('只能随发送的用户消息提交排队消息。')
        draft_key = _draft_key(draft_from, draft_agent_id) if draft_from is not _KEEP_DRAFT else None
        with self.connect() as db:
            if followup_id is not None:
                db.execute('BEGIN IMMEDIATE')
                head = db.execute(_FOLLOWUP_ROWS + ' LIMIT 1', (identity,)).fetchone()
                if head is None or head[0] != followup_id or head[1].strip() != content:
                    raise ValueError('排队消息已改变，请重新查看队列。')
                db.execute('DELETE FROM conversation_followups WHERE id=?', (followup_id,))
            agent_id = self._session_agent(db, identity)
            if draft_key is not None and draft_agent_id != agent_id:
                raise ValueError('草稿的 AI 身份与会话不同。')
            message = db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',
                                 (identity, role, content))
            if reasoning:
                db.execute('INSERT INTO messages_reasoning(message_id,text) VALUES(?,?)',
                           (message.lastrowid, reasoning))
            if memory_notice is not None:
                db.execute('INSERT INTO messages_memory_notices(message_id,text) VALUES(?,?)',
                           (message.lastrowid, memory_notice))
            db.execute('UPDATE sessions SET updated=? WHERE id=?', (self.now(), identity))
            if role == 'user':
                db.execute("""UPDATE sessions SET title=? WHERE id=? AND title='新的对话'
                              AND NOT EXISTS (SELECT 1 FROM session_manual_titles t WHERE t.session_id=sessions.id)""",
                           (content.replace('\n', ' ')[:22], identity))
            if draft_key is not None:
                self._consume_saved_draft(db, draft_key)
                db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',
                           (ACTIVE_DRAFT_SESSION, json.dumps(identity)))
        self._known_drafts.pop(draft_key, None)
        return message.lastrowid

    def project_settings(self, session_id):
        with self.connect() as db:
            row = db.execute('SELECT settings_json FROM session_project WHERE session_id=?',
                             (session_id,)).fetchone()
        return json.loads(row[0]) if row else {}

    def set_project_settings(self, session_id, settings):
        if (not isinstance(settings, dict) or any(
                key not in PROJECT_SETTING_TYPES or type(value) is not PROJECT_SETTING_TYPES[key]
                for key, value in settings.items()
        ) or ('permission_mode' in settings and settings['permission_mode'] not in PROJECT_PERMISSION_MODES)):
            raise ValueError('项目会话设置无效。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM sessions WHERE id=?', (session_id,)).fetchone():
                raise ValueError('会话不存在。')
            row = db.execute('SELECT settings_json FROM session_project WHERE session_id=?',
                             (session_id,)).fetchone()
            merged = json.loads(row[0]) if row else {}
            if ('workspace' in settings and 'permission_mode' in merged and 'permission_mode' not in settings
                    and Path(settings['workspace']) != Path(merged.get('workspace', ''))):
                merged.update(permission_mode='standard', allow_write=True)
            merged.update(settings)
            encoded = json.dumps(merged, ensure_ascii=False)
            if len(encoded.encode('utf-8')) > PROJECT_RECORD_LIMIT:
                raise ValueError('项目会话设置超过 512 KiB。')
            db.execute('INSERT OR REPLACE INTO session_project VALUES(?,?)', (session_id, encoded))

    def save_project_run(self, session_id, assistant_index, result, workspace, activity):
        if (type(assistant_index) is not int or assistant_index < 0 or not isinstance(result, dict)
                or not isinstance(workspace, str) or not isinstance(activity, str)):
            raise ValueError('项目运行记录无效。')
        encoded = self._encode_project_run(result, workspace, activity)
        with self.connect() as db:
            row = db.execute('SELECT role FROM messages WHERE session_id=? ORDER BY id LIMIT 1 OFFSET ?',
                             (session_id, assistant_index)).fetchone()
            if row is None or row[0] != 'assistant':
                raise ValueError('项目运行记录必须关联本会话的助手消息。')
            self._write_project_run(db, session_id, assistant_index, encoded, workspace, activity)

    @staticmethod
    def _encode_project_run(result, workspace, activity):
        public = {field: result[field] for field in PROJECT_RESULT_FIELDS if field in result}
        reasoning = _bounded_reasoning(public.pop('reasoning')) if 'reasoning' in public else ''
        if 'memory_notice' in public and not isinstance(public['memory_notice'], str):
            raise ValueError('长期记忆提示必须为文本。')
        if 'capability_mode' in public and public['capability_mode'] not in ('assistant', 'project'):
            raise ValueError('助手能力范围无效。')
        if 'csv_attachment' in public and type(public['csv_attachment']) is not bool:
            raise ValueError('表格附件标记无效。')
        if 'web_sources' in public:
            sources = public['web_sources']
            if not isinstance(sources, list):
                raise ValueError('联网来源记录无效。')
            public['web_sources'] = [
                {key: row[key] for key in ('url', 'title', 'kind', 'fetched_at', 'provider') if isinstance(row.get(key), str)}
                for row in sources if isinstance(row, dict)
                and isinstance(row.get('url'), str) and row.get('kind') in ('search', 'page')
            ]
        if 'native_delegations' in public:
            receipts = public['native_delegations']
            if not isinstance(receipts, list):
                raise ValueError('组件委派记录无效。')
            public['native_delegations'] = [
                {'name': row['name'][:256], 'status': 'started'} for row in receipts
                if isinstance(row, dict) and isinstance(row.get('name'), str) and row.get('status') == 'started'
            ]
        if 'tool_activity' in public:
            entries = public['tool_activity']
            if not isinstance(entries, list):
                raise ValueError('工具活动记录无效。')
            public['tool_activity'] = [' '.join(text.split())[:200] for text in entries[-4:]
                                       if isinstance(text, str) and text.strip()]
        state = public.get('task_state')
        if isinstance(state, dict):
            structured = {field: state[field] for field in PROJECT_STATE_FIELDS if field in state}
            if 'failed_writes' in state:
                structured['failed_writes'] = [path for path in state['failed_writes'] if isinstance(path, str)]
            if 'failed_utilities' in state:
                structured['failed_utilities'] = [name for name in state['failed_utilities'] if isinstance(name, str)]
            for group, fields in (('plan', ('text', 'status')), ('edits', ('path', 'sha256')),
                                  ('observations', ('tool', 'subject', 'status', 'detail')),
                                  ('unresolved', ('id', 'tool', 'subject'))):
                if group in state:
                    structured[group] = [{field: row[field] for field in fields if field in row}
                                         for row in state[group]]
            if 'verification' in state:
                verification = state['verification']
                check_fields = ('command', 'cwd', 'status', 'returncode', 'detail', 'current')
                structured['verification'] = {
                    'status': verification['status'],
                    'checks': [{field: row[field] for field in check_fields if field in row}
                               for row in verification.get('checks', [])],
                }
            public['task_state'] = structured
        try:
            encoded = json.dumps(public, ensure_ascii=False, allow_nan=False)
            size = sum(len(value.encode('utf-8')) for value in (encoded, workspace, activity))
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError('项目运行记录无法保存。') from exc
        if size > PROJECT_RECORD_LIMIT:
            raise ValueError('项目运行记录超过 512 KiB。')
        if reasoning:
            reasoning = _fit_project_reasoning(reasoning, PROJECT_RECORD_LIMIT - size - (2 if public else 0))
            if reasoning:
                public['reasoning'] = reasoning
                encoded = json.dumps(public, ensure_ascii=False, allow_nan=False)
        return encoded

    @staticmethod
    def _write_project_run(db, session_id, assistant_index, encoded, workspace, activity):
        db.execute('INSERT OR REPLACE INTO session_project_runs VALUES(?,?,?,?,?)',
                   (session_id, assistant_index, encoded, workspace, activity))

    def append_project_reply(self, session_id, result, workspace, activity):
        encoded = self._encode_project_run(result, workspace, activity)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM sessions WHERE id=?', (session_id,)).fetchone():
                raise ValueError('会话不存在。')
            index = db.execute('SELECT count(*) FROM messages WHERE session_id=?', (session_id,)).fetchone()[0]
            db.execute('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',
                       (session_id, 'assistant', result['answer']))
            db.execute('UPDATE sessions SET updated=? WHERE id=?', (self.now(), session_id))
            self._write_project_run(db, session_id, index, encoded, workspace, activity)
        return index

    def update_project_reply(self, session_id, assistant_index, result, workspace, activity):
        if (type(assistant_index) is not int or assistant_index < 0 or not isinstance(result, dict)
                or not isinstance(result.get('answer'), str)):
            raise ValueError('项目回复无效。')
        encoded = self._encode_project_run(result, workspace, activity)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            run = db.execute('SELECT workspace FROM session_project_runs WHERE session_id=? AND assistant_index=?',
                             (session_id, assistant_index)).fetchone()
            reply = db.execute('SELECT id,role FROM messages WHERE session_id=? ORDER BY id LIMIT 1 OFFSET ?',
                               (session_id, assistant_index)).fetchone()
            if run is None or run[0] != workspace or reply is None or reply[1] != 'assistant':
                raise ValueError('项目运行记录必须关联原工作区的助手消息。')
            db.execute('UPDATE messages SET content=? WHERE id=?', (result['answer'], reply[0]))
            self._write_project_run(db, session_id, assistant_index, encoded, workspace, activity)
            db.execute('UPDATE sessions SET updated=? WHERE id=?', (self.now(), session_id))

    def annotate_project_reply(self, session_id, assistant_index, note, activity):
        if type(assistant_index) is not int or assistant_index < 0 or not isinstance(note, str) or not note.strip():
            raise ValueError('项目回复注释无效。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            run = db.execute('SELECT result_json,workspace FROM session_project_runs '
                             'WHERE session_id=? AND assistant_index=?', (session_id, assistant_index)).fetchone()
            reply = db.execute('SELECT id,role,content FROM messages WHERE session_id=? ORDER BY id LIMIT 1 OFFSET ?',
                               (session_id, assistant_index)).fetchone()
            if run is None or reply is None or reply[1] != 'assistant':
                raise ValueError('项目运行记录必须关联本会话的助手消息。')
            result = json.loads(run[0])
            content = reply[2] + '\n\n' + note
            result['answer'] = content
            encoded = self._encode_project_run(result, run[1], activity)
            db.execute('UPDATE messages SET content=? WHERE id=?', (content, reply[0]))
            self._write_project_run(db, session_id, assistant_index, encoded, run[1], activity)
        return content

    def project_runs(self, session_id):
        with self.connect() as db:
            rows = db.execute(
                'SELECT assistant_index,result_json,workspace,activity FROM session_project_runs '
                'WHERE session_id=? ORDER BY assistant_index', (session_id,),
            ).fetchall()
        return [{'assistant_index': index, 'result': json.loads(result), 'workspace': workspace,
                 'activity': activity} for index, result, workspace, activity in rows]

    def project_experience_source(self, session_id, assistant_index, agent_id):
        with self.connect() as db:
            row = db.execute('''WITH indexed AS (
                SELECT id, role, content, row_number() OVER (ORDER BY id) - 1 AS idx
                FROM messages WHERE session_id=?
            ) SELECT reply.id, run.workspace, run.result_json,
                (SELECT content FROM indexed WHERE idx < reply.idx AND role='user' ORDER BY idx DESC LIMIT 1)
              FROM session_project_runs run JOIN indexed reply ON reply.idx=run.assistant_index
              JOIN session_identity owner ON owner.session_id=run.session_id
              WHERE run.session_id=? AND run.assistant_index=? AND owner.agent_id=? AND reply.role='assistant'
            ''', (session_id, session_id, assistant_index, agent_id)).fetchone()
        if row is None:
            raise ValueError('找不到当前 AI 的原任务记录。')
        reply_id, workspace, result, request = row
        return {'reply_id': reply_id, 'workspace': workspace, 'result': json.loads(result), 'request': request or ''}

    def assistant_message_index(self, session_id, message_id):
        with self.connect() as db:
            row = db.execute('''SELECT (SELECT count(*) FROM messages prior
                WHERE prior.session_id=reply.session_id AND prior.id<reply.id)
                FROM messages reply WHERE reply.id=? AND reply.session_id=? AND reply.role='assistant'
            ''', (message_id, session_id)).fetchone()
        return row[0] if row is not None else None

    def imported_project_check(self, session_id, message_id, agent_id):
        with self.connect() as db:
            row = db.execute('''SELECT receipt.command,receipt.output FROM imported_project_checks receipt
                JOIN messages m ON m.id=receipt.message_id JOIN session_identity i ON i.session_id=m.session_id
                WHERE m.session_id=? AND m.id=? AND m.role='assistant' AND i.agent_id=?''',
                (session_id, message_id, agent_id)).fetchone()
        return dict(command=row[0], output=row[1]) if row is not None else None

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default
    def set(self, key, value):
        self.set_many({key: value})

    def set_many(self, settings):
        with self.connect() as db:
            db.executemany('INSERT OR REPLACE INTO settings VALUES(?,?)',
                           ((key, json.dumps(value, ensure_ascii=False)) for key, value in settings.items()))
