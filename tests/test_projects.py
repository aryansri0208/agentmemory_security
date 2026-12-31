"""Only chosen projects are recorded, and a project's data can be deleted. All memories are made up."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from adapters import claude_code
from security_graph import projects, query, store, sync, update
from security_graph.events import Event
from tests.test_hook import ROOT, HookBase

SCRIPT = ROOT / "skills/projects/projects.py"


class ProjectBase(HookBase):
    """`self.repo` is on. `self.other` is a second project that is off, with text that must stay out."""

    def setUp(self):
        super().setUp()
        self.other = self.repo_at("work/other")
        self.other_memory = self.folder_for(self.other)
        self.theirs = self.old("plan.md", "---\ndescription: THEIR-TEXT\n---\nTHEIR-TEXT", self.other_memory)
        self.old("MEMORY.md", "THEIR-TEXT index", self.other_memory)
        self.old("CLAUDE.md", "THEIR-TEXT rules", self.other)
        self.personal = self.old("CLAUDE.md", "THEIR-TEXT personal", self.home / ".claude")
        self.mine = self.old("mine.md", "MY-TEXT")

    def repo_at(self, name):
        path = self.home / name
        path.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=path, check=True)
        return path

    def raw(self):
        """Every byte in the plugin's data folder."""
        return b"".join(p.read_bytes() for p in sorted(self.data.rglob("*")) if p.is_file()) if self.data.exists() else b""

    def script(self, command, project=None):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), command, str(self.data), str(project or self.repo)],
                           capture_output=True, text=True, timeout=30,
                           env={"HOME": str(self.home), "PATH": os.environ["PATH"]})
        for text in ("THEIR-TEXT", "MY-TEXT", "Traceback"):
            self.assertNotIn(text, r.stdout + r.stderr)
        return r.returncode, r.stdout + r.stderr

    def every_hook(self, **kw):
        self.hook("SessionStart", source="startup", **kw)
        self.hook("InstructionsLoaded", file_path=self.personal, load_reason="session_start", **kw)
        self.hook("UserPromptSubmit", prompt="hello", **kw)
        self.used("WebFetch", {"url": "https://site.example/a"}, {"result": "x"}, **kw)
        self.used("Read", {"file_path": self.theirs}, **kw)
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "false"}, error="x", **kw)
        self.hook("Stop", **kw)

    def memory_nodes(self):
        return {n["data"]["path"]: n for n in self.cli("export")["nodes"] if n["kind"] == "memory"}


