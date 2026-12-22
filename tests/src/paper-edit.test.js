// Tests for src/paper-edit.js — the Edit details form and Delete.
//
// The module runs in a vm with stubbed app globals (api, toast, state,
// loadPapers, confirm); the routes themselves are covered by
// tests/test_paper_edit.py.

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { readText } = require("./harness");

const SRC = readText(path.join(__dirname, "..", "..", "src", "paper-edit.js"));

function load({ confirmAnswer = true, apiImpl } = {}) {
  const calls = { api: [], loadPapers: 0, toasts: [] };
  const pane = { innerHTML: "x", hidden: false };
  const ctx = {
    window: {},
    state: { selectedSlug: "roe-2025-2", detail: { slug: "roe-2025-2" } },
    confirm: () => confirmAnswer,
    api: async (url, opts) => { calls.api.push([url, opts]); return apiImpl ? apiImpl(url, opts) : {}; },
    toast: (m, kind) => calls.toasts.push([m, kind]),
    loadPapers: async () => { calls.loadPapers += 1; },
    loadPaperDetail: async () => {},
    refreshOpenNote: async () => {},
    SaveGuard: { headers: (id) => (id ? { "X-Corpus-Paper": id } : {}) },
    $: () => pane,
    escAttr: s => s, escHtml: s => s,
  };
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  return { PE: ctx.window.PaperEdit, ctx, calls, pane };
}

test("a typed DOI is sent alone, so the lookup decides every other field", () => {
  // Catches sending the old title/year with a DOI: the server would
  // then have two answers for the same field.
  const { PE } = load();
  assert.deepEqual(JSON.parse(JSON.stringify(PE.detailsPayload({ doi: " 10.1234/x ", title: "Old", year: "2025" }))),
                   { doi: "10.1234/x" });
});

test("an empty DOI sends the typed details", () => {
  // Catches a blank-but-spaces DOI field being treated as a DOI, which
  // the server rejects — the user could never save typed details.
  const { PE } = load();
  const p = PE.detailsPayload({ doi: "  ", title: "T", year: "2023", authors: "Li, J.", venue: "CogSci" });
  assert.deepEqual(JSON.parse(JSON.stringify(p)),
                   { title: "T", year: "2023", authors: "Li, J.", venue: "CogSci" });
});

test("the form shows the server's message, not the bare status", () => {
  // Catches "HTTP 400" in place of "Year must be four digits."
  const { PE } = load();
  assert.equal(PE.errorText({ message: "HTTP 400", body: { message: "Year must be four digits." } }),
               "Year must be four digits.");
  assert.equal(PE.errorText({ message: "HTTP 500" }), "HTTP 500");
});

test("cancelling the confirm deletes nothing", async () => {
  // Catches the DELETE being sent before (or regardless of) the confirm.
  const { PE, calls } = load({ confirmAnswer: false });
  await PE.deletePaper("roe-2025-2", "T");
  assert.equal(calls.api.length, 0);
});

test("a confirmed delete clears the open paper and reloads the list", async () => {
  // Catches the deleted paper staying on screen (its PDF is gone, so
  // every action on it would 404) or lingering in the list.
  const { PE, ctx, calls, pane } = load();
  await PE.deletePaper("roe-2025-2", "T", "p1-2");
  assert.equal(calls.api[0][0], "/api/paper/roe-2025-2");
  // Without the id, a name that passed to another paper deletes that paper.
  assert.equal(calls.api[0][1].headers["X-Corpus-Paper"], "p1-2");
  assert.equal(calls.api[0][1].method, "DELETE");
  assert.equal(ctx.state.selectedSlug, null);
  assert.equal(pane.hidden, true);
  assert.equal(calls.loadPapers, 1);
});

test("deleting a duplicate says which copy the links now open", async () => {
  // Catches a duplicate delete reported like any other: the user would
  // not know their links were moved, or where.
  const { PE, calls } = load({ apiImpl: () => ({ ok: true, duplicate_of: "roe-2025-1" }) });
  await PE.deletePaper("roe-2025-2", "T");
  assert.match(calls.toasts.at(-1)[0], /roe-2025-1/);
});

test("a failed delete leaves the open paper alone", async () => {
  // Catches clearing the selection when the server refused.
  const { PE, ctx, calls } = load({ apiImpl: () => { throw Object.assign(new Error("HTTP 404"), {}); } });
  await PE.deletePaper("roe-2025-2", "T");
  assert.equal(ctx.state.selectedSlug, "roe-2025-2");
  assert.equal(calls.loadPapers, 0);
  assert.equal(calls.toasts.at(-1)[1], "err");
});

test("the paper view offers both actions, outside note panels only", () => {
  // Catches the buttons being dropped from the template, or shown in a
  // note's panel, where deleting the paper would pull it out from under
  // the note being written.
  const pd = readText(path.join(__dirname, "..", "..", "src", "paper-detail.js"));
  const panelBranch = pd.slice(pd.indexOf('${panel ? "" : `<button class="btn" id="btn-add-to-project"'),
                               pd.indexOf("</div>", pd.indexOf('id="btn-reextract"')));
  assert.match(panelBranch, /id="btn-edit-details"/);
  assert.match(panelBranch, /id="btn-delete-paper"/);
  const html = readText(path.join(__dirname, "..", "..", "src", "index.html"));
  assert.ok(html.indexOf('src="paper-edit.js"') > 0, "paper-edit.js is not loaded");
});
