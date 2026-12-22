// Tests for src/library-refresh.js — what the bar, the Settings field, the lists and the report say.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");

const { window } = loadInVM(["library-refresh.js"]);
const L = window.LibraryRefresh;
const same = (a, b) => assert.deepEqual(JSON.parse(JSON.stringify(a)), b);

const OLD = { total: 412, behind: 214, copies: 37, services: ["crossref", "openalex"], seconds: 321,
  fills: ["publisher", "journal ID", "author IDs"], running: null, dismissed: false, result: null, result_seen: false };
const RESULT = { filled: [
    { slug: "smith-2020", title: "Two Smiths", added: ["publisher"], lacking: ["journal ID"], names: [
      { name: "Mary Smith", removed: [{ name: "University of X", why: "other_author", from: "John Smith" }], kept: [] }] }],
  not_found: [{ slug: "u", title: "", added: [], lacking: ["publisher"], why: "uncertain", unsure: [{ name: "Ann Lee", names: ["University of Y"] }] }],
  failed: [{ slug: "f", title: "F", why: "no_answer", services: ["openalex"] }],
  ended: "", left: 0, searches_left: 0, backup: "backups/refresh-1" };
const acts = (b) => b.buttons.map(x => x[0]);

test("before a click: how many of how many, what, where, how long, what is removed", () => {
  const b = L.bar(OLD, "");
  assert.equal(b.text, "214 of 412 papers are out of date after an update.");
  assert.equal(b.detail, "Looks up publisher, journal ID and author IDs at Crossref and OpenAlex (sends DOI or title), " +
    "about 6 minutes. Removes wrongly copied affiliation names from 37 papers. Changed files are backed up first.");
  same(b.buttons, [["start", "Refresh 214 papers"], ["details", "Details"], ["dismiss", "Not now"]]);
  assert.doesNotMatch(L.bar({ ...OLD, copies: 0 }, "").detail, /affiliation/);
});

test("nothing old or put off: no bar, but Settings keeps the button", () => {
  assert.equal(L.bar({ ...OLD, behind: 0 }, ""), null);
  assert.equal(L.bar({ ...OLD, dismissed: true }, ""), null);
  same(acts(L.settings({ ...OLD, dismissed: true })), ["start", "details"]);
  assert.equal(L.settings({ ...OLD, behind: 0 }).line, "All papers are up to date.");
});

test("while it runs: progress and Stop; stopping offers nothing more to click", () => {
  const b = L.bar({ running: { done: 34, total: 214, stopping: false } }, "");
  assert.equal(b.text, "Refreshing papers: 34 of 214");
  same(acts(b), ["details", "stop"]);
  same(acts(L.bar({ running: { done: 34, total: 214, stopping: true } }, "")), []);
});

test("each way of ending says what is left and offers to carry on only then", () => {
  const after = (result, behind) => L.bar({ ...OLD, behind, result: { ...RESULT, ...result } }, "");
  assert.equal(after({}, 1).text, "Refresh finished: 1 filled in, 1 not found, 1 failed (still to do).");
  same(acts(after({ failed: [] }, 0)), ["results", "dismiss"]);
  assert.match(after({ ended: "stopped" }, 180).text, /^Refresh stopped: .* 180 left\.$/);
  same(acts(after({ ended: "stopped" }, 180)), ["start", "results", "dismiss"]);
  const none = after({ ended: "no_answer" }, 180);
  assert.equal(none.text, "OpenAlex did not answer or refused. 180 papers still to do.");
  assert.equal(none.alert, true);
  const gone = { ended: "library_gone" };                    // an unplugged drive: nothing to count until it is back
  assert.match(after(gone, 0).text, /library folder couldn't be reached.* after 3 papers/);
  same(acts(after(gone, 0)), ["again", "results", "dismiss"]);
  same(acts(after(gone, 9)), ["start", "results", "dismiss"]);
  assert.match(after({ searches_left: 120 }, 120).detail, /120 papers without a DOI were not searched for/);
  assert.equal(L.bar({ ...OLD, behind: 0, result: RESULT, result_seen: true }, ""), null);
});

test("the closing lists hold every paper with its reason, what needs attention first", () => {
  const list = L.afterSections(RESULT);
  same(list.map(x => x.title), ["Failed (still to do)", "Need Re-extract", "Not found", "Filled in", "Affiliation names removed"]);
  const t = L.reportText([], list);
  assert.match(t, /F \(f\)\n {2}OpenAlex did not answer or refused/);
  assert.match(t, /\nu\n {2}no sure match, so nothing was filled in/);
  assert.match(t, /added: publisher\n {2}copied affiliation names removed\n {2}not found: journal ID/);
  assert.match(t, /Mary Smith: "University of X", copied from John Smith's entry\n {2}Mary Smith, left: no affiliation/);
  assert.match(t, /Ann Lee: University of Y/);
});

test("the preview lists what would change, and what is left alone and why", () => {
  const list = L.beforeSections({ papers: [{ slug: "a", title: "A", lacks: ["publisher"], by_title: true }],
    typed: [{ slug: "t", title: "T" }], unreadable: ["bad"],
    affiliations: { fix: [], unsure: [], damaged: [{ slug: "d", title: "Broken", reason: "author_line_broken" }] } });
  const t = L.reportText([], list);
  assert.match(t, /missing: publisher \(no DOI, searched by title\)/);
  assert.match(t, /Could not be read \(left alone\): 2\nBroken \(d\)\n {2}an author line is broken\nbad\n/);
  assert.match(t, /Details typed by you \(left alone\): 1\nT \(t\)/);
  assert.match(L.whyText({ why: "check_failed_body" }), /left as it was/);
});
