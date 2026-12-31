// node --test frontend/tests/model.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { buildModel, clean, columnNote, isChat, layout, memoryNotes, moments, projectNames, textNote, usedColumns, visible, wrap } from "../security_graph/model.js";

const source = (id, type = "web", trust = "outside") => ({ id, kind: "source", label: id, trust, data: { type, trust } });
const memory = (id, at, trust = "outside") => ({ id, kind: "memory", label: id, trust, text: "", data: { first_seen: at, updated: at } });
const session = (id, at) => ({ id, kind: "session", label: id, trust: null, data: { started: at, last_event: at + 50 } });
const tool = (id) => ({ id, kind: "tool", label: id, trust: null, data: {} });
const link = (source, target, kind, times, more = {}) =>
  ({ source, target, kind, evidence: "recorded", background: 0, count: 1, times, ...more });

const example = () => buildModel({
  nodes: [source("web"), memory("m1", 100), memory("m2", 200), session("s", 300), tool("shell")],
  links: [link("web", "m1", "shaped", [[90, 100]]), link("m1", "m2", "shaped", [[150, 200]]),
    link("m2", "s", "loaded", [[310, 310]]), link("s", "shell", "used", [[320, 340]])],
});

test("the slider reveals items as they appeared", () => {
  const m = example();
  assert.deepEqual([...visible(m, 0, 95).nodes], []);
  assert.deepEqual([...visible(m, 0, 100).nodes].sort(), ["m1", "web"]);
  assert.equal(visible(m, 0, 199).links.size, 1);
  assert.equal(visible(m, 0, 320).links.size, 4);
  assert.equal(visible(m, 0, Infinity).nodes.size, 5);
  assert.deepEqual(moments(m).slice(0, 3), [90, 100, 150]);
});

test("the date filter hides older activity", () => {
  const shown = visible(example(), 305, Infinity);
  assert.ok(shown.nodes.has("s") && shown.nodes.has("m2") && !shown.nodes.has("web"));
});

test("an unknown origin with no time follows its memory", () => {
  const m = buildModel({ nodes: [source("u", "unknown", "unknown"), memory("m", 100)],
    links: [link("u", "m", "shaped", [[0, 0]], { evidence: "unknown" })] });
  assert.equal(visible(m, 0, 50).nodes.size, 0);
  assert.equal(visible(m, 0, 100).links.size, 1);
});

test("background loads are counted, not drawn, unless they carry outside content", () => {
  const nodes = (trust) => [memory("rules", 1, trust), session("s", 5)];
  const links = [link("rules", "s", "loaded", [[5, 5]], { background: 1 })];
  const quiet = buildModel({ nodes: nodes("unknown"), links });
  assert.equal(quiet.links.length, 0);
  assert.equal(quiet.background.get("rules").length, 1);
  assert.equal(buildModel({ nodes: nodes("outside"), links }).links.length, 1);
});

test("repo files with the same links are grouped", () => {
  const files = ["a", "b", "c", "d"].map((f) => source(f, "file", "unverified"));
  const m = buildModel({ nodes: [...files, memory("m", 9), memory("n", 9)],
    links: [...["a", "b", "c"].map((f) => link(f, "m", "shaped", [[1, 9]])), link("d", "n", "shaped", [[1, 9]])] });
  assert.deepEqual([...m.groups.values()], [["a", "b", "c"]]);
});

test("each kind has its own column and nothing overlaps", () => {
  const m = example(), at = layout(m, visible(m, 0, Infinity), (id) => id).positions;
  assert.deepEqual(["web", "m1", "s", "shell"].map((id) => at.get(id).x), [95, 395, 695, 995]);
  assert.equal(new Set([...at.values()].map((p) => `${p.x},${p.y}`)).size, 5);
});

test("tall columns wrap into strips, in order and without overlap", () => {
  const view = { width: 1100, height: 700 };
  assert.deepEqual(wrap([5, 8, 6, 5], view).strips, [1, 1, 1, 1]);
  const nodes = Array.from({ length: 200 }, (_, i) => memory(`m${i}`, i + 1)).concat(tool("shell"), session("s", 1));
  const m = buildModel({ nodes, links: [link("s", "shell", "used", [[1, 1]])] });
  const { positions } = layout(m, visible(m, 0, Infinity), (id) => id, view), at = [...positions];
  for (const [i, [a, p]] of at.entries()) for (const [b, q] of at.slice(i + 1)) {
    assert.ok(Math.abs(p.x - q.x) >= 190 || Math.abs(p.y - q.y) >= 44, `${a} overlaps ${b}`);
  }
  const memories = at.filter(([id]) => id.startsWith("m")).map(([, p]) => p.x);
  assert.ok(new Set(memories).size > 1 && Math.max(...memories) < positions.get("s").x && positions.get("s").x < positions.get("shell").x);
});

