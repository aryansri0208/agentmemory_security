// node --test frontend/tests/model.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { buildModel, clean, layout, moments, projectNames, textNote, visible, wrap } from "../security_graph/model.js";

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
