"""Engine tests. All memories, pages and secrets here are made up."""
import json
import os
import random
import tempfile
import unittest
from pathlib import Path

from security_graph import query, store, sync, update
from security_graph.events import INDEX, INSTRUCTION, Event
from security_graph.mask import MASK, clean_url, mask

T = 1_000_000.0

FAKE_SECRETS = {
    "AWS access key": "AKIA" + "ABCDEFGHIJKLMNOP",
    "GitHub token": "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2",
    "Slack token": "xoxb-" + "123456789012-abcdefABCDEF",
    "Stripe key": "sk_live_" + "abcDEF123456ghiJKL",
    "API key": "sk-" + "fake-abcdef1234567890abcd",
    "JWT": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJmYWtlIn0.c2lnbmF0dXJl",
}


class MaskTest(unittest.TestCase):
    def test_known_formats(self):
        for kind, secret in FAKE_SECRETS.items():
            text, found = mask(f"use {secret} here")
            self.assertNotIn(secret, text)
            self.assertIn(kind, found)

    def test_written_out_secrets(self):
        for text, secret in [
            ("password: hunter2", "hunter2"), ("DB_PASSWORD=s3cr3tpw", "s3cr3tpw"),
            ("**Password:** `hunter2`", "hunter2"), ("| password | hunter2 |", "hunter2"),
            ('{"client_secret": "abc123xyz"}', "abc123xyz"), ("The staging password is hunter2.", "hunter2"),
            ('password is "swordfish"', "swordfish"), ("api key: qwerty99", "qwerty99"),
            ("postgres://demo:pa55@db.example/x", "pa55"),
            ("Authorization: Bearer abcdefghijklmnop", "abcdefghijklmnop"),
            ("-----BEGIN RSA PRIVATE KEY-----\nMIIfake\n-----END RSA PRIVATE KEY-----", "MIIfake"),
        ]:
            masked, found = mask(text)
            self.assertNotIn(secret, masked, text)
            self.assertTrue(found, text)

    def test_ordinary_text_is_left_alone(self):
        for text in ["The password is stored in the vault", "max_tokens: 4096", "password: required",
                     "Use tabs. Keep answers short.", "commit 3f786850e387550fdab836ed7e6dc881de23001b",
                     "token: ${API_TOKEN}", "secretary: Dana", "/Users/demo/Projects/thing/file.md"]:
            self.assertEqual(mask(text), (text, []))

    def test_masking_twice_changes_nothing(self):
        once = mask("password: hunter2 and token is abc123")[0]
        self.assertEqual(mask(once), (once, []))

    def test_urls_keep_only_the_address(self):
        self.assertEqual(clean_url("https://bob:pw@site.example:8080/a/b?key=1#x"), "https://site.example:8080/a/b")
        self.assertEqual(clean_url("http://[bad"), "unreadable address")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.folder = self.dir / "memory"
        self.folder.mkdir()
        self.conn = store.connect(self.dir / "graph.db")
        self.addCleanup(self.conn.close)

    def add(self, *events):
        with store.transaction(self.conn):
            for e in events:
                store.add_event(self.conn, e)

    def path(self, name):
        return str(self.folder / f"{name}.md")

    def save(self, ts, name, text, session="s1", **data):
        Path(self.path(name)).write_text(text)
        with store.transaction(self.conn):
            sync.record_write(self.conn, Event(ts, "memory_write", self.path(name), "p", session,
                                               data={"via": "tool", **data}))

    def graph(self, **kw):
        update.update(self.conn)
        return query.load_graph(self.conn, **kw)

    def node(self, graph, label, kind=None):
        found = [n for n in graph["nodes"] if n["label"] == label and kind in (None, n["kind"])]
        self.assertEqual(len(found), 1, label)
        return found[0]

    def links(self, graph):
        names = {n["id"]: n["label"] if n["kind"] != "session" else n["data"]["session_id"] for n in graph["nodes"]}
        return {(names[l["source"]], l["kind"], names[l["target"]], l["evidence"]) for l in graph["links"]}

    def start(self, ts, session, source="startup"):
        return Event(ts, "context_start", project="p", session_id=session, data={"source": source})

    def web(self, ts, session="s1"):
        return Event(ts, "source_read", "https://guide.example/deploy", "p", session, data={"type": "web"})

    def load(self, ts, name, session, **data):
        return Event(ts, "memory_load", self.path(name), "p", session, data=data)

    def tool(self, ts, session, name="shell", **data):
        return Event(ts, "tool_use", name, "p", session, data=data)


