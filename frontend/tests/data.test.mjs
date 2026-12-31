// node --test frontend/tests/data.test.mjs
import test from "node:test";
import assert from "node:assert/strict";

const stored = new Map([["token", "old"]]), sent = [], shown = [], listeners = {};
let status = 200, reloads = 0;
globalThis.location = { hash: "#token=new-1_a", pathname: "/", reload: () => reloads++ };
globalThis.history = { replaceState: (_, __, url) => { shown.push(url); location.hash = ""; } };
globalThis.sessionStorage = { getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v), removeItem: (k) => stored.delete(k) };
globalThis.addEventListener = (name, fn) => { listeners[name] = fn; };
globalThis.fetch = async (url, options) => { sent.push([url, options.headers["X-Token"]]); return { status, ok: status === 200, json: async () => ({}) }; };
const data = await import("../security_graph/data.js");

test("a token in the link replaces the stored one and leaves the address bar", async () => {
  assert.equal(stored.get("token"), "new-1_a");
  assert.deepEqual(shown, ["/"]);
  await data.getStatus();
  await data.getTrace("n1");
  assert.deepEqual(sent.map(([, token]) => token), ["new-1_a", "new-1_a"]);
  assert.ok(sent.every(([url]) => !url.includes("new-1_a")), "never in a URL");
});

test("a refused token is cleared", async () => {
  status = 401;
  await assert.rejects(data.getGraph(), data.LinkExpired);
  assert.equal(stored.has("token"), false);
});

test("a new link in an open tab is picked up", () => {
  location.hash = "#token=newer";
  listeners.hashchange();
  assert.equal(stored.get("token"), "newer");
  assert.equal(reloads, 1);
});

test("both dead ends give every way back", async () => {
  const help = /\/agent-memory-security:graph.*desktop app.*terminal.*newest link/;
  status = 401;
  await assert.rejects(data.getStatus(), help);
  globalThis.fetch = async () => { throw new TypeError("connection refused"); };
  await assert.rejects(data.getStatus(), help);
});
