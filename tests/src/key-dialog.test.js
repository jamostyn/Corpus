// The question asked when the secure store refuses an API key (src/key-dialog.js).
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");

const KD = () => loadInVM(["key-dialog.js"]).window.KeyDialog;

test("the question names the refused key and says what plain text means", () => {
  // Catches a vague question: the person must read that anyone with file access could read the key.
  const one = KD().wording(["openalex_key"]);
  assert.match(one.body, /OpenAlex API key/);
  assert.match(one.body, /plain text/);
  assert.match(one.body, /Anyone who can open your files/);
  assert.match(KD().wording(["semantic_scholar_key", "openalex_key"]).body, /Semantic Scholar and OpenAlex API keys/);
});

test("the notice about a plain-text key shows only for such a key", () => {
  // Catches the notice appearing for keys in the Keychain, or not appearing for plain ones.
  assert.equal(KD().plainNotice(false), "");
  assert.match(KD().plainNotice(true), /plain text.*paste the key again/);
});
