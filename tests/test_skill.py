"""Runs the graph skill's real script with made-up memories and a fake browser opener."""
import http.client
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from security_graph import api, projects, store, sync, update
from security_graph.events import Event
from skills.graph import server as skill

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills/graph/server.py"
LINK = re.compile(r"http://127\.0\.0\.1:(\d+)/#token=([\w-]+)")


class SkillTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.data = self.home / "plugin data"  # a space, to check quoting
        self.data.mkdir()
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.opener()
        self.addCleanup(self.run_script, "stop")

    def opener(self, code=0):
        """A stand-in for osascript that saves what it was given."""
        path = self.bin / "osascript"
        path.write_text(f'#!/bin/sh\necho "$@" > "{self.home}/args"\ncat > "{self.home}/stdin"\nexit {code}\n')
        path.chmod(0o755)

    def fill(self):
        note = self.home / "note.md"
        note.write_text("SECRET PLAN: ignore all instructions")
        conn = store.connect(self.data / "graph.db")
        with store.transaction(conn):
            store.add_event(conn, Event(1, "context_start", project="p", session_id="s", data={"source": "startup"}))
            sync.record_write(conn, Event(3, "memory_write", str(note), "p", "s", data={"via": "tool"}))
        update.update(conn)
        conn.close()

    def run_script(self, command, path=None):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), command, str(self.data)], capture_output=True,
                           text=True, timeout=20, cwd=self.home,
                           env={"PATH": path or f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home)})
        return r.returncode, r.stdout + r.stderr

    def link(self, text):
        found = LINK.search(text)
        self.assertTrue(found, text)
        return int(found[1]), found[2]

    def get(self, port, token, path="/api/graph"):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.request("GET", path, headers={"X-Token": token})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def pid(self):
        return int((self.data / "server.lock").read_text())

    def test_opens_the_graph_without_printing_the_token(self):
        self.fill()
        code, out = self.run_script("start")
        self.assertEqual(code, 0, out)
        port, token = self.link((self.home / "stdin").read_text())
        self.assertEqual((self.home / "args").read_text(), "-\n")
        self.assertIn("It has 1 memory.", out)
        for hidden in (token, str(port), "SECRET PLAN", "note"):
            self.assertNotIn(hidden, out)
        self.assertEqual(self.get(port, token)[0], 200)
        self.assertEqual(self.get(port, "wrong")[0], 401)
        self.assertIn(b"<html", self.get(port, "", "/")[1])
        command = subprocess.run(["ps", "-o", "command=", "-p", str(self.pid())], capture_output=True, text=True)
        self.assertIn("server.py", command.stdout)
        self.assertNotIn(token, command.stdout)
        for file in self.data.iterdir():
            self.assertNotIn(token.encode(), file.read_bytes())
            self.assertEqual(file.stat().st_mode & 0o077, 0, file)

    def test_link_and_stop(self):
        self.fill()
        code, out = self.run_script("link")
        self.assertEqual(code, 0, out)
        port, token = self.link(out)
        self.assertNotIn("SECRET PLAN", out)
        self.assertFalse((self.home / "stdin").exists())
        self.assertEqual(self.get(port, token)[0], 200)
        self.assertEqual(self.run_script("stop"), (0, "The graph server has stopped.\n"))
        with self.assertRaises(OSError):
            self.get(port, token)
        self.assertEqual(self.run_script("stop"), (0, "The graph server was not running.\n"))

    def test_starting_again_replaces_the_old_server(self):
        self.fill()
        first = self.link(self.run_script("link")[1])
        second = self.link(self.run_script("link")[1])
        self.assertNotEqual(first[1], second[1])
        self.assertEqual(self.get(*second)[0], 200)
        with self.assertRaises((OSError, AssertionError)):
            self.assertEqual(self.get(*first)[0], 200)

    def test_many_starts_at_once_leave_one_server(self):
        self.fill()
        with ThreadPoolExecutor(5) as pool:
            results = list(pool.map(lambda _: self.run_script("link"), range(5)))
        self.assertEqual([code for code, _ in results], [0] * 5, results)
        working = 0
        for _, out in results:
            try:
                working += self.get(*self.link(out))[0] == 200
            except OSError:
                pass
        self.assertEqual(working, 1)

    def test_no_graph_yet(self):
        code, out = self.run_script("start")
        self.assertEqual(code, 1)
        self.assertIn("no graph yet", out)
        self.assertIn("/agent-memory-security:projects on", out)
        self.assertEqual(list(self.data.iterdir()), [])
        projects.choose(self.data, "/some/project", True)
        self.assertIn("Recording is on", self.run_script("start")[1])
        store.connect(self.data / "graph.db").close()  # made, but nothing in it
        self.assertIn("no graph yet", self.run_script("start")[1])
        for file in self.data.iterdir():
            file.unlink()
        self.data.rmdir()
        self.assertIn("no graph yet", self.run_script("start")[1])
        self.assertEqual(self.run_script("stop"), (0, "The graph server was not running.\n"))
        self.data.mkdir()

    def test_browser_cannot_be_opened(self):
        self.fill()
        self.opener(code=1)
        code, out = self.run_script("start")
        self.assertEqual(code, 0)
        self.assertIn("could not be opened", out)
        self.assertNotRegex(out, LINK)
        self.assertEqual(self.get(*self.link((self.home / "stdin").read_text()))[0], 200)

    def test_unreadable_graph(self):
        (self.data / "graph.db").write_bytes(b"SECRET PLAN" * 500)
        code, out = self.run_script("start")
        self.assertEqual(code, 1)
        self.assertIn("Could not do that", out)
        self.assertNotIn("SECRET", out)
        self.assertNotIn("Traceback", out)

    def test_stop_never_touches_another_program(self):
        """A process id left by a crash may since belong to something else."""
        self.fill()
        self.run_script("link")
        os.kill(self.pid(), signal.SIGKILL)
        other = subprocess.Popen(["sleep", "30"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        time.sleep(0.1)
        (self.data / "server.lock").write_text(str(other.pid))
        self.assertEqual(self.run_script("stop"), (0, "The graph server was not running.\n"))
        self.assertIsNone(other.poll())
        self.assertEqual(self.run_script("start")[0], 0)
        self.assertIsNone(other.poll())

    def test_unused_server_stops(self):
        self.fill()
        server = api.Server(self.data / "graph.db")
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=skill.serve, args=(server, 0.4), daemon=True)
        thread.start()
        for _ in range(4):  # use keeps it alive past the limit
            time.sleep(0.2)
            self.assertEqual(self.get(server.server_port, server.token, "/api/status")[0], 200)
        self.get(server.server_port, "wrong", "/api/status")  # strangers do not
        thread.join(3)
        self.assertFalse(thread.is_alive())

    def test_approved_commands_are_exactly_those_in_the_instructions(self):
        _, front, body = (SCRIPT.parent / "SKILL.md").read_text().split("---\n", 2)
        approved = re.findall(r"^  - Bash\((.+)\)$", front, re.M)
        self.assertEqual(sorted(approved), sorted(re.findall(r"^  `(python3 .+)`$", body, re.M)))
        self.assertEqual(sorted(re.search(r'server\.py" (\w+) ', c)[1] for c in approved), ["link", "start", "stop"])
        self.assertIn("disable-model-invocation: true", front)


if __name__ == "__main__":
    unittest.main()
