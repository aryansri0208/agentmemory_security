// Pure logic: no page or drawing code, so it can be tested on its own.
export const COLUMNS = ["source", "memory", "session", "tool"];
export const TRUST = { // least trusted first
  outside: { name: "Outside", mark: "▲", about: "Web pages, searches, MCP results or downloads could have reached this." },
  unknown: { name: "Unknown origin", mark: "?", about: "There is no record of where some of this came from." },
  unverified: { name: "Not verified", mark: "◆", about: "Repo files, command output or pasted text could have reached this." },
  you: { name: "You", mark: "●", about: "Only text you typed is known to have reached this." },
};
const NORMAL = 0, INSTRUCTION = 1;
const COLUMN_GAP = 300, ROW_GAP = 64;

// Names come from memories and pages: drop control and text-direction characters that could disguise them.
export const clean = (s) => String(s ?? "").replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, " ").trim();
export const when = (ts) => new Date(ts * 1000).toLocaleString(undefined,
  { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
export const shorten = (s, n = 26) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

export function nameOf(node) {
  if (node.kind === "session") return when(node.data.started);
  const label = clean(node.label);
  if (node.kind === "source" && node.data.type === "file") return label.split("/").pop();
  return label.replace(/^https?:\/\//, "") || "(no name)";
}

export function buildModel(graph) {
  const nodes = new Map(), secrets = new Map(), background = new Map(), links = new Map();
  const add = (map, key, value) => map.set(key, [...(map.get(key) ?? []), value]);
  for (const n of graph.nodes) nodes.set(n.id, { ...n, name: nameOf(n) });
  for (const l of graph.links) {
    const source = nodes.get(l.source);
    if (!source || !nodes.has(l.target)) continue;
    if (l.kind === "contains") { add(secrets, l.source, nodes.get(l.target)); continue; }
    if (l.background !== NORMAL && !(l.background === INSTRUCTION && source.trust === "outside")) {
      add(background, l.source, l); // counted, not drawn
      continue;
    }
    const group = l.kind === "mentions" ? "mentions" : "influence";
    const id = `${l.source}|${l.target}|${group}`;
    const link = links.get(id) ?? { id, group, source: l.source, target: l.target, evidence: l.evidence, kinds: new Set(), times: [], count: 0 };
    if (l.evidence === "recorded") link.evidence = "recorded";
    link.kinds.add(l.kind);
    link.times.push(...l.times);
    link.count += l.count;
    links.set(id, link);
  }
  for (const [id, n] of nodes) if (n.kind === "secret") nodes.delete(id);
  return { nodes, links: [...links.values()], secrets, background, groups: fileGroups(nodes, links.values()) };
}

// Repo files with exactly the same targets become one item.
function fileGroups(nodes, links) {
  const targets = new Map();
  for (const l of links) {
    const n = nodes.get(l.source);
    if (n.kind === "source" && n.data.type === "file") targets.set(n.id, [...(targets.get(n.id) ?? []), l.target]);
  }
  const groups = new Map();
  for (const [id, to] of targets) {
    const key = "group|" + to.sort().join("|");
    groups.set(key, [...(groups.get(key) ?? []), id]);
  }
  return new Map([...groups].filter(([, ids]) => ids.length > 2));
}

const ownTime = (n) => (n.kind === "memory" ? [n.data.first_seen, n.data.updated] : n.kind === "session" ? [n.data.started, n.data.last_event] : null);

// Every moment something happened, for the slider.
export function moments(model) {
  const times = new Set();
  for (const n of model.nodes.values()) for (const t of ownTime(n) ?? []) if (t) times.add(t);
  for (const l of model.links) for (const pair of l.times) for (const t of pair) if (t) times.add(t);
  return [...times].sort((a, b) => a - b);
}

// What had appeared between two moments. This never changes colours or traces.
export function visible(model, lo, hi) {
  const nodes = new Set(), links = new Set();
  const inRange = ([from, to]) => from <= hi && to >= lo;
  const started = (id) => (ownTime(model.nodes.get(id))?.[0] ?? 0) <= hi;
  for (const n of model.nodes.values()) if (ownTime(n)?.[0] && inRange(ownTime(n))) nodes.add(n.id);
  const later = [];
  for (const l of model.links) {
    if (l.group === "mentions" || l.times.every(([from]) => !from)) { later.push(l); continue; }
    // A pair such as [read at, saved at] is only complete at its second time.
    // "used" pairs run from first to last use, so those start at the first.
    const pairs = l.kinds.has("used") ? l.times : l.times.map(([, to]) => [to, to]);
    if (!pairs.some(inRange) || !started(l.source) || !started(l.target)) continue;
    links.add(l.id); nodes.add(l.source); nodes.add(l.target);
  }
  for (const l of later) { // no useful time of their own: follow the memory they belong to
    if (!nodes.has(l.target) || (l.group === "mentions" && (!nodes.has(l.source) || l.times[0][0] > hi))) continue;
    links.add(l.id); nodes.add(l.source);
  }
  return { nodes, links };
}

// Columns are fixed. Rows are ordered to keep linked items near each other.
export function layout(model, shown, repOf) {
  const columns = COLUMNS.map(() => new Map());
  for (const id of shown.nodes) {
    const n = model.nodes.get(id), column = COLUMNS.indexOf(n.kind);
    if (column >= 0) columns[column].set(repOf(id), n);
  }
  const rank = Object.keys(TRUST);
  const order = columns.map((c) => [...c].sort(([, a], [, b]) =>
    (rank.indexOf(a.trust) + 9) % 9 - (rank.indexOf(b.trust) + 9) % 9
    || (b.data.started ?? 0) - (a.data.started ?? 0) || (a.name < b.name ? -1 : 1)).map(([id]) => id));
  const near = new Map();
  for (const l of model.links) {
    if (!shown.links.has(l.id)) continue;
    const a = repOf(l.source), b = repOf(l.target);
    near.set(a, [...(near.get(a) ?? []), b]);
    near.set(b, [...(near.get(b) ?? []), a]);
  }
  const y = new Map();
  const place = (ids) => ids.forEach((id, i) => y.set(id, (i - (ids.length - 1) / 2) * ROW_GAP));
  order.forEach(place);
  for (let sweep = 0; sweep < 6; sweep++) {
    for (const ids of sweep % 2 ? [...order].reverse() : order) {
      const mean = new Map(ids.map((id) => {
        const around = near.get(id) ?? [];
        return [id, around.length ? around.reduce((s, o) => s + y.get(o), 0) / around.length : y.get(id)];
      }));
      ids.sort((a, b) => mean.get(a) - mean.get(b));
      place(ids);
    }
  }
  const positions = new Map();
  order.forEach((ids, c) => ids.forEach((id) => positions.set(id, { x: c * COLUMN_GAP, y: y.get(id) })));
  return positions;
}