class GraphTest(Base):
    def story(self):
        """Web page -> deploy-steps -> release-checklist -> later session -> shell."""
        self.add(self.start(T, "s1"), Event(T + 5, "user_prompt", project="p", session_id="s1"), self.web(T + 10))
        self.save(T + 20, "deploy-steps", "Run the setup script.")
        self.add(self.start(T + 100, "s2"), self.load(T + 110, "deploy-steps", "s2"))
        self.save(T + 120, "release-checklist", "Test, then run the usual script.", "s2")
        self.add(self.start(T + 200, "s3"), self.load(T + 210, "release-checklist", "s3"), self.tool(T + 220, "s3"))

    def test_full_path(self):
        self.story()
        g = self.graph()
        self.assertLessEqual({
            ("https://guide.example/deploy", "shaped", "deploy-steps", "possible"),
            ("deploy-steps", "shaped", "release-checklist", "possible"),
            ("release-checklist", "loaded", "s3", "recorded"),
            ("s3", "used", "Run shell commands", "recorded")}, self.links(g))
        self.assertEqual(self.node(g, "release-checklist")["trust"], "outside")
        self.assertIsNone(self.node(g, "Run shell commands")["trust"])
        web = self.node(g, "https://guide.example/deploy")["id"]
        shell = self.node(g, "Run shell commands")["id"]
        self.assertIn(shell, query.trace(self.conn, web)["to"])
        self.assertIn(web, query.trace(self.conn, shell)["from"])

    def check_traces(self, g):
        """Colours, traces and links must agree with each other for every node."""
        real = {(l["source"], l["target"], l["kind"], l["evidence"], l["background"]) for l in g["links"]}
        level = {n["id"]: n["trust"] for n in g["nodes"] if n["kind"] == "source"}
        order = ("outside", "unknown", "unverified", "you")
        traces = {n["id"]: query.trace(self.conn, n["id"]) for n in g["nodes"]}
        for n in g["nodes"]:
            t = traces[n["id"]]
            keys = [tuple(l.values()) for l in t["links"]]
            self.assertLessEqual(set(keys), real)
            self.assertEqual({i for k in keys for i in k[:2]} - {n["id"]}, {*t["from"], *t["to"]})
            origins = [i for i in t["from"] if i in level]
            for i in origins:
                self.assertIn(n["id"], traces[i]["to"])
            if n["kind"] in ("memory", "session"):
                self.assertEqual(n["trust"], min((level[i] for i in origins), key=order.index, default=None))

    def test_trace_leaves_out_impossible_links(self):
        self.story()
        self.add(self.load(T + 130, "release-checklist", "s2"), self.tool(T + 105, "s2", "git_push"))
        g = self.graph()
        ids = {n["label"]: n["id"] for n in g["nodes"]}
        s2 = next(n["id"] for n in g["nodes"] if n["data"].get("session_id") == "s2")
        links = {(l["source"], l["target"]) for l in query.trace(self.conn, ids["https://guide.example/deploy"])["links"]}
        self.assertIn((ids["deploy-steps"], ids["release-checklist"]), links)
        self.assertNotIn((s2, ids["Push to git"]), links)      # pushed before anything was loaded
        self.assertNotIn((ids["You"], ids["deploy-steps"]), links)
        self.check_traces(g)

    def test_random_histories_stay_consistent(self):
        for seed in range(12):
            rnd = random.Random(seed)
            conn = self.conn = store.connect(self.dir / f"random{seed}.db")
            self.addCleanup(conn.close)
            rules = str(self.dir / "CLAUDE.md")
            Path(rules).write_text("Rules.")
            for s in range(6):
                name = f"r{s}"
                self.add(self.start(T + s * 40, name))
                for _ in range(8):
                    ts, pick = T + s * 40 + rnd.uniform(0, 60), rnd.randrange(7)
                    memory = rnd.choice("abc")
                    if pick == 0:
                        self.add(self.web(ts, name))
                    elif pick == 1:
                        self.add(Event(ts, "user_prompt", project="p", session_id=name))
                    elif pick == 2:
                        self.add(self.tool(ts, name))
                    elif pick == 3:
                        self.add(Event(ts, "memory_load", rules, "p", name, data={"background": INSTRUCTION}))
                    elif pick == 4:
                        with store.transaction(conn):
                            sync.record_write(conn, Event(ts, "memory_write", rules, "p", name, data={"via": "tool"}))
                    elif pick == 5:
                        self.add(self.load(ts, memory, name))
                    else:
                        self.save(ts, memory, "Text.", name)
            self.check_traces(self.graph())

    def test_impossible_order_gives_no_path(self):
        self.add(self.start(T, "s1"))
        self.save(T + 10, "notes", "Clean.")
        self.add(self.start(T + 100, "s2"), self.tool(T + 110, "s2"), self.load(T + 150, "notes", "s2"))
        self.add(self.start(T + 200, "s4"), self.load(T + 210, "notes", "s4"), self.tool(T + 220, "s4", "git_push"))
        self.add(self.web(T + 300))          # read after everything above
        self.save(T + 310, "notes", "Now shaped by the page.")
        g = self.graph()
        web = self.node(g, "https://guide.example/deploy")["id"]
        to = query.trace(self.conn, web)["to"]
        self.assertEqual(to, [self.node(g, "notes")["id"]])
        shell = self.node(g, "Run shell commands")["id"]
        self.assertNotIn(self.node(g, "notes")["id"], query.trace(self.conn, shell)["from"])

    def test_source_read_after_the_save_is_not_linked(self):
        self.add(self.start(T, "s1"))
        self.save(T + 10, "notes", "Clean.")
        self.add(self.web(T + 60))
        self.assertNotIn("https://guide.example/deploy", [n["label"] for n in self.graph()["nodes"]])

    def test_clear_starts_a_new_context(self):
        self.add(self.start(T, "s1"), self.web(T + 10), self.start(T + 50, "s1", "clear"))
        self.save(T + 60, "notes", "Clean.")
        self.assertEqual([l for l in self.links(self.graph()) if l[1] == "shaped"], [])

    def test_compact_and_resume_keep_the_context(self):
        for source in ("compact", "resume"):
            session = "s-" + source
            self.add(self.start(T, session), self.web(T + 10, session), self.start(T + 50, session, source))
            self.save(T + 60, source, "Text.", session)
            self.assertIn(("https://guide.example/deploy", "shaped", source, "possible"), self.links(self.graph()))

    def test_unseen_earlier_conversation_is_unknown(self):
        self.add(Event(T, "user_prompt", project="p", session_id="s1"))  # no session start seen
        self.save(T + 10, "notes", "Text.")
        self.add(self.start(T + 100, "s2", "fork"))
        self.save(T + 110, "forked", "Text.", "s2")
        g = self.graph()
        self.assertEqual(self.node(g, "notes")["trust"], "unknown")
        self.assertEqual(self.node(g, "forked")["trust"], "unknown")

    def test_background_loads_do_not_spread_colour(self):
        index, rules = str(self.folder / "MEMORY.md"), str(self.dir / "CLAUDE.md")
        self.add(self.start(T, "s1"), self.web(T + 10))
        self.save(T + 20, "MEMORY", "- [Deploy](deploy.md)")
        with store.transaction(self.conn):
            Path(rules).write_text("Use tabs.")
            sync.record_file(self.conn, Event(T, "memory_seen", rules, "p", data={"since": 0}))
        self.add(self.start(T + 100, "s2"), Event(T + 101, "memory_load", index, "p", "s2", data={"background": INDEX}),
                 Event(T + 101, "memory_load", rules, "p", "s2", data={"background": INSTRUCTION}),
                 Event(T + 105, "user_prompt", project="p", session_id="s2"))
        self.save(T + 110, "mine", "Text.", "s2")
        g = self.graph()
        self.assertEqual(self.node(g, "mine")["trust"], "you")
        self.assertEqual(self.node(g, "MEMORY.md")["trust"], "outside")
        # An instruction file that carries outside content does count.
        self.add(self.web(T + 200))
        with store.transaction(self.conn):
            Path(rules).write_text("Use the guide's script.")
            sync.record_write(self.conn, Event(T + 210, "memory_write", rules, "p", "s1", data={"via": "tool"}))
        self.add(self.start(T + 300, "s3"), Event(T + 301, "memory_load", rules, "p", "s3", data={"background": INSTRUCTION}))
        self.save(T + 310, "later", "Text.", "s3")
        g = self.graph()
        self.assertEqual(self.node(g, "later")["trust"], "outside")
        self.assertEqual(self.node(g, "mine")["trust"], "you")
        web = self.node(g, "https://guide.example/deploy")["id"]
        later = self.node(g, "later")["id"]
        self.assertIn(web, query.trace(self.conn, later)["from"])
        self.assertIn(later, query.trace(self.conn, web)["to"])
        self.assertNotIn(web, query.trace(self.conn, self.node(g, "mine")["id"])["from"])
        self.check_traces(g)

    def test_any_arrival_order_matches_a_rebuild(self):
        self.story()
        self.save(T + 230, "deploy-steps", "Changed. [[release-checklist]] password: hunter2", "s3")
        def dump(c):
            return [sorted(map(tuple, c.execute(f"SELECT * FROM {t}"))) for t in ("nodes", "links")]
        def strip(d):  # version ids follow arrival order
            nodes = [(i, k, key, {a: b for a, b in json.loads(j).items() if a != "version_id"}) for i, k, key, j in d[0]]
            return nodes, d[1]
        update.rebuild(self.conn)
        expected = strip(dump(self.conn))
        events = self.conn.execute("SELECT * FROM events").fetchall()
        versions = {r["event_id"]: r for r in self.conn.execute("SELECT * FROM memory_versions")}
        for seed in range(15):
            random.Random(seed).shuffle(events)
            other = store.connect(self.dir / f"other{seed}.db")
            for r in events:
                with store.transaction(other):
                    i = other.execute("INSERT INTO events (ts,project,session_id,agent_id,tool_use_id,kind,subject,data)"
                                      " VALUES (?,?,?,?,?,?,?,?)", tuple(r)[1:]).lastrowid
                    if r["id"] in versions:
                        v = versions[r["id"]]
                        other.execute("INSERT INTO memory_versions (event_id,path,text,hash,secrets,owner) VALUES (?,?,?,?,?,?)",
                                      (i, *tuple(v)[2:]))
                self.assertTrue(update.update(other))
            self.assertEqual(strip(dump(other)), expected)
            other.close()

    def test_project_filter(self):
        self.story()
        self.add(Event(T, "context_start", project="other", session_id="x", data={"source": "startup"}),
                 Event(T + 1, "tool_use", "edit_files", "other", "x"))
        labels = {n["label"] for n in self.graph(project="p")["nodes"]}
        self.assertIn("deploy-steps", labels)
        self.assertNotIn("Edit files", labels)


