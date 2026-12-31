// Draws the model with Cytoscape.js. Labels are painted on a canvas, so they are never treated as HTML.
import { BOX, COLUMNS, TRUST, isChat, layout, sharedTrust, shorten, sourceName } from "./model.js";
import { board, folderName } from "./board.js";

const HEADINGS = { source: "Sources", memory: "Memories", session: "Sessions", tool: "Tools" };
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();

function style() {
  const text = css("text"), edge = css("edge");
  return [
    { selector: "node", style: {
      shape: "round-rectangle", ...BOX, label: "data(label)", color: text,
      "background-color": css("surface"), "border-width": 2, "border-color": css("none"),
      "font-family": "system-ui, sans-serif", "font-size": 12, "min-zoomed-font-size": 4 * devicePixelRatio, "line-height": 1.3,
      "text-wrap": "wrap", "text-max-width": 186, "text-valign": "center", "text-halign": "center" } },
    ...Object.keys(TRUST).map((t) => ({ selector: `node[trust = "${t}"]`, style: { "border-color": css(t) } })),
    { selector: "node[group]", style: { "border-style": "double", "border-width": 5 } },
    { selector: "edge", style: {
      width: 1.5, "line-color": edge, "target-arrow-color": edge, "target-arrow-shape": "triangle", "arrow-scale": 0.8,
      "curve-style": "straight", "source-endpoint": "50% 0", "target-endpoint": "-50% 0" } },
    { selector: "edge[evidence = 'possible']", style: { "line-style": "dashed" } },
    { selector: "edge[evidence = 'unknown']", style: { "line-style": "dotted" } },
    { selector: "edge[evidence = 'reported']", style: { "line-style": "dashed", "line-dash-pattern": [12, 4] } },
    { selector: "edge[bend]", style: { // both ends in one column: curve around its right side
      "curve-style": "unbundled-bezier", "edge-distances": "endpoints",
      "control-point-distances": "data(bend)", "control-point-weights": 0.5,
      "target-endpoint": "50% 0" } },
    { selector: "edge[back]", style: { "source-endpoint": "-50% 0", "target-endpoint": "50% 0" } },
    { selector: "edge[kind = 'mentions']", style: { width: 1, opacity: 0.55, "target-arrow-shape": "vee" } },
    // Claude chats: folder cards at the back, then links, then memories.
    { selector: "node[folder]", style: {
      width: "data(width)", height: "data(height)", "background-color": css("panel"), "border-width": 1, "border-color": css("line"),
      "text-valign": "top", "text-margin-y": 26, "font-size": 13, "font-weight": 600, "text-max-width": BOX.width,
      events: "no", "z-index-compare": "manual", "z-index": 0 } },
    { selector: "node[chat]", style: { "z-index-compare": "manual", "z-index": 3 } },
    { selector: "edge[chat]", style: { "z-index-compare": "manual", "z-index": 1 } },
    { selector: "edge[chat][kind = 'mentions']", style: { width: 2.5, opacity: 1, "line-color": css("text-2"), "target-arrow-color": css("text-2"), "target-arrow-shape": "triangle" } },
    { selector: ".faded", style: { opacity: 0.15 } },
    { selector: "edge[quiet]", style: { opacity: 0 } }, // source lines wait until something is picked
    { selector: "edge.traced", style: { width: 3, "line-color": text, "target-arrow-color": text, opacity: 1, "z-index": 2 } },
    { selector: "node.selected", style: { "border-width": 4, "background-color": css("panel"), "font-weight": 700 } },
    { selector: ".later", style: { visibility: "hidden" } },
  ];
}

