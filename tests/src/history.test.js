// history.js: Back and Forward, alone (no page).
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");
const H = loadInVM(["history.js"]).HistoryNav;

const P = (mode, id, view = null) => ({ mode, id, view });
const ids = (h) => Array.from(h.snapshot().items).map((x) => `${x.mode}:${x.id}${x.view ? ":" + x.view : ""}`).slice();

test("each new place is recorded in order; the same place twice is one", () => {
  // Catches: recording on every render, so Back steps through the same paper.
  const h = H.create();
  h.record(P("papers", "a")); h.record(P("papers", "a")); h.record(P("papers", "b")); h.record(P("notes", "n1"));
  assert.deepEqual(ids(h), ["papers:a", "papers:b", "notes:n1"]);
});

test("the view is part of the place: Paper info and PDF are two places", () => {
  // Catches: Back landing on the paper but the wrong view.
  const h = H.create();
  h.record(P("papers", "a", "info")); h.record(P("papers", "a", "pdf"));
  assert.deepEqual(ids(h), ["papers:a:info", "papers:a:pdf"]);
});

test("Back and Forward walk the list and say what they can reach", async () => {
  const h = H.create();
  h.record(P("papers", "a")); h.record(P("papers", "b")); h.record(P("papers", "c"));
  assert.equal(h.canForward(), false);
  assert.equal((await h.step(-1)).id, "b");
  assert.equal((await h.step(-1)).id, "a");
  assert.equal(h.canBack(), false);
  assert.equal(await h.step(-1), null);
  assert.equal((await h.step(1)).id, "b");
  assert.equal(h.canForward(), true);
});

test("a new place after Back drops the Forward steps", async () => {
  // Catches: appending instead of truncating (Forward jumping somewhere never visited from here).
  const h = H.create();
  h.record(P("papers", "a")); h.record(P("papers", "b")); h.record(P("papers", "c"));
  await h.step(-1); await h.step(-1);
  h.record(P("papers", "d"));
  assert.deepEqual(ids(h), ["papers:a", "papers:d"]);
  assert.equal(h.canForward(), false);
});

test("places that no longer exist are skipped and dropped by the move", async () => {
  // Catches: Back landing on a deleted paper, or lit with nowhere to go.
  const gone = new Set();
  const h = H.create({ exists: (p) => !gone.has(p.id) });
  h.record(P("papers", "a")); h.record(P("papers", "b")); h.record(P("papers", "c"));
  gone.add("b");
  assert.equal(h.canBack(), true);
  assert.equal((await h.step(-1)).id, "a");
  assert.deepEqual(ids(h), ["papers:a", "papers:c"]);
  gone.add("a");
  assert.equal(h.canBack(), false);
  assert.equal(await h.step(-1), null);
});

test("a deleted place beside nothing else leaves Back greyed, not lit", () => {
  const h = H.create({ exists: (p) => p.id !== "a" });
  h.record(P("papers", "a")); h.record(P("papers", "b"));
  assert.equal(h.canBack(), false);
});

test("the guard runs before a move and can cancel it", async () => {
  // Catches: Back losing unsaved typing, or moving after the save failed.
  let ok = false, calls = 0;
  const h = H.create({ guard: async () => { calls++; return ok; } });
  h.record(P("notes", "n1")); h.record(P("papers", "a"));
  assert.equal(await h.step(-1), null);
  assert.equal(h.current().id, "a");
  ok = true;
  assert.equal((await h.step(-1)).id, "n1");
  assert.equal(calls, 2);
});

test("the guard is not asked when there is nowhere to go", async () => {
  let calls = 0;
  const h = H.create({ guard: async () => { calls++; return true; } });
  h.record(P("papers", "a"));
  assert.equal(await h.step(-1), null);
  assert.equal(calls, 0);
});

test("opening a tab then picking in it is one place; a view change is not merged", () => {
  // Catches: Back landing on the tab with nothing new to show; and a PDF/info
  // switch right after a tab switch swallowing the tab's own entry.
  const h = H.create();
  h.record(P("papers", "a", "info"));
  h.record(P("notes", null), { viaTab: true });
  h.record(P("notes", "n1"));
  assert.deepEqual(ids(h), ["papers:a:info", "notes:n1"]);
  const g = H.create();
  g.record(P("notes", "x"));
  g.record(P("papers", "a", "info"), { viaTab: true });
  g.record(P("papers", "a", "pdf"));
  assert.deepEqual(ids(g), ["notes:x", "papers:a:info", "papers:a:pdf"]);
});

test("only the first pick after a tab switch merges", () => {
  const h = H.create();
  h.record(P("notes", null), { viaTab: true });
  h.record(P("notes", "n1")); h.record(P("notes", "n2"));
  assert.deepEqual(ids(h), ["notes:n1", "notes:n2"]);
});

test("the list is capped, oldest dropped", () => {
  const h = H.create({ max: 5 });
  for (let i = 0; i < 12; i++) h.record(P("papers", "p" + i));
  assert.equal(h.snapshot().items.length, 5);
  assert.equal(h.current().id, "p11");
  assert.equal(h.snapshot().items[0].id, "p7");
});

// ---------- shortcuts ----------
const key = (k, o = {}) => ({ key: k, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, typing: false, ...o });

test("a Mac uses Cmd+[ and Cmd+], and not the Windows keys", () => {
  // Catches: both systems' keys accepted everywhere (Alt+Arrow also moves text on a Mac).
  assert.equal(H.shortcut(key("[", { metaKey: true }), true), -1);
  assert.equal(H.shortcut(key("]", { metaKey: true }), true), 1);
  assert.equal(H.shortcut(key("ArrowLeft", { altKey: true }), true), 0);
  assert.equal(H.shortcut(key("[", { ctrlKey: true }), true), 0);
});

test("Windows uses Alt+Left and Alt+Right, and not Ctrl+[", () => {
  assert.equal(H.shortcut(key("ArrowLeft", { altKey: true }), false), -1);
  assert.equal(H.shortcut(key("ArrowRight", { altKey: true }), false), 1);
  assert.equal(H.shortcut(key("[", { ctrlKey: true }), false), 0);
  assert.equal(H.shortcut(key("[", { metaKey: true }), false), 0);
});

test("no shortcut while typing, and plain arrows or Shift chords never count", () => {
  // Catches: Alt+Arrow in a note moving the page instead of the caret by word.
  assert.equal(H.shortcut(key("[", { metaKey: true, typing: true }), true), 0);
  assert.equal(H.shortcut(key("ArrowLeft", { altKey: true, typing: true }), false), 0);
  assert.equal(H.shortcut(key("ArrowLeft"), false), 0);
  assert.equal(H.shortcut(key("[", { metaKey: true, shiftKey: true }), true), 0);
});
