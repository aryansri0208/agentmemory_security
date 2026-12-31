"""Neutral events. An adapter produces these; the updater turns them into a graph."""
from dataclasses import dataclass, field

KINDS = {
    "context_start",   # data: source = startup | clear | fork | resume | compact
    "user_prompt",
    "source_read",     # data: type = one of SOURCES
    "memory_load",     # data: background = 0 | 1 | 2, evidence, at_start
    "memory_write",    # data: via = tool | shell, existed
    "memory_seen",     # found on disk with no recorded write. data: since, baseline
    "memory_deleted",
    "memory_listed",   # an assistant reported it in an import. data: by, title, since
    "tool_use",        # subject is a TOOLS key or "mcp:<server>". data: failed
}

# Trust levels, least trusted first.
TRUST = ("outside", "unknown", "unverified", "you")

SOURCES = {  # type: (trust, fixed label or None to use the subject)
    "you": ("you", "You"),
    "file": ("unverified", None),
    "command": ("unverified", "Command output"),
    "paste": ("unverified", "Pasted text"),
    "unknown": ("unknown", "Unknown origin"),
    "earlier": ("unknown", "Earlier conversation"),
    "web": ("outside", None),
    "search": ("outside", "Web search"),
    "download": ("outside", None),
    "mcp": ("outside", None),
}

TOOLS = {
    "shell": "Run shell commands",
    "git_push": "Push to git",
    "edit_files": "Edit files",
    "network": "Use the network",
}

# How a memory reached a session. Background loads happen in nearly every session.
NORMAL, INSTRUCTION, INDEX = 0, 1, 2


@dataclass
class Event:
    ts: float
    kind: str
    subject: str = ""
    project: str = ""
    session_id: str = ""
    agent_id: str = None
    tool_use_id: str = None
    data: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError("unknown event kind")
        if self.kind == "source_read" and self.data.get("type") not in SOURCES:
            raise ValueError("unknown source type")
