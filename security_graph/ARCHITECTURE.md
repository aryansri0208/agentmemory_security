# Security graph architecture

Status: backend built. The frontend is built separately and reads the data in
section 7. Checked against the Claude Code docs on 30 December 2026 (v2.1.358).

## 1. Purpose

For every memory, answer two questions:

1. What could have shaped it?
2. What could it have affected later?

Phase 1 records these paths. It does not score risk, simulate attacks, suggest
fixes or block anything.

## 2. How it fits together

```
Claude Code hooks (async)          Project turned on: its memory files
   |                                  |
   v                                  v
Claude Code adapter  <----------------+     hook data or files -> events
   |
   v
Mask                 removes secrets before anything is saved
   |
   v
Event log            append-only history, the source of truth
   |
   v
Graph updater        applies new events to the stored graph
   |
   v
Stored graph         nodes and links, always current
   |
   v
Trace and export     plain data for the frontend
```

**The graph is stored and updated in the background after every event.** The
event log is still kept, so the graph can be rebuilt from scratch when a rule
changes.

Each app has one adapter file, so a change to Claude Code's hooks or the desktop
app affects one place, and the engine can be tested with made-up events. Claude
chat memories come in another way: see "Claude chat memories" in section 5.

## 3. Graph model

Four columns, left to right: **Sources -> Memories -> Sessions -> Tools**.

### Nodes

| Node | What it is | Identified by |
|---|---|---|
| Source | Where text came from | Kind plus URL, file path or MCP tool |
| Memory | One auto memory file or instruction file (`CLAUDE.md`, rules) | File path |
| Session | One continuous context; `/clear` starts a new one | Session ID plus start event |
| Tool | Something the agent can do | Capability name |
| Secret | A masked secret found in a memory | Memory plus secret type |

A memory is one node with a version history. Secrets sit under their memory.

### Links

| Link | Meaning | Evidence |
|---|---|---|
| Source -> Memory | Source was in context before the memory was saved | Possible |
| Unknown origin -> Memory | No recorded write explains this text | Unknown |
| Reported source -> Memory | The assistant says the memory came from there | Reported |
| Memory -> Memory | First was loaded before the second was saved | Possible |
| Memory -> Memory | First mentions the second with a `[[name]]` link. Does not affect colour | Recorded |
| Memory -> Session | Full text was read into the session | Recorded |
| Session -> Tool | Tool was used | Recorded |
| Memory -> Secret | Secret pattern found in the text | Recorded |

Hooks can show that a source was present, never that it caused a memory. So
source links are always "possible", including links from you.

### Trust levels

From most to least trusted. An item takes the colour of the least trusted
source that could have reached it, and keeps the full list of sources.

| Level | Applies to |
|---|---|
| You | Text you typed |
| Not verified | Repo files, ordinary command output, text you pasted |
| Unknown origin | Anything with no recorded source |
| Outside | Web pages, web searches, MCP results, output of `curl`, `wget` and `gh` |

Tools have no trust colour.

## 4. Rules that keep the graph honest

**Time order.** A path counts only if it could have happened in that order. A
memory loaded at 3:00 cannot have shaped a command run at 2:00. Each link keeps
the times it occurred, and a trace may only move forward in time. Hooks run in
parallel, so events within 2 seconds count as either order.

**Distrust sticks.** Rewriting or summarizing a memory keeps its earlier
sources.

**Background context.** The `MEMORY.md` index and instruction files load in
nearly every session. Treated as normal links, they would connect everything to
everything. They are recorded and shown as a count, but do not affect colour.
Exception: an instruction file with a recorded outside source counts normally.
*Known gap:* a harmful index line would not colour the graph. The Phase 2 scan
must check index lines directly.

**Memory only.** A web page can also influence a command in the same session
without any memory. That is ordinary prompt injection and is not drawn.

**Subagents.** They count as part of the session that started them. This may
link too much, but does not miss a path. Agent IDs are saved so we can refine it.

## 5. Recording

