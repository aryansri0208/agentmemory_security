"""Read the graph. This is the interface for a frontend.

All text in the result comes from memories, pages and files, so treat it as
untrusted: show it as plain text, never as HTML.
"""
import json
import time
from collections import defaultdict

from .store import get_meta
from .trace import Graph


def status(conn):
    one = lambda sql: conn.execute(sql).fetchone()[0]
    applied = int(get_meta(conn, "applied", 0))
    return {
        "events": one("SELECT count(*) FROM events"),
        "pending": conn.execute("SELECT count(*) FROM events WHERE id > ?", (applied,)).fetchone()[0],
        "memories": one("SELECT count(*) FROM nodes WHERE kind = 'memory'"),
        "links": one("SELECT count(*) FROM links"),
        "folders": one("SELECT count(*) FROM meta WHERE key LIKE 'baseline:%'"),
    }


def load_graph(conn, project=None):
    """The whole graph as plain data. `project` limits memories and sessions to one project."""
    conn.execute("BEGIN")  # one consistent snapshot, even while hooks are writing
    try:
        trust = Graph(conn).trust()
        nodes = {}
        for r in conn.execute("SELECT n.*, v.text FROM nodes n LEFT JOIN memory_versions v"
                              " ON v.id = json_extract(n.data, '$.version_id')"):
            data = json.loads(r["data"])
            label = data.pop("label", r["key"])
            node = {"id": r["id"], "kind": r["kind"], "label": label, "trust": trust.get(r["id"])}
            if r["kind"] == "memory":
                node["text"] = r["text"] or ""
            nodes[r["id"]] = {**node, "data": data}
        if project is not None:
            nodes = {i: n for i, n in nodes.items() if n["kind"] not in ("memory", "session")
                     or project in (n["data"].get("projects") or [n["data"].get("project")])}
        links = defaultdict(lambda: {"count": 0, "times": []})
        for r in conn.execute("SELECT * FROM links ORDER BY t_from, t_to"):
            if r["src"] in nodes and r["dst"] in nodes:
                link = links[r["src"], r["dst"], r["kind"], r["evidence"], r["background"]]
                link["count"] += r["count"]
                link["times"].append([r["t_from"], r["t_to"]])
        if project is not None:
            used = {i for key in links for i in key[:2]}
            nodes = {i: n for i, n in nodes.items() if n["kind"] == "memory" or i in used}
        return {
            "schema": 1, "generated": time.time(), "status": status(conn),
            "origin": get_meta(conn, "origin", "claude_code"),
            "nodes": list(nodes.values()),
            "links": [{"source": s, "target": t, "kind": k, "evidence": e, "background": b, **link}
                      for (s, t, k, e, b), link in links.items()],
        }
    finally:
        conn.execute("COMMIT")


def trace(conn, node):
    """What could have shaped `node`, and what it could have affected, respecting time."""
    graph = Graph(conn)
    if node not in graph.kinds:
        raise KeyError(node)
    before, after, edges = graph.trace(node)
    links = sorted({(e.src, e.dst, e.kind, e.evidence, e.background) for e in edges})
    return {"node": node, "from": sorted(before), "to": sorted(after),
            "links": [dict(zip(("source", "target", "kind", "evidence", "background"), key)) for key in links]}
