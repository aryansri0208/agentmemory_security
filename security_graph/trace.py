"""Follow links through time. A path counts only if it could have happened in order."""
import heapq
import math
from collections import defaultdict, namedtuple

from .events import INSTRUCTION, NORMAL, TRUST
from .update import SLACK

INFLUENCE = ("shaped", "loaded", "used")  # "mentions" and "contains" are not influence

# Instruction files load everywhere, so they count only when they carry outside content.
WITH_INSTRUCTIONS = (NORMAL, INSTRUCTION)

Edge = namedtuple("Edge", "src dst leave arrive background kind evidence")


class Graph:
    def __init__(self, conn):
        self.sources = {}   # source id -> trust
        self.kinds = {}
        self.out, self.into = defaultdict(list), defaultdict(list)
        for r in conn.execute("SELECT id, kind, json_extract(data, '$.trust') AS trust FROM nodes"):
            self.kinds[r["id"]] = r["kind"]
            if r["kind"] == "source":
                self.sources[r["id"]] = r["trust"]
        for r in conn.execute("SELECT * FROM links"):
            if r["kind"] in INFLUENCE:
                # A "used" link spans first to last use; the last one decides what could come before it.
                leave = r["t_to"] if r["kind"] == "used" else r["t_from"]
                edge = Edge(r["src"], r["dst"], leave, r["t_to"], r["background"], r["kind"], r["evidence"])
                self.out[r["src"]].append(edge)
                self.into[r["dst"]].append(edge)

    def forward(self, starts, allow=(NORMAL,), at=-math.inf):
        """Node -> earliest time that influence leaving `starts` at `at` could have reached it."""
        reached, queue = {}, [(at, s) for s in starts]
        while queue:
            at, node = heapq.heappop(queue)
            if node in reached:
                continue
            reached[node] = at
            for e in self.out[node]:
                if e.dst not in reached and e.background in allow and e.leave + SLACK >= at:
                    heapq.heappush(queue, (max(e.arrive, at), e.dst))
        return reached

    def backward(self, node, allow=(NORMAL,)):
        """Node -> latest time it could have had influence and still have reached `node`."""
        reached, queue = {}, [(-math.inf, node)]
        while queue:
            neg, n = heapq.heappop(queue)
            if n in reached:
                continue
            reached[n] = by = -neg
            for e in self.into[n]:
                if e.src not in reached and e.background in allow and e.arrive <= by + SLACK:
                    heapq.heappush(queue, (-min(e.leave, by), e.src))
        return reached

    def _of(self, level):
        return [s for s, t in self.sources.items() if t == level]

    def trace(self, node):
        """(nodes before, nodes after, edges), using the same rules as `trust`."""
        before, after, edges = set(), set(), set()

        def add_before(back, allow, reached=None):
            # `reached` limits the result to paths that begin where it began.
            for n, by in back.items():
                if reached is None or reached.get(n, math.inf) <= by + SLACK:
                    before.add(n)
                    for e in self.into[n]:
                        start = -math.inf if reached is None else reached.get(e.src, math.inf)
                        if (e.background in allow and max(e.arrive, start) <= by + SLACK
                                and start <= e.leave + SLACK):
                            edges.add(e)

        def add_after(reached, allow):
            for n, at in reached.items():
                after.add(n)
                edges.update(e for e in self.out[n] if e.background in allow and e.leave + SLACK >= at)

        add_before(self.backward(node), (NORMAL,))
        add_after(self.forward([node]), (NORMAL,))
        outside = self.forward(self._of("outside"), WITH_INSTRUCTIONS)
        add_before(self.backward(node, WITH_INSTRUCTIONS), WITH_INSTRUCTIONS, outside)
        if node in outside:
            add_after(self.forward([node], WITH_INSTRUCTIONS, outside[node]), WITH_INSTRUCTIONS)
        return before - {node}, after - {node}, edges

    def trust(self):
        """Node -> least trusted level that could have reached it. Tools have none."""
        result = {}
        for level in TRUST:
            allow = WITH_INSTRUCTIONS if level == "outside" else (NORMAL,)
            for node in self.forward(self._of(level), allow):
                if self.kinds[node] != "tool":
                    result.setdefault(node, level)
        return result
