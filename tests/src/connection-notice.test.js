// Tests for src/connection-notice.js — the bar for a service that failed the
// certificate check.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");

function load() {
  const words = { textContent: "" }, clicks = {};
  const bar = { hidden: true, querySelector: () => words };
  const document = { body: { classList: { contains: () => false } }, addEventListener() {},
    getElementById: (id) => id === "connection-notice" ? bar : { addEventListener: (_, fn) => { clicks[id] = fn; } } };
  const { window } = loadInVM(["connection-notice.js"], { document });
  return { N: window.ConnectionNotice, bar, words, clicks };
}

test("the bar names each service once, goes when they pass, and a dismissed one comes back only as a new problem", () => {
  // Catches a silent failure, a bar that comes back with every request after
  // Dismiss, and one that stays when the connection is good again.
  const { N, bar, words, clicks } = load();
  N.heard("");
  assert.equal(bar.hidden, true);
  N.heard("api.github.com,api.openalex.org,github.com");
  assert.equal(bar.hidden, false);
  assert.match(words.textContent, /talking to GitHub and OpenAlex, so it sent nothing. Lookups/);
  clicks["cn-dismiss"]();
  N.heard("api.github.com,api.openalex.org,github.com");
  assert.equal(bar.hidden, true);
  N.heard(null);                       // an answer without the header says nothing either way
  assert.equal(bar.hidden, true);
  N.heard("");
  N.heard("api.openalex.org");
  assert.equal(bar.hidden, false);
});
