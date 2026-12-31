// Draws the model with Cytoscape.js. Labels are painted on a canvas, so they are never treated as HTML.
import { COLUMNS, TRUST, layout, shorten } from "./model.js";

const HEADINGS = { source: "Sources", memory: "Memories", session: "Sessions", tool: "Tools" };
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();

function style() {
  const text = css("text"), edge = css("edge");
  return [
    { selector: "node", style: {
      shape: "round-rectangle", width: 190, height: 44, label: "data(label)", color: text,
      "background-color": css("surface"), "border-width": 2, "border-color": css("none"),
      "font-family": "system-ui, sans-serif", "font-size": 12, "line-height": 1.3,
      "text-wrap": "wrap", "text-max-width": 186, "text-valign": "center", "text-halign": "center" } },
    ...Object.keys(TRUST).map((t) => ({ selector: `node[trust = "${t}"]`, style: { "border-color": css(t) } })),
    { selector: "node[group]", style: { "border-style": "double", "border-width": 5 } },
    { selector: "edge", style: {
      width: 1.5, "line-color": edge, "target-arrow-color": edge, "target-arrow-shape": "triangle", "arrow-scale": 0.8,
      "curve-style": "straight", "source-endpoint": "50% 0", "target-endpoint": "-50% 0" } },
    { selector: "edge[evidence = 'possible']", style: { "line-style": "dashed" } },
    { selector: "edge[evidence = 'unknown']", style: { "line-style": "dotted" } },
    { selector: "edge[bend]", style: { // both ends in one column: curve around its right side
      "curve-style": "unbundled-bezier", "edge-distances": "endpoints",
      "control-point-distances": "data(bend)", "control-point-weights": 0.5,
      "target-endpoint": "50% 0" } },
    { selector: "edge[kind = 'mentions']", style: { width: 1, opacity: 0.55, "target-arrow-shape": "vee" } },
    { selector: ".faded", style: { opacity: 0.15 } },
    { selector: "edge.traced", style: { width: 3, "line-color": text, "target-arrow-color": text, "z-index": 5 } },
    { selector: "node.selected", style: { "border-width": 4, "background-color": css("panel"), "font-weight": 700 } },
    { selector: ".later", style: { visibility: "hidden" } },
  ];
}

export function createGraph({ box, headings, onPick }) {
  const cy = cytoscape({ container: box, style: style(), userZoomingEnabled: false, autoungrabify: true,
    boxSelectionEnabled: false, autounselectify: true, minZoom: 0.2, maxZoom: 2.5 });
  let repOf = (id) => id;

  const labels = COLUMNS.map((kind) => {
    const span = document.createElement("span");
    span.textContent = HEADINGS[kind];
    headings.append(span);
    return span;
  });
  const moveHeadings = () => labels.forEach((el, i) => { el.style.left = `${cy.pan().x + i * 300 * cy.zoom()}px`; });
  cy.on("viewport resize", moveHeadings);
  cy.pan({ x: 125, y: 0 }); // so the headings fit before anything is drawn
  cy.on("tap", (e) => onPick(e.target === cy || e.target.isEdge() ? null : e.target.id()));
  cy.on("mouseover", "node", () => { box.style.cursor = "pointer"; });
  cy.on("mouseout", "node", () => { box.style.cursor = ""; });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => cy.style(style()));

  const zoomBy = (factor, at = { x: cy.width() / 2, y: cy.height() / 2 }) =>
    cy.zoom({ level: cy.zoom() * factor, renderedPosition: at });
  box.addEventListener("wheel", (e) => { // scroll moves, ctrl/cmd + scroll or a pinch zooms
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) zoomBy(Math.exp(-e.deltaY / 200), { x: e.offsetX, y: e.offsetY });
    else cy.panBy({ x: -e.deltaX, y: -e.deltaY });
  }, { passive: false });

  function fit() {
    const all = cy.elements();
    if (!all.length) return;
    cy.fit(all, 30);
    if (cy.zoom() > 1.15) { cy.zoom(1.15); cy.center(all); }
    if (cy.zoom() < 0.55) { // too tall to read: keep it readable and start at the top
      cy.zoom(Math.min(0.8, (cy.width() - 40) / 1100));
      cy.center(all);
      cy.panBy({ x: 0, y: 20 - all.renderedBoundingBox().y1 });
    }
    moveHeadings();
  }

  // Redraw everything. `base` is what the filters allow; the slider then hides part of it in place.
  function draw(model, base, expanded) {
    const members = new Map();
    for (const [key, ids] of model.groups) if (!expanded.has(key)) for (const id of ids) members.set(id, key);
    repOf = (id) => members.get(id) ?? id;
    const at = layout(model, base, repOf), elements = new Map();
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
      if (at.get(source).x === at.get(target).x) {
        const dy = at.get(target).y - at.get(source).y;
        data.bend = -Math.sign(dy) * Math.min(130, 40 + Math.abs(dy) / 4);
      }
      elements.set(id, { group: "edges", data });
    }
    cy.elements().remove();
    cy.add([...elements.values()]);
    fit();
  }

  function showOnly(model, now) {
    const keep = new Set([...now.nodes].map(repOf));
    for (const l of model.links) if (now.links.has(l.id)) keep.add(`${repOf(l.source)}|${repOf(l.target)}|${l.group}`);
    cy.batch(() => cy.elements().forEach((el) => { el.toggleClass("later", !keep.has(el.id())); }));
  }

  function highlight(id, trace) {
    cy.batch(() => {
      cy.elements().removeClass("faded traced selected");
      if (!id) return;
      const nodes = new Set([id, ...trace.from, ...trace.to].map(repOf));
      const links = new Set(trace.links.map((l) => `${repOf(l.source)}|${repOf(l.target)}|influence`));
      cy.nodes().forEach((n) => { n.toggleClass("faded", !nodes.has(n.id())); });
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

  return { draw, showOnly, highlight, reveal, fit, zoomBy, cy };
}
