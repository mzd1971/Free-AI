"""Transaction-backed storage for local batch inference, isolated per AI."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3


class BatchHistory:
    """Open a short-lived connection per operation. Methods belong on worker threads."""

    def __init__(self, directory):
        self.path = Path(directory) / 'batch-history.sqlite3'

    def load(self):
        from inference_studio import Batch, BatchItem, STATES

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS batch_jobs (
                    id TEXT PRIMARY KEY, model TEXT NOT NULL, created TEXT NOT NULL,
                    context INTEGER NOT NULL, started INTEGER NOT NULL DEFAULT 0,
                    finished INTEGER NOT NULL DEFAULT 0, elapsed REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS batch_items (
                    job TEXT NOT NULL, pos INTEGER NOT NULL, prompt TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending', answer TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '', PRIMARY KEY(job, pos)
                );
            """)
            jobs = []
            db.execute('BEGIN')
            for key, model, created, ctx, started, finished, elapsed in db.execute(
                    'SELECT id, model, created, context, started, finished, elapsed FROM batch_jobs ORDER BY rowid'):
                items = []
                for prompt, state, answer, error in db.execute(
                        'SELECT prompt,status,answer,error FROM batch_items WHERE job=? ORDER BY pos', (key,)):
                    if state not in STATES or not all(isinstance(v, str) for v in (prompt, answer, error)):
                        raise ValueError('任务记录内容无效。')
                    if started and not finished and state in ('pending', 'running'):
                        state, error = 'stopped', '上次运行未记录此条结果，未自动重新运行。'
                    items.append(BatchItem(prompt, state, answer, error))
                if not items or not isinstance(model, str) or not isinstance(ctx, int) or not isinstance(elapsed, (float, int)):
                    raise ValueError('任务记录不完整。')
                jobs.append(Batch(model, items, created, ctx, bool(started), key, elapsed))
            return jobs

    def create(self, key, model, created, ctx, prompts):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO batch_jobs (id,model,created,context) VALUES(?,?,?,?)',
                       (key, model, created, ctx))
            db.executemany('INSERT INTO batch_items (job,pos,prompt) VALUES(?,?,?)',
                           ((key, i, p) for i, p in enumerate(prompts)))

    def start(self, key):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute('UPDATE batch_jobs SET started=1 WHERE id=? AND started=0', (key,)).rowcount == 1

    def row(self, key, index, status, message, elapsed):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE batch_items SET status=?,answer=?,error=? WHERE job=? AND pos=?',
                       (status, message if status == 'done' else '', message if status == 'failed' else '', key, index))
            db.execute('UPDATE batch_jobs SET elapsed=? WHERE id=?', (elapsed, key))

    def finish(self, key, elapsed):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE batch_items SET status='stopped' WHERE job=? AND status IN ('pending','running')", (key,))
            db.execute('UPDATE batch_jobs SET elapsed=?,finished=1 WHERE id=?', (elapsed, key))
