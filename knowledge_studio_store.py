"""A portable, local reference collection. Documents never enter memory or chat."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import codecs
import hashlib
import os
import re
import sqlite3
import unicodedata

TEXT_TYPES = ('.txt', '.md', '.markdown', '.csv', '.tsv', '.json', '.jsonl', '.rst', '.log')
MAX_BYTES = 512 * 1024
_COMMON = set('什么 如何 怎样 怎么 多少 以及 可以 请问 是否 哪些 为什么 是什 的是 的吗 么是 the a an for to is are what how when which of in on and does do'.split())


def _fold(s):
    return unicodedata.normalize('NFKC', s).casefold()


def terms(s, *, index=False):
    result = set()
    # Split Latin/CJK boundaries even in names such as AI规则.
    for run in re.findall(r'[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+', _fold(s)):
        if '\u3400' <= run[0] <= '\u9fff':
            if index:
                result.update(run)
            result.update(run[i:i+2] for i in range(max(1, len(run)-1)))
        else:
            result.add(run[:96])
    return result - _COMMON


def passages(text, width=760):
    """Return excerpts and their inclusive, one-based source line numbers."""
    buf, first, last, size = [], 1, 1, 0
    for line_no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            if buf:
                yield first, last, '\n'.join(buf)
                buf, size = [], 0
            continue
        for pos in range(0, len(line), width):
            part = line[pos:pos + width]
            if buf and size + len(part) + 1 > width:
                yield first, last, '\n'.join(buf)
                buf, size = [], 0
            if not buf:
                first = line_no
            last = line_no
            buf.append(part)
            size += len(part) + 1
    if buf:
        yield first, last, '\n'.join(buf)


def _decode(raw):
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ('utf-16',)
    else:
        encodings = ('utf-8-sig', 'gb18030')
    for encoding in encodings:
        try:
            text = raw.decode(encoding)
        except UnicodeError:
            continue
        if any(ord(c) < 32 and c not in '\t\r\n\f' for c in text):
            break
        if not text.strip():
            raise ValueError('文件没有可检索的正文。')
        return text
    raise ValueError('无法读取文本编码，支持 UTF-8、带 BOM 的 UTF-16 和 GB18030。')


class DocumentLibrary:
    def __init__(self, path=None):
        if path is None:
            from paths import ARTIFACTS
            path = ARTIFACTS / 'reference_library' / 'documents.sqlite3'
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY, path_key TEXT UNIQUE, path TEXT, name TEXT,
                    digest TEXT, imported TEXT, byte_size INTEGER, passage_count INTEGER);
                CREATE TABLE IF NOT EXISTS passages (
                    id INTEGER PRIMARY KEY, source_id INTEGER REFERENCES sources ON DELETE CASCADE,
                    first_line INTEGER, last_line INTEGER, body TEXT);
                CREATE INDEX IF NOT EXISTS source_passages ON passages(source_id);
                CREATE TABLE IF NOT EXISTS postings (
                    term TEXT, passage_id INTEGER REFERENCES passages ON DELETE CASCADE,
                    PRIMARY KEY(term, passage_id)) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS passage_terms ON postings(passage_id);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            with db:
                yield db
        finally:
            db.close()

    def import_file(self, source):
        path = Path(source).resolve(strict=True)
        if path.suffix.lower() not in TEXT_TYPES or not path.is_file():
            raise ValueError('请选择支持的文本文件。')
        with path.open('rb') as file:
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('单个文件不能超过 512 KiB。')
        digest = hashlib.sha256(raw).hexdigest()
        key = os.path.normcase(str(path))
        parts = list(passages(_decode(raw)))
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT id,digest FROM sources WHERE path_key=?', (key,)).fetchone()
            if previous and previous['digest'] == digest:
                return 'unchanged'
            db.execute("""INSERT INTO sources(path_key,path,name,digest,imported,byte_size,passage_count)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(path_key) DO UPDATE SET path=excluded.path,
                name=excluded.name,digest=excluded.digest,imported=excluded.imported,
                byte_size=excluded.byte_size,passage_count=excluded.passage_count""",
                (key, str(path), path.name, digest, datetime.now(timezone.utc).isoformat(), len(raw), len(parts)))
            sid = db.execute('SELECT id FROM sources WHERE path_key=?', (key,)).fetchone()[0]
            db.execute('DELETE FROM passages WHERE source_id=?', (sid,))
            for start, end, body in parts:
                pid = db.execute('INSERT INTO passages(source_id,first_line,last_line,body) VALUES(?,?,?,?)',
                                 (sid, start, end, body)).lastrowid
                db.executemany('INSERT INTO postings VALUES(?,?)', ((word, pid) for word in terms(body, index=True)))
        return 'updated' if previous else 'added'

    def sources(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                'SELECT id,path,name,imported,byte_size,passage_count FROM sources ORDER BY imported DESC,id DESC')]

    def remove(self, source_id):
        with self.connect() as db:
            db.execute('DELETE FROM sources WHERE id=?', (source_id,))

    def search(self, query, limit=8):
        if not query.strip() or len(query) > 500:
            raise ValueError('请输入 1 到 500 个字符的关键词或问题。')
        wanted = sorted(terms(query))
        if not wanted:
            return []
        markers = ','.join('?' for _ in wanted)
        with self.connect() as db:
            rows = db.execute(f"""SELECT p.id, p.first_line, p.last_line, p.body, s.name, s.path,
                count(*) matches FROM postings x JOIN passages p ON p.id=x.passage_id
                JOIN sources s ON s.id=p.source_id WHERE x.term IN ({markers}) GROUP BY p.id
                ORDER BY matches DESC, s.imported DESC, p.id LIMIT ?""", (*wanted, min(50, max(1, limit))))
            return [dict(row) for row in rows]


def citation(row):
    first, last = row['first_line'], row['last_line']
    return f"{row['name']} · 第 {first}" + (f"–{last}" if first != last else '') + " 行"


def quoted_answer(query, rows):
    """Produce an extractive response, with a verifiable source for every quote."""
    if not rows:
        return '没有找到相关原文。请尝试资料中的专有名词，或先到「数据接入」导入文件。'
    query_terms = terms(query)
    result = []
    for row in rows[:3]:
        candidates = []
        for line_no, line in enumerate(row['body'].splitlines(), row['first_line']):
            for text in re.split(r'(?<=[。！？!?])|(?<=\.)\s+', line):
                if text.strip():
                    candidates.append((line_no, text.strip()))
        def relevance(candidate):
            tokens = terms(candidate[1], index=True)
            return len(tokens & query_terms), -len(candidate[1])
        line_no, best = max(candidates, key=relevance)
        result.append(f'「{best}」\n{row["name"]} · 第 {line_no} 行\n{row["path"]}')
    return '与问题匹配的原文摘录\n\n' + '\n\n'.join(result)
