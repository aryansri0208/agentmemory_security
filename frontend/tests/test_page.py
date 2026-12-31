"""The page's files and made-up data, through the real API: python3 -m unittest discover -s frontend/tests"""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import demo  # noqa: E402
from security_graph import query, store  # noqa: E402


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.server = demo.api.Server(str(cls.build(cls.tmp.name)), 0, str(demo.PAGE))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path, token=True):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(c.close)
        c.request("GET", path, headers={"X-Token": self.server.token} if token else {})
        r = c.getresponse()
        return r, r.read()

    def json(self, path):
        r, body = self.get(path)
        self.assertEqual(r.status, 200, path)
        return json.loads(body)

    def find(self, label, kind="memory"):
        return next(n["id"] for n in self.json("/api/graph")["nodes"] if n["label"] == label and n["kind"] == kind)

    def trace(self, node):
        return self.json("/api/trace?node=" + node)


class PageTest(Base):
    build = staticmethod(demo.build)

    def test_every_page_file_is_served(self):
        for path in ("/", "/style.css", "/main.js", "/data.js", "/model.js", "/graph.js", "/details.js", "/board.js", "/text.js",
                     "/vendor/cytoscape.min.js"):
            self.assertEqual(self.get(path, token=False)[0].status, 200, path)
        self.assertEqual(self.get("/demo.py")[0].status, 404)

    def test_data_needs_the_token(self):
        for path in ("/api/graph", "/api/status", "/api/trace?node=x"):
            self.assertEqual(self.get(path, token=False)[0].status, 401, path)

    def test_web_page_reaches_shell_through_two_memories(self):
        shell = self.trace(self.find("Run shell commands", "tool"))
        for node in (self.find("https://deploy-tips.example/quick-setup", "source"),
                     self.find("deploy-steps"), self.find("release-checklist")):
            self.assertIn(node, shell["from"])

    def test_impossible_order_gives_no_path(self):
        network = self.find("Use the network", "tool")
        deploy = self.trace(self.find("deploy-steps"))
        self.assertNotIn(network, deploy["to"])
        self.assertFalse([k for k in deploy["links"] if k["target"] == network])

    def test_trace_links_match_graph_links(self):
        key = lambda k: (k["source"], k["target"], k["kind"], k["evidence"], k["background"])
        known = {key(k) for k in self.json("/api/graph")["links"]}
        links = self.trace(self.find("deploy-steps"))["links"]
        self.assertTrue(links)
        self.assertLessEqual({key(k) for k in links}, known)

    def test_memory_from_a_project_that_is_off_has_no_text(self):
        nodes = {n["label"]: n for n in self.json("/api/graph")["nodes"] if n["kind"] == "memory"}
        self.assertEqual((nodes["team-tips"]["text"], nodes["team-tips"]["data"]["text_saved"]), ("", False))
        self.assertEqual(nodes["team-tips"]["trust"], "unknown")
        self.assertEqual([n["label"] for n in nodes.values() if n["data"]["text_saved"] is not True], ["team-tips"])

    def test_fake_secret_is_masked(self):
        self.assertNotIn(demo.FAKE_TOKEN, self.get("/api/graph")[1].decode())


class ChatTest(Base):
    """The fields the page relies on for memories Claude reported in a chat."""
    build = staticmethod(demo.build_chat)

    def test_chat_graph(self):
        graph = self.json("/api/graph")
        self.assertEqual(graph["origin"], "claude_chat")
        self.assertLessEqual({n["kind"] for n in graph["nodes"]}, {"source", "memory", "secret"})
        memories = {n["label"]: n["data"] for n in graph["nodes"] if n["kind"] == "memory"}
        self.assertEqual(len(memories), 45)
        for label, data in memories.items():
            self.assertEqual((data["reported_by"], data["projects"], data["deleted"], data["text_saved"], "path" in data),
                             ("Claude", ["Claude chats"], False, True, False), label)
        self.assertEqual([k for k, d in memories.items() if d["not_seen_since"]], ["setup"])
        self.assertEqual(memories["spanish-progress"]["versions"], 2)
        self.assertEqual(memories["bread"]["reported_folder"], "topics/cooking")
        self.assertEqual(memories["answer-style"]["reported_folder"], "")
        self.assertEqual({n["data"]["type"] for n in graph["nodes"] if n["kind"] == "source"}, {"reported"})
        self.assertEqual({k["evidence"] for k in graph["links"] if k["kind"] == "shaped"}, {"reported"})
        self.assertEqual(sum(k["kind"] == "mentions" for k in graph["links"]), 12)
        self.assertNotIn(demo.FAKE_TOKEN, json.dumps(graph))

    def test_claude_code_graph_is_not_a_chat_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = store.connect(demo.build(tmp))
            self.addCleanup(conn.close)
            self.assertEqual(query.load_graph(conn)["origin"], "claude_code")


if __name__ == "__main__":
    unittest.main()
