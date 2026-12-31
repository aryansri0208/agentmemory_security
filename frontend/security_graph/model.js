// Pure logic: no page or drawing code, so it can be tested on its own.
export const COLUMNS = ["source", "memory", "session", "tool"];
export const TRUST = { // least trusted first
  outside: { name: "Outside", mark: "▲", about: "Web pages, searches, MCP results or downloads could have reached this." },
  unknown: { name: "Unknown origin", mark: "?", about: "There is no record of where some of this came from." },
  unverified: { name: "Not verified", mark: "◆", about: "Repo files, command output or pasted text could have reached this." },
  you: { name: "You", mark: "●", about: "Only text you typed is known to have reached this." },
};
const NORMAL = 0, INSTRUCTION = 1;
const byName = new Intl.Collator(undefined, { numeric: true }); // 2 before 10
export const BOX = { width: 190, height: 44 };
const GUTTER = 110;                            // between the four columns
const LOOSE = 64, TIGHT = 52, STRIP = 204;     // row height, row height once wrapped, strip width
const READABLE = 0.7;                          // below this zoom, labels are under about 8 px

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

// Project path -> shortest name that tells it apart: "shop", or "work/shop" when two folders are called shop.
export function projectNames(paths) {
  const all = [...new Set(paths)].map((path) => ({ path, parts: path.split("/").filter(Boolean) }));
  const end = (p, n) => clean(p.parts.slice(-n).join("/")) || p.path;
  return new Map(all.map((p) => {
    let n = 1;
    while (n < p.parts.length && all.some((o) => o !== p && end(o, n) === end(p, n))) n++;
    return [p.path, n < p.parts.length || p.parts.length === 1 ? end(p, n) : clean(p.path)];
  }));
}

export const projectsOf = (n) => n.data.projects ?? (n.data.project ? [n.data.project] : []);

// Chat memories live in their own graph. They are what Claude said it remembers, not files we read.
// A source Claude named itself could be called anything, even "You", so always say whose word it is.
export const sourceName = (n) => (n.data.type === "reported" ? `Claude says “${shorten(clean(n.label), 14)}”` : shorten(n.name));

// The trust level every item shares, if there is only one. Then each box need not repeat it.
export function sharedTrust(model) {
  const levels = new Set([...model.nodes.values()].filter((n) => n.kind !== "tool").map((n) => n.trust));
  return levels.size === 1 ? [...levels][0] : null;
}

export const isChat = (model) => model.origin === "claude_chat";

// Why some columns are missing, or nothing if they are all there.
export function columnNote(model, columns) {
  const missing = COLUMNS.filter((kind) => !columns.includes(kind)).map((kind) => `${kind}s`);
  if (!missing.length) return "";
  if (isChat(model)) {
    return (sharedTrust(model) === "unknown" ? "Every memory here has unknown origin. " : "")
      + "Sessions and tools are not shown, because Claude does not report which chats used a memory.";
  }
  const list = missing.length > 1 ? `${missing.slice(0, -1).join(", ")} or ${missing.at(-1)}` : missing[0];
  return `No ${list} recorded yet.`;
}

// Notes about a memory's record: where it came from, and how current it is.
export function memoryNotes({ data: d }) {
  if (!d.updated || d.text_saved === false) return d.deleted ? ["Deleted."] : []; // without text, the times are only of use
  const versions = `${d.versions} ${d.versions === 1 ? "version" : "versions"}`;
  if (!d.reported_by) return [`${versions}, last changed ${when(d.updated)}${d.deleted ? ". Deleted." : ""}`];
  const notes = [`Reported by ${clean(d.reported_by)} in a chat, not read from a file.`,
    `First seen with this text ${when(d.updated)}.`];
  if (d.versions > 1) notes.push(`${versions} of the text. Claude may word a memory differently each time, so this may not be a real change.`);
  if (d.not_seen_since) notes.push(`Not in the latest import. Last seen ${when(d.not_seen_since)}. Claude may have left it out, so it may still exist.`);
  return notes;
}

// Text that was never saved is not the same as an empty memory.
export const textNote = (n) => (n.data.text_saved === false
  ? "Not saved, because this memory is outside the projects you turned on or in a shared folder."
  : n.text ? "" : "This memory is empty.");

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
  return { origin: graph.origin, nodes, links: [...links.values()], secrets, background, groups: fileGroups(nodes, links.values()) };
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

// The columns with anything in them. Give it the whole graph: one emptied by a filter should stay.
export function usedColumns(model) {
  const kinds = new Set([...model.nodes.values()].map((n) => n.kind));
  return kinds.size ? COLUMNS.filter((kind) => kinds.has(kind)) : COLUMNS;
}

// How many rows and strips each column needs, so that everything fits the view with the largest labels.
// Columns stay single while that is readable. Taller ones wrap into strips side by side.
export function wrap(counts, view) {
  const tallest = Math.max(1, ...counts);
  const plan = (rows, gap) => {
    const strips = counts.map((n) => Math.max(1, Math.ceil(n / rows)));
    const width = strips.reduce((sum, s) => sum + (s - 1) * STRIP + BOX.width, 0) + GUTTER * (counts.length - 1);
    return { strips, gap, zoom: Math.min(view.width / width, view.height / (rows * gap)) };
  };
  const single = plan(tallest, LOOSE);
  if (single.zoom >= READABLE) return single;
  let best = plan(tallest, TIGHT);
  for (let rows = tallest - 1; rows > 0; rows--) {
    const next = plan(rows, TIGHT);
    if (next.zoom > best.zoom) best = next;
  }
  return best;
}

// The four columns keep their order. Rows are ordered to keep linked items near each other.
export function layout(model, shown, repOf, view = { width: 1100, height: 700 }, kinds = COLUMNS) {
  const columns = kinds.map(() => new Map());
  for (const id of shown.nodes) {
    const n = model.nodes.get(id), column = kinds.indexOf(n.kind);
    if (column >= 0) columns[column].set(repOf(id), n);
  }
  const rank = Object.keys(TRUST);
  const order = columns.map((c) => [...c].sort(([, a], [, b]) =>
    (rank.indexOf(a.trust) + 9) % 9 - (rank.indexOf(b.trust) + 9) % 9
    || (b.data.started ?? 0) - (a.data.started ?? 0) || byName.compare(a.name, b.name)).map(([id]) => id));
  const near = new Map();
  for (const l of model.links) {
    if (!shown.links.has(l.id)) continue;
    const a = repOf(l.source), b = repOf(l.target);
    near.set(a, [...(near.get(a) ?? []), b]);
    near.set(b, [...(near.get(b) ?? []), a]);
  }
  const y = new Map();
  const place = (ids) => ids.forEach((id, i) => y.set(id, i - (ids.length - 1) / 2));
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
  const positions = new Map(), centres = [], { strips, gap } = wrap(order.map((ids) => ids.length), view);
  let left = 0;
  order.forEach((ids, c) => {
    const rows = Math.ceil(ids.length / strips[c]);
    ids.forEach((id, i) => positions.set(id, {
      x: left + BOX.width / 2 + Math.floor(i / rows) * STRIP, y: ((i % rows) - (rows - 1) / 2) * gap }));
    const width = (strips[c] - 1) * STRIP + BOX.width;
    centres.push(left + width / 2);
    left += width + GUTTER;
  });
  return { positions, centres };
}
