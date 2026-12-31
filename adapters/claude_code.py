"""Claude Code hook -> events. The only file that knows about Claude Code.

Runs in the background on every hook. It must never print, never fail loudly
and never change anything outside the plugin's data folder. For a project the
user has not turned on, it stops before it writes anything at all.
"""
import time
STARTED = time.time()  # first, so events carry the time the hook fired

import glob
import json
import os
import re
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from security_graph import projects, store, sync, update  # noqa: E402
from security_graph.events import INDEX, INSTRUCTION, NORMAL, Event  # noqa: E402
from security_graph.mask import clean_url  # noqa: E402

DEADLINE, BASELINE_DEADLINE = 5, 60  # seconds. Claude Code does not time out async hooks.

_START = r"(?:^|[|;&(`\n]|\$\()\s*(?:(?:sudo|env|time|command|exec|xargs)\s+|\w+=\S*\s+)*(?:\S*/)?"
DOWNLOAD = re.compile(_START + r"(curl|wget|gh)\b")
GIT_PUSH = re.compile(_START + r"git\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*push\b")
URL = re.compile(r"https?://[^\s\"'`<>|;)]+")
ONLY_LISTS = re.compile(r"^\s*(?:ls|stat|wc|mkdir)\b[^|;&\n]*$")


# --- finding memories -------------------------------------------------------

def config_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def git_root(start):
    """The main repository folder, or None outside git. Worktrees lead to the same one."""
    for folder in (start, *start.parents):
        git = folder / ".git"
        if git.is_dir():
            return folder
        if git.is_file():
            try:
                gitdir = folder / git.read_text().split("gitdir:", 1)[1].strip()
                common = Path(os.path.realpath(gitdir / (gitdir / "commondir").read_text().strip()))
                back = (gitdir / "gitdir").read_text().strip()
            except (OSError, ValueError, IndexError):
                return folder  # a submodule is its own repository
            if os.path.realpath(gitdir / back) != os.path.realpath(git):
                return folder  # that repository does not list this folder as its worktree
            return common.parent if common.name == ".git" else common
    return None


def slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def _setting(root):
    """autoMemoryDirectory from the settings file with the highest priority, and whether
    that file is the project's own."""
    managed = {"darwin": "/Library/Application Support/ClaudeCode/managed-settings.json"}.get(
        sys.platform, "/etc/claude-code/managed-settings.json")
    for path, own in ((managed, False), (root / ".claude/settings.local.json", True),
                      (root / ".claude/settings.json", True), (config_dir() / "settings.json", False)):
        try:
            value = json.loads(Path(path).read_text()).get("autoMemoryDirectory")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(value, str) and value.startswith(("/", "~/")):
            return Path(value).expanduser(), own
    return None, False


def under(path, folder):
    return Path(path).is_relative_to(folder)


class Project:
    """One project: its main folder, its memory folder, and which files belong to it."""

    def __init__(self, start):
        start = Path(os.path.realpath(start))
        self.root = git_root(start) or start
        self.name = str(self.root)
        base = config_dir() / "projects"
        name, certain = slug(self.root), True
        if os.environ.get("CLAUDE_CONFIG_DIR") and os.environ.get("CLAUDE_CODE_PROJECT_DIR_NAME"):
            name, certain = os.environ["CLAUDE_CODE_PROJECT_DIR_NAME"], False  # the same for every project
        elif len(name) > 200:  # Claude Code shortens these and adds a hash
            matches = glob.glob(glob.escape(str(base / name[:200])) + "*")
            name, certain = os.path.basename(matches[0]) if len(matches) == 1 else name[:200], False
        custom, from_project = _setting(self.root)
        self.folder = custom or base / name / "memory"
        # Several projects can share one memory folder. We save text only from a folder
        # that is this project's alone, because nothing says which project wrote what.
        real = os.path.realpath(self.folder)
        if custom:
            self.folder_is_own = from_project and self.contains(real)
        else:
            self.folder_is_own = certain and real == os.path.join(os.path.realpath(base), name, "memory")
        self.default = re.compile(re.escape(str(base)) + r"/[^/]+/memory/.+\.md$")

    def contains(self, path):
        """Whether a path is part of the project itself, not of Claude's own folder or another repository."""
        path = Path(os.path.realpath(path))
        if under(path, os.path.realpath(config_dir())):
            return False
        repo = git_root(path)
        return repo == self.root if repo else under(path, self.root)

    def owns(self, path):
        """Whether we may save this file's text when only this project is on."""
        return (self.folder_is_own and under(os.path.realpath(path), os.path.realpath(self.folder))
                or self.contains(path))

    def is_auto(self, path):
        return path.endswith(".md") and (path.startswith(str(self.folder) + "/")
                                         or bool(self.default.match(path)))

    def background(self, path):
        """None if not a memory, otherwise how it reaches a session."""
        if self.is_auto(path):
            return INDEX if os.path.basename(path) == "MEMORY.md" else NORMAL
        return INSTRUCTION if update.is_instruction(path) else None