| Hook | What we record |
|---|---|
| `SessionStart` | New or continued context; compare memory files with the last known versions |
| `InstructionsLoaded` | Which instruction file loaded |
| `UserPromptSubmit` | That you typed something, and whether it included marked pasted text. Never the prompt itself |
| `PostToolUse` | Source reads, memory reads and writes, tool use |
| `PostToolUseFailure` | Same, marked failed. A failed command may still have done something |
| `Stop` | Nothing new. Checks memory files for changes and catches up |

How tool calls are read:

- `Read` or `Grep` in the memory folder is a memory load. Elsewhere it is a
  repo source.
- `Write` or `Edit` on a memory is a new version. We read the saved file rather
  than the tool input, because Claude Code can add a `modified` field to it.
- Every hook checks whether memory files changed. If one changed while a shell
  command ran, it is linked to that session as "possible".
- A memory that changed with no recorded write gets "unknown origin".

**Finding the memory folder:** use the `autoMemoryDirectory` setting if present,
otherwise the `memory/` folder for the main git repository (or the project root
outside git). It is not always beside the transcript: transcripts are filed by
working directory, but worktrees and subfolders share the repository's memory
folder. If no folder is found, say so.

### Chosen projects

Nothing is recorded until the user runs `/agent-memory-security:projects on` in a
project. The chosen projects are listed in `${CLAUDE_PLUGIN_DATA}/projects.json`. If
that file is missing or unreadable, every project is off.

- **Off means nothing is written.** The hook stops before it creates or changes any
  file, including the database and error log.
- **A project is its main folder.** Subfolders and git worktrees count as the main
  repository. A nested repository or a submodule is its own project.
- **A moved session stops recording** when `/cd` or `cd` takes it into a project that
  is off. Work inside a submodule still counts as the project's.
- **Text is saved only for files that belong to a chosen project:** its own memory
  folder, and instruction files inside it. Links are followed first, so a link to
  another project's file does not count.
- **Other memories it uses are shown without text,** with "unknown origin". That
  covers the personal `CLAUDE.md`, organization files and other projects' memories.
- **A shared memory folder counts as someone else's.** Nothing says which project
  wrote which memory there. `CLAUDE_CODE_PROJECT_DIR_NAME`, or an
  `autoMemoryDirectory` from user or managed settings or outside the project, makes
  a folder shared.

`off` stops recording and keeps the data. `delete` also deletes the project's data:

1. The project leaves the list first. Hooks check the list again inside every
   write, so one that is already running cannot add data back.
2. Its events and memory text are deleted, and the graph is rebuilt from the rest.
   Sources, links and sessions recorded by other projects stay. If its sessions
   wrote another project's memory, that text stays with "unknown origin".
3. The database is rewritten and its write-ahead log emptied, so deleted text is in
   neither file. If something keeps the database busy, the user is told to repeat it.

Memory files are only ever read.

### Turning a project on: the baseline

1. Find the project's memory folder.
2. Read, mask and save each memory as a `memory_seen` event.
3. Build the first graph: memories, links between them, masked secrets, and
   "unknown origin" as the source.

This is one transaction. If it does not finish, the next hook does it.

New activity then adds sources, sessions and tools to the same graph.

**Not built: history import.** Old session transcripts could show where some
memories came from, after asking first. Claude Code writes an undocumented
`originSessionId` into memories, which would help find the right transcript. We
keep it as `claimed_session`, because anyone can edit the file.

### Claude chat memories

A desktop extension (`desktop/`, `adapters/claude_chat.py`) adds the memories Claude
keeps for chats in the desktop app. Those are not files on this Mac, so the user
asks Claude to list them and Claude passes them to a small local MCP server. A
plugin cannot do this, because chats ignore a plugin's local server.

| Tool | What it does |
|---|---|
| `start_import` | Returns the steps Claude must follow |
| `add_memories` | Takes up to 25 numbered memories. Drafts stay in memory, never on disk |
| `finish_import` | Checks for gaps, asks the user, saves, and opens the page |
| `open_graph` | Opens the page |

- **Any chat text could make Claude call these tools.** So nothing is saved until the
  user clicks Save in a macOS dialog, which Claude cannot answer. Cancel, no answer
  in two minutes, an error, or the app closing all save nothing.
- **The dialog and tool results hold fixed words and counts only.** No memory text,
  link or token goes back to Claude.
