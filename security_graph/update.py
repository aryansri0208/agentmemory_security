"""Turn events into the stored graph.

New events mark a session or a memory folder as changed, and that part of the
graph is worked out again from all its events. So the order hooks finish in does
not matter, and an incremental update always equals a full rebuild.
"""
import hashlib
import json
import os
import re
import sqlite3
from bisect import bisect_right
from collections import defaultdict

from . import frontmatter
from .events import NORMAL, SOURCES, TOOLS
from .store import get_meta, set_meta, transaction

RULES = 2            # raise this when reported memories are read differently, so `upgrade` rebuilds saved graphs
SLACK = 2.0          # hooks run in parallel, so events this close count as either order
START_WINDOW = 5.0   # startup files may be reported just before the session start
EXPLAIN_WINDOW = 120.0
NEW_CONTEXT = {"startup", "clear", "fork"}
MEMORY_KINDS = ("memory_write", "memory_seen", "memory_deleted", "memory_listed")


def node_id(kind, key):
    """The same item always gets the same id, even after a rebuild."""
    return f"{kind}-{hashlib.sha256(f'{kind}|{key}'.encode()).hexdigest()[:16]}"


def update(conn):
    """Apply every event not yet in the graph. Returns False if another update is running."""
    while True:
        conn.execute("PRAGMA busy_timeout = 200")
        try:
            with transaction(conn):
                done = int(get_meta(conn, "applied", 0))
                rows = conn.execute("SELECT id, session_id, kind, subject FROM events WHERE id > ?",
                                    (done,)).fetchall()
                if not rows:
                    return True
                _apply(conn, rows)
                set_meta(conn, "applied", max(r["id"] for r in rows))
        except sqlite3.OperationalError as e:
            if "locked" in str(e) or "busy" in str(e):
                return False
            raise
        finally:
            conn.execute("PRAGMA busy_timeout = 3000")
        # Look again: a hook may have added an event while we held the lock.


def rebuild(conn):
    """Throw the graph away and build it again from the event log."""
    with transaction(conn):
        rebuild_inside(conn)


def rebuild_inside(conn):
    """The same, as part of a transaction that is already open."""
    conn.execute("DELETE FROM links")
    conn.execute("DELETE FROM nodes")
    rows = conn.execute("SELECT id, session_id, kind, subject FROM events").fetchall()
    _apply(conn, rows)
    set_meta(conn, "applied", max((r["id"] for r in rows), default=0))
    set_meta(conn, "rules", RULES)


def upgrade(conn):
    """Rebuild a graph that an older version made from the same events. Only used for reported memories."""
    with transaction(conn):
        if get_meta(conn, "rules") != str(RULES):
            rebuild_inside(conn)


def _apply(conn, rows):
    sessions = {r["session_id"] for r in rows if r["session_id"]}
    paths = {r["subject"] for r in rows if r["kind"] in MEMORY_KINDS or r["kind"] == "memory_load"}
    for path in paths:  # a late save can explain a change first linked to a command
        sessions.update(r[0] for r in conn.execute(
            "SELECT DISTINCT session_id FROM events WHERE subject = ? AND kind = 'memory_write'", (path,)))
    for folder in sorted({os.path.dirname(p) for p in paths}):
        _build_folder(conn, folder)
    for session in sorted(sessions - {""}):
        _build_session(conn, session)
    conn.execute("DELETE FROM nodes WHERE kind != 'memory' AND id NOT IN (SELECT src FROM links)"
                 " AND id NOT IN (SELECT dst FROM links)")


def _node(conn, kind, key, data):
    i = node_id(kind, key)
    conn.execute("INSERT INTO nodes VALUES (?,?,?,?) ON CONFLICT (id) DO UPDATE SET data = excluded.data",
                 (i, kind, key, json.dumps(data, sort_keys=True)))
    return i


