// Tests for src/open-pdfs.js — one place per PDF, seen from a page.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { loadInVM } = require("./harness");

const KEY = "paper:roe-2025";

/** The page of the main window, with a placeholder for KEY on it. */
function load(api, over = {}) {
  const did = [], on = {}, pageOn = {};
  const line = { textContent: "", hidden: true };
  const document = {
    addEventListener: (type, fn) => { on[type] = fn; },
    querySelector: (sel) => (sel.startsWith("iframe") ? over.frame || null : null),
    querySelectorAll: (sel) => (sel.includes(".pdf-elsewhere-msg") ? [line] : []),
    getElementById: () => ({ innerHTML: "" }),
  };
  const state = { detached: null, detachedWindows: new Map([[KEY, true]]), panelPapers: new Map(), ...over.state };
  const { window } = loadInVM(["open-pdfs.js"], {
    document, state, CSS: { escape: (s) => s }, navigator: {}, pywebview: { api },
    addEventListener: (type, fn) => { pageOn[type] = fn; },
    escAttr: (s) => String(s), escHtml: (s) => String(s), tt: (k) => k,
    _hasPywebviewBridge: () => true,
    isDetachedElsewhere: (kind, id) => state.detachedWindows.has(`${kind}:${id}`), _panelHolderOf: () => null,
    _afterDetachChange: (...a) => did.push(["drawn", ...a]), selectPaper: (s) => did.push(["select", s]),
    SaveGuard: { settle: async () => over.saves !== false, close: () => did.push(["closed"]), renamed: () => {} },
    NoteWorkspace: { dropPdf: () => did.push(["dropped"]) }, ...over.globals,
  });
  const click = (attr) => on.click({ target: { closest: () => ({ hasAttribute: (a) => a === attr, getAttribute: () => KEY }) } });
  return { P: window.OpenPdfs, state, did, line, click, pageOn };
}
const soon = () => new Promise(r => setTimeout(r, 5));

test("Show it here draws the PDF only after the other window let go, at its page", async () => {
  // Catches the PDF being drawn here while the other window still has it.
  let letGo;
  const t = load({ take_pdf: () => new Promise(r => { letGo = r; }) });
  t.click("data-pdf-here");
  await soon();
  assert.equal(t.P.isMoving(KEY), true);
  assert.deepEqual(t.did, []);
  letGo({ ok: true, page: 12 });
  await soon();
  assert.deepEqual(t.did, [["drawn", "paper", "roe-2025"]]);
  assert.equal(t.state.detachedWindows.has(KEY), false);
  assert.equal(t.P.takePage(KEY), 12);
  assert.equal(t.P.takePage(KEY), null, "only once");
});

test("nothing moves when the other window can't save or doesn't answer, and that is said", async () => {
  // Catches a silent button, or the PDF opening here as well.
  for (const [why, words] of [["unsaved", /couldn't be saved/], ["no_answer", /isn't answering/]]) {
    const t = load({ take_pdf: async () => ({ ok: false, why }) });
    t.click("data-pdf-here");
    await soon();
    assert.match(t.line.textContent, words);
    assert.equal(t.line.hidden, false);
    assert.deepEqual(t.did, []);
    assert.equal(t.state.detachedWindows.has(KEY), true);
  }
});

test("a window that can't be raised is named; one that is gone frees the PDF", async () => {
  // Catches a dead Bring to front button.
  const t = load({ raise_pdf: async () => ({ ok: false, title: "Corpus — roe-2025", where: "window" }) });
  t.click("data-pdf-raise");
  await soon();
  assert.match(t.line.textContent, /couldn't bring “Corpus — roe-2025” to the front/);
  const g = load({ raise_pdf: async () => ({ ok: false, gone: true, title: "" }) });
  g.click("data-pdf-raise");
  await soon();
  assert.deepEqual(g.did, [["drawn", "paper", "roe-2025"]]);
});

test("a window asked to let go keeps its PDF when the last save fails", async () => {
  // Catches the viewer being taken away with unsaved highlights in it.
  const frame = () => ({ gone: false, remove() { this.gone = true; }, contentWindow: { PDFViewerApplication: { page: 4 } } });
  const bad = frame(), good = frame();
  assert.deepEqual({ ...await load({}, { frame: bad, saves: false }).P.giveUp(KEY) }, { ok: false, page: 4 });
  assert.equal(bad.gone, false);
  assert.deepEqual({ ...await load({}, { frame: good }).P.giveUp(KEY) }, { ok: true, page: 4 });
  assert.equal(good.gone, true);
  const note = load({}, { frame: frame(), state: { detached: { kind: "note", id: "n" } } });
  await note.P.giveUp(KEY);
  assert.deepEqual(note.did, [["dropped"]], "a note closes its panel");
});

test("a window that needed longer than the other side waits keeps its PDF", async () => {
  // Catches a blank pane: the launcher has given up and said that nothing moved.
  const frame = { gone: false, remove() { this.gone = true; }, contentWindow: {} };
  let now = 0;
  const did = [];
  const t = load({}, { frame, globals: { Date: { now: () => now },
    SaveGuard: { settle: async () => { now += 7500; return true; }, reopen: () => did.push("reopened") } } });
  assert.equal((await t.P.giveUp(KEY)).ok, false);
  assert.equal(frame.gone, false);
  assert.deepEqual(did, ["reopened"]);
  const launcher = fs.readFileSync(path.join(__dirname, "../../launcher.py"), "utf8");
  const page = fs.readFileSync(path.join(__dirname, "../../src/open-pdfs.js"), "utf8");
  assert.ok(Number(/LET_GO_MS = (\d+)/.exec(page)[1]) < 1000 * Number(/_ANSWER_S = ([\d.]+)/.exec(launcher)[1]));
});

test("a viewer another copy of the app already has is taken out again", async () => {
  // Catches two running copies showing one PDF, both saving.
  const pane = { innerHTML: "" };
  const frame = { closest: () => pane };
  const t = load({ claim_pdf: async () => "other_copy" }, { frame, state: { detachedWindows: new Map() } });
  await t.P.claimPane("papers", KEY);
  assert.deepEqual(t.did, [["closed"]]);
  assert.match(pane.innerHTML, /another copy of Corpus.*Try again/s);
  assert.doesNotMatch(pane.innerHTML, /Bring to front|Show it here/);
});

test("a renamed paper keeps its place, a deleted one frees it", () => {
  // Catches a rename making the main window think the PDF is free.
  const t = load({});
  t.pageOn["corpus-paper-moved"]({ detail: { old: KEY, new: "paper:roe-2025-1" } });
  assert.deepEqual([...t.state.detachedWindows.keys()], ["paper:roe-2025-1"]);
  t.pageOn["corpus-paper-moved"]({ detail: { old: "paper:roe-2025-1", new: null } });
  assert.equal(t.state.detachedWindows.size, 0);
});

test("in a browser the tab that has a PDF keeps it until it lets go", async () => {
  // Catches two tabs showing one PDF, and a lock that outlives its tab's use of it.
  const held = new Set();
  const locks = { request: async (name, _how, fn) => {
    if (held.has(name)) return fn(null);
    held.add(name);
    await fn({ name });
    held.delete(name);
  } };
  const tab = () => loadInVM(["open-pdfs.js"], { navigator: { locks }, setTimeout }).OpenPdfs;
  const [one, two] = [tab(), tab()];
  assert.equal(await one.tabClaim("papers", KEY), "ok");
  assert.equal(await two.tabClaim("papers", KEY), "other_tab");
  one.tabFree("papers");
  assert.equal(await two.tabClaim("papers", KEY, 300), "ok");
});
