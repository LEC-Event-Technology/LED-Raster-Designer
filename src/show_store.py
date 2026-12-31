"""Where the hosted server keeps its shows (multi-show mode).

The server holds each open show in memory (show_sessions.py) and writes it
here a few seconds after it changes, so a restart loses at most those
seconds. Every explicit save also adds a version, so any earlier state of a
show can be read back.

ShowStore is the interface. SQLiteStore keeps shows in one SQLite file: the
store for a laptop, for tests, and the shape the Cloudflare D1 store
(phase 3) mirrors table for table.

A show is stored as its JSON text. json.dumps encodes in C without letting
another thread in (the reason app._emit_snapshot gives), so the text is one
consistent moment of a show that request threads keep changing.
"""
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request

import show_sessions

SCHEMA = """
CREATE TABLE IF NOT EXISTS shows (
    id TEXT PRIMARY KEY,
    name TEXT,
    external_ref TEXT,
    doc TEXT NOT NULL,
    rev INTEGER NOT NULL DEFAULT 0,
    updated_by TEXT,
    updated_at REAL NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS shows_external_ref ON shows(external_ref)
    WHERE external_ref IS NOT NULL;
CREATE TABLE IF NOT EXISTS show_versions (
    show_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    doc TEXT NOT NULL,
    saved_by TEXT,
    saved_at REAL NOT NULL,
    note TEXT,
    PRIMARY KEY (show_id, version)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    show_id TEXT NOT NULL,
    kinds TEXT NOT NULL,
    state TEXT NOT NULL,
    requested_by TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    error TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS jobs_show ON jobs(show_id, created_at);
CREATE TABLE IF NOT EXISTS outputs (
    id TEXT PRIMARY KEY,
    show_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    filename TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    blob_key TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS outputs_show ON outputs(show_id, created_at);
CREATE INDEX IF NOT EXISTS outputs_job ON outputs(job_id);
"""


def show_text(project):
    return json.dumps(project, separators=(',', ':'))


def _name_of(project):
    name = project.get('name') if isinstance(project, dict) else None
    return name if isinstance(name, str) and name.strip() else None


class ShowStore:
    """What the server needs from wherever shows are kept."""

    def load(self, show_id):
        """(project, its stored text), or None when nothing is stored."""
        raise NotImplementedError

    def save(self, show_id, text, by=None):
        """Store TEXT as the show's current state."""
        raise NotImplementedError

    def add_version(self, show_id, text, by=None, note=None):
        """Keep TEXT as the show's next version. Returns its number."""
        raise NotImplementedError

    def versions(self, show_id):
        """[{version, saved_by, saved_at, note}], newest first."""
        raise NotImplementedError

    def load_version(self, show_id, version):
        raise NotImplementedError

    def list_shows(self, include_archived=False):
        """[{id, name, external_ref, rev, updated_by, updated_at, archived}], newest first."""
        raise NotImplementedError

    def find_by_external_ref(self, external_ref):
        """The id of the show with this outside reference, or None."""
        raise NotImplementedError

    def set_external_ref(self, show_id, external_ref):
        raise NotImplementedError

    # Export jobs and the files they made (show_jobs.py). A job's kinds and
    # detail are JSON text; a file's bytes are in the blob store under
    # blob_key, only its record is here.

    def add_job(self, job):
        raise NotImplementedError

    def update_job(self, job_id, **fields):
        raise NotImplementedError

    def get_job(self, job_id):
        raise NotImplementedError

    def list_jobs(self, show_id, limit=20):
        raise NotImplementedError

    def add_output(self, output):
        raise NotImplementedError

    def get_output(self, output_id):
        raise NotImplementedError

    def list_outputs(self, show_id=None, job_id=None):
        raise NotImplementedError


