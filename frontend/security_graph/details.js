// The side panel. Everything is added as text, never as HTML.
import { TRUST, clean, memoryNotes, projectsOf, sourceName, textNote, when } from "./model.js";
import { blocks, inline, readMemory } from "./text.js";
import { title } from "./board.js";

const KIND = { source: "Source", memory: "Memory", session: "Session", tool: "Tool" };
const EVIDENCE = { recorded: "Recorded", possible: "Possible", unknown: "No record", reported: "Reported by Claude, not recorded" };

export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children); // strings become text nodes
  return node;
}

export function itemButton(node, note, onPick) {
  const button = el("button", { className: "item", type: "button", onclick: () => onPick(node.id) },
    el("span", { className: node.trust ? `trust-${node.trust}` : "" }, node.data.type === "reported" ? sourceName(node) : node.name), el("small", {}, note));
  return el("li", {}, button);
}

export function showHelp(panel, chat) {
  panel.replaceChildren(
    el("h2", {}, "Pick an item"),
    ...(chat ? [el("p", {}, "Click a memory to read it and see which memories it links to."),
      el("p", {}, "Click a source to see which memories Claude listed under it.")]
      : [el("p", {}, "Click anything in the graph to see what could have shaped it, and what it could have affected later."),
        el("p", { className: "muted" }, "A path is highlighted only if it could have happened in that order.")]),
    el("p", { className: "muted" }, "Scroll to move. Hold Ctrl or ⌘ and scroll to zoom."));
}

export function showGroup(panel, files, { onPick, onExpand }) {
  panel.replaceChildren(
    el("h2", {}, `${files.length} repo files`),
    el("p", { className: "muted" }, "Grouped because they link to the same memories."),
    el("button", { type: "button", onclick: onExpand }, "Show each file"),
    el("ul", { className: "items" }, ...files.map((n) => itemButton(n, clean(n.label), onPick))));
}

// A memory's text with headings, lists and so on, built only from text nodes.
function formatted(body) {
  const box = el("div", { className: "text" });
  const spans = (text) => inline(text).map((s) => (s.type === "bold" ? el("strong", {}, s.text)
    : s.type === "code" ? el("code", {}, s.text) : s.type === "memory" ? el("span", { className: "memory", title: clean(s.text) }, title(s.text)) : s.text));
  for (const b of blocks(body)) {
    if (b.type === "item") {
      if (box.lastChild?.tagName !== "UL") box.append(el("ul"));
      box.lastChild.append(el("li", {}, ...spans(b.text)));
    } else if (b.type === "code") box.append(el("pre", {}, b.text));
    else box.append(el({ heading: "h3", quote: "blockquote", text: "p" }[b.type], {}, ...spans(b.text)));
  }
  return box;
}

const linkList = (model, node, onPick) => {
  const found = model.links.filter((l) => l.group === "mentions" && (l.source === node.id || l.target === node.id));
  return found.length ? [el("h3", {}, "Mentions"), el("ul", { className: "items" }, ...found.map((l) => {
    const from = l.source === node.id;
    return itemButton(model.nodes.get(from ? l.target : l.source), from ? "Mentioned here" : "Mentions this", onPick);
  }))] : [];
};

const secretList = (model, node) => {
  const found = model.secrets.get(node.id) ?? [];
  return found.length ? [el("h3", {}, "Secrets found"), ...found.map((s) =>
    el("p", {}, `${clean(s.label)} (hidden)${s.data.current ? "" : ", in an earlier version"}`))] : [];
};

// A memory Claude reported: what it says first, then what is known about it.
function chatMemory(model, node, trust, origins, onPick) {
  const { fields, body } = readMemory(node.text), description = clean(node.data.description ?? fields.description?.join(" "));
  const aliases = (fields.aliases ?? []).filter((a) => title(a) !== node.name);
  const muted = (text) => el("p", { className: "muted" }, text);
  return [
    muted(node.folder ? `Memory · ${node.folder}` : "Memory"), el("h2", {}, node.name),
    ...(description ? [el("p", {}, description)] : []),
    ...(body ? [formatted(body)] : description ? [] : [muted("This memory is empty.")]),
    ...linkList(model, node, onPick), ...secretList(model, node),
    el("h3", {}, "About this memory"),
    ...(trust ? [el("p", { className: `trust-${node.trust}` }, trust.name)] : []),
    ...memoryNotes(node).map(muted),
    ...(aliases.length ? [muted(`Also called: ${clean(aliases.join(", "))}`)] : []),
    ...origins,
    el("details", {}, el("summary", {}, "Original text"), ...(node.data.reported_path ? [muted(`Claude listed it as ${clean(node.data.reported_path)}`)] : []), el("pre", {}, node.text)),
  ];
}

