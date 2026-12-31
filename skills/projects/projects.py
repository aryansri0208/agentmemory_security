"""Choose what is recorded: projects.py {on,off,delete,list} DATA_FOLDER PROJECT_FOLDER

Claude sees everything this prints, so it prints project paths and counts, never memory text.
"""
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from adapters import claude_code  # noqa: E402
from security_graph import projects, store, update  # noqa: E402

DELETE = "/agent-memory-security:projects delete"


def database(folder):
    """The open database, or None if there is none yet."""
    db = folder / "graph.db"
    return store.connect(db) if db.exists() else None


def memories(conn, name):
    n = conn.execute("SELECT count(DISTINCT path) FROM memory_versions WHERE owner = ?", (name,)).fetchone()[0]
    return f"{n} {'memory' if n == 1 else 'memories'}"


def turn_on(folder, start):
    project = claude_code.Project(start)
    folder.mkdir(parents=True, exist_ok=True)
    conn = store.connect(folder / "graph.db")  # first, so an unusable database changes nothing
    projects.choose(folder, project.name, True)
    print(f"Recording is on for {project.name}")
    claude_code.import_memories(conn, project, time.time())
    update.update(conn)
    if project.folder_is_own:
        print(f"Saved a copy of {memories(conn, project.name)}, with known secret formats masked.")
    else:
        print("Its memory folder may be shared with other projects, so the graph shows when those memories are"
              " used but does not save their text.")
    print("Other projects are not recorded unless you turn them on. If this project uses your personal CLAUDE.md or"
          " another project's memory, the graph shows that without saving the text.\n"
          "Open the graph: /agent-memory-security:graph\nStop recording: /agent-memory-security:projects off")


def named(folder, conn, start):
    """The project to turn off. It may be listed but no longer exist on disk."""
    known = projects.chosen(folder) | (projects.recorded(conn) if conn else set())
    return start if start in known else claude_code.Project(start).name


def turn_off(folder, start, delete):
    conn = problem = None
    try:
        conn = database(folder)
    except (sqlite3.Error, RuntimeError) as e:
        problem = e  # recording must still stop when the data cannot be read
    name = named(folder, conn, start)
    was_on = folder.is_dir() and projects.choose(folder, name, False)
    print(f"Recording is {'now' if was_on else 'already'} off for {name}")
    if problem:
        raise problem
    if not conn or name not in projects.recorded(conn) and not delete:
        print("It has no graph data.")
    elif not delete:
        print(f"Its graph data is kept, including a copy of {memories(conn, name)}. To delete that: {DELETE}")
    else:
        count = memories(conn, name)
        clean = projects.delete_data(conn, name)
        print(f"Deleted its graph data, including the copy of {count}. Your memory files were not changed.")
        if not clean:
            print("The database was busy, so traces of the deleted text may still be in its files. Close the graph"
                  " and other Claude Code sessions, then run this again.")


def show(folder, start):
    conn = database(folder)
    on = projects.chosen(folder)
    kept = projects.recorded(conn) if conn else set()
    here = claude_code.Project(start).name
    print(f"This project, {here}, is {'on' if here in on else 'off'}.")
    if not on:
        print("No project is on.")
    for name in sorted(on | kept):
        about = f"{memories(conn, name)} saved" if name in kept else "nothing recorded yet"
        print(f"- {'on ' if name in on else 'off'} {name} ({about})")
    if here not in on:
        print("To record this project: /agent-memory-security:projects on")


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in ("on", "off", "delete", "list") or not os.path.isabs(sys.argv[3]):
        sys.exit("usage: projects.py {on,off,delete,list} DATA_FOLDER PROJECT_FOLDER")
    command, folder, start = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    os.umask(0o077)
    if command == "on":
        if not os.path.isdir(start):
            sys.exit("That project folder does not exist.")
        turn_on(folder, start)
    elif command == "list":
        show(folder, start)
    else:
        turn_off(folder, start, delete=command == "delete")


if __name__ == "__main__":
    try:
        main()
    except store.WrongVersion:
        sys.exit("The graph database was made by a different version of the plugin, so it cannot be used. To start"
                 f" again, delete the files whose names start with graph.db in {sys.argv[2]}")
    except (OSError, ImportError, sqlite3.Error, RuntimeError) as e:
        # The message could hold a path or content, so name only the kind of error.
        sys.exit(f"Could not finish ({type(e).__name__}). Run /agent-memory-security:projects list to see what is on.")
