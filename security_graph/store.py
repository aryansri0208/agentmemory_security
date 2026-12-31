"""SQLite storage. The event log is the truth; nodes and links are derived from it."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .mask import mask

SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE events (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, project TEXT NOT NULL, session_id TEXT NOT NULL,
  agent_id TEXT, tool_use_id TEXT, kind TEXT NOT NULL, subject TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX events_session ON events (session_id, ts);
CREATE INDEX events_subject ON events (subject, kind);
CREATE TABLE memory_versions (
  id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
  path TEXT NOT NULL, text TEXT NOT NULL, hash TEXT NOT NULL, secrets TEXT NOT NULL,
  owner TEXT NOT NULL);
CREATE INDEX versions_event ON memory_versions (event_id);
CREATE TABLE memory_files (
  path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, hash TEXT NOT NULL);
CREATE TABLE nodes (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, data TEXT NOT NULL,
  UNIQUE (kind, key));
CREATE TABLE links (
  src TEXT NOT NULL REFERENCES nodes(id), dst TEXT NOT NULL REFERENCES nodes(id),
  kind TEXT NOT NULL, evidence TEXT NOT NULL, background INTEGER NOT NULL,
  t_from REAL NOT NULL, t_to REAL NOT NULL, count INTEGER NOT NULL, scope TEXT NOT NULL,
  UNIQUE (src, dst, kind, evidence, background, t_from, t_to, scope));
CREATE INDEX links_scope ON links (scope);
CREATE INDEX links_dst ON links (dst);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class WrongVersion(RuntimeError):
    """The database was made by a different version of the plugin."""


def connect(path, timeout=3.0):
    """Open the database, creating it if needed. Only the current user can read it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    os.chmod(path, 0o600)
    conn = sqlite3.connect(path, timeout=timeout, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA secure_delete = ON")  # overwrite deleted text
    if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
        conn.execute("PRAGMA journal_mode = WAL")
        with transaction(conn):
            if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
                for statement in SCHEMA.split(";\n"):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        conn.close()
        raise WrongVersion
    return conn


def connect_read_only(path):
    """Open an existing database without being able to change it."""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    # Not mode=ro: Apple's SQLite then fails if another SQLite closed the file last. query_only refuses changes.
    conn = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=rw", uri=True, timeout=3.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        conn.close()
        if version == 0:
            raise FileNotFoundError(path)  # still being created
        raise WrongVersion
    return conn


@contextmanager
def transaction(conn, check=None):
    """`check` runs first, once nothing else can write. It raises to call the whole thing off."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if check:
            check()
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _masked(value):
    if isinstance(value, str):
        return mask(value)[0]
    if isinstance(value, dict):
        return {k: _masked(v) for k, v in value.items()}
    return value


def add_event(conn, e):
    """Save one event and return its id. Call inside a transaction."""
    return conn.execute(
        "INSERT INTO events (ts, project, session_id, agent_id, tool_use_id, kind, subject, data)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (e.ts, e.project, e.session_id, e.agent_id, e.tool_use_id, e.kind,
         _masked(e.subject), json.dumps(_masked(e.data), sort_keys=True))).lastrowid


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                 (key, str(value)))
