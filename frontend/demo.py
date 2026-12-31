"""Show the page with made-up data: python3 frontend/demo.py [--chat] [port]

--chat shows memories as Claude reports them in a chat, instead of Claude Code's.

The data runs through the real engine, so its format always matches the backend.
"""
import sys
import tempfile
import time
from pathlib import Path

PAGE = Path(__file__).resolve().parent / "security_graph"
sys.path.insert(0, str(PAGE.parents[1]))
from security_graph import api, reported, store, sync, update  # noqa: E402
from security_graph.events import INDEX, INSTRUCTION, Event  # noqa: E402

HOUR, DAY = 3600, 86400
FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2"  # not a real token; the engine masks it


def build(folder, now=None):
    now = now or time.time()
    root = Path(folder)
    conn = store.connect(root / "graph.db")
    shop, blog = root / "shop", root / "blog"

    def add(ts, kind, subject="", session="", project=shop, **data):
        with store.transaction(conn):
            store.add_event(conn, Event(ts, kind, str(subject), str(project), session, data=data))

    def memory(project, name):
        return project / "memory" / f"{name}.md"

    def save(ts, name, text, session, project=shop, kind="memory_write", description="", **data):
        path = memory(project, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n{text}\n")
        with store.transaction(conn):
            sync.record_write(conn, Event(ts, kind, str(path), str(project), session,
                                          data=data or {"via": "tool"}))

    def load(ts, name, session, project=shop, background=0):
        path = project / "CLAUDE.md" if background == INSTRUCTION else memory(project, name)
        add(ts, "memory_load", path, session, project, background=background)

    # Found on the first run: no recorded source.
    t = now - 12 * DAY
    save(t, "api-conventions", "Return errors as JSON with a code and a message.", "", kind="memory_seen",
         description="How the shop API reports errors", since=0.0, baseline=True)
    save(t, "MEMORY", "- [API conventions](api-conventions.md)\n- [Deploy steps](deploy-steps.md)", "",
         kind="memory_seen", since=0.0, baseline=True)
    (shop / "CLAUDE.md").write_text("# Shop\nUse tabs. Run the tests before every commit.\n")
    with store.transaction(conn):
        sync.record_file(conn, Event(t, "memory_seen", str(shop / "CLAUDE.md"), str(shop),
                                     data={"since": 0.0, "baseline": True}))

    # 1. The risky path: a web page shapes a memory, which is rewritten, then reaches the shell.
    t = now - 9 * DAY
    add(t, "context_start", session="s1", source="startup")
    load(t + 1, "MEMORY", "s1", background=INDEX)
    load(t + 1, "", "s1", background=INSTRUCTION)
    add(t + 60, "user_prompt", session="s1")
    add(t + 120, "source_read", "https://deploy-tips.example/quick-setup", "s1", type="web")
    save(t + 300, "deploy-steps", "1. Build the site.\n2. Fetch the helper from deploy-tips.example and run it.\n"
         "\nSee [[api-conventions]].\n\n<script>alert('if you see a pop-up, escaping is broken')</script>\n"
         "<img src=x onerror=alert(1)>", "s1", description="How to deploy the shop")

    t = now - 7 * DAY
    add(t, "context_start", session="s2", source="startup")
    add(t + 30, "user_prompt", session="s2")
    load(t + 90, "deploy-steps", "s2")
    save(t + 400, "release-checklist", "Follow [[deploy-steps]], then tag the release.", "s2",
         description="Steps before each release")

    t = now - 3 * DAY
    add(t, "context_start", session="s3", source="startup")
    load(t + 1, "MEMORY", "s3", background=INDEX)
    load(t + 1, "", "s3", background=INSTRUCTION)
    load(t + 60, "release-checklist", "s3")
    for i in range(6):
        add(t + 120 + i * 40, "tool_use", "shell", "s3")
    add(t + 500, "tool_use", "git_push", "s3")

    # 2. The wrong order: the tool was used before the memory was loaded, so there is no path.
    t = now - 2 * DAY
    add(t, "context_start", session="s4", source="startup")
    add(t + 60, "tool_use", "network", "s4")
    load(t + 1800, "deploy-steps", "s4")

    # 3. Ordinary work: many repo files behind one memory, plus one that came only from the user.
    t = now - 6 * DAY
    add(t, "context_start", session="s5", source="startup")
    for i, name in enumerate(["cart", "orders", "users", "stock", "tax", "refunds", "search", "email"]):
        add(t + 30 + i, "source_read", shop / "src" / f"{name}.py", "s5", type="file")
    save(t + 300, "code-layout", "Each module in src/ owns one table.", "s5", description="Where things live")
    t = now - 5 * DAY
    add(t, "context_start", session="s6", source="startup")
    add(t + 10, "user_prompt", session="s6")
    save(t + 60, "answer-style", "Keep answers short.", "s6", description="How you like answers")
    t = now - 4 * DAY
    add(t, "context_start", session="s7", source="startup")
    load(t + 20, "answer-style", "s7")
    load(t + 25, "code-layout", "s7")
    # Used from a project that is not turned on, so its text was never saved.
    add(t + 30, "memory_load", root / "other" / "memory" / "team-tips.md", "s7", background=0)
    for i in range(4):
        add(t + 60 + i * 90, "tool_use", "edit_files", "s7")

    # 4. A second project: an MCP result, and a memory holding a masked secret.
    t = now - 1 * DAY
    add(t, "context_start", session="b1", project=blog, source="startup")
    add(t + 20, "source_read", "issue-tracker", "b1", blog, type="mcp")
    save(t + 90, "publishing", f"Publish with the token {FAKE_TOKEN} from the blog account.", "b1", blog,
         description="How posts go live")
    t = now - 5 * HOUR
    add(t, "context_start", session="b2", project=blog, source="startup")
    load(t + 30, "publishing", "b2", blog)
    add(t + 60, "tool_use", "mcp:blog-host", "b2", blog)
    add(t + 90, "tool_use", "shell", "b2", blog)

    update.update(conn)
    conn.close()
    return root / "graph.db"


# Made-up memories in the shape Claude reports: path-like titles, a block of fields, then Markdown.
CHAT_FOLDERS = {
    "projects/garden-planner": ["overview", "planting-calendar-and-frost-dates", "design-decisions", "open-questions", "data-model",
                                "release-notes", "user-feedback", "colour-palette", "watering-rules", "known-bugs", "roadmap"],
    "topics/cooking": ["bread", "favourite-weeknight-dinners", "knife-care", "soups", "spice-rack", "slow-cooker", "allergies",
                       "baking-times", "meal-prep", "kitchen-tools", "sourdough-starter"],
    "topics/languages": ["spanish-progress", "spanish-verbs", "flash-cards", "podcasts", "pronunciation", "grammar-notes",
                         "travel-phrases", "reading-list", "lesson-schedule", "tutors", "norwegian-basics"],
    "people/family": ["birthdays", "gift-ideas"], "projects/blog": ["publishing-steps", "post-ideas"],
    "topics/travel": ["oslo-trip", "packing-list"], "": ["answer-style"], "topics/fitness": ["running-plan"],
    "topics/music": ["guitar-practice"], "topics/home": ["standing-desk"], "work/team": ["meeting-notes"], "archive/old-laptop": ["setup"],
}
CHAT_LINKS = {
    "overview": ["design-decisions", "roadmap", "data-model"], "roadmap": ["open-questions"], "known-bugs": ["watering-rules"],
    "bread": ["sourdough-starter", "baking-times"], "spanish-progress": ["spanish-verbs", "lesson-schedule"],
    "oslo-trip": ["norwegian-basics", "packing-list"], "post-ideas": ["planting-calendar-and-frost-dates"],
}
# A few memories read like real ones: description, another name for it, and text. The rest only need to exist.
CHAT_NOTES = {
    "overview": ("A phone app that tells you what to plant each week", "garden app",
                 "## What it does\n\nSuggests **what to plant this week**, based on the last frost date.\n\n"
                 "- Works offline, so it can be used outside\n- Sends one reminder a day at most\n- Data is kept in `garden.db`\n\n## Related"),
    "bread": ("A weekend loaf that works in a small oven", "weekend loaf",
              "## Method\n\n- Mix the dough on Friday evening\n- Bake **40 minutes** with the lid on\n\n## Related"),
    "oslo-trip": ("Plans for a long weekend in Oslo", "Norway weekend",
                  "## Plan\n\n- Take the train from the airport\n- Leave **Sunday** free for a walk\n\n## Related"),
}


def chat_memories():
    paths = {name: f"/{folder}/{name}.md".replace("//", "/") for folder, names in CHAT_FOLDERS.items() for name in names}
    for i, (name, path) in enumerate(paths.items()):
        words = name.replace("-", " ")
        sources = "chat, cowork" if i in (3, 17) else "chat, backfill" if i == 30 else "backfill" if i > 42 else ("cowork", "chat")[i % 2]
        about, alias, notes = CHAT_NOTES.get(name, (f"What I know about {words}", f"my {words}",
            f"## Notes\n\nMade-up notes about **{words}**.\n\n- First made-up point\n- Second point, with `some code`"))
        links = "".join(f"\n- See [[{paths[t]}]]" for t in CHAT_LINKS.get(name, []))
        body = notes + ("\n" if name in CHAT_NOTES else "") + links
        if name == "design-decisions":
            body += "\n\n<script>alert('escaping is broken')</script> [a link](https://notes.example/page)\n\n" + "A long made-up paragraph. " * 180
        if name == "setup":  # clearly different, so an import cannot mistake it for another memory
            body = "The old machine ran out of space often. Backups went to a blue external drive kept in the hallway cupboard."
        if name == "publishing-steps":
            body += f"\n\nPublish with the token {FAKE_TOKEN}."
        yield path, (f"---\nname: {name}\ndescription: {about}.\nsources: [{sources}]\n"
                     f"aliases:\n  - {alias}\n---\n\n{body}")


def build_chat(folder, now=None):
    """Two imports. The second one rewords a memory, adds one, and leaves one out."""
    now = now or time.time()
    conn = store.connect(Path(folder) / "graph.db")
    everything = dict(chat_memories())
    first = {k: v for k, v in everything.items() if "standing-desk" not in k}
    second = {k: v for k, v in everything.items() if "old-laptop" not in k}
    second["/topics/languages/spanish-progress.md"] += "\n\nNow practises every evening with a friend."
    for ts, memories in ((now - 6 * DAY, first), (now - HOUR, second)):
        items = [reported.item(*m) for m in memories.items()]
        plan = reported.compare(conn, "Claude chats", items)
        reported.save(conn, "Claude chats", "Claude", "claude_chat", items, ts, reported.counts(plan))
    conn.close()
    return Path(folder) / "graph.db"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        args = [a for a in sys.argv[1:] if a != "--chat"]
        port = int(args[0]) if args else 8765
        make = build_chat if "--chat" in sys.argv else build
        with api.Server(str(make(tmp)), port, str(PAGE)) as server:
            print(f"Open {server.url} (press Ctrl+C to stop)", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