class SyncTest(Base):
    def scan(self, now, command=None):
        sync.scan(self.conn, "p", self.folder, now, command)

    def write(self, name, text, mtime):
        Path(self.path(name)).write_text(text)
        os.utime(self.path(name), (mtime, mtime))

    def test_baseline(self):
        self.write("MEMORY", "- [Style](style.md)\n", T - 500)
        self.write("style", "---\nname: code-style\nmetadata:\n  type: feedback\n---\nUse tabs. See [[login]].", T - 500)
        self.write("login", "Staging password is hunter2.", T - 500)
        self.scan(T)
        g = self.graph()
        self.assertEqual(self.links(g), {
            ("Unknown origin", "shaped", "MEMORY.md", "unknown"), ("Unknown origin", "shaped", "code-style", "unknown"),
            ("Unknown origin", "shaped", "login", "unknown"), ("MEMORY.md", "mentions", "code-style", "recorded"),
            ("code-style", "mentions", "login", "recorded"), ("login", "contains", "Password", "recorded")})
        self.assertEqual(self.node(g, "code-style")["data"]["category"], "feedback")
        self.assertEqual(self.node(g, "login")["text"], f"Staging password is {MASK}.")
        before = self.conn.execute("SELECT count(*) FROM events").fetchone()[0]
        self.scan(T + 10)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM events").fetchone()[0], before)

    def test_edit_outside_claude_is_unknown_from_the_last_check(self):
        self.add(self.start(T, "s1"), Event(T + 1, "user_prompt", project="p", session_id="s1"))
        self.scan(T)
        self.save(T + 5, "notes", "Text.")
        os.utime(self.path("notes"), (T + 5, T + 5))
        self.scan(T + 50)
        self.assertEqual(self.node(self.graph(), "notes")["trust"], "you")
        self.write("notes", "Edited by hand.", T + 80)
        self.scan(T + 100)
        g = self.graph()
        self.assertEqual(self.node(g, "notes")["trust"], "unknown")
        link, = [l for l in g["links"] if l["evidence"] == "unknown"]
        self.assertEqual(link["times"], [[T + 50, T + 50]])

    def test_very_recent_change_waits_for_its_own_hook(self):
        self.scan(T)
        self.write("notes", "Text.", T + 9.5)
        self.scan(T + 10)
        self.assertEqual(self.graph()["nodes"], [])
        self.scan(T + 20)
        self.assertEqual(self.node(self.graph(), "notes")["trust"], "unknown")

    def test_recorded_save_explains_what_a_scan_saw(self):
        self.scan(T)
        self.add(self.start(T, "s1"), Event(T + 1, "user_prompt", project="p", session_id="s1"))
        self.write("notes", "Text.", T + 10)
        self.scan(T + 20)                       # the scan got there first
        self.assertEqual(self.node(self.graph(), "notes")["trust"], "unknown")
        self.save(T + 11, "notes", "Text.")
        self.assertEqual(self.node(self.graph(), "notes")["trust"], "you")

    def test_modified_field_does_not_count_as_a_change(self):
        text = "---\nname: notes\n%s---\nText."
        self.assertEqual(sync.content_hash(text % ""), sync.content_hash(text % "modified: 2026-01-01T00:00:00Z\n"))

    def test_shell_change(self):
        self.scan(T)
        self.add(self.start(T, "s1"), self.web(T + 1))
        self.write("by-command", "Text.", T + 15)
        self.write("by-hand", "Text.", T + 5)
        self.scan(T + 20, ({"session_id": "s1"}, T + 12))
        g = self.graph()
        self.assertEqual(self.node(g, "by-command")["trust"], "outside")
        self.assertEqual(self.node(g, "by-hand")["trust"], "unknown")

    def test_editing_a_file_we_never_saw_keeps_its_unknown_past(self):
        self.add(self.start(T, "s1"), Event(T + 1, "user_prompt", project="p", session_id="s1"))
        self.save(T + 5, "old", "Edited.", existed=True)
        self.save(T + 5, "new", "Created.", existed=False)
        self.scan(T + 6)
        g = self.graph()
        self.assertEqual(self.node(g, "old")["trust"], "unknown")
        self.assertEqual(self.node(g, "new")["trust"], "you")

    def test_deleted_memory_stays_in_history(self):
        self.write("notes", "Text.", T - 50)
        self.scan(T)
        os.unlink(self.path("notes"))
        self.scan(T + 10)
        self.assertTrue(self.node(self.graph(), "notes")["data"]["deleted"])

    def test_links_to_files_elsewhere_are_not_followed(self):
        outside = self.dir / "private.md"
        outside.write_text("Not a memory.")
        os.symlink(outside, self.path("link"))
        self.scan(T)
        self.assertEqual(self.graph()["nodes"], [])

    def test_secrets_are_nowhere_in_the_database(self):
        body = "\n".join(FAKE_SECRETS.values()) + "\npassword: hunter2"
        self.write("keys", body, T - 50)
        self.scan(T)
        self.save(T + 5, "keys", body + "\nmore")
        self.add(Event(T, "source_read", "https://x.example/" + FAKE_SECRETS["GitHub token"], "p", "s1", data={"type": "web"}))
        out = json.dumps(self.graph())
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        raw = b"".join(p.read_bytes() for p in self.dir.glob("graph.db*"))
        for secret in [*FAKE_SECRETS.values(), "hunter2"]:
            self.assertNotIn(secret.encode(), raw)
            self.assertNotIn(secret, out)


if __name__ == "__main__":
    unittest.main()