- **Memories are marked as reported by Claude**, with "unknown origin". They were not
  read from a file, and Claude can skip or reword them.
- **Lost batches are caught, skipped memories are not.** Claude numbers the list, so
  gaps show. If the total falls by more than a fifth, the user is warned.
- **A missing memory is "not seen", never deleted.**
- **Matching** (`reported.py`): same text, then same title, then one clear match with
  mostly the same words. Anything uncertain becomes a new memory.
- **Fields in the text are used, as claims** (`frontmatter.py`). Titles are often paths
  such as `/work/plan.md`, and texts start with `name`, `description`, `sources` and
  `aliases`. They give the label, folder, description and `[[links]]`. A link that could
  mean two memories is not drawn. All fields have length and number limits.
- **`sources` earns no trust.** Each word, such as `chat` or `backfill`, becomes a source
  node with evidence "reported" and trust "unknown". The words are undocumented, and
  "chat" does not say who wrote the content. Without the field, it is unknown origin.
- **Saved graphs are upgraded** from their stored text when these rules change
  (`RULES` in `update.py`), so nobody has to import again.
- **The app may run two copies of the server.** Drafts belong to one copy, so batches
  split between them are refused and nothing is saved.
- **Its own database**, in `~/Library/Application Support/Agent Memory Security/`,
  because it needs separate consent and Claude Code can delete its own data folder.
  Nothing updates in the background. `claude_chat.py delete` deletes it all, and is
  not offered to Claude.

An export file could be added later as another caller of `reported.save`.

### Permanent install

`.claude-plugin/marketplace.json` lets Claude Code install the plugin from a local
folder. Claude Code runs such a plugin directly from that folder, so install it from
a separate clone. Then uncommitted edits here never run in real sessions, and
`git pull` in the clone is the update.

The data folder is named after how the plugin was loaded: `agent-memory-security-inline`
with `--plugin-dir`, `agent-memory-security-memory-graph` when installed. If both are
used, only the `--plugin-dir` copy runs, so nothing is recorded twice. Uninstalling the
plugin or removing its marketplace deletes the installed copy's graph, unless the
plugin is uninstalled with `--keep-data` first.

### Background updates

Each hook saves its event, then applies every event the graph has not seen yet.

- One update runs at a time, using a SQLite lock. If another hook holds it, this
  one leaves its event for the running update, which looks again before it stops.
  Reading the graph also catches up.
- The event and graph changes are saved in transactions, so a crash cannot leave
  a half-updated graph.
- Hooks can finish out of order. A new event makes the updater work out that
  session or memory folder again from all its events, so arrival order does not
  matter.
- There is no always-running process. Nothing runs while Claude Code is idle.

### Hook safety

- Run with `async: true` and move to a separate process, so Claude never waits
  and `claude -p` cannot stop a save half-way. Only `Stop` is waited for, about
  0.05 seconds at the end of a turn, so the last events are not lost.
- Always exit 0 and print nothing. `SessionStart` output would be added to
  Claude's context.
- Stop after 5 seconds, or 60 for the baseline. Claude Code does not enforce timeouts on async hooks.
- On error, add the error type and line number to `errors.log`, never its message.

## 6. Storage

One SQLite file, `${CLAUDE_PLUGIN_DATA}/graph.db`, readable only by you.

| Table | Holds |
|---|---|
| `events` | What happened and when. The source of truth |
| `memory_versions` | Masked text of each version of each memory, and the project it belongs to |
| `memory_files` | Size and time of each file, to notice changes quickly |
| `nodes`, `links` | The current graph |
| `meta` | Last event applied, and which projects have a baseline |

The exact columns are in `store.py`.

`nodes` and `links` can always be rebuilt from the
other tables. Trust is worked out when the graph is read, because it
depends on time order.

Event kinds: `context_start`, `user_prompt`, `source_read`, `memory_load`,
`memory_write`, `memory_seen`, `memory_deleted`, `memory_listed`, `tool_use`.

**Never stored:** prompts, page contents, file contents, command text, or URL
logins and query strings. Only memory text is kept, after masking.

Uninstalling the plugin deletes this data by default.

## 7. Data for the frontend