def _link(conn, scope, src, dst, kind, evidence, t_from, t_to=None, background=NORMAL, count=1):
    conn.execute("INSERT OR IGNORE INTO links VALUES (?,?,?,?,?,?,?,?,?)",
                 (src, dst, kind, evidence, background, t_from, t_from if t_to is None else t_to,
                  count, scope))


def _source(conn, kind, subject=""):
    trust, label = SOURCES[kind]
    key = f"{kind}:{'' if label else subject}"
    return _node(conn, "source", key, {"type": kind, "label": label or subject, "trust": trust})


def _memory(conn, path):
    """Make sure a memory node exists. _build_folder fills in the details."""
    i = node_id("memory", path)
    conn.execute("INSERT OR IGNORE INTO nodes VALUES (?, 'memory', ?, ?)",
                 (i, path, json.dumps(_describe(path), sort_keys=True)))
    return i


# --- memory folders ---------------------------------------------------------

def is_instruction(path):
    return (os.path.basename(path) in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
            or "/.claude/rules/" in path)


def _describe(path, text=""):
    name = os.path.basename(path)
    kind = "instructions" if is_instruction(path) else "index" if name == "MEMORY.md" else "memory"
    d = {"label": name[:-3] if kind == "memory" else name, "path": path, "type": kind}
    head = re.match(r"---\n(.*?)\n---", text, re.S)
    if head and kind == "memory":
        for field, value in re.findall(r"(?m)^\s*(name|description|type):[ \t]*(\S.*)$", head[1]):
            d[{"name": "label", "type": "category"}.get(field, field)] = value.strip().strip("\"'")
        # Claude Code writes this, but anyone can edit the file, so it is a claim and not evidence.
        saved_by = re.search(r"(?m)^\s*originSessionId:[ \t]*([\w-]+)", head[1])
        if saved_by:
            d["claimed_session"] = saved_by[1]
    return d


def _describe_listed(row, latest_import, text):
    """A memory an assistant reported. There is no file, and one it left out may still exist."""
    given = json.loads(row["data"])
    d, aliases, _ = frontmatter.describe(given["title"], text)
    return {**d, "type": "memory", "reported_by": given["by"], "last_listed": row["ts"],
            "not_seen_since": row["ts"] if row["ts"] < latest_import else None}, aliases


def _reported_sources(conn, row, common):
    """Source nodes for what the memory's own text says it came from, or unknown origin.

    This is the assistant's claim. It does not say who wrote the content, so it earns no trust.
    """
    words = [w for w in frontmatter.describe("", row["text"])[2] if w in common]
    by = json.loads(row["data"])["by"]
    return [(_node(conn, "source", f"reported:{w}", {
        "type": "reported", "label": w, "trust": "unknown", "reported_by": by}), "reported") for w in words
    ] or [(_source(conn, "unknown"), "unknown")]


def _saved_hashes(conn, path):
    """Hash -> first time a recorded save produced that text."""
    saved = {}
    for r in conn.execute(
            "SELECT e.ts, e.data, v.hash FROM events e JOIN memory_versions v ON v.event_id = e.id"
            " WHERE e.subject = ? AND e.kind = 'memory_write'", (path,)):
        if json.loads(r["data"]).get("via") != "shell":
            saved[r["hash"]] = min(r["ts"], saved.get(r["hash"], r["ts"]))
    return saved


def _explained(saved, digest, ts):
    return digest in saved and saved[digest] <= ts + EXPLAIN_WINDOW


