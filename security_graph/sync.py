"""Keep our masked copy of memory files in step with the files on disk. Read-only."""
import hashlib
import os
import re
import stat
from pathlib import Path

from .events import Event
from .mask import mask
from .store import add_event, get_meta, set_meta, transaction

MAX_BYTES = 256 * 1024
MAX_FILES = 5000
SETTLE = 2.0  # a file changed this recently may still have its own hook on the way


def content_hash(masked):
    """Hash of the masked text, ignoring the `modified:` field Claude Code may add."""
    head = re.match(r"---\n.*?\n---", masked, re.S)
    if head:
        masked = re.sub(r"(?m)^\s*modified:.*\n", "", head[0]) + masked[head.end():]
    return hashlib.sha256(masked.encode()).hexdigest()


def _read(path):
    with open(path, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        raw = f.read(MAX_BYTES + 1)
    text, secrets = mask(raw[:MAX_BYTES].decode("utf-8", "replace"))
    if len(raw) > MAX_BYTES:
        text += "\n[cut: file is larger than 256 KB]"
    return info, text, secrets


def _key(path):
    """Paths are stored masked too, in case a file name holds a secret."""
    return mask(str(path))[0]


def _save_state(conn, path, info, digest):
    conn.execute("INSERT OR REPLACE INTO memory_files VALUES (?,?,?,?)",
                 (_key(path), info.st_mtime_ns, info.st_size, digest))


def _save_version(conn, event, info, text, secrets, digest, owner=None):
    event_id = add_event(conn, event)
    conn.execute("INSERT INTO memory_versions (event_id, path, text, hash, secrets, owner) VALUES (?,?,?,?,?,?)",
                 (event_id, _key(event.subject), text, digest, ",".join(secrets), owner or event.project))
    _save_state(conn, event.subject, info, digest)


def record_write(conn, event, owner=None):
    """A recorded save. Reads the file itself, so the copy matches what was really saved.

    `owner` is the project the memory belongs to, if a different project's session saved it.
    """
    try:
        info, text, secrets = _read(event.subject)
    except FileNotFoundError:
        return  # already deleted again; the next scan notes that
    _save_version(conn, event, info, text, secrets, content_hash(text), owner)


def record_file(conn, event):
    """Note a file we did not see being written, such as CLAUDE.md, if it is new or changed."""
    info, text, secrets = _read(event.subject)
    digest = content_hash(text)
    row = conn.execute("SELECT hash FROM memory_files WHERE path = ?", (_key(event.subject),)).fetchone()
    if row and row[0] == digest:
        _save_state(conn, event.subject, info, digest)
    else:
        _save_version(conn, event, info, text, secrets, digest)


def memory_files(folder):
    found = []
    for root, dirs, names in os.walk(folder):  # does not follow links to folders
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = os.path.join(root, name)
            if name.endswith(".md") and not name.startswith(".") and not os.path.islink(path):
                found.append(path)
                if len(found) >= MAX_FILES:
                    return found
    return found


def scan(conn, project, folder, now, command=None, check=None):
    """Compare a memory folder with our copy and record any difference.

    The first scan of a folder is its baseline. `command` is (Event fields, start
    time) for a shell command that just ran: only files changed while it ran are
    linked to it. Anything else changed with no recorded write is unknown origin.
    `check` is passed to `transaction`.
    """
    folder = str(folder)
    if not os.path.isdir(folder):
        return
    place = f"{project}\n{folder}"
    with transaction(conn, check):
        first = get_meta(conn, "baseline:" + place) is None
        since = 0.0 if first else float(get_meta(conn, "scan:" + place, 0))
        prefix = _key(folder.rstrip("/") + "/")
        known = {r["path"]: r for r in conn.execute(
            "SELECT * FROM memory_files WHERE substr(path, 1, ?) = ?", (len(prefix), prefix))}
        settled = True
        on_disk = memory_files(folder)
        for path in on_disk:
            try:
                info = os.lstat(path)
                row = known.get(_key(path))
                if row and (row["mtime_ns"], row["size"]) == (info.st_mtime_ns, info.st_size):
                    continue
                changed = info.st_mtime
                by_command = command and changed >= command[1]
                if not first and not by_command and -60 < now - changed < SETTLE:
                    settled = False
                    continue
                info, text, secrets = _read(path)
            except OSError:
                settled = False
                continue
            digest = content_hash(text)
            if row and row["hash"] == digest:
                _save_state(conn, path, info, digest)
                continue
            if by_command and not first:
                event = Event(now, "memory_write", path, project, data={"via": "shell"}, **command[0])
            else:
                event = Event(now, "memory_seen", path, project,
                              data={"since": since, "baseline": first})
            _save_version(conn, event, info, text, secrets, digest)
        if len(on_disk) < MAX_FILES:
            for path in sorted(known.keys() - {_key(p) for p in on_disk}):
                add_event(conn, Event(now, "memory_deleted", path, project))
                conn.execute("DELETE FROM memory_files WHERE path = ?", (path,))
        if settled:
            set_meta(conn, "scan:" + place, now)
        if first:
            set_meta(conn, "baseline:" + place, now)
