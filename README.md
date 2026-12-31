# Agent Memory Security

See what Claude remembers about you and your projects, and where each memory may have come from.

Claude keeps notes between conversations. Some come from what you typed, others from web pages, files or tools. This project draws those memories as a map in your browser, so you can look through them and spot the ones with no clear origin.

**This is not a security scanner.** It finds no vulnerabilities and blocks nothing. A scan for weak points is planned as Phase 2.

There are two parts. Install either one, or both:

| | Claude Code plugin | Claude chats extension |
|---|---|---|
| Shows | Memories in projects you choose | Memories Claude has from your chats |
| Works in | Claude Code | The Claude desktop app on a Mac |
| Updates | By itself, as you work | When you ask Claude to import again |

![The graph of a Claude Code project's memories](docs/images/claude-code.png)

![The graph of memories from Claude chats](docs/images/claude-chats.png)

## What you need

- A Mac. This has been tested on one Mac only: Apple silicon, macOS 26.5, Claude Code 2.1.358, and Python 3.9 and 3.14.
- Python 3.9 or newer. On a Mac, Apple's command line tools include it. To install them, run `xcode-select --install` in Terminal.

Linux has not been tested. The plugin may work there, but it can't open your browser, so you would use `/agent-memory-security:graph link` instead. Windows is not supported.

## Claude Code plugin

**Install.** In Terminal, with `GITHUB-OWNER` replaced by the account name in this page's address:

```
claude plugin marketplace add GITHUB-OWNER/agentmemory_security
claude plugin install agent-memory-security@memory-graph
```

**First use.** Nothing is recorded until you turn a project on. Open the project in Claude Code and type:

```
/agent-memory-security:projects on
```

This saves a copy of the project's current memories and records new activity from then on. Older memories show "Unknown origin", because nothing recorded how they were made. To see the graph:

```
/agent-memory-security:graph
```

**Everyday commands**

| Type this in Claude Code | What it does |
|---|---|
| `/agent-memory-security:projects list` | Shows which projects are on |
| `/agent-memory-security:projects off` | Stops recording this project and keeps its graph |
| `/agent-memory-security:projects delete` | Stops recording this project and deletes its graph |
| `/agent-memory-security:graph stop` | Closes the graph page's server |

**Update.** In Terminal, then start a new Claude Code session:

```
claude plugin marketplace update memory-graph
claude plugin update agent-memory-security@memory-graph
```

**Uninstall.** This also deletes every graph the plugin saved:

```
claude plugin uninstall agent-memory-security@memory-graph
```

To keep the graphs, add `--keep-data` to that command. Removing the `memory-graph` marketplace while the plugin is installed deletes the graphs too. Claude's own memories are never changed.

## Claude chats extension

**Install.**

1. Download `agent-memory-security.mcpb` from the [Releases page](../../releases).
2. In the Claude desktop app, open Settings > Desktop app > Extensions > Manage.
3. Drag the file in and click Install.

**First use.** In a normal chat, write:

> Import all your memories about me into my memory graph.

Claude lists its memories, then a window on your Mac shows how many it found. Nothing is saved unless you click **Save**. The graph then opens in your browser. Compare the number with the memory list in Claude's settings, because Claude may miss some.

To open the graph later, write "Open my memory graph." To bring it up to date, ask for the import again.

**Update.** Download the new file and drag it in again. It does not update by itself.

**Delete the saved data.** Quit the Claude app. In Finder, choose Go > Go to Folder, enter `~/Library/Application Support/`, move the `Agent Memory Security` folder to the Trash and empty it. Claude's own memories are not changed.

**Uninstall.** Remove the extension on the same Extensions page. Delete the folder above as well if you want the data gone.

## Your privacy

- **It stays on your Mac.** This project makes no network calls and has no tracking. The graph page is served only to your own computer, using a private link that changes each time.
- **What the plugin saves,** only for projects you turn on: the text of their memories and instruction files such as `CLAUDE.md`, and a record of activity. That record holds times, session IDs, file paths, web addresses without their query part, and the names of tools used. It does not save your prompts, Claude's replies or the commands Claude runs.
- **What the extension saves:** the text and titles of the memories Claude lists, and when it listed them.
- **Where:** the plugin uses `~/.claude/plugins/data/agent-memory-security-memory-graph/`. The extension uses `~/Library/Application Support/Agent Memory Security/`.
- **A chat import copies your memories into that chat.** Claude has to write them out to send them, so they become part of the chat's history, passwords included if a memory holds one.
- **Hiding secrets is not perfect.** Known formats, such as common API keys and "password: ...", are masked before anything is saved. Others can get through.
- **The saved files are not encrypted.** Other user accounts can't read them, but any program running as you can.

## Known limits

- Claude may skip or reword chat memories, and the extension can't tell which ones.
- Origins are often unknown. For chat memories, the only clue is Claude's own label, such as "chat", which doesn't say who wrote the content.
- In Claude Code, a link from a source means it was present before the memory was saved, not that it caused it.

## For developers

The design is described in [ARCHITECTURE.md](security_graph/ARCHITECTURE.md). Nothing needs installing to run the tests (the last command needs Node.js) or to build the extension:

```
python3 -m unittest discover -s tests -t .
python3 frontend/tests/test_page.py
node --test frontend/tests/*.mjs
python3 desktop/build.py
```

## License

[MIT](LICENSE). The graph drawing uses [Cytoscape.js](https://js.cytoscape.org), also under the [MIT license](frontend/security_graph/vendor/cytoscape.LICENSE).
