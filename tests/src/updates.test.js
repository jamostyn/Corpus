// What the update bar and the Settings line say (src/updates.js).
//
// Requirement (2026-12-14): the app updates itself when there is a new
// release; the person decides when to download and when to restart.

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");

const U = () => loadInVM(["updates.js"]).window.Updates;
const st = (more) => ({ supported: true, version: "0.5.0", phase: "idle", percent: 0, found: null,
                        error: null, note: null, may_ask_password: false, ...more });
const found = { version: "0.6.0", news: ["Fix a thing"] };
const acts = (b) => Array.from(b.buttons, x => x[0]);

test("nothing is shown without news, from source, or while quietly looking", () => {
  // Catches the bar bothering people who can do nothing with it.
  for (const s of [null, st(), st({ phase: "checking" }), st({ error: "offline" }),
                   st({ supported: false, found, phase: "found" })]) {
    assert.equal(U().bar(s, null, ""), null);
  }
});

test("each step offers its own click", () => {
  // Catches a restart offered before the new version was checked, or a step
  // with no way out.
  assert.deepEqual(acts(U().bar(st({ phase: "found", found }), null, "")), ["news", "download", "later"]);
  assert.deepEqual(acts(U().bar(st({ phase: "downloading", found, percent: 45 }), null, "")), ["cancel"]);
  assert.deepEqual(acts(U().bar(st({ phase: "testing", found }), null, "")), []);
  assert.deepEqual(acts(U().bar(st({ phase: "ready", found }), null, "")), ["news", "restart", "later"]);
});

test("Later hides that version only", () => {
  // Catches a newer version staying hidden because an older one was put off.
  assert.equal(U().bar(st({ phase: "found", found }), "0.6.0", ""), null);
  assert.ok(U().bar(st({ phase: "found", found: { ...found, version: "0.7.0" } }), "0.6.0", ""));
});

test("problems and refusals come first and can be dismissed", () => {
  // Catches a failed update that looks like nothing happened.
  for (const b of [U().bar(st({ phase: "found", found, error: "no space" }), "0.6.0", ""),
                   U().bar(st({ phase: "ready", found }), null, "Close the open dialog first"),
                   U().bar(st({ note: { ok: false, text: "was undone", news: [] } }), null, "")]) {
    assert.equal(b.alert, true);
    assert.deepEqual(acts(b), ["dismiss"]);
  }
  const ok = U().bar(st({ note: { ok: true, text: "Updated to version 0.6.0.", news: ["x"] } }), null, "");
  assert.deepEqual(acts(ok), ["news", "dismiss"]);
});

test("the password sentence appears only for people it concerns", () => {
  // Catches scaring people without saved keys, or saying nothing to those a
  // Mac will ask.
  const html = (ask) => U().barHtml(U().bar(st({ phase: "ready", found, may_ask_password: ask }), null, ""));
  assert.match(html(true), /login password/);
  assert.doesNotMatch(html(false), /login password/);
});

test("the percentage is not read out at every step", () => {
  // Catches a screen reader announcing every percent of a download.
  const html = U().barHtml(U().bar(st({ phase: "downloading", found, percent: 45 }), null, ""));
  assert.match(html, /<span aria-hidden="true">45%<\/span>/);
});

test("Settings answers the check that was asked for", () => {
  // Catches "newest version" shown before anyone looked, or a failed check
  // reported as no update.
  const line = U().settingsLine;
  assert.equal(line(st(), false), "");
  assert.equal(line(st(), true), "You have the newest version.");
  assert.equal(line(st({ error: "Couldn't reach" }), true), "Couldn't reach");
  assert.match(line(st({ phase: "found", found }), true), /0\.6\.0 is available/);
  assert.equal(line(st({ supported: false, why_not: "from source" }), true), "from source");
});
