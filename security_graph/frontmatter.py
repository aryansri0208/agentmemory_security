"""Fields that Claude's chat memories carry in their own text: a path as title, and frontmatter.

All of it is untrusted text and a claim, not evidence. Nothing here opens a path.
"""
import re
from collections import Counter, defaultdict

HEAD = 8000                                # characters searched for frontmatter
MAX_LABEL, MAX_DESCRIPTION, MAX_WORD = 120, 500, 60
MAX_ALIASES, MAX_SOURCES = 20, 8           # for one memory
MAX_SOURCE_NODES = 30                      # for the whole graph
MAX_LINKS = 100                            # from one memory

# Every part has a limit, so text such as "[[[[[[..." cannot make the search slow.
LINK = re.compile(r"\[\[([^\[\]\n|]{1,300})(?:\|[^\[\]\n]{0,300})?\]\]|\]\(([^()\[\]\s]{1,300}\.md)\)")
_ITEM = re.compile(r""""([^"]*)"|'([^']*)'|([^,\[\]\s"'][^,\]]*)""")


def _short(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _fields(text):
    """Field name -> its lines. Reads only the simple YAML these files use."""
    head = re.match(r"---[ \t]*\r?\n(.*?)\n---[ \t]*\r?(?:\n|\Z)", text[:HEAD], re.S)
    fields, lines = {}, []
    for line in head[1].splitlines() if head else ():
        start = re.match(r"([A-Za-z][\w-]{0,40}):(?:[ \t]+(.*))?$", line.rstrip())
        if start:
            lines = [start[2] or ""]
            fields.setdefault(start[1].lower(), lines)  # the first one counts
        else:
            lines.append(line.strip())
    return fields


def _one(lines, limit):
    if lines and re.fullmatch(r"[|>][+-]?", lines[0].strip()):
        lines = lines[1:]
    value = " ".join(lines).strip()
    if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return _short(value, limit)


def _many(lines, most):
    if any(line.startswith("- ") for line in lines):
        items = [line[2:].strip().strip("\"'") for line in lines if line.startswith("- ")]
    else:
        items = [a or b or c for a, b, c in _ITEM.findall(" ".join(lines))]
    items = [_short(i, MAX_WORD) for i in items]
    return list(dict.fromkeys(i for i in items if i and i not in ("null", "~")))[:most]


def _file_name(path):
    return re.sub(r"\.md$", "", path.rstrip("/").rsplit("/", 1)[-1], flags=re.I)


def describe(title, text):
    """(node data, aliases, sources) for one memory."""
    fields, d = _fields(text), {}
    if re.fullmatch(r"/[^\n]*[^/\n]\.md", title, re.I):
        d["reported_path"] = title
        d["reported_folder"] = title.rsplit("/", 1)[0].strip("/")
    name = _one(fields.get("name", []), MAX_LABEL)
    if "/" in name and name.lower().endswith(".md"):
        name = _file_name(name)
    d["label"] = name or _short(_file_name(title) if "reported_path" in d else title, MAX_LABEL)
    description = _one(fields.get("description", []), MAX_DESCRIPTION)
    if description:
        d["description"] = description
    return d, _many(fields.get("aliases", []), MAX_ALIASES), _many(fields.get("sources", []), MAX_SOURCES)


def common_sources(lists):
    """The source words that get their own node, so odd text cannot flood the graph."""
    counted = Counter(word for words in lists for word in words)
    return {word for word, _ in sorted(counted.items(), key=lambda c: (-c[1], c[0]))[:MAX_SOURCE_NODES]}


def _key(name):
    return re.sub(r"\.md$", "", re.sub(r"[#^].*", "", name, flags=re.S).strip().casefold())


class Names:
    """Finds the memory a [[link]] means, or nothing if more than one would fit."""

    def __init__(self):
        self.paths, self.endings, self.labels, self.aliases = (defaultdict(set) for _ in range(4))

    def add(self, node, data, aliases):
        path = data.get("reported_path")
        if path:
            parts = _key(path).strip("/").split("/")
            self.paths["/".join(parts)].add(node)
            for i in range(max(0, len(parts) - 10), len(parts)):
                self.endings["/".join(parts[i:])].add(node)
        self.labels[_key(data["label"])].add(node)
        for alias in aliases:
            self.aliases[_key(alias)].add(node)

    def find(self, link):
        key = re.sub(r"^(?:\.{0,2}/)+", "", _key(link))
        whole = [self.paths] if "/" in link else []
        for names in whole + [self.endings, self.labels, self.aliases]:
            if key and key in names:
                return next(iter(names[key])) if len(names[key]) == 1 else None
        return None
