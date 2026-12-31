"""Which projects the user turned on, and deleting a project's data.

A project is named by the full path of its main folder. Nothing is recorded for
a project that is not in the list, so a missing or unreadable list means none.
"""
import json
import os
import sqlite3
import time
from pathlib import Path

from .store import transaction
from .update import rebuild_inside

LIST = "projects.json"


class TurnedOff(Exception):
    """The project was turned off while a hook was running."""


def chosen(folder):
    """The projects that are on."""
    try:
        found = json.loads(Path(folder, LIST).read_text())["projects"]
        if isinstance(found, list) and all(isinstance(p, str) and os.path.isabs(p) for p in found):
            return frozenset(found)
    except Exception:
        pass
    return frozenset()


def choose(folder, project, on):
    """Turn a project on or off. Returns whether that changed anything."""
    import fcntl  # not on Windows, where hooks still have to be able to load this file
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    lock = os.open(folder / "projects.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = chosen(folder)
        after = before | {project} if on else before - {project}
        if after != before:
            new = folder / (LIST + ".new")
            with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump({"projects": sorted(after)}, f, indent=2)
            os.replace(new, folder / LIST)  # hooks see the old list or the new one, never half of one
        return after != before
    finally:
        os.close(lock)


def recorded(conn):
    """Every project with data in the graph, on or off."""
    return {r[0] for r in conn.execute("SELECT project FROM events UNION SELECT owner FROM memory_versions")} - {""}


def delete_data(conn, project):
    """Delete everything recorded for a project. Turn it off first, so no hook adds it back.

    What other projects recorded stays, including that they used one of this project's
    memories, but this project's memory text goes. Returns whether every old copy is
    gone from the database files too.
    """
    with transaction(conn):
        paths = [r[0] for r in conn.execute("SELECT DISTINCT path FROM memory_versions WHERE owner = ?", (project,))]
        conn.execute("DELETE FROM memory_versions WHERE owner = ?", (project,))
        conn.executemany("DELETE FROM memory_files WHERE path = ?", [(p,) for p in paths])
        # This project's sessions may have written another project's memory. That text is
        # not ours to delete, but how it got there is, so it becomes unknown origin.
        conn.execute(
            "UPDATE events SET kind = 'memory_seen', session_id = '', agent_id = NULL, tool_use_id = NULL,"
            " data = json_object('since', ts),"
            " project = (SELECT owner FROM memory_versions v WHERE v.event_id = events.id)"
            " WHERE project = ? AND id IN (SELECT event_id FROM memory_versions)", (project,))
        conn.execute("DELETE FROM events WHERE project = ?", (project,))
        for kind in ("baseline:", "scan:"):
            prefix = f"{kind}{project}\n"
            conn.execute("DELETE FROM meta WHERE substr(key, 1, ?) = ?", (len(prefix), prefix))
        rebuild_inside(conn)
    return _scrub(conn)


def _scrub(conn):
    """Rewrite the database so deleted text is in neither its unused space nor its WAL."""
    conn.execute("PRAGMA temp_store = MEMORY")
    give_up = time.monotonic() + 5
    while time.monotonic() < give_up:
        try:
            conn.execute("VACUUM")
            if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0:
                return True
        except sqlite3.OperationalError:
            pass  # something else is using it for a moment
        time.sleep(0.05)
    return False
