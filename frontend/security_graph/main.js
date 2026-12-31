import { LinkExpired, getGraph, getStatus, getTrace } from "./data.js";
import { TRUST, buildModel, moments, visible, when } from "./model.js";
import { createGraph } from "./graph.js";
import { el, itemButton, showGroup, showHelp, showNode } from "./details.js";

const $ = (id) => document.getElementById(id);
const panel = $("details");
const graph = createGraph({ box: $("graph"), headings: $("columns"), onPick: pick });
const expanded = new Set();
let model, stamp, seen, times = [], selected = null, request = 0;

const latest = () => Number($("time").value) >= times.length - 1;
const from = () => (Number($("dates").value) ? Date.now() / 1000 - Number($("dates").value) * 86400 : 0);

function say(text) {
  $("message").textContent = text;
  $("message").hidden = !text;
}

async function load() {
  try {
    const data = await getGraph($("project").value);
    const next = JSON.stringify([$("project").value, data.nodes, data.links]);
    if (next === stamp) return;
    stamp = next;
    model = buildModel(data);
    listProjects(data);
    redraw();
    if (selected) await pick(selected);
  } catch (e) {
    if (!expired(e)) say(e.message);
  }
}

// The token is missing or old: stop asking, and say what to do. Anything already drawn stays.
function expired(e) {
  if (!(e instanceof LinkExpired)) return false;
  clearInterval(timer);
  document.removeEventListener("visibilitychange", check);
  request++; // ignore answers still on their way
  if (!model) say("");
  panel.replaceChildren(el("h2", {}, "Open the newest link"), el("p", {}, e.message));
  return true;
}

function listProjects(data) {
  if ($("project").value) return; // a filtered graph does not know about the others
  const all = new Set(data.nodes.flatMap((n) => n.data.projects ?? (n.data.project ? [n.data.project] : [])));
  $("project").replaceChildren(el("option", { value: "" }, "All projects"),
    ...[...all].sort().map((p) => el("option", { value: p, title: p }, p.split("/").pop() || p)));
}

function redraw() {
  const wasLatest = latest(), at = times[Number($("time").value)];
  const base = visible(model, from(), Infinity);
  graph.draw(model, base, expanded);
  times = moments(model).filter((t) => t >= from());
  $("time").max = Math.max(0, times.length - 1);
  $("time").value = wasLatest ? times.length : Math.max(0, times.findLastIndex((t) => t <= at));
  $("time").disabled = times.length < 2;
  $("regroup").hidden = !expanded.size;
  say(base.nodes.size ? "" : from() ? "Nothing happened in this period." : "No memories recorded yet.");
  moveTime();
}

function moveTime() {
  const at = latest() ? Infinity : times[Number($("time").value)];
  const now = visible(model, from(), at);
  graph.showOnly(model, now);
  $("time-label").textContent = latest() ? "Now" : when(at);
  $("time").setAttribute("aria-valuetext", $("time-label").textContent);
  const n = [...now.nodes].filter((id) => model.nodes.get(id).kind === "memory").length;
  $("count").textContent = `${n} ${n === 1 ? "memory" : "memories"}`;
}

async function pick(id) {
  const mine = ++request;
  if (model.groups.has(id)) {
    selected = null;
    graph.highlight(null);
    return showGroup(panel, model.groups.get(id).map((i) => model.nodes.get(i)),
      { onPick: pick, onExpand: () => { expanded.add(id); redraw(); showHelp(panel); } });
  }
  if (!id || !model.nodes.has(id)) {
    selected = null;
    graph.highlight(null);
    return showHelp(panel);
  }
  try {
    const trace = await getTrace(id);
    if (mine !== request) return; // something else was picked meanwhile
    selected = id;
    graph.highlight(id, trace);
    graph.reveal(id);
    showNode(panel, model, model.nodes.get(id), trace, pick);
  } catch (e) {
    if (!expired(e) && mine === request) panel.replaceChildren(el("p", {}, e.message));
  }
}

function search() {
  const words = $("search").value.trim().toLowerCase();
  const found = words && model ? [...model.nodes.values()].filter((n) =>
    `${n.name} ${n.label} ${n.data.description ?? ""}`.toLowerCase().includes(words)).slice(0, 20) : [];
  $("results").replaceChildren(...(found.length
    ? found.map((n) => itemButton(n, n.kind[0].toUpperCase() + n.kind.slice(1), (id) => { closeSearch(); pick(id); }))
    : [el("li", { className: "muted" }, "Nothing found")]));
  $("results").hidden = !words;
}
function closeSearch() { $("search").value = ""; $("results").hidden = true; }

$("legend").append(
  ...Object.entries(TRUST).reverse().map(([key, t]) => el("span", { className: `trust-${key}` }, t.name)),
  ...[["recorded", "Recorded"], ["possible", "Possible"], ["unknown", "No record"], ["mentions", "Mentions only"]].map(([key, name]) =>
    el("span", {}, el("i", { className: `stroke ${key}` }), name)),
  el("span", {}, "The slider shows what existed by then. Colours and traces always use the full history."));

$("project").onchange = () => { expanded.clear(); pick(null); load(); };
$("dates").onchange = redrawKeepingSelection;
$("time").oninput = moveTime;
$("search").oninput = search;
$("regroup").onclick = () => { expanded.clear(); redrawKeepingSelection(); };
$("fit").onclick = () => graph.fit();
$("zoom-in").onclick = () => graph.zoomBy(1.25);
$("zoom-out").onclick = () => graph.zoomBy(0.8);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeSearch(); if (model) pick(null); } });
document.addEventListener("click", (e) => { if (!e.target.closest(".search")) $("results").hidden = true; });
// Reload when something new is recorded. A failed check waits for the next one.
async function check() {
  if (document.hidden) return;
  try {
    const { events, pending } = await getStatus(), now = `${events}/${pending}`;
    if (now !== seen) { await load(); seen = now; }
  } catch (e) { expired(e); /* otherwise the page keeps showing what it has */ }
}
document.addEventListener("visibilitychange", check);
const timer = setInterval(check, 10000);

function redrawKeepingSelection() {
  if (!model) return;
  redraw();
  if (selected) pick(selected);
}

showHelp(panel);
load();