```
python3 -m security_graph export --db PATH [--project NAME]
python3 -m security_graph trace NODE_ID --db PATH
python3 -m security_graph status --db PATH
python3 -m security_graph rebuild --db PATH
```

Each prints JSON. From Python, use `load_graph` and `trace` in `query.py`.

### Local API

```
python3 -m security_graph serve --db PATH [--port 8765] [--static frontend/FOLDER]
```

| Request | Returns |
|---|---|
| `GET /api/graph` or `/api/graph?project=NAME` | Same as `export` |
| `GET /api/trace?node=NODE_ID` | Same as `trace` |
| `GET /api/status` | Same as `status`. Cheap, so poll this and reload the graph when `events` changes |
| `GET /` and other paths | Files from the `--static` folder, if given |

Every `/api/` request needs an `X-Token` header. The server makes a new token
each time it starts and prints a link, `http://127.0.0.1:PORT/#token=TOKEN`. In
Python, `api.Server` has it as `.token` and `.url`. The page's own files need no
token, because they hold no memory data.

Errors are `{"error": "message"}`: 400 missing `node`, 401 missing or wrong
token, 403 unexpected caller, 404
not found, 405 not a GET, 500 unreadable database, 503 no graph yet.

- Listens on `127.0.0.1` only, and opens the database read-only. Unlike the
  commands above, it does not apply waiting events; hooks do that.
- Refuses any request with an unexpected `Host` or `Origin`, or that the browser
  marks as coming from another site. So the page must be served from the same
  address, which is what `--static` is for. Links from other sites may open the
  page itself, but never `/api/`.
- Pages may load only their own files. Inline scripts and CDNs are blocked;
  inline styles are allowed.
- The caller is checked first, then the token, then the request. So a caller
  without the token cannot learn which endpoints or nodes exist.
- The token is never written to disk or logged. The page should remove it from the
  address bar, keep it in `sessionStorage`, and drop it on a 401. Do not pass the
  link or token to a shell command, because other accounts may see its arguments.
- The token stops other accounts and programs without access to your files. It
  cannot stop a program running as you, which can read the database directly.

### Opening it from Claude Code

`/agent-memory-security:graph` runs `skills/graph/server.py`, which starts the
API and page in the background and opens the browser. Add `stop` to stop the
server, or `link` to print the link instead.

- Claude sees what the script prints, so it prints a memory count and never memory
  text. Only `link` prints the token, which then stays in the conversation.
- The script passes the link to macOS's `osascript` through stdin, so it appears in
  no command's arguments. Elsewhere it cannot open the browser, so use `link`,
  ideally in a separate terminal.
- The system picks a free port. Starting again replaces the old server and its link.
- The server holds a lock on `server.lock` while it runs, so `stop` never signals
  another program. It stops by itself after an hour without a request that
  carries the token.
- Only the user can start the skill, and it approves only its three exact commands.

### Format

**Node:** `id` (stable), `kind` (source, memory, session, tool, secret), `label`,
`trust` (you, unverified, unknown, outside, or null), `data`, and `text` for
memories. A memory with `data.text_saved` false was used but its text was not
saved, so say that instead of showing it as empty. `data.projects` lists the projects
that own, wrote or used it.

The graph's `origin` is `claude_code` or `claude_chat`. Chat memories have no `path`,
but can have `reported_path` and `reported_folder` ("" is the top level). These are not
files on this Mac. Their sources have type `reported` and `reported_by`. They also have
`reported_by`, `last_listed` (the last import that included it) and
`not_seen_since` (the same time if it was not in the latest import, otherwise null).
Their `updated` is the import where the current text was first seen.

**Link:** `source`, `target`, `kind`, `evidence` (recorded, possible, reported, unknown),
`background` (0 normal, 1 instruction file, 2 index), `count`, and `times`, a list
of `[left, arrived]` pairs in Unix seconds. For `used` links these are the first
and last use.

| Link kind | Meaning |
|---|---|
| `shaped` | Source or memory may have shaped a memory |
| `loaded` | Memory was read into a session |
| `used` | Session used a tool |
| `mentions`, `contains` | Structure only, not influence |

**Frontend rules**

- Show every `label`, `text` and `data` value as plain text, never as HTML. They
  can come from an attacker.
