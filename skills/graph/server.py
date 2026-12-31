"""Start or stop the graph page in the background: server.py {start,link,stop} DATA_FOLDER

Claude sees everything this prints, so it prints counts and never memory text.
Only `link` prints the token.
"""
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

try:
    import fcntl
except ImportError:
    sys.exit("The graph page needs macOS or Linux.")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from security_graph import api, projects, query, store  # noqa: E402

PAGE = ROOT / "frontend" / "security_graph"
IDLE = 3600  # seconds without a request before the server stops itself


def summary(folder):
    """What the user can expect to see. Exits with a plain message if there is nothing to open."""
    counts = {"events": 0}
    try:
        conn = store.connect_read_only(folder / "graph.db")
    except FileNotFoundError:
        pass
    else:
        try:
            counts = query.status(conn)
        finally:
            conn.close()
    if counts["events"]:
        return f"It has {counts['memories']} {'memory' if counts['memories'] == 1 else 'memories'}."
    if projects.chosen(folder):
        sys.exit("There is no graph yet. Recording is on, so send another message, then try again.")
    sys.exit("There is no graph yet, because nothing is recorded until you turn a project on. To do that, open the"
             " project in Claude Code and run /agent-memory-security:projects on")


def take_lock(folder):
    """Stop any running server and take its place. Returns (lock, whether one was running).

    A server holds the lock for as long as it runs. So the process id in the file is only
    used while its owner is alive, and can never point at some other program.
    """
    lock = os.open(folder / "server.lock", os.O_RDWR | os.O_CREAT, 0o600)
    asked, give_up = None, time.monotonic() + 5
    while time.monotonic() < give_up:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(lock, 0)
            return lock, asked is not None
        except BlockingIOError:
            pid = os.pread(lock, 20, 0)
            if pid and pid != asked:
                try:
                    os.kill(int(pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass
                asked = pid
            time.sleep(0.02)
    sys.exit("Another graph server is running and did not stop.")


def serve(server, idle=IDLE):
    server.timeout = min(idle, 60)
    while time.monotonic() - server.last_used < idle:
        server.handle_request()


def start(folder):
    """Start a server in its own process and return its link."""
    lock, _ = take_lock(folder)
    server = api.Server(folder / "graph.db", 0, PAGE)  # port 0: the system picks a free one
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            null = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2):
                os.dup2(null, fd)
            serve(server)
        finally:
            os._exit(0)
    os.pwrite(lock, str(pid).encode(), 0)
    return server.url


def open_browser(url):
    """Pass the link through stdin, because other accounts can see a command's arguments."""
    if not shutil.which("osascript"):
        return False
    try:
        return subprocess.run(["osascript", "-"], input=f'open location "{url}"', text=True,
                              capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("start", "link", "stop"):
        sys.exit("usage: server.py {start,link,stop} DATA_FOLDER")
    command, folder = sys.argv[1], Path(sys.argv[2])
    if command == "stop":
        stopped = folder.is_dir() and take_lock(folder)[1]
        print("The graph server has stopped." if stopped else "The graph server was not running.")
        return
    about = summary(folder)
    url = start(folder)
    if command == "link":
        print(f"{url}\n{about} Anyone using this computer who has this link can read the graph until the server stops.")
    elif open_browser(url):
        print(f"Opened the graph in the browser. {about}")
    else:
        print(f"The graph server is running, but the browser could not be opened from here. {about}")
    print("Links from earlier runs no longer work. The server stops after an hour without use,"
          " or with /agent-memory-security:graph stop.")


if __name__ == "__main__":
    try:
        main()
    except store.WrongVersion:
        sys.exit("The graph database was made by a different version of the plugin."
                 " /agent-memory-security:projects list says what to do.")
    except (OSError, sqlite3.Error, RuntimeError) as e:
        # The message could hold a path or content, so name only the kind of error.
        sys.exit(f"Could not do that ({type(e).__name__}). The graph data was not changed.")
