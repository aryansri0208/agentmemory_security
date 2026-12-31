"""Memories an assistant lists itself, when there are no files to read.

Each import is a full list. It is compared with what we have, so the same memory
keeps its place when its title or wording changes a little. The assistant may skip
or reword memories, so one that is missing is "not seen", never deleted, and an
uncertain match becomes a new memory instead of being merged by guesswork.
"""
import json
import re
import secrets
from collections import defaultdict, namedtuple

from .events import Event
from .mask import mask
from .store import add_event, set_meta, transaction
from .sync import content_hash
from .update import update, upgrade

ALIKE = 0.7      # share of words two versions of one memory have in common
FEW_WORDS = 6    # shorter texts are too easy to mistake for each other
TITLE = 60

Item = namedtuple("Item", "title text hash secrets")
Known = namedtuple("Known", "key title text hash listed")
Plan = namedtuple("Plan", "matches missing repeated last_total last_time")


class Changed(Exception):
    """The database changed after the user confirmed."""


def item(title, text):
    """One reported memory, masked before anything else happens to it."""
    title, found = mask(" ".join(title.split()))
    text, more = mask(text.strip())
    if not title:
        start = " ".join(text.split())
        title = start if len(start) <= TITLE else start[:TITLE - 1] + "…"
    return Item(title, text, content_hash(text), sorted({*found, *more}))


def known(conn, group):
    """The latest version of every memory in a group."""
    result = {}
    for r in conn.execute("SELECT e.subject, e.ts, e.data, v.text, v.hash FROM events e LEFT JOIN memory_versions v"
                          " ON v.event_id = e.id WHERE e.project = ? AND e.kind = 'memory_listed' ORDER BY e.ts, e.id",
                          (group,)):
        before = result.get(r["subject"])
        text, digest = (r["text"], r["hash"]) if r["hash"] else (before.text, before.hash)
        result[r["subject"]] = Known(r["subject"], json.loads(r["data"])["title"], text, digest, r["ts"])
    return list(result.values())


def _simple(title):
    return " ".join(re.findall(r"\w+", title.casefold()))


def _pair_unique(items, old, key):
    """Match items that share a key, if only one on each side has it."""
    sides = [defaultdict(list), defaultdict(list)]
    for side, things in zip(sides, (items, old)):
        for thing in things:
            if key(thing):
                side[key(thing)].append(thing)
    return [(mine[0], sides[1][k][0]) for k, mine in sides[0].items() if len(mine) == 1 and len(sides[1].get(k, ())) == 1]


def _pair_alike(items, old):
    """Match texts with mostly the same words, if each has only one candidate."""
    words = lambda t: frozenset(re.findall(r"\w+", t.text.casefold()))
    new_words, old_words = [words(i) for i in items], [words(o) for o in old]
    close = []
    for i, a in enumerate(new_words):
        for j, b in enumerate(old_words):
            small, big = sorted((len(a), len(b)))
            if small >= FEW_WORDS and small >= ALIKE * big and len(a & b) >= ALIKE * len(a | b):
                close.append((i, j))
    lefts, rights = [i for i, _ in close], [j for _, j in close]
    return [(items[i], old[j]) for i, j in close if lefts.count(i) == 1 and rights.count(j) == 1]


def compare(conn, group, items):
    """Match a full list with what we have. Changes nothing."""
    unique = list({(_simple(i.title), i.hash): i for i in items}.values())
    old = known(conn, group)
    left, rest, matches = list(unique), list(old), []
    for pairs in (lambda: _pair_unique(left, rest, lambda t: (_simple(t.title), t.hash)),
                  lambda: _pair_unique(left, rest, lambda t: t.hash),
                  lambda: _pair_unique(left, rest, lambda t: _simple(t.title)),
                  lambda: _pair_alike(left, rest)):
        for mine, theirs in pairs():
            matches.append((mine, theirs))
            left.remove(mine)
            rest.remove(theirs)
    latest = max((k.listed for k in old), default=None)
    return Plan(matches + [(i, None) for i in left], rest, len(items) - len(unique),
                sum(k.listed == latest for k in old), latest)


def counts(plan):
    """What an import would do, in numbers only."""
    return {"total": len(plan.matches), "new": sum(old is None for _, old in plan.matches),
            "changed": sum(old is not None and old.hash != new.hash for new, old in plan.matches),
            "missing": len(plan.missing), "repeated": plan.repeated, "last_total": plan.last_total}


def save(conn, group, by, origin, items, now, expected):
    """Save a full list, if it still does what `expected` (from `counts`) told the user."""
    with transaction(conn):
        plan = compare(conn, group, items)
        if counts(plan) != expected:
            raise Changed
        if plan.last_time is not None:
            now = max(now, plan.last_time + 1)  # later than the last import, even if the clock went back
        for new, old in plan.matches:
            key = old.key if old else f"{group}/{secrets.token_hex(8)}"
            # Any change happened at some unknown time since the memory was last listed.
            event = add_event(conn, Event(now, "memory_listed", key, group, data={
                "by": by, "title": new.title, "since": old.listed if old else 0.0}))
            if old is None or old.hash != new.hash:
                conn.execute("INSERT INTO memory_versions (event_id, path, text, hash, secrets, owner)"
                             " VALUES (?,?,?,?,?,?)", (event, key, new.text, new.hash, ",".join(new.secrets), group))
        set_meta(conn, "origin", origin)
    upgrade(conn)
    update(conn)
