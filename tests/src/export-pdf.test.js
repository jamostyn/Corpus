// Tests for src/export-pdf.js — what the page says after an export.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");

const { window } = loadInVM(["export-pdf.js"]);
const E = window.ExportPdf;

test("saved: says where the file went, folder and name on their own lines", () => {
  const m = E.messageFor({ status: "saved", folder: "/exports/Papers", name: "Smith - 2020 - T.pdf" });
  assert.equal(m.kind, "ok");
  assert.equal(JSON.stringify(m.lines), JSON.stringify(["/exports/Papers", "Smith - 2020 - T.pdf"]));
});

test("failed: an error that carries the reason", () => {
  const m = E.messageFor({ status: "failed", message: "No space left." });
  assert.equal(m.kind, "err");
  assert.match(m.text, /No space left/);
});

test("cancelled or other answers show no message", () => {
  assert.equal(E.messageFor({ status: "cancelled" }), null);
});

test("note batch: counts, every skipped and failed paper named, stays on screen", () => {
  const m = E.noteMessageFor({
    status: "done", folder: "/out", not_tried: 0,
    saved: [{ name: "A.pdf" }], skipped: [{ title: "Beta", reason: "no_pdf" }],
    failed: [{ title: "Gamma", message: "Disk full." }],
  });
  assert.equal(m.kind, "err");
  assert.match(m.text, /Saved 1 PDF, 1 skipped, 1 failed/);
  assert.ok(m.lines.includes("Skipped, no PDF: Beta") && m.lines.includes("Failed: Gamma: Disk full."));
  assert.equal(m.sticky, true);
});

test("note batch: nothing wrong is plain ok; no papers says so; cancelled shows nothing", () => {
  assert.equal(E.noteMessageFor({ status: "done", folder: "/o", saved: [{ name: "A.pdf" }, { name: "B.pdf" }], skipped: [], failed: [], not_tried: 0 }).kind, "ok");
  assert.match(E.noteMessageFor({ status: "no_papers" }).text, /no papers/);
  assert.equal(E.noteMessageFor({ status: "cancelled" }), null);
});
