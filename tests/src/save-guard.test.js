// Tests for src/save-guard.js — the id sent with the viewer's saves, and the
// bar shown when one is refused.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { loadInVM } = require("./harness");

const VIEWER = "/vendor/pdfjs/web/viewer.html?file=" + encodeURIComponent("/pdf/roe-2025?paper=p1-2") + "#zoom=page-width";

function el() {
  const e = { className: "", children: [], textContent: "", setAttribute() {},
    classList: { contains: (c) => e.className.split(" ").includes(c) },
    appendChild(c) { e.children.push(c); }, remove() { e.gone = true; } };
  return e;
}

/** One page with one viewer. `answer(url, opts)`: the server, for the viewer and the page alike. */
function load(answer, { files = [], ...globals } = {}) {
  const sent = [], bars = [], listeners = {};
  const words = {}, notice = { hidden: true, querySelector: () => words };
  const document = { createElement: el, addEventListener: (type, fn, capture) => { listeners[type] = { fn, capture }; },
    getElementById: (id) => (id === "unsaved-notice" ? notice : (globals.elements || {})[id] || null) };
  const heard = {}, toasts = [];
  document.querySelectorAll = () => [frame];
  const ask = async (url, opts) => { sent.push([url, opts]); return answer(url, opts); };
  const { window } = loadInVM(["save-guard.js", ...files], { document, URLSearchParams, setTimeout, clearTimeout, fetch: ask,
    toast: (t) => toasts.push(t), addEventListener: (type, fn) => { heard[type] = fn; }, ...globals });
  const win = { fetch: ask };
  const frame = { contentWindow: win, getAttribute: () => VIEWER, closest: () => null, matches: () => true,
    before(b) { bars.push(b); }, get previousElementSibling() { return bars.filter(b => !b.gone).at(-1) || null; } };
  const list = (highlights) => heard.message({ source: win, data: { source: "corpus-highlights", type: "highlights", highlights } });
  return { G: window.SaveGuard, window, win, frame, sent, listeners, heard, list, toasts, notice, words, shown: () => bars.filter(b => !b.gone) };
}
const reply = (ok, body) => ({ ok, json: async () => body, clone() { return this; } });

test("the paper's id is read from the viewer's address; documents have none", () => {
  const { G } = load();
  assert.deepEqual({ ...G.targetOf(VIEWER) }, { api: "/api/paper/roe-2025/highlights", paperId: "p1-2" });
  const doc = "/vendor/pdfjs/web/viewer.html?file=" + encodeURIComponent("/document/ch-3/pdf");
  assert.deepEqual({ ...G.targetOf(doc) }, { api: "/api/document/ch-3/highlights", paperId: "" });
  assert.equal(G.targetOf("/vendor/pdfjs/web/viewer.html?file=%2Fother.pdf"), null);
});

test("a refused save says so above the PDF, and a later good one clears it", async () => {
  // Catches the viewer's own silence: it ignores the answer, so highlights
  // would look saved.
  let refuse = true;
  const t = load((url, opts) => (!opts ? reply(true, { highlights: [] })
    : refuse ? reply(false, { description: "Not saved: the paper shown here is now called roe-2025-1." }) : reply(true, {})));
  await t.G.guard(t.frame);
  const save = () => t.win.fetch("/api/paper/roe-2025/highlights", { method: "POST", headers: { a: "b" }, body: JSON.stringify({ highlights: [hl("a")] }) });
  await save();
  assert.equal(t.sent.at(-1)[1].headers["X-Corpus-Paper"], "p1-2");
  assert.equal(t.shown().length, 1);
  assert.match(t.shown()[0].children[0].textContent, /now called roe-2025-1.*stay on screen/);
  await save();
  assert.equal(t.shown().length, 1, "one bar, not one per try");
  refuse = false;
  await save();
  assert.equal(t.shown().length, 0);
});