- Get click-to-trace results from `trace`. It returns `from` and `to` node ids, and
  the `links` on those paths, with the same identity fields as in `export`
  (`source`, `target`, `kind`, `evidence`, `background`). Following links without checking times
  shows paths that could not have happened.
- Prefer `export` to reading the tables. If you do open the database, do not hold
  a write lock, or hooks may fail to save. SQLite's read-only mode can fail when
  no hook is running, because the database uses a write-ahead log.

## 8. Files

```
.claude-plugin/plugin.json
hooks/hooks.json
skills/graph/              opens the graph page, or stops its server
skills/projects/           turns projects on or off, or deletes their data
adapters/claude_code.py    hook data -> events
adapters/claude_chat.py    desktop app chats -> events, over MCP
desktop/                   the desktop extension's manifest, and build.py
security_graph/            engine, no Claude-specific code
  events.py                event types and checks
  mask.py                  secret masking
  store.py                 SQLite
  update.py                events -> stored graph, and full rebuild
  projects.py              the chosen projects, and deleting a project's data
  frontmatter.py           fields in a chat memory's own text, and what its [[links]] mean
  reported.py              comparing lists of memories that an assistant reports
  sync.py                  baseline, and noticing changed memory files
  trace.py                 time-aware paths
  query.py                 data for the frontend
  api.py                   read-only local API
  __main__.py              command line
tests/
```

## 9. Known limits

- Files attached with `@` are not reported to hooks, so they can be missed.
- Shell output is classified by command name. A script that downloads
  something is marked "not verified", not "outside".
- A forked session does not name its parent in the hook data, so its earlier
  context is "unknown origin".
- A database locked for more than 3 seconds loses that hook's event.
- If a memory is edited by hand and then by Claude before any hook runs, the hand
  edit is not noticed.
- Claude Code gives `/x/a-b` and `/x/a/b` the same memory folder. Another project's
  settings can also point into a chosen project's folder. Either way, memories
  written there by the other project are treated as the chosen project's.
- If a path is over 200 characters, its memory folder cannot be confirmed, so it is
  treated as shared.
- Only the user can start the skills, but a program running as the user, including a
  command Claude is allowed to run, could still change the list of projects.
- Deleting data does not reach backups or snapshots of the disk.
- Work done while a session is in a project that is off is missing from its history.
- Claude may leave out chat memories, and nothing here can tell which.
- Chat memories pass through the chat, so they are in its history, unmasked.
- Masking finds known patterns. It can miss an unusual secret.
- Tools that were available but unused are not shown, because hooks do not
  report them.

## 10. Checked in real Claude Code

Run with a fake local model and made-up memories. The baseline, `CLAUDE.md`
loads, sources, saves, loads and shell use were all recorded, including from a
subfolder. Worktrees are covered by our own tests.

The graph skill was run the same way: it started and stopped the server, and the
token was in nothing sent to the model. With demo data, the default browser opened
the page and loaded the graph.

Still open:

1. Can Claude receive a memory's full text without a `Read` call? If so, some
   loads would be missed. This needs a real model.
2. Does `/clear` change the session ID? Not tested, but both cases are handled.

## 11. Backend tests cover

- A made-up web page -> memory -> rewritten memory -> later session -> shell
  path appears, with correct evidence labels.
- The same events in an impossible order produce no path.
- A chosen project's existing memories appear after the first hook.
- Nothing at all is written for a project that is off.
- Another project's memory text never reaches the database, whether it is read, saved,
  linked to, in a shared folder, or used from a chosen project.
- Deleting a project leaves the graph as if it had never been recorded, with none of
  its text in the database files, even while hooks are running.
- Events applied one by one, in any arrival order, give the same graph as a full
  rebuild.
- Many hooks running at once lose no events.
- A memory edited outside Claude shows "unknown origin".
- A fake secret appears nowhere in the database or export.
- Bad input, a locked database and a missing folder all exit 0 with no output.
- Chat imports save nothing without a click on Save, survive lost and repeated
  batches, and send no memory text, link or token back.
- The graph skill never prints memory text, keeps the token out of its output,
  arguments and files, leaves one server after many starts, and never stops
  another program.
