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