def owner(path, project, on):
    """The chosen project a memory belongs to, or None if we may not save its text."""
    if project.owns(path):
        return project.name
    return next((name for name in sorted(on - {project.name}) if Project(name).owns(path)), None)


# --- hooks to events --------------------------------------------------------

def tool_events(p, mem, make, failed):
    """Events for one finished tool call. Returns (events, writes)."""
    tool, given = p.get("tool_name") or "", p.get("tool_input") or {}
    result = p.get("tool_response")
    events, writes = [], []
    path = given.get("file_path") or given.get("notebook_path") or ""

    def source(kind, subject=""):
        events.append(make("source_read", subject, type=kind))

    def use(name):
        events.append(make("tool_use", name, failed=failed))

    def load(target, evidence="recorded"):
        events.append(make("memory_load", target, background=mem.background(target), evidence=evidence))

    if tool == "Read" and path and not failed:
        source("file", path) if mem.background(path) is None else load(path)
    elif tool == "Grep" and not failed and given.get("output_mode") == "content":
        where = given.get("path") or p.get("cwd") or ""
        names = result.get("filenames") if isinstance(result, dict) else None
        if mem.background(where) is not None:
            load(where)
        elif where.rstrip("/") == str(mem.folder):
            listed = [os.path.join(where, n) for n in names or []] or sync.memory_files(where)
            for name in filter(mem.is_auto, listed):
                load(name, "possible")
        else:
            source("file", where)
    elif tool in ("Write", "Edit", "NotebookEdit") and path:
        if mem.background(path) is None:
            use("edit_files")
        elif not failed:
            created = isinstance(result, dict) and result.get("type") == "create"
            writes.append(make("memory_write", path, via="tool", existed=not created))
    elif tool == "WebFetch":
        use("network")
        if not failed:
            source("web", clean_url(given.get("url") or ""))
    elif tool == "WebSearch":
        use("network")
        if not failed:
            source("search")
    elif tool in ("Bash", "PowerShell"):
        command = given.get("command") or ""
        use("shell")
        if GIT_PUSH.search(command):
            use("git_push")
        downloads = sorted(set(DOWNLOAD.findall(command)))
        if downloads:
            use("network")
            for subject in {clean_url(u) for u in URL.findall(command)} or {f"{d} output" for d in downloads}:
                source("download", subject)
        else:
            source("command")
        folder = str(mem.folder)
        spellings = (folder, folder.replace(str(Path.home()), "~", 1), folder.replace(str(Path.home()), "$HOME", 1))
        if any(s in command for s in spellings) and not ONLY_LISTS.match(command):
            files = sync.memory_files(folder)
            for name in [f for f in files if os.path.basename(f) in command] or files:
                load(name, "possible")
    elif tool.startswith("mcp__"):
        parts = tool.split("__", 2)
        server = (p.get("mcp_server") or {}).get("name") or parts[1]
        use("mcp:" + server)
        source("mcp", f"{server}: {parts[2] if len(parts) > 2 else tool}")
    return events, writes


