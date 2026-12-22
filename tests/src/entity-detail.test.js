// Tests for src/entity-detail.js — the shared render skeleton for
// author / institution / journal detail panes.
//
// EntityDetail.render depends on `Coverage.renderTable` from
// provenance.js and on `escHtml`, `escAttr`, `_relativeTime` from
// app.js at call-time. The harness stubs those; provenance.js is
// loaded as a real dep so `Coverage.renderTable` is genuine.

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");

const sandbox = loadInVM(["provenance.js", "entity-detail.js"], {
  // _relativeTime is on app.js; stub for tests.
  _relativeTime: (iso) => (iso ? "recent" : "unknown"),
});
const ED = sandbox.window.EntityDetail;

// ---------- basic skeleton ----------

test("render — header h1 + subtitle appear when provided", () => {
  const html = ED.render({
    h1: "Kahneman, Daniel",
    subtitle: "Princeton University · US",
    metaRows: [],
    coverage: [],
  });
  assert.match(html, /<h1>Kahneman, Daniel<\/h1>/);
  assert.match(html, /class="pd-authors">Princeton University · US</);
});

test("render — subtitle omitted when empty", () => {
  const html = ED.render({
    h1: "Just A Name",
    metaRows: [],
    coverage: [],
  });
  assert.match(html, /<h1>Just A Name<\/h1>/);
  assert.doesNotMatch(html, /pd-authors/);
});

test("render — metaRows render as dt/dd pairs", () => {
  const html = ED.render({
    h1: "X",
    metaRows: [
      ["Papers in corpus", "5"],
      ["ORCID",            "<a>0000-0001</a>"],
    ],
    coverage: [],
  });
  assert.match(html, /<dt>Papers in corpus<\/dt><dd>5<\/dd>/);
  assert.match(html, /<dt>ORCID<\/dt><dd><a>0000-0001<\/a><\/dd>/);
});

// ---------- refresh bar ----------

test("refresh — bar omitted when descriptor.refresh is null", () => {
  const html = ED.render({ h1: "X", metaRows: [], coverage: [] });
  assert.doesNotMatch(html, /pd-refresh/);
});

test("refresh — bar rendered when descriptor.refresh present", () => {
  const html = ED.render({
    h1: "X",
    metaRows: [],
    refresh: { entity: "author", key: "kahneman-daniel", fetchedAt: "2026-08-16T12:00:00Z" },
    coverage: [],
  });
  assert.match(html, /pd-refresh/);
  assert.match(html, /data-refresh-entity="author"/);
  assert.match(html, /data-refresh-key="kahneman-daniel"/);
  assert.match(html, /OpenAlex enrichment fetched recent/);   // via stubbed _relativeTime
});

test("refresh — 'no cache yet' state when fetchedAt is empty", () => {
  const html = ED.render({
    h1: "X",
    metaRows: [],
    refresh: { entity: "institution", key: "ror-abc", fetchedAt: "" },
    coverage: [],
  });
  assert.match(html, /no OpenAlex enrichment cached yet/);
});

// ---------- side blocks ----------

test("sideBlocks — rendered in order, empties filtered", () => {
  const html = ED.render({
    h1: "X",
    metaRows: [],
    sideBlocks: [
      `<div class="a">block A</div>`,
      "",                              // empty — should be filtered
      `<div class="b">block B</div>`,
      null,                            // null — should be filtered
      `<div class="c">block C</div>`,
    ],
    coverage: [],
  });
  const aIdx = html.indexOf("block A");
  const bIdx = html.indexOf("block B");
  const cIdx = html.indexOf("block C");
  assert.ok(aIdx > 0 && bIdx > aIdx && cIdx > bIdx, "blocks must render in given order");
});

// ---------- coverage ----------

test("coverage — always renders a Coverage.renderTable call, empty array ok", () => {
  const html = ED.render({ h1: "X", metaRows: [], coverage: [] });
  assert.match(html, /cov-table/);       // Coverage.renderTable output present
  assert.match(html, /Crossref/);        // column header rendered
});

// ---------- possibly the same ----------

test("sameness — each suggestion gets Same / Different buttons for both keys", () => {
  // Catches: a suggestion shown with no way to answer it, or buttons
  // that send the wrong pair of keys.
  const html = ED.render({ h1: "X", metaRows: [], coverage: [],
    sameness: { kind: "author", rec: { key: "smith-j", answers_state: "ok",
      possibly_same: [{ key: "smith-john", name: "Smith, John", num_papers: 2, why: "same surname" }] } } });
  assert.match(html, /Possibly the same as <a href="#" data-open-author="smith-john">Smith, John<\/a>/);
  assert.match(html, /data-entity-choice="same"[^>]*data-key="smith-j" data-other="smith-john"[^>]*>Same author</);
  assert.match(html, /data-entity-choice="different"[^>]*>Different authors</);
});

test("sameness — earlier answers can be undone; an unreadable answers file is said", () => {
  // Catches: a join the person made that can't be separated again, and
  // answers silently not applied when their file is damaged.
  const html = ED.render({ h1: "X", metaRows: [], coverage: [],
    sameness: { kind: "journal", rec: { key: "issn-0010-0277", answers_state: "damaged", possibly_same: [],
      joined_by_you: [{ id: "a1", key: "cognition", name: "Cognition" }],
      kept_apart: [{ id: "a2", key: "cog", name: "Cog" }] } } });
  assert.match(html, /You joined Cognition into this entry\.[\s\S]*data-entity-undo="a1"[^>]*>Separate</);
  assert.match(html, /data-entity-undo="a2"[^>]*>Undo</);
  assert.match(html, /can't be read/);
});

test("sameness — no block when there is nothing to ask or undo", () => {
  const html = ED.render({ h1: "X", metaRows: [], coverage: [],
    sameness: { kind: "institution", rec: { key: "k", answers_state: "ok", possibly_same: [] } } });
  assert.doesNotMatch(html, /pd-same/);
});

test("showChoice — an old link naming several entries becomes a pick list", () => {
  // Catches: a note link from an earlier version opening nothing.
  const pane = { innerHTML: "" };
  assert.equal(ED.showChoice(pane, "author", { key: "x" }), false);
  assert.equal(ED.showChoice(pane, "author", { choose: [{ key: "smith-john-a", name: "Smith, John A." },
                                                        { key: "smith-john-0001", name: "Smith, John" }] }), true);
  assert.match(pane.innerHTML, /data-open-author="smith-john-a"/);
  assert.match(pane.innerHTML, /data-open-author="smith-john-0001"/);
});