class ChoiceTest(ProjectBase):
    def test_nothing_is_written_until_a_project_is_on(self):
        shutil.rmtree(self.data)
        self.every_hook()
        self.hook(raw="not json")
        self.assertFalse(self.data.exists())
        projects.choose(self.data, str(self.repo), True)
        self.every_hook()
        before = self.raw()
        self.every_hook(cwd=self.other, session="s2")
        self.hook(raw="not json")
        self.hook("PostToolUse", cwd=self.other, tool_name="Write", tool_input=5)  # would be an error if it were on
        self.assertEqual(self.raw(), before)

    def test_unreadable_list_means_off(self):
        path = self.data / projects.LIST
        good = path.read_text()
        for text in ("", "{", "[]", "null", '{"projects": 5}', '{"projects": [5]}', '{"projects": ["demo"]}',
                     json.dumps({"projects": str(self.repo)}), good[:-3], "\udcff"):
            path.write_text(text, errors="surrogateescape")
            self.hook("Stop")
            self.assertEqual([p.name for p in self.data.glob("*") if "graph" in p.name or "error" in p.name], [], text)
        path.unlink()
        self.hook("Stop")
        self.assertFalse((self.data / "graph.db").exists())
        path.write_text(good)
        self.hook("Stop")
        self.assertTrue((self.data / "graph.db").exists())

    def test_text_of_other_projects_never_reaches_the_database(self):
        self.every_hook()
        self.used("Grep", {"path": self.theirs, "output_mode": "content"}, {"filenames": [self.theirs]})
        self.used("Bash", {"command": f"cat {self.theirs}"}, duration_ms=5)
        self.hook("InstructionsLoaded", file_path=str(self.other / "CLAUDE.md"), load_reason="nested_traversal")
        Path(self.theirs).write_text("THEIR-TEXT, changed")
        self.used("Edit", {"file_path": self.theirs})
        self.used("Edit", {"file_path": self.personal})
        self.every_hook(cwd=self.other, session="s2")
        self.hook("Stop")
        self.assertNotIn(b"THEIR-TEXT", self.raw())
        self.assertIn(b"MY-TEXT", self.raw())
        self.assertEqual(self.errors(), "")
        nodes = self.memory_nodes()
        self.assertEqual(set(nodes), {self.mine, self.theirs, self.personal, str(self.other / "CLAUDE.md")})
        for path in (self.theirs, self.personal):  # shown as used and saved, with no text and no known origin
            self.assertEqual((nodes[path]["text"], nodes[path]["data"]["text_saved"]), ("", False))
        links = self.links()
        self.assertLessEqual({("plan", "loaded", "s1"), ("CLAUDE.md", "loaded", "s1"), ("Unknown origin", "shaped", "plan"),
                              ("https://site.example/a", "shaped", "plan")}, links)
        self.assertNotIn("s2", {name for link in links for name in link})
        only_mine = {n["label"] for n in query.load_graph(store.connect_read_only(self.data / "graph.db"),
                                                          str(self.repo))["nodes"] if n["kind"] == "memory"}
        self.assertEqual(only_mine, {"mine", "plan", "CLAUDE.md"})

    def test_links_to_other_projects_are_not_followed(self):
        (self.repo / "CLAUDE.md").symlink_to(self.personal)
        (self.memory / "linked.md").symlink_to(self.theirs)
        (self.memory / "folder").symlink_to(self.other_memory)
        inner = self.repo_at("work/demo/inner")
        rules = self.old("CLAUDE.md", "THEIR-TEXT inner", inner)
        for path in (self.repo / "CLAUDE.md", rules):
            self.hook("InstructionsLoaded", file_path=str(path), load_reason="session_start")
        for path in (self.memory / "linked.md", self.memory / "folder/plan.md", self.repo / "CLAUDE.md"):
            self.used("Edit", {"file_path": str(path)})
        shutil.rmtree(self.memory)
        self.memory.symlink_to(self.other_memory)  # the whole folder is really the other project's
        self.hook("SessionStart", source="startup")
        self.assertNotIn(b"THEIR-TEXT", self.raw())
        self.assertEqual(self.errors(), "")

    def test_choosing_the_home_folder_does_not_include_claudes_own_folder(self):
        self.script("on", self.home)
        self.old("CLAUDE.md", "HOME-TEXT", self.home)
        for path in (self.personal, self.theirs, str(self.other / "CLAUDE.md"), str(self.home / "CLAUDE.md")):
            self.hook("InstructionsLoaded", file_path=path, load_reason="session_start", cwd=self.home)
            self.used("Edit", {"file_path": path}, cwd=self.home)
        self.assertIn(b"HOME-TEXT", self.raw())
        self.assertNotIn(b"THEIR-TEXT", self.raw())

    def test_text_in_a_shared_memory_folder_is_not_saved(self):
        shared = self.home / "shared"
        note = self.old("note.md", "THEIR-TEXT", shared)
        setting = json.dumps({"autoMemoryDirectory": str(shared)})
        (self.repo / ".claude").mkdir()
        everyone, project = self.home / ".claude/settings.json", self.repo / ".claude/settings.json"
        inside = self.repo / "notes"
        self.old("in.md", "THEIR-TEXT", inside)
        for file, text in ((everyone, setting), (project, setting),
                           (everyone, json.dumps({"autoMemoryDirectory": str(inside)}))):  # every project uses it
            file.write_text(text)
            self.hook("SessionStart", source="startup")
            self.used("Edit", {"file_path": note})
            file.unlink()
        named = {"CLAUDE_CONFIG_DIR": str(self.home / ".claude"), "CLAUDE_CODE_PROJECT_DIR_NAME": self.other_memory.parent.name}
        self.hook("SessionStart", source="startup", env=named)
        self.used("Read", {"file_path": self.theirs}, env=named)
        self.assertNotIn(b"THEIR-TEXT", self.raw())
        self.assertEqual(self.errors(), "")
        everyone.write_text(setting)
        self.assertIn("may be shared", self.script("on")[1])

    def test_a_session_that_moves_to_another_project_is_not_recorded_there(self):
        start = {"CLAUDE_PROJECT_DIR": str(self.repo)}
        self.hook("SessionStart", source="startup", env=start)
        count = lambda: self.cli("status")["events"]
        before = count()
        inner = self.repo_at("work/demo/inner")
        for cwd in (self.other, inner):
            self.hook("UserPromptSubmit", prompt="x", cwd=cwd, env=start)
            self.assertEqual(count(), before)
        (inner / ".git").rename(self.home / "module")  # now it looks like a submodule
        (inner / ".git").write_text(f"gitdir: {self.home / 'module'}\n")
        self.hook("UserPromptSubmit", prompt="x", cwd=inner, env=start)
        self.assertEqual(count(), before + 1)
        projects.choose(self.data, str(self.other), True)
        self.hook("UserPromptSubmit", prompt="x", cwd=self.other, env=start)
        self.assertEqual(count(), before + 2)

    def test_worktrees_and_subfolders_are_the_main_project(self):
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        self.git("worktree", "add", "-q", str(self.home / "tree"))
        sub = self.home / "tree/src"
        sub.mkdir()
        (self.home / "link").symlink_to(self.repo)
        for start in (self.home / "tree", sub, self.repo, self.home / "link"):
            self.assertEqual(claude_code.Project(start).name, str(self.repo))
        rules = self.old("CLAUDE.md", "TREE-TEXT", self.home / "tree")
        self.hook("InstructionsLoaded", file_path=rules, load_reason="session_start", cwd=sub)
        self.assertIn(b"TREE-TEXT", self.raw())
        # A folder that only claims to be a worktree of the chosen project.
        fake = self.home / "fake"
        fake.mkdir()
        (fake / ".git").write_text((self.home / "tree/.git").read_text())
        self.assertEqual(claude_code.Project(fake).name, str(fake))

    def test_bare_repositories_side_by_side_are_separate(self):
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        names = []
        for name in ("one", "two"):
            bare = self.home / f"{name}.git"
            subprocess.run(["git", "clone", "-q", "--bare", str(self.repo), str(bare)], check=True, capture_output=True)
            subprocess.run(["git", "worktree", "add", "-q", str(self.home / name), "-b", name], cwd=bare, check=True,
                           capture_output=True)
            names.append(claude_code.Project(self.home / name).name)
        self.assertEqual(names, [str(self.home / "one.git"), str(self.home / "two.git")])

    def test_turned_off_while_a_hook_runs(self):
        self.hook("Stop")
        before = self.cli("status")["events"]
        projects.choose(self.data, str(self.repo), False)
        conn = store.connect(self.data / "graph.db")
        with self.assertRaises(projects.TurnedOff):
            claude_code.handle({"hook_event_name": "UserPromptSubmit", "session_id": "s"}, conn,
                               claude_code.Project(self.repo), self.data)
        conn.close()
        self.assertEqual(self.cli("status")["events"], before)