class SQLStore(ShowStore):
    """The store over SQL. RUN(sql, args) runs one statement and returns
    its rows as dicts: a local SQLite file (SQLiteStore) or the hosted
    server's D1 database through the Worker (D1Store). The SQL is the
    subset both speak."""

    def __init__(self, run):
        self._run = run

    def _q(self, sql, args=()):
        return self._run(sql, list(args))

    def load(self, show_id):
        rows = self._q('SELECT doc FROM shows WHERE id = ?', (show_id,))
        if not rows:
            return None
        text = rows[0]['doc']
        return json.loads(text), text

    def save(self, show_id, text, by=None):
        name = _name_of(json.loads(text))
        self._q(
            'INSERT INTO shows (id, name, doc, rev, updated_by, updated_at) VALUES (?, ?, ?, 1, ?, ?) '
            'ON CONFLICT(id) DO UPDATE SET name = excluded.name, doc = excluded.doc, '
            'rev = shows.rev + 1, updated_by = COALESCE(excluded.updated_by, shows.updated_by), '
            'updated_at = excluded.updated_at',
            (show_id, name, text, by, time.time()))

    def add_version(self, show_id, text, by=None, note=None):
        # One statement, so two saves at once cannot take the same number.
        rows = self._q(
            'INSERT INTO show_versions (show_id, version, doc, saved_by, saved_at, note) '
            'SELECT ?, COALESCE(MAX(version), 0) + 1, ?, ?, ?, ? FROM show_versions WHERE show_id = ? '
            'RETURNING version', (show_id, text, by, time.time(), note, show_id))
        return rows[0]['version']

    def versions(self, show_id):
        return [dict(r) for r in self._q(
            'SELECT version, saved_by, saved_at, note FROM show_versions '
            'WHERE show_id = ? ORDER BY version DESC', (show_id,))]

    def load_version(self, show_id, version):
        rows = self._q('SELECT doc FROM show_versions WHERE show_id = ? AND version = ?',
                       (show_id, int(version)))
        return json.loads(rows[0]['doc']) if rows else None

    def list_shows(self, include_archived=False):
        sql = ('SELECT id, name, external_ref, rev, updated_by, updated_at, archived FROM shows'
               + ('' if include_archived else ' WHERE archived = 0')
               + ' ORDER BY updated_at DESC')
        return [dict(r) for r in self._q(sql)]

    def find_by_external_ref(self, external_ref):
        rows = self._q('SELECT id FROM shows WHERE external_ref = ?', (external_ref,))
        return rows[0]['id'] if rows else None

    def set_external_ref(self, show_id, external_ref):
        self._q('UPDATE shows SET external_ref = ? WHERE id = ?', (external_ref, show_id))

    _JOB_FIELDS = ('id', 'show_id', 'kinds', 'state', 'requested_by', 'created_at',
                   'started_at', 'finished_at', 'error', 'detail')
    _OUTPUT_FIELDS = ('id', 'show_id', 'job_id', 'kind', 'filename', 'mime', 'size',
                      'blob_key', 'created_at')

    def _insert(self, table, fields, record):
        cols = [f for f in fields if f in record]
        self._q(f'INSERT INTO {table} ({", ".join(cols)}) VALUES ({", ".join("?" for _ in cols)})',
                [record[c] for c in cols])

    def add_job(self, job):
        self._insert('jobs', self._JOB_FIELDS, job)

    def update_job(self, job_id, **fields):
        cols = [f for f in fields if f in self._JOB_FIELDS and f != 'id']
        if cols:
            self._q(f'UPDATE jobs SET {", ".join(c + " = ?" for c in cols)} WHERE id = ?',
                    [fields[c] for c in cols] + [job_id])

    def get_job(self, job_id):
        rows = self._q('SELECT * FROM jobs WHERE id = ?', (job_id,))
        return dict(rows[0]) if rows else None

    def list_jobs(self, show_id, limit=20):
        return [dict(r) for r in self._q(
            'SELECT * FROM jobs WHERE show_id = ? ORDER BY created_at DESC LIMIT ?',
            (show_id, int(limit)))]

    def add_output(self, output):
        self._insert('outputs', self._OUTPUT_FIELDS, output)

    def get_output(self, output_id):
        rows = self._q('SELECT * FROM outputs WHERE id = ?', (output_id,))
        return dict(rows[0]) if rows else None

    def list_outputs(self, show_id=None, job_id=None):
        where, args = [], []
        if show_id:
            where.append('show_id = ?'); args.append(show_id)
        if job_id:
            where.append('job_id = ?'); args.append(job_id)
        sql = 'SELECT * FROM outputs' + (' WHERE ' + ' AND '.join(where) if where else '')
        return [dict(r) for r in self._q(sql + ' ORDER BY created_at DESC, filename', args)]


