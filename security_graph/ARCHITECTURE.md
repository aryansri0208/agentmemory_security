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
Claude Code hooks (async)          First run: existing memory files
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

Scope is Claude Code only. Hook parsing still stays in one file, the adapter, so
a change to Claude Code's hooks affects one place and the engine can be tested
with made-up events.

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

### First run: the baseline

There is no hook for "plugin installed", so the first hook of any kind that
finds no baseline starts it, in the background.

1. Find every project's memory folder in Claude Code's default location. A
   custom folder is added the first time its project is opened.
2. Read, mask and save each memory as a `memory_seen` event.
3. Build the first graph: memories, links between them, masked secrets, and
   "unknown origin" as the source.
4. Mark each project done, so an interrupted baseline continues next time.

New activity then adds sources, sessions and tools to the same graph.

**Not built: history import.** Old session transcripts could show where some
memories came from, after asking first. Claude Code writes an undocumented
`originSessionId` into memories, which would help find the right transcript. We
keep it as `claimed_session`, because anyone can edit the file.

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
| `memory_versions` | Masked text of each version of each memory |
| `memory_files` | Size and time of each file, to notice changes quickly |
| `nodes`, `links` | The current graph |
| `meta` | Last event applied, and which folders have a baseline |

The exact columns are in `store.py`.

`nodes` and `links` can always be rebuilt from the
other tables. Trust is worked out when the graph is read, because it
depends on time order.

Event kinds: `context_start`, `user_prompt`, `source_read`, `memory_load`,
`memory_write`, `memory_seen`, `memory_deleted`, `tool_use`.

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

### Format

**Node:** `id` (stable), `kind` (source, memory, session, tool, secret), `label`,
`trust` (you, unverified, unknown, outside, or null), `data`, and `text` for
memories.

**Link:** `source`, `target`, `kind`, `evidence` (recorded, possible, unknown),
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
adapters/claude_code.py    hook data -> events
security_graph/            engine, no Claude-specific code
  events.py                event types and checks
  mask.py                  secret masking
  store.py                 SQLite
  update.py                events -> stored graph, and full rebuild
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
- Masking finds known patterns. It can miss an unusual secret.
- Tools that were available but unused are not shown, because hooks do not
  report them.

## 10. Checked in real Claude Code

Run with a fake local model and made-up memories. The baseline, `CLAUDE.md`
loads, sources, saves, loads and shell use were all recorded, including from a
subfolder. Worktrees are covered by our own tests.

Still open:

1. Can Claude receive a memory's full text without a `Read` call? If so, some
   loads would be missed. This needs a real model.
2. Does `/clear` change the session ID? Not tested, but both cases are handled.

## 11. Backend tests cover

- A made-up web page -> memory -> rewritten memory -> later session -> shell
  path appears, with correct evidence labels.
- The same events in an impossible order produce no path.
- Existing made-up memories appear after the first hook.
- An interrupted baseline finishes on the next hook, with no duplicates.
- Events applied one by one, in any arrival order, give the same graph as a full
  rebuild.
- Many hooks running at once lose no events.
- A memory edited outside Claude shows "unknown origin".
- A fake secret appears nowhere in the database or export.
- Bad input, a locked database and a missing folder all exit 0 with no output.