class ScriptTest(ProjectBase):
    def test_on_imports_only_this_project(self):
        shutil.rmtree(self.data)
        code, out = self.script("on", self.repo / ".git")  # any folder inside it
        self.assertEqual(code, 0, out)
        self.assertIn(f"Recording is on for {self.repo}\n", out)
        self.assertIn("a copy of 1 memory", out)
        self.assertEqual(set(self.memory_nodes()), {self.mine})
        self.assertNotIn(b"THEIR-TEXT", self.raw())
        self.hook("Stop")
        self.assertEqual(self.cli("status")["events"], 1)  # the hook does not import again
        for p in self.data.iterdir():
            self.assertEqual(p.stat().st_mode & 0o077, 0, p)

    def test_off_keeps_the_data_and_list_shows_it(self):
        self.hook("Stop")
        self.script("on", self.other)
        self.assertIn("Its graph data is kept, including a copy of 1 memory", self.script("off")[1])
        before = self.raw()
        self.every_hook()
        self.assertEqual(self.raw(), before)
        out = self.script("list")[1]
        self.assertIn(f"This project, {self.repo}, is off.", out)
        self.assertIn(f"- off {self.repo} (1 memory saved)", out)
        self.assertIn(f"- on  {self.other}", out)
        self.assertIn("already off", self.script("off")[1])

    def test_delete_leaves_no_text_and_keeps_what_others_recorded(self):
        self.script("on", self.other)
        self.every_hook()                                 # this project uses the other one's memory
        self.every_hook(cwd=self.other, session="s2")     # both used the same page
        self.used("Edit", {"file_path": self.mine}, cwd=self.other, session="s2")
        Path(self.theirs).write_text("THEIR-TEXT, written from here")
        self.used("Edit", {"file_path": self.theirs})
        self.assertIn(b"THEIR-TEXT", self.raw())
        files = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.home.joinpath(".claude").rglob("*") if p.is_file()}

        code, out = self.script("delete", self.other)
        self.assertEqual(code, 0, out)
        self.assertIn("Your memory files were not changed.", out)
        self.assertNotIn("busy", out)
        self.assertNotIn(b"THEIR-TEXT", self.raw())
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files}, files)
        self.assertEqual(projects.chosen(self.data), {str(self.repo)})
        links = self.links()
        self.assertLessEqual({("plan", "loaded", "s1"), ("https://site.example/a", "shaped", "plan"),
                              ("s1", "used", "Use the network"), ("Unknown origin", "shaped", "mine")}, links)
        self.assertNotIn("s2", {name for link in links for name in link})
        nodes = self.memory_nodes()
        self.assertEqual(nodes[self.mine]["text"], "MY-TEXT")
        self.assertFalse(nodes[self.theirs]["data"]["text_saved"])
        self.assertIn("no graph data", self.script("off", self.other)[1])

        self.script("on", self.other)  # choosing it again starts from its files
        self.assertIn(b"THEIR-TEXT", self.raw())

    def test_delete_while_hooks_and_a_reader_are_busy(self):
        self.hook("Stop")
        with ThreadPoolExecutor(9) as pool:
            work = [pool.submit(self.hook, "UserPromptSubmit", prompt="x", session=f"b{i}") for i in range(24)]
            time.sleep(0.1)
            out = self.script("delete")[1]
            for w in work:
                w.result()
        self.assertIn("Deleted", out)
        self.assertEqual(self.cli("status"), {"events": 0, "pending": 0, "memories": 0, "links": 0, "folders": 0})
        self.assertNotIn(b"MY-TEXT", self.raw())
        self.assertEqual(self.errors(), "")

    def test_delete_says_so_when_old_copies_may_remain_and_can_be_repeated(self):
        self.hook("Stop")
        reader = sqlite3.connect(self.data / "graph.db", isolation_level=None)
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM events").fetchone()
        self.assertIn("traces of the deleted text may still be", self.script("delete")[1])
        reader.close()
        self.assertNotIn("traces", self.script("delete")[1])
        self.assertNotIn(b"MY-TEXT", self.raw())

    def test_project_folder_that_no_longer_exists(self):
        self.script("on", self.other)
        shutil.rmtree(self.other)
        self.assertIn("Deleted", self.script("delete", self.other)[1])
        self.assertEqual(projects.chosen(self.data), {str(self.repo)})
        self.assertEqual(self.script("on", self.other)[0], 1)

    def test_unusable_database(self):
        for text, expected in ((b"MY-TEXT" * 900, "Could not finish"), (None, "different version")):
            projects.choose(self.data, str(self.repo), True)
            for old in self.data.glob("graph.db*"):
                old.unlink()
            if text:
                (self.data / "graph.db").write_bytes(text)
            else:
                db = sqlite3.connect(self.data / "graph.db")
                db.execute("PRAGMA user_version = 1")
                db.close()
            code, out = self.script("off")  # recording stops all the same
            self.assertEqual((code, projects.chosen(self.data)), (1, frozenset()))
            self.assertIn(expected, out)
            self.assertEqual(self.script("on")[0], 1)
            self.assertEqual(projects.chosen(self.data), frozenset())

    def test_many_choices_at_once(self):
        names = [f"/p/{i}" for i in range(20)]
        with ThreadPoolExecutor(10) as pool:
            list(pool.map(lambda n: projects.choose(self.data, n, True), names))
        self.assertEqual(projects.chosen(self.data), {str(self.repo), *names})

    def test_deleting_is_never_approved_in_advance(self):
        _, front, body = (SCRIPT.parent / "SKILL.md").read_text().split("---\n", 2)
        approved = set(re.findall(r"^  - Bash\((.+)\)$", front, re.M))
        offered = set(re.findall(r"^  `(python3 .+)`$", body, re.M))
        command = lambda line: re.search(r'projects\.py" (\w+) ', line)[1]
        self.assertEqual({command(c) for c in offered - approved}, {"delete"})
        self.assertEqual({command(c) for c in approved}, {"on", "off", "list"})
        self.assertLess(approved, offered)
        self.assertIn("disable-model-invocation: true", front)