class SQLiteStore(SQLStore):
    """Shows in one SQLite file: the store for a laptop and for tests."""

    def __init__(self, path):
        self.path = path
        if path != ':memory:':
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(SCHEMA)
        super().__init__(self._execute)

    def _execute(self, sql, args):
        with self._lock, self._db:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]


class D1Store(SQLStore):
    """Shows in Cloudflare D1, reached through the Worker. The container
    POSTs {sql, params} to the store gateway (cloudflare/src/gateways.ts),
    which the Worker answers with the D1 binding; the container holds no
    database credential. The tables come from cloudflare/migrations."""

    def __init__(self, url, timeout=30):
        self.url = url.rstrip('/') + '/query'
        self.timeout = timeout
        super().__init__(self._execute)

    def _execute(self, sql, args):
        body = json.dumps({'sql': sql, 'params': args}).encode('utf-8')
        req = urllib.request.Request(self.url, data=body, method='POST',
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'store: {e.code} {e.read()[:500]!r}') from e
        return data.get('rows') or []


def store_from_env():
    """LRD_STORE=sqlite:<path> or d1:<gateway url> (the hosted server's
    setting), or None."""
    spec = os.environ.get('LRD_STORE', '').strip()
    if not spec:
        return None
    if spec.startswith('sqlite:'):
        return SQLiteStore(spec[len('sqlite:'):])
    if spec.startswith('d1:'):
        return D1Store(spec[len('d1:'):])
    raise ValueError(f'LRD_STORE: unknown store {spec!r}')


# ── Writing shows back ─────────────────────────────────────────────────────

def flush_session(session, by=None):
    """Write SESSION's show to the store if it changed since it was last
    written. True when it wrote."""
    store = show_sessions.store()
    if store is None:
        return False
    with session.lock:
        text = show_text(session.project)
        if text == session.saved_text:
            return False
        store.save(session.id, text, by=by)
        session.saved_text = text
        return True


def flush_all():
    wrote = 0
    for session in show_sessions.sessions():
        try:
            wrote += bool(flush_session(session))
        except Exception as exc:  # one show's failure must not stop the others
            print(f'[show_store] flush of {session.id} failed: {exc}')
    return wrote


def evict_idle(idle_seconds, now=None):
    """Write and forget the shows nobody has used for IDLE_SECONDS and no
    page has open. Returns the ids forgotten."""
    now = time.time() if now is None else now
    gone = []
    for session in show_sessions.sessions():
        if session.sockets or now - session.last_used < idle_seconds:
            continue
        flush_session(session)
        show_sessions.drop(session.id)
        gone.append(session.id)
    return gone


def save_version(session, by=None, note=None):
    """An explicit save: the show now, kept as its next version."""
    store = show_sessions.store()
    if store is None:
        return None
    flush_session(session, by=by)
    with session.lock:
        text = show_text(session.project)
    return store.add_version(session.id, text, by=by, note=note)


_flusher = None


def start_flusher(interval=None, idle_seconds=None):
    """Write changed shows every INTERVAL seconds and forget idle ones, on a
    daemon thread. Settings: LRD_FLUSH_SECONDS (5), LRD_IDLE_SECONDS (3600)."""
    global _flusher
    if _flusher is not None:
        return _flusher
    interval = float(interval or os.environ.get('LRD_FLUSH_SECONDS') or 5)
    idle_seconds = float(idle_seconds or os.environ.get('LRD_IDLE_SECONDS') or 3600)

    def run():
        while True:
            time.sleep(interval)
            flush_all()
            evict_idle(idle_seconds)

    _flusher = threading.Thread(target=run, name='show-flusher', daemon=True)
    _flusher.start()
    return _flusher