export function createGraph({ box, headings, onPick }) {
  const cy = cytoscape({ container: box, style: style(), userZoomingEnabled: false, autoungrabify: true,
    boxSelectionEnabled: false, autounselectify: true, minZoom: 0.002, maxZoom: 2.5 });
  let repOf = (id) => id, centres = COLUMNS.map((_, i) => 95 + i * 300);
  let byHand = false; // the user moved or zoomed the view since it was last fitted

  let labels = [];
  function setHeadings(kinds) {
    labels = kinds.map((kind) => Object.assign(document.createElement("span"), { textContent: HEADINGS[kind] }));
    headings.replaceChildren(...labels);
  }
  setHeadings(COLUMNS);
  const moveHeadings = () => labels.forEach((el, i) => { el.style.left = `${cy.pan().x + centres[i] * cy.zoom()}px`; });
  cy.on("viewport resize", moveHeadings);
  cy.pan({ x: 30, y: 0 }); // so the headings fit before anything is drawn
  cy.on("dragpan", () => { byHand = true; });
  cy.on("resize", () => { if (!byHand) fit(); });
  cy.on("tap", (e) => onPick(e.target === cy || e.target.isEdge() ? null : e.target.id()));
  cy.on("mouseover", "node", () => { box.style.cursor = "pointer"; });
  cy.on("mouseout", "node", () => { box.style.cursor = ""; });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => cy.style(style()));

  const zoomBy = (factor, at = { x: cy.width() / 2, y: cy.height() / 2 }) => {
    byHand = true;
    cy.zoom({ level: cy.zoom() * factor, renderedPosition: at });
  };
  box.addEventListener("wheel", (e) => { // scroll moves, ctrl/cmd + scroll or a pinch zooms
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) zoomBy(Math.exp(-e.deltaY / 200), { x: e.offsetX, y: e.offsetY });
    else { byHand = true; cy.panBy({ x: -e.deltaX, y: -e.deltaY }); }
  }, { passive: false });

  // Show everything on display, as large as fits. Small graphs are not blown up.
  function fit() {
    const shown = cy.nodes().not(".later");
    if (!shown.length) return;
    byHand = false;
    cy.fit(shown, 24);
    if (cy.zoom() > 1.15) { cy.zoom(1.15); cy.center(shown); }
    moveHeadings();
  }

  // Claude chats: one card per folder, and memory links in front of everything else.
  function drawChat(model, base) {
    repOf = (id) => id;
    const shown = [...base.nodes].map((id) => model.nodes.get(id));
    const memories = shown.filter((n) => n.kind === "memory"), sources = shown.filter((n) => n.kind === "source");
    const placed = board(memories, sources.map((n) => n.id), { width: cy.width() - 48, height: cy.height() - 48 });
    setHeadings(sources.length ? ["source", "memory"] : ["memory"]);
    centres = placed.centres;
    const at = placed.positions, elements = [], same = sharedTrust(model);
    for (const f of placed.frames) {
      const name = placed.frames.some((o) => o.folder !== null) ? folderName(f.folder) : "";
      elements.push({ group: "nodes", position: { x: f.x, y: f.y },
        data: { id: f.id, folder: 1, members: f.ids, width: f.width, height: f.height, label: f.part ? `${shorten(name, 16)}, continued` : shorten(name, 28) } });
    }
    for (const n of shown) {
      const uses = model.links.filter((l) => l.source === n.id && base.links.has(l.id)).length;
      const label = n.kind === "source" ? `${sourceName(n)}\n${uses} ${uses === 1 ? "memory" : "memories"}`
        : `${shorten(n.name, 46)}${model.secrets.has(n.id) ? " · secret" : ""}`;
      elements.push({ group: "nodes", position: { ...at.get(n.id) },
        data: { id: n.id, chat: 1, trust: n.trust ?? "none", label: `${same ? "" : TRUST[n.trust]?.mark ?? ""} ${label}`.trim() } });
    }
    for (const l of model.links) {
      if (!base.links.has(l.id)) continue;
      const data = { id: l.id, chat: 1, source: l.source, target: l.target, evidence: l.evidence, kind: l.group };
      const from = at.get(l.source), to = at.get(l.target);
      if (l.group === "influence") data.quiet = 1;
      if (from.x > to.x) data.back = 1;
      if (from.x === to.x) data.bend = -Math.sign(to.y - from.y) * 50;
      elements.push({ group: "edges", data });
    }
    cy.elements().remove();
    cy.add(elements);
    moveHeadings();
  }

  // Redraw everything. `base` is what the filters allow; the slider then hides part of it in place.
  function draw(model, base, expanded, kinds = COLUMNS) {
    if (isChat(model)) return drawChat(model, base);
    const members = new Map();
    for (const [key, ids] of model.groups) if (!expanded.has(key)) for (const id of ids) members.set(id, key);
    repOf = (id) => members.get(id) ?? id;
    const placed = layout(model, base, repOf, { width: cy.width() - 48, height: cy.height() - 48 }, kinds);
    setHeadings(kinds);
    const at = placed.positions, elements = new Map();
    centres = placed.centres;
    for (const id of base.nodes) {
      const n = model.nodes.get(id), rep = repOf(id);
      if (elements.has(rep) || !at.has(rep)) continue;
      const trust = TRUST[n.trust];
      const files = model.groups.get(rep)?.length;
      const extra = n.kind === "tool" ? "" : trust ? `${trust.mark} ${trust.name}` : "No recorded source";
      const flags = (model.secrets.has(id) ? " · secret" : "") + (n.data.deleted ? " · deleted" : "");
      const data = { id: rep, trust: n.trust ?? "none", label: `${files ? `${files} repo files` : shorten(n.name)}\n${extra}${flags}`.trim() };
      if (files) data.group = 1;
      elements.set(rep, { group: "nodes", data, position: { ...at.get(rep) } });
    }
    for (const l of model.links) {
      const source = repOf(l.source), target = repOf(l.target), id = `${source}|${target}|${l.group}`;
      if (!base.links.has(l.id) || elements.has(id)) continue;
      const data = { id, source, target, evidence: l.evidence, kind: l.group };
      if (at.get(source).x > at.get(target).x) data.back = 1; // to a strip further left
      if (at.get(source).x === at.get(target).x) {
        const dy = at.get(target).y - at.get(source).y;
        data.bend = -Math.sign(dy) * Math.min(130, 40 + Math.abs(dy) / 4);
      }
      elements.set(id, { group: "edges", data });
    }
    cy.elements().remove();
    cy.add([...elements.values()]);
    moveHeadings();
  }

  function showOnly(model, now) {
    const keep = new Set([...now.nodes].map(repOf));
    for (const l of model.links) if (now.links.has(l.id)) keep.add(`${repOf(l.source)}|${repOf(l.target)}|${l.group}`);
    cy.batch(() => cy.elements().forEach((el) => {
      const members = el.data("members");
      el.toggleClass("later", members ? !members.some((id) => keep.has(id)) : !keep.has(el.id()));
    }));
  }

  function highlight(id, trace) {
    cy.batch(() => {
      cy.elements().removeClass("faded traced selected");
      if (!id) return;
      const nodes = new Set([id, ...trace.from, ...trace.to].map(repOf));
      const links = new Set(trace.links.map((l) => `${repOf(l.source)}|${repOf(l.target)}|influence`));
      cy.edges("[chat][kind = 'mentions']").forEach((e) => { // in chats, a memory's links matter as much as its source
        if (e.source().id() !== id && e.target().id() !== id) return;
        links.add(e.id()); nodes.add(e.source().id()); nodes.add(e.target().id());
      });
      cy.nodes("[!folder]").forEach((n) => { n.toggleClass("faded", !nodes.has(n.id())); });
      cy.edges().forEach((e) => { e.addClass(links.has(e.id()) ? "traced" : "faded"); });
      cy.getElementById(repOf(id)).addClass("selected");
    });
  }

  function reveal(id) {
    const node = cy.getElementById(repOf(id));
    if (!node.length) return;
    const b = node.renderedBoundingBox();
    if (b.x1 < 0 || b.y1 < 0 || b.x2 > cy.width() || b.y2 > cy.height()) cy.center(node);
  }

  return { draw, showOnly, highlight, reveal, fit, zoomBy, movedByHand: () => byHand };
}