def _build_folder(conn, folder):
    scope = "memory:" + folder
    conn.execute("DELETE FROM links WHERE scope = ?", (scope,))
    prefix = folder.rstrip("/") + "/"
    events = defaultdict(list)
    for r in conn.execute(
            "SELECT e.*, v.id AS version, v.text, v.hash, v.secrets FROM events e"
            " LEFT JOIN memory_versions v ON v.event_id = e.id"
            " WHERE e.subject >= ? AND e.subject < ?"
            " AND e.kind IN ('memory_write','memory_seen','memory_deleted','memory_load','memory_listed') ORDER BY e.ts, e.id",
            (prefix, prefix[:-1] + "0")):  # "0" sorts straight after "/"
        if "/" not in r["subject"][len(prefix):]:
            events[r["subject"]].append(r)

    current, names, reported = {}, {}, frontmatter.Names()
    latest_import = max((r["ts"] for rows in events.values() for r in rows if r["kind"] == "memory_listed"), default=None)
    common = frontmatter.common_sources(frontmatter.describe("", r["text"])[2] for rows in events.values()
                                        for r in rows if r["version"] and r["kind"] == "memory_listed")
    for path, rows in events.items():
        versions = [r for r in rows if r["version"]]
        last = versions[-1] if versions else None
        listed = rows[-1] if rows[-1]["kind"] == "memory_listed" else None
        text = last["text"] if last else ""
        d, aliases = _describe_listed(listed, latest_import, text) if listed else (_describe(path, text), [])
        changes = [r for r in rows if r["kind"] != "memory_load"]
        projects = sorted({r["project"] for r in rows if r["project"]})  # that own, wrote or used it
        d.update(projects=projects, versions=len({r["hash"] for r in versions}),
                 first_seen=(changes or rows)[0]["ts"], updated=(last or (changes or rows)[-1])["ts"],
                 deleted=bool(changes) and changes[-1]["kind"] == "memory_deleted",
                 version_id=last["version"] if last else None, text_saved=last is not None)
        node = _node(conn, "memory", path, d)
        current[path] = (node, last)
        if listed:
            reported.add(node, d, aliases)
        elif not d["deleted"]:
            for name in (d["label"], os.path.basename(path), os.path.basename(path)[:-3]):
                names.setdefault(name.lower(), node)

        if not versions:
            # Its text belongs to a project that is not on, or to every project, so we
            # do not save it or watch it. Something we never saw may have written it.
            _link(conn, scope, _source(conn, "unknown"), node, "shaped", "unknown", 0.0)
        saved = _saved_hashes(conn, path)
        for r in versions:
            if r["kind"] in ("memory_seen", "memory_listed") and not _explained(saved, r["hash"], r["ts"]):
                # It changed some time after the last check, so use that earlier time.
                came_from = (_reported_sources(conn, r, common) if r["kind"] == "memory_listed"
                             else [(_source(conn, "unknown"), "unknown")])
                for source, evidence in came_from:
                    _link(conn, scope, source, node, "shaped", evidence, json.loads(r["data"]).get("since", 0.0))
        first = next((r for r in versions if r["kind"] == "memory_write"), None)
        if first and json.loads(first["data"]).get("existed"):
            # The first save we saw changed an older file, whose text we know nothing about.
            _link(conn, scope, _source(conn, "unknown"), node, "shaped", "unknown", 0.0)
        found = {}
        for r in versions:
            for secret in filter(None, r["secrets"].split(",")):
                found.setdefault(secret, r["ts"])
        for secret, ts in found.items():
            still = secret in last["secrets"].split(",")
            _link(conn, scope, node, _node(conn, "secret", f"{path}|{secret}",
                  {"label": secret, "current": still}), "contains", "recorded", ts)

    for path, (node, last) in current.items():
        if last is None:
            continue
        targets = set()
        for wiki, file in frontmatter.LINK.findall(last["text"]):
            name = (wiki or file.removeprefix("./")).strip()
            target = reported.find(name) if last["kind"] == "memory_listed" else names.get(name.lower())
            if target and target != node and len(targets) < frontmatter.MAX_LINKS:
                targets.add(target)
        for target in targets:
            _link(conn, scope, node, target, "mentions", "recorded", last["ts"])


# --- sessions ---------------------------------------------------------------