test("highlights that can't be read are said to be, instead of looking absent", async () => {
  const t = load(() => reply(true, { highlights: [], unreadable: true }));
  await t.G.guard(t.frame);
  assert.match(t.shown()[0].children[0].textContent, /can't be read/);
});

test("every viewer frame is guarded, whichever pane drew it", () => {
  // `load` does not bubble: without capture no frame would be guarded.
  const t = load(() => reply(true, {}));
  assert.equal(t.listeners.load.capture, true);
  t.listeners.load.fn({ target: t.frame });
  assert.equal(t.win.corpusSaveGuard, true);
});

// ---------- before a PDF moves ----------

const hl = (id, note) => ({ id, page: 1, color: "#fe0", text: id, rects: [{ x: 1, y: 2, width: 3, height: 4 }],
                            created_at: "t", ...(note === undefined ? {} : { note }) });
const posts = (t) => t.sent.filter(([, o]) => o).map(([, o]) => JSON.parse(o.body));
const viewerSaves = (t, highlights) =>
  t.win.fetch("/api/paper/roe-2025/highlights", { method: "POST", headers: {}, body: JSON.stringify({ highlights }) });

test("a move saves what the viewer and the note cards still hold, once", async () => {
  // Catches the last highlight or the last words of a card lost in a move.
  const t = load((url, opts) => reply(true, opts ? {} : { highlights: [hl("a", "old"), hl("b")] }));
  await t.G.guard(t.frame);
  t.list([{ ...hl("a", "old"), absoluteY: 5 }, hl("b")]);
  assert.equal(await t.G.settle(t.frame), true);
  assert.deepEqual(posts(t), [], "nothing changed, nothing sent");
  t.G.reopen(t.frame);
  t.list([hl("a", "old"), hl("c")]);
  t.window.takeNoteCardEdits = () => [{ id: "a", note: "last words" }];
  assert.equal(await t.G.settle(t.frame), true);
  assert.deepEqual(posts(t), [{ changes: [hl("a", "last words"), hl("c")], removed: ["b"] }]);
  assert.equal(t.sent.at(-1)[1].headers["X-Corpus-Paper"], "p1-2");
});

test("a highlight the viewer has not reported yet is waited for", async () => {
  // Catches a move right after marking: the viewer lists a highlight only when its own delayed save runs.
  const t = load((url, opts) => reply(true, opts ? {} : { highlights: [] }));
  const on = {};
  t.win.addEventListener = (type, fn) => { on[type] = fn; };
  await t.G.guard(t.frame);
  on.pointerup();
  setTimeout(() => viewerSaves(t, [hl("new")]), 200);
  assert.equal(await t.G.settle(t.frame), true);
  assert.deepEqual(posts(t), [{ changes: [hl("new")], removed: [] }]);
});

test("a refused last save keeps the PDF where it is, saving for itself again", async () => {
  // Catches a move that goes ahead without the last highlight.
  let ok = false;
  const t = load((url, opts) => reply(!opts || ok, opts ? { description: "Not saved: disk full." } : { highlights: [] }));
  await t.G.guard(t.frame);
  t.list([hl("a")]);
  assert.equal(await t.G.settle(t.frame), false);
  assert.match(t.shown()[0].children[0].textContent, /disk full/);
  ok = true;
  await viewerSaves(t, [hl("a")]);
  assert.deepEqual(posts(t).at(-1), { changes: [hl("a")], removed: [] });
});

test("a viewer that never got its list removes nothing", async () => {
  // Catches a failed load emptying the file.
  const t = load((url, opts) => reply(true, opts ? {} : { highlights: [hl("a"), hl("b")] }));
  await t.G.guard(t.frame);
  t.list([]);
  await t.G.settle(t.frame);
  assert.deepEqual(posts(t), []);
});

test("a closing window sends only what changed, in a request that outlives it", async () => {
  // Catches the last words of a note card lost with the window, and a note taken away coming back.
  const t = load((url, opts) => reply(true, opts ? {} : { highlights: [hl("a", "x"), hl("b", "y")] }));
  await t.G.guard(t.frame);
  t.list([hl("a", "x"), hl("b", "y")]);
  t.G.cardSent(t.frame, { type: "update-note", id: "a", note: "words" });
  t.G.cardSent(t.frame, { type: "update-note", id: "b", note: "more" });
  t.G.cardSent(t.frame, { type: "delete-note", id: "b" });
  t.list([hl("a", "x"), hl("b")]);
  t.heard.pagehide();
  assert.deepEqual(posts(t), [{ changes: [hl("a", "words"), hl("b")], removed: [] }]);
  assert.equal(t.sent.at(-1)[1].keepalive, true);
});

test("a deleted paper's viewer saves nothing more", async () => {
  // Catches highlights of a deleted paper written to the next one of that name.
  const t = load((url, opts) => reply(true, opts ? {} : { highlights: [] }));
  await t.G.guard(t.frame);
  t.list([hl("a")]);
  t.G.close(t.frame);
  await viewerSaves(t, [hl("a"), hl("b")]);
  t.heard.pagehide();
  assert.equal(await t.G.settle(t.frame), true);
  assert.deepEqual(posts(t), []);
});

// ---------- a list that could not be read ----------

test("a mark in a viewer that opened without the saved highlights is added to them, and that is said", async () => {
  // Catches the viewer's whole list replacing the stored one: its own reading failed, the page's second one worked.
  const t = load((url, opts) => reply(true, opts ? {} : { highlights: [hl("old", "my words"), hl("b")] }));
  t.list([]);                                          // what the viewer got, before its frame had loaded
  await t.G.guard(t.frame);
  assert.match(t.shown()[0].children[0].textContent, /not shown here.*still saved/);
  await viewerSaves(t, [hl("new")]);
  assert.deepEqual(posts(t), [{ changes: [hl("new")], removed: [] }]);
  assert.match(t.shown()[0].children[0].textContent, /not shown here/, "a good save does not take the words away");
});

test("a mark made while the file can't be read is saved once it can", async () => {
  // Catches the mark being lost, or the earlier ones being replaced by it.
  let readable = false;
  const t = load((url, opts) => (opts ? reply(readable, { description: "Can't be read." })
    : reply(true, readable ? { highlights: [hl("old")] } : { highlights: [], unreadable: true })));
  t.list([]);
  await t.G.guard(t.frame);
  await viewerSaves(t, [hl("new")]);
  readable = true;
  t.G.reopen(t.frame);                                 // what the timer does
  await viewerSaves(t, [hl("new")]);
  assert.deepEqual(posts(t).at(-1), { changes: [hl("new")], removed: [] });
  assert.match(t.shown()[0].children[0].textContent, /not shown here/);
});

test("a highlight erased by the person is still removed, also when only the page's look failed", async () => {
  // Catches erased highlights coming back.
  for (const ok of [true, false]) {
    const t = load((url, opts) => reply(Boolean(opts) || ok, opts ? {} : { highlights: [hl("a"), hl("b")] }));
    t.list([hl("a"), hl("b")]);
    await t.G.guard(t.frame);
    assert.equal(t.shown().length, 0);
    await viewerSaves(t, [hl("b")]);
    assert.deepEqual(posts(t), [{ changes: [], removed: ["a"] }]);
  }
});

// ---------- a viewer that goes while something is unsaved ----------

test("marks that could not be saved are kept when the person goes on, and saved later", async () => {
  // Catches opening another paper throwing them away, and an older kept version replacing a newer one.
  let ok = false;
  const t = load((url, opts) => reply(!opts || ok, opts ? { description: "Not saved: disk full." } : { highlights: [] }));
  const pane = { querySelectorAll: () => [t.frame] }, empty = { querySelectorAll: () => [] };
  await t.G.guard(t.frame);
  t.list([hl("a", "old words"), hl("b")]);
  await t.G.settleIn(pane);
  assert.equal(t.notice.hidden, false);
  await t.G.saveKept();
  assert.match(t.words.textContent, /“roe-2025” are not saved yet\. Not saved: disk full\. Corpus keeps them/);
  t.heard["corpus-paper-moved"]({ detail: { old: "paper:roe-2025", new: "paper:roe-2025-1" } });
  ok = true;
  await t.G.settleIn(empty);
  const [url, opts] = t.sent.at(-1);
  assert.equal(url, "/api/paper/roe-2025-1/highlights");
  assert.equal(opts.headers["X-Corpus-Paper"], "p1-2");
  assert.deepEqual(JSON.parse(opts.body), { changes: [hl("a", "old words"), hl("b")], removed: [] });
  assert.equal(t.notice.hidden, true);
});

test("a newer version of a kept highlight wins", async () => {
  // Catches the kept one being saved over it at the next try.
  let ok = false;
  const t = load((url, opts) => reply(!opts || ok, opts ? {} : { highlights: [] }));
  await t.G.guard(t.frame);
  t.list([hl("a", "old words"), hl("b")]);
  await t.G.letGo(t.frame);
  ok = true;
  t.G.reopen(t.frame);
  await viewerSaves(t, [hl("a", "new words"), hl("b")]);
  await t.G.saveKept();
  assert.equal(posts(t).filter(p => p.changes.some(h => h.note === "old words")).length, 1, "only before saving worked again");
  assert.equal(t.notice.hidden, true);
});

/** One top-level function of a file that can't be loaded whole. */
function cut(file, head) {
  const src = fs.readFileSync(path.join(__dirname, "../../src", file), "utf8"), a = src.indexOf(head);
  return src.slice(a, src.indexOf("\n}\n", a) + 3);
}

test("a mark made while the PDF is on its way to a window of its own is saved", async () => {
  // Catches the moment between the save before the move and the old view being replaced.
  for (const answer of ["opened", "error"]) {
    let made;
    const state = { detachedWindows: new Map() }, stub = () => {};
    const t = load((url, opts) => reply(true, opts ? {} : { highlights: [] }), { state,
      location: { origin: "", pathname: "" }, detachKey: (k, i) => `${k}:${i}`, _hasPywebviewBridge: () => true,
      isDetachedElsewhere: () => false, OpenPdfs: { frameOf: () => t.frame, pageIn: () => 1 },
      _afterDetachChange: () => { t.gone = posts(t).length; },
      pywebview: { api: { open_detached: () => new Promise(r => { made = r; }) } } });
    vm.runInContext(cut("app.js", "async function openDetached("), t.window);
    await t.G.guard(t.frame);
    const moving = t.window.openDetached("paper", "roe-2025");
    await new Promise(r => setTimeout(r, 5));
    await viewerSaves(t, [hl("late")]);
    assert.deepEqual(posts(t), []);
    made(answer);
    await moving;
    await new Promise(r => setTimeout(r, 5));
    assert.deepEqual(posts(t), [{ changes: [hl("late")], removed: [] }]);
    if (answer === "opened") assert.equal(t.gone, 1, "saved before the old view went");
  }
});

test("a mark made while a note's panel waits for its next PDF is saved", async () => {
  // Catches the same moment in the panel, where the main window can take seconds to let go.
  for (const answer of ["ok", "busy"]) {
    let handed;
    const body = { set innerHTML(v) { t.gone = t.gone ?? posts(t).length; }, querySelectorAll: () => [t.frame] };
    const plain = { classList: { add() {} } };
    const t = load((url, opts) => reply(true, opts ? {} : { highlights: [] }), { files: ["note-workspace.js"],
      elements: { "note-workspace": plain, "nw-panel": plain, "nw-panel-body": body }, detachKey: (k, i) => `${k}:${i}`,
      state: { detached: { kind: "note", id: "n" }, panelSlug: "paper:roe-2025" }, api: async () => ({ pdf_url: "/pdf/b" }),
      OpenPdfs: { placeholderHtml: () => "", raise() {}, takePage() {} }, pdfViewerSrc: () => "",
      pywebview: { api: { set_panel_paper: (_n, key) => (key ? new Promise(r => { handed = r; }) : "ok") } } });
    t.window.document.querySelectorAll = (s) => (s.startsWith("iframe") ? [t.frame] : []);
    await t.G.guard(t.frame);
    const moving = t.window.NoteWorkspace.showPdf("paper", "b");
    await new Promise(r => setTimeout(r, 5));
    await viewerSaves(t, [hl("late")]);
    handed(answer);
    await moving;
    assert.deepEqual(posts(t), [{ changes: [hl("late")], removed: [] }]);
    assert.equal(t.gone, 1, "saved before the old view went");
  }
});