function times(link) {
  const known = link.times.filter(([from]) => from);
  if (!known.length) return "time not known";
  const [from, to] = known.at(-1);
  if (link.evidence === "unknown") return `some time after ${when(from)}`; // the last check before the change
  if (link.kinds.has("used")) return `used ${link.count}×, last ${when(to)}`;
  if (link.kinds.has("shaped") && from !== to) return `seen ${when(from)}, saved ${when(to)}`;
  return when(to);
}

export function showNode(panel, model, node, trace, names, onPick) {
  const direct = new Map();
  for (const l of model.links) {
    if (l.group !== "influence") continue;
    if (l.source === node.id) direct.set(l.target, l);
    if (l.target === node.id) direct.set(l.source, l);
  }
  const list = (title, ids, empty) => {
    const known = ids.filter((id) => model.nodes.has(id)).map((id) => model.nodes.get(id));
    known.sort((a, b) => direct.has(b.id) - direct.has(a.id));
    const hidden = ids.length - known.length;
    return [
      el("h3", {}, title),
      known.length ? el("ul", { className: "items" }, ...known.map((n) => {
        const l = direct.get(n.id);
        return itemButton(n, `${KIND[n.kind]} · ${l ? `${EVIDENCE[l.evidence]}, ${times(l)}` : "through another item"}`, onPick);
      })) : el("p", { className: "muted" }, empty),
      ...(hidden ? [el("p", { className: "muted" }, `${hidden} more in other projects`)] : []),
    ];
  };

  const d = node.data, trust = TRUST[node.trust];
  if (node.kind === "memory" && d.reported_by) {
    panel.replaceChildren(...chatMemory(model, node, trust, list("Could have been shaped by", trace.from, "Nothing recorded."), onPick));
    panel.scrollTop = 0;
    return;
  }
  const out = [
    el("p", { className: "muted" }, KIND[node.kind]), el("h2", {}, node.data.type === "reported" ? sourceName(node) : node.name)];
  if (d.type === "reported") out.push(el("p", {}, "This is Claude’s own word for where these memories came from. We do not know what it covers, so their origin still counts as unknown."));
  if (trust) out.push(el("p", { className: `trust-${node.trust}` }, trust.name), el("p", { className: "muted" }, trust.about));
  else if (node.kind !== "tool") out.push(el("p", { className: "muted" }, "No source is recorded for this."));
  if (d.description) out.push(el("p", {}, clean(d.description)));
  const place = d.path ?? (node.kind === "source" ? node.label : "");
  if (place && clean(place) !== node.name) out.push(el("p", { className: "muted" }, clean(place)));
  const projects = projectsOf(node);
  if (projects.length) {
    out.push(el("p", { className: "muted" }, node.kind === "memory" ? "Owned, changed or used by: " : "Project: ",
      ...projects.flatMap((p, i) => [i ? ", " : "", el("span", { title: clean(p) }, names.get(p) ?? clean(p))])));
    if (node.kind === "session") out.push(el("p", { className: "muted" }, clean(d.project)));
  }
  if (node.kind === "memory") out.push(...memoryNotes(node).map((note) => el("p", { className: "muted" }, note)));
  if (d.partial) out.push(el("p", { className: "muted" }, "Recording started part-way through this session."));

  if (node.kind !== "source") out.push(...list("Could have been shaped by", trace.from, "Nothing recorded."));
  if (node.kind !== "tool") out.push(...list("Could have affected", trace.to, "Nothing recorded."));

  out.push(...secretList(model, node), ...linkList(model, node, onPick));
  const background = (model.background.get(node.id) ?? []).filter((l) => l.kind === "loaded");
  if (background.length) {
    const n = new Set(background.map((l) => l.target)).size;
    out.push(el("p", { className: "muted" }, `Loaded in the background of ${n} ${n === 1 ? "session" : "sessions"}. Not drawn.`));
  }
  if (node.kind === "memory") {
    const note = textNote(node);
    out.push(el("h3", {}, "Current text"), note ? el("p", { className: "muted" }, note) : el("pre", {}, node.text));
  }
  panel.replaceChildren(...out);
  panel.scrollTop = 0;
}
