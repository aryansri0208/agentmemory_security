"""API tests over real local requests. All data is made up."""
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from security_graph import query, store, sync, update
from security_graph.api import Server
from security_graph.events import Event


class ApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.db = self.dir / "graph.db"
        self.static = self.dir / "site"
        self.static.mkdir()
        (self.static / "index.html").write_text("<p>page</p>")
        (self.static / "app.js").write_text("1")
        self.server = Server(self.db, 0, self.static)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def fill(self):
        memory = self.dir / "note.md"
        memory.write_text("<script>alert(1)</script> password: hunter2")
        conn = store.connect(self.db)
        with store.transaction(conn):
            store.add_event(conn, Event(1, "context_start", project="p", session_id="s", data={"source": "startup"}))
            store.add_event(conn, Event(2, "source_read", "https://x.example/a", "p", "s", data={"type": "web"}))
            sync.record_write(conn, Event(3, "memory_write", str(memory), "p", "s", data={"via": "tool"}))
        update.update(conn)
        expected = query.load_graph(conn)
        conn.close()
        return expected

    def ask(self, path, method="GET", host=None, token=True, **headers):
        """`token` is True for the real one, None for none, or a value to send."""
        if token is not None:
            headers["X_Token"] = self.server.token if token is True else token
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest(method, path, skip_host=True)
        for name, value in {"Host": host or f"127.0.0.1:{self.port}", **headers}.items():
            c.putheader(name.replace("_", "-"), value)
        c.endheaders()
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body, r.headers

    def json(self, path):
        code, body, headers = self.ask(path)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        return code, json.loads(body)

    def test_same_data_as_the_command_line(self):
        expected = self.fill()
        code, graph = self.json("/api/graph")
        self.assertEqual(code, 200)
        self.assertEqual({**graph, "generated": 0}, {**expected, "generated": 0})
        self.assertNotIn("hunter2", json.dumps(graph))
        node = next(n["id"] for n in graph["nodes"] if n["kind"] == "memory")
        conn = store.connect_read_only(self.db)
        self.assertEqual(self.json("/api/trace?node=" + node), (200, query.trace(conn, node)))
        self.assertEqual(self.json("/api/status"), (200, query.status(conn)))
        conn.close()
        self.assertEqual([n["kind"] for n in self.json("/api/graph?project=none")[1]["nodes"]], [])

    def test_errors(self):
        self.assertEqual(self.json("/api/graph"), (503, {"error": "no graph yet"}))
        self.assertFalse(self.db.exists())
        self.fill()
        self.assertEqual(self.json("/api/trace")[0], 400)
        self.assertEqual(self.json("/api/trace?node=nope")[0], 404)
        self.assertEqual(self.json("/api/nope")[0], 404)
        self.db.write_bytes(b"broken" * 1000)
        for extra in self.dir.glob("graph.db-*"):
            extra.unlink()
        self.assertEqual(self.json("/api/graph"), (500, {"error": "could not read the graph"}))

    def test_other_sites_are_refused(self):
        self.fill()
        here = f"127.0.0.1:{self.port}"
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1", f"127.0.0.1:{self.port + 1}"):
            self.assertEqual(self.ask("/api/graph", host=host)[0], 403, host)
        for origin in ("https://evil.example", "null", f"https://{here}", f"http://localhost:{self.port + 1}"):
            self.assertEqual(self.ask("/api/graph", Origin=origin)[0], 403, origin)
        for site in ("cross-site", "same-site"):
            self.assertEqual(self.ask("/api/graph", Sec_Fetch_Site=site)[0], 403, site)
        self.assertEqual(self.ask("/api/graph", Origin=f"http://{here}", Sec_Fetch_Site="same-origin")[0], 200)
        self.assertEqual(self.ask("/api/graph", host=f"localhost:{self.port}")[0], 200)
        headers = self.ask("/api/graph")[2]
        self.assertIsNone(headers["Access-Control-Allow-Origin"])
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")

    def test_api_needs_the_token(self):
        self.fill()
        real = self.server.token
        for path in ("/api/graph", "/api/status", "/api/trace", "/api/trace?node=nope", "/api/nope",
                     "/api/graph?token=" + real, "/api/graph?X-Token=" + real):
            for token in (None, "", "wrong", real[:-1], real + "x", real.swapcase(), "\u00e9"):
                code, body, _ = self.ask(path, token=token)
                self.assertEqual((code, json.loads(body)), (401, {"error": "token required"}), (path, token))
        self.assertEqual(self.ask("/api/graph")[0], 200)

    def test_two_token_headers_are_refused(self):
        self.fill()
        self.assertEqual(self.ask("/api/status", x_token="wrong")[0], 401)

    def test_other_sites_are_refused_before_the_token_is_checked(self):
        self.fill()
        for token in (None, True):
            self.assertEqual(self.ask("/api/graph", token=token, Origin="https://evil.example")[0], 403)
            self.assertEqual(self.ask("/api/graph", token=token, host="evil.example")[0], 403)

    def test_page_files_need_no_token_and_do_not_contain_it(self):
        for path in ("/", "/app.js"):
            code, body, headers = self.ask(path, token=None)
            self.assertEqual(code, 200)
            self.assertNotIn(self.server.token, body.decode() + str(headers))

    def test_each_server_has_its_own_token(self):
        other = Server(self.db)
        self.addCleanup(other.server_close)
        self.assertNotEqual(other.token, self.server.token)
        self.assertGreaterEqual(len(other.token), 43)
        self.assertEqual(other.url, f"http://127.0.0.1:{other.server_port}/#token={other.token}")

    def test_links_from_other_sites_open_only_the_page(self):
        self.fill()
        link = {"Sec_Fetch_Site": "cross-site", "Sec_Fetch_Mode": "navigate", "Sec_Fetch_Dest": "document"}
        self.assertEqual(self.ask("/", **link)[0], 200)
        self.assertEqual(self.ask("/api/graph", **link)[0], 403)
        self.assertEqual(self.ask("/", host="evil.example", **link)[0], 403)
        self.assertEqual(self.ask("/", Origin="https://evil.example", **link)[0], 403)
        for change in ({"Sec_Fetch_Dest": "iframe"}, {"Sec_Fetch_Mode": "no-cors", "Sec_Fetch_Dest": "script"}):
            self.assertEqual(self.ask("/", **{**link, **change})[0], 403, change)

    def test_only_listens_on_this_computer(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_nothing_can_be_changed(self):
        self.fill()
        before = self.db.read_bytes()
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"):
            self.assertEqual(self.ask("/api/graph", method)[0], 405)
        self.json("/api/graph")
        self.assertEqual(self.db.read_bytes(), before)
        conn = store.connect_read_only(self.db)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("DELETE FROM events")
        conn.close()

    def test_reads_while_a_hook_is_writing(self):
        self.fill()
        conn = store.connect(self.db)
        conn.execute("BEGIN IMMEDIATE")
        store.add_event(conn, Event(9, "user_prompt", session_id="s"))
        self.assertEqual(self.json("/api/status")[1]["events"], 3)
        conn.execute("COMMIT")
        self.assertEqual(self.json("/api/status")[1]["events"], 4)
        conn.close()

    def test_frontend_files(self):
        self.assertEqual(self.ask("/")[1], b"<p>page</p>")
        code, body, headers = self.ask("/app.js")
        self.assertEqual((code, body), (200, b"1"))
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        (self.dir / "private.html").write_text("private")
        (self.static / ".hidden.html").write_text("private")
        os.symlink(self.dir / "private.html", self.static / "link.html")
        for path in ("/../private.html", "/%2e%2e/private.html", "/..%2fprivate.html", "/.hidden.html", "/link.html",
                     "//private.html", "/missing.html", str(self.dir / "private.html")):
            self.assertEqual(self.ask(path)[0], 404, path)


if __name__ == "__main__":
    unittest.main()
