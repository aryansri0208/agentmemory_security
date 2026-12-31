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


class PageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.server = demo.api.Server(str(demo.build(cls.tmp.name)), 0, str(demo.PAGE))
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

    def test_every_page_file_is_served(self):
        for path in ("/", "/style.css", "/main.js", "/data.js", "/model.js", "/graph.js", "/details.js",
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


if __name__ == "__main__":
    unittest.main()