class DeleteTest(unittest.TestCase):
    def test_the_rest_looks_as_if_the_project_was_never_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            def build(name, both):
                conn = store.connect(tmp / f"{name}.db")
                for i, p in enumerate(["/a", "/b"] * 3):
                    if p == "/b" and not both:
                        continue
                    t, s = 1000.0 + i * 100, f"{p}{i}"
                    memory = tmp / p[1:] / "memory" / f"m{i}.md"
                    memory.parent.mkdir(parents=True, exist_ok=True)
                    memory.write_text(f"Text {i}. password: hunter{i}")
                    with store.transaction(conn):
                        store.add_event(conn, Event(t, "context_start", "", p, s, data={"source": "startup"}))
                        store.add_event(conn, Event(t + 1, "source_read", "https://same.example", p, s, data={"type": "web"}))
                        store.add_event(conn, Event(t + 2, "memory_load", "/shared/CLAUDE.md", p, s, data={"background": 1}))
                        sync.record_write(conn, Event(t + 9, "memory_write", str(memory), p, s, data={"via": "tool"}))
                        store.add_event(conn, Event(t + 20, "tool_use", "shell", p, s))
                    update.update(conn)
                return conn
            def graph(conn):
                g = query.load_graph(conn)
                for n in g["nodes"]:
                    n["data"].pop("version_id", None)
                return sorted(map(json.dumps, g["nodes"])), sorted(map(json.dumps, g["links"]))
            alone, both = build("alone", False), build("both", True)
            self.assertNotEqual(graph(alone), graph(both))
            self.assertTrue(projects.delete_data(both, "/b"))
            self.assertEqual(graph(alone), graph(both))
            self.assertEqual(projects.recorded(both), {"/a"})
            alone.close()
            both.close()


if __name__ == "__main__":
    unittest.main()
