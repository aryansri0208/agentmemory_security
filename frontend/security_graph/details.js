// The side panel. Everything is added as text, never as HTML.
import { TRUST, clean, projectsOf, textNote, when } from "./model.js";

const KIND = { source: "Source", memory: "Memory", session: "Session", tool: "Tool" };
const EVIDENCE = { recorded: "Recorded", possible: "Possible", unknown: "No record" };

export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children); // strings become text nodes
  return node;
}

export function itemButton(node, note, onPick) {
  const button = el("button", { className: "item", type: "button", onclick: () => onPick(node.id) },
    el("span", { className: node.trust ? `trust-${node.trust}` : "" }, node.name), el("small", {}, note));
  return el("li", {}, button);
}

export function showHelp(panel) {
  panel.replaceChildren(
    el("h2", {}, "Pick an item"),
    el("p", {}, "Click anything in the graph to see what could have shaped it, and what it could have affected later."),
    el("p", { className: "muted" }, "A path is highlighted only if it could have happened in that order."),
    el("p", { className: "muted" }, "Scroll to move. Hold Ctrl or ⌘ and scroll to zoom."));
}

export function showGroup(panel, files, { onPick, onExpand }) {
  panel.replaceChildren(
    el("h2", {}, `${files.length} repo files`),
    el("p", { className: "muted" }, "Grouped because they link to the same memories."),
    el("button", { type: "button", onclick: onExpand }, "Show each file"),
    el("ul", { className: "items" }, ...files.map((n) => itemButton(n, clean(n.label), onPick))));
}

function times(link) {
  const known = link.times.filter(([from]) => from);
  if (!known.length) return "before recording began";
  const [from, to] = known.at(-1);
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

  const d = node.data, trust = TRUST[node.trust], out = [
    el("p", { className: "muted" }, KIND[node.kind]), el("h2", {}, node.name)];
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
  // Without saved text, the only times known are when it was used.
  if (node.kind === "memory" && d.updated && d.text_saved !== false) {
    out.push(el("p", { className: "muted" },
      `${d.versions} ${d.versions === 1 ? "version" : "versions"}, last changed ${when(d.updated)}${d.deleted ? ". Deleted." : ""}`));
  }
  if (d.partial) out.push(el("p", { className: "muted" }, "Recording started part-way through this session."));

  if (node.kind !== "source") out.push(...list("Could have been shaped by", trace.from, "Nothing recorded."));
  if (node.kind !== "tool") out.push(...list("Could have affected", trace.to, "Nothing recorded."));

  const secrets = model.secrets.get(node.id) ?? [];
  if (secrets.length) {
    out.push(el("h3", {}, "Secrets found"), ...secrets.map((s) =>
      el("p", {}, `${clean(s.label)} (hidden)${s.data.current ? "" : ", in an earlier version"}`)));
  }
  const mentions = model.links.filter((l) => l.group === "mentions" && (l.source === node.id || l.target === node.id));
  if (mentions.length) {
    out.push(el("h3", {}, "Mentions"), el("ul", { className: "items" }, ...mentions.map((l) => {
      const from = l.source === node.id;
      return itemButton(model.nodes.get(from ? l.target : l.source), from ? "Mentioned here" : "Mentions this", onPick);
    })));
  }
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
