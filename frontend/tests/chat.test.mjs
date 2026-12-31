// node --test frontend/tests/chat.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { board, folderName, folders, placeOf, title } from "../security_graph/board.js";
import { blocks, inline, readMemory } from "../security_graph/text.js";
import { sourceName } from "../security_graph/model.js";

const sizes = [11, 11, 11, 2, 2, 2, 1, 1, 1, 1, 1, 1];
const memories = sizes.flatMap((n, f) => Array.from({ length: n }, (_, i) => ({ id: `${f}-${i}`, folder: `area/f${f}`, name: `Note ${i}` })));

test("names and folders are readable", () => {
  assert.equal(title("/work/projects/garden-plan.md"), "Garden plan");
  assert.equal(title("garden_plan"), "Garden plan");
  assert.equal(title("Already a title-like name"), "Already a title-like name");
  assert.deepEqual(placeOf({ label: "bread", data: { reported_folder: "topics/cooking" } }), { folder: "topics/cooking", name: "Bread" });
  assert.equal(placeOf({ label: "bread", data: {} }).folder, null);
  assert.deepEqual([folderName("a/b/c"), folderName(""), folderName(null)], ["b / c", "Top level", "No folder"]);
});

test("every memory sits inside its own folder's card and nothing overlaps", () => {
  const { positions, frames, centres } = board(memories, ["s1", "s2", "s3"], { width: 1200, height: 620 });
  assert.equal(positions.size, 48);
  assert.equal(frames.length, sizes.length); // folders this size are never split
  assert.equal(centres.length, 2);
  for (const f of frames) for (const id of f.ids) {
    const p = positions.get(id);
    assert.equal(memories.find((m) => m.id === id).folder, f.folder);
    assert.ok(Math.abs(p.x - f.x) + 95 <= f.width / 2 && Math.abs(p.y - f.y) + 22 <= f.height / 2, id);
  }
  frames.forEach((a, i) => frames.slice(i + 1).forEach((b) =>
    assert.ok(Math.abs(a.x - b.x) >= (a.width + b.width) / 2 || Math.abs(a.y - b.y) >= (a.height + b.height) / 2, `${a.id} overlaps ${b.id}`)));
});

test("a long folder continues on more cards, and an empty graph is fine", () => {
  const many = Array.from({ length: 100 }, (_, i) => ({ id: `${i}`, folder: null, name: `${i}` }));
  const { frames } = board(many, [], { width: 1200, height: 620 });
  assert.ok(frames.length > 1);
  assert.equal(frames.flatMap((f) => f.ids).length, 100);
  assert.equal(board([], [], { width: 1200, height: 620 }).positions.size, 0);
  assert.equal(folders(memories)[0][1].length, 11);
});

test("fields at the top are split from the text", () => {
  const { fields, body } = readMemory('---\nname: x\ndescription: "About: this"\nsources: [chat, cowork]\naliases:\n  - one\n  - two\n---\n\n# Title\ntext');
  assert.deepEqual(fields, { name: ["x"], description: ["About: this"], sources: ["chat", "cowork"], aliases: ["one", "two"] });
  assert.equal(body, "# Title\ntext");
  assert.deepEqual(readMemory("no fields\n---\nhere"), { fields: {}, body: "no fields\n---\nhere" });
  assert.equal(readMemory("---\nnever closed").body, "---\nnever closed");
});

test("Markdown becomes plain data, and HTML stays text", () => {
  assert.deepEqual(blocks("# Top\n\nOne\ntwo\n\n- a\n- b\n> q\n```\n<b>\n```").map((b) => [b.type, b.text]),
    [["heading", "Top"], ["text", "One two"], ["item", "a"], ["item", "b"], ["quote", "q"], ["code", "<b>"]]);
  assert.deepEqual(blocks("<script>alert(1)</script>"), [{ type: "text", text: "<script>alert(1)</script>" }]);
  assert.deepEqual(inline("a **b** `c` [[d]] [e](javascript:x)").map((s) => [s.type, s.text]),
    [["plain", "a "], ["bold", "b"], ["plain", " "], ["code", "c"], ["plain", " "], ["memory", "d"], ["plain", " "], ["plain", "e (javascript:x)"]]);
});

test("a source named by Claude is always shown as Claude's word", () => {
  assert.equal(sourceName({ label: "You", name: "You", data: { type: "reported" } }), "Claude says “You”");
});