def _contexts(rows):
    """Split a session's events into contexts. /clear and new sessions start a fresh one."""
    starts = [r["ts"] for r in rows if r["kind"] == "context_start"
              and r["data"].get("source") in NEW_CONTEXT]
    forks = {r["ts"] for r in rows if r["kind"] == "context_start" and r["data"].get("source") == "fork"}
    groups = defaultdict(list)
    for r in rows:
        i = bisect_right(starts, r["ts"]) - 1
        if (r["data"].get("at_start") and i + 1 < len(starts)
                and starts[i + 1] - r["ts"] <= START_WINDOW
                and (i < 0 or r["ts"] - starts[i] > 0.5)):
            i += 1
        groups[i].append(r)
    # i == -1: recording began part-way through, so there is context we never saw.
    return [(i, i == -1 or starts[i] in forks, group) for i, group in sorted(groups.items())]


def _pairs(before, after):
    """(b, a) pairs where b could come before a, without pairs implied by a tighter one."""
    before, best = sorted(before), {}
    for a in sorted(after):
        i = bisect_right(before, a + SLACK) - 1
        if i >= 0:
            best.setdefault(before[i], a)
    return list(best.items())


def _build_session(conn, session):
    scope = "session:" + session
    conn.execute("DELETE FROM links WHERE scope = ?", (scope,))
    rows = []
    for r in conn.execute("SELECT e.*, v.hash FROM events e LEFT JOIN memory_versions v"
                          " ON v.event_id = e.id WHERE e.session_id = ? ORDER BY e.ts, e.id", (session,)):
        r = dict(r)
        r["data"] = json.loads(r["data"])
        rows.append(r)

    for index, continued, group in _contexts(rows):
        sources, loads, writes = defaultdict(list), defaultdict(list), defaultdict(list)
        tools = defaultdict(list)
        if continued:
            sources["earlier", ""].append(group[0]["ts"])
        for r in group:
            kind, subject, data = r["kind"], r["subject"], r["data"]
            if kind == "user_prompt":
                sources["you", ""].append(r["ts"])
            elif kind == "source_read":
                sources[data["type"], subject].append(r["ts"])
            elif kind == "memory_load":
                key = subject, data.get("evidence", "recorded"), data.get("background", NORMAL)
                loads[key].append(r["ts"])
            elif kind == "memory_write":
                if data.get("via") == "shell" and _explained(_saved_hashes(conn, subject), r["hash"], r["ts"]):
                    continue
                writes[subject].append(r["ts"])
            elif kind == "tool_use":
                tools[subject].append((r["ts"], bool(data.get("failed"))))

        for path, saved_at in writes.items():
            target = _memory(conn, path)
            for (kind, subject), seen_at in sources.items():
                pairs = _pairs(seen_at, saved_at)
                if pairs:
                    source = _source(conn, kind, subject)
                    for a, b in pairs:
                        _link(conn, scope, source, target, "shaped", "possible", a, b)
            for (other, _, background), loaded_at in loads.items():
                if other != path:
                    for a, b in _pairs(loaded_at, saved_at):
                        _link(conn, scope, _memory(conn, other), target, "shaped", "possible", a, b, background)

        if not loads and not tools:
            continue
        node = _node(conn, "session", f"{session}#{index}", {
            "session_id": session, "project": group[0]["project"], "started": group[0]["ts"],
            "last_event": group[-1]["ts"], "partial": continued})
        for (path, evidence, background), times in loads.items():
            for ts in times:
                _link(conn, scope, _memory(conn, path), node, "loaded", evidence, ts, background=background)
        for tool, uses in tools.items():
            label = TOOLS.get(tool) or tool.removeprefix("mcp:")
            target = _node(conn, "tool", tool, {"label": label, "mcp": tool.startswith("mcp:")})
            # The last use is enough to know whether a load came before some use.
            _link(conn, scope, node, target, "used", "recorded", uses[0][0], max(u[0] for u in uses), count=len(uses))