test("columns the whole graph never uses are left out", () => {
  const nodes = [source("u", "unknown", "unknown"), ...Array.from({ length: 60 }, (_, i) => memory(`m${i}`, i + 1, "unknown"))];
  const m = buildModel({ nodes, links: nodes.slice(1).map((n) => link("u", n.id, "shaped", [[0, 0]], { evidence: "unknown" })) });
  assert.deepEqual(usedColumns(m), ["source", "memory"]);
  assert.equal(usedColumns(example()).length, 4);
  assert.equal(usedColumns(buildModel({ nodes: [], links: [] })).length, 4);
  const { positions, centres } = layout(m, visible(m, 0, Infinity), (id) => id, undefined, usedColumns(m));
  assert.equal(centres.length, 2);
  assert.equal(positions.size, 61);
});

const reported = (id, more = {}) => {
  const n = memory(id, 1000, "unknown");
  Object.assign(n.data, { reported_by: "Claude", last_listed: 2000, not_seen_since: null, projects: ["Claude chats"], versions: 1, text_saved: true }, more);
  return n;
};

test("a chat graph is recognised and says why columns are missing", () => {
  const chat = buildModel({ origin: "claude_chat", nodes: [source("u", "unknown", "unknown"), reported("m")], links: [] });
  assert.equal(isChat(chat), true);
  assert.match(columnNote(chat, usedColumns(chat)), /^Every memory here has unknown origin.*Claude does not report which chats/);
  const code = buildModel({ origin: "claude_code", nodes: [source("u", "unknown", "unknown"), memory("m", 1)], links: [] });
  assert.equal(isChat(code), false);
  assert.equal(columnNote(code, usedColumns(code)), "No sessions or tools recorded yet.");
  assert.equal(columnNote(example(), usedColumns(example())), "");
  assert.deepEqual([...projectNames(["Claude chats"]).values()], ["Claude chats"]);
});

test("a chat memory says who reported it, and never that it was deleted", () => {
  const now = memoryNotes(reported("m")).join(" ");
  assert.match(now, /Reported by Claude in a chat, not read from a file/);
  assert.match(now, /First seen with this text/);
  assert.doesNotMatch(now, /last changed|Not in the latest/);
  const missing = memoryNotes(reported("m", { not_seen_since: 2000, versions: 2 })).join(" ");
  assert.match(missing, /Not in the latest import\. Last seen .*may still exist/);
  assert.match(missing, /may not be a real change/);
  assert.doesNotMatch(missing, /delete/i);
  const file = memory("m", 1000); file.data.versions = 1;
  assert.match(memoryNotes(file).join(" "), /^1 version, last changed/);
});

test("projects show a short name, longer only when two would match", () => {
  const names = projectNames(["/home/me/work/shop", "/home/me/old/shop", "/home/me/blog", "/home/me/blog", "/shop"]);
  assert.deepEqual(Object.fromEntries(names), { "/home/me/work/shop": "work/shop", "/home/me/old/shop": "old/shop", "/home/me/blog": "blog", "/shop": "shop" });
  const nested = [...projectNames(["/a/shop", "/x/a/shop", "/y/x/a/shop"]).values()];
  assert.equal(new Set(nested).size, 3);
});

test("text that was not saved is never called empty", () => {
  const note = (text, data) => textNote({ text, data });
  assert.match(note("", { text_saved: false }), /Not saved.*projects you turned on.*shared folder/);
  assert.match(note("", { text_saved: true }), /empty/);
  assert.equal(note("hello", { text_saved: true }), "");
});

test("names lose characters that could disguise them", () => {
  assert.equal(clean("safe\u202egpj.exe\n"), "safe gpj.exe");
});

test("page code never builds HTML from text or names another site", () => {
  const dir = new URL("../security_graph/", import.meta.url);
  for (const f of readdirSync(dir).filter((f) => /\.(js|html|css)$/.test(f))) {
    const code = readFileSync(new URL(f, dir), "utf8");
    assert.doesNotMatch(code, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(/, f);
    assert.doesNotMatch(code, /["'(]https?:\/\/\w/, f);
  }
});