def project_of(p, on):
    """The project this hook belongs to, or None if it must not be recorded."""
    cwd = p.get("cwd") or os.getcwd()
    project = Project(os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
    if project.name not in on:
        return None
    # /cd can move a session into another project, while CLAUDE_PROJECT_DIR stays the same.
    now = Project(cwd)
    submodule = under(now.root, project.root) and (now.root / ".git").is_file()
    return project if project.contains(cwd) or submodule or now.name in on else None


def import_memories(conn, project, now, command=None, check=None):
    """Bring our copy of a project's memory folder up to date. The first time is its baseline."""
    if project.folder_is_own:
        sync.scan(conn, project.name, project.folder, now, command, check)


def handle(p, conn, mem, data_folder):
    hook = p.get("hook_event_name")
    session = p.get("session_id") or ""

    who = {"session_id": session, "agent_id": p.get("agent_id"), "tool_use_id": p.get("tool_use_id")}

    def make(kind, subject="", **data):
        return Event(STARTED, kind, subject, mem.name, data=data, **who)

    events, writes, command = [], [], None
    if hook == "SessionStart":
        source = p.get("source") or "startup"
        events.append(make("context_start", source=source))
        index = str(mem.folder / "MEMORY.md")
        if source in ("startup", "clear", "compact") and os.path.isfile(index):
            # Claude Code loads the index at startup, but no hook confirms it.
            events.append(make("memory_load", index, background=INDEX, evidence="possible"))
    elif hook == "InstructionsLoaded" and p.get("file_path"):
        events.append(make("memory_load", p["file_path"], background=INSTRUCTION, evidence="recorded",
                           at_start=p.get("load_reason") in ("session_start", "include")))
    elif hook == "UserPromptSubmit":
        events.append(make("user_prompt"))
        if "<pasted_content" in (p.get("prompt") or ""):
            events.append(make("source_read", type="paste"))
    elif hook in ("PostToolUse", "PostToolUseFailure"):
        events, writes = tool_events(p, mem, make, failed=hook == "PostToolUseFailure")
        if p.get("tool_name") in ("Bash", "PowerShell"):
            command = (who, STARTED - (p.get("duration_ms") or 0) / 1000 - 0.25)

    on = frozenset()

    def check():
        # The user may turn the project off, and delete its data, while this hook runs.
        nonlocal on
        on = projects.chosen(data_folder)
        if mem.name not in on:
            raise projects.TurnedOff

    # Save what happened first, so a slow or failing step below cannot lose it.
    with store.transaction(conn, check):
        for event in events:
            store.add_event(conn, event)
    with store.transaction(conn, check):
        for event in writes:
            whose = owner(event.subject, mem, on)
            if whose:
                sync.record_write(conn, event, whose)
            else:
                store.add_event(conn, event)  # that it was saved, without its text
        if hook == "InstructionsLoaded" and p.get("file_path"):
            whose = owner(p["file_path"], mem, on)
            if whose:
                sync.record_file(conn, Event(STARTED, "memory_seen", p["file_path"], whose, data={"since": 0.0}))
    if mem.folder_is_own and store.get_meta(conn, f"baseline:{mem.name}\n{mem.folder}") is None:
        deadline(BASELINE_DEADLINE)
    import_memories(conn, mem, STARTED, command, check)
    update.update(conn)


# --- running safely ---------------------------------------------------------

def deadline(seconds):
    if hasattr(signal, "SIGALRM"):
        signal.alarm(seconds)


def _timed_out(*_):
    raise TimeoutError


def note_error(folder, error):
    """Record what kind of error happened and where, never its message, which could hold content."""
    try:
        tb = error.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        where = f"{os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}" if tb else "?"
        path = os.path.join(folder, "errors.log")
        if not os.path.exists(path) or os.path.getsize(path) < 100_000:
            with open(path, "a") as f:
                f.write(f"{STARTED:.0f} {type(error).__name__} {where}\n")
    except OSError:
        pass


def detach():
    """Carry on in a separate process, because `claude -p` kills background hooks when it exits."""
    if hasattr(os, "fork") and not os.environ.get("MEMORY_GRAPH_FOREGROUND"):
        if os.fork():
            os._exit(0)
        os.setsid()
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)


def main():
    os.umask(0o077)
    folder = os.environ.get("CLAUDE_PLUGIN_DATA")
    on = projects.chosen(folder) if folder else None
    if not on:
        return
    project = None
    try:
        if hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, _timed_out)
        deadline(DEADLINE)
        payload = json.load(sys.stdin)
        project = project_of(payload, on) if isinstance(payload, dict) else None
        if not project:
            return
        detach()
        deadline(DEADLINE)  # a new process does not inherit the timer
        conn = store.connect(os.path.join(folder, "graph.db"))
        try:
            handle(payload, conn, project, folder)
        finally:
            conn.close()
    except projects.TurnedOff:
        pass
    except Exception as error:
        if project:  # otherwise write nothing at all
            note_error(folder, error)


if __name__ == "__main__":
    sys.stdout = sys.stderr = open(os.devnull, "w")  # SessionStart output would reach Claude
    try:
        main()
    finally:
        os._exit(0)
