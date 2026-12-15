// What Settings asks when the computer's secure store won't keep an API key — window.KeyDialog.
//
// Corpus never writes a key as plain text unless the person says so here, in clear words. The safe
// choice ("Don't save the key") is the one with focus; Escape, a click outside and Enter pick it.
// Only a click on "Save as plain text" returns true.

window.KeyDialog = (function () {
  "use strict";

  const LABELS = { semantic_scholar_key: "Semantic Scholar", openalex_key: "OpenAlex" };

  /** The dialog's sentences for the refused keys (their setting names). */
  function wording(names) {
    const which = names.map(n => LABELS[n] || n);
    const key = which.length === 1 ? `the ${which[0]} API key` : `the ${which.join(" and ")} API keys`;
    return {
      title: "Can't use the secure store",
      body: `Your computer would not keep ${key} in its secure password store (the Mac Keychain or ` +
        `Windows Credential Locker). Corpus can save it as plain text in a file in your user folder ` +
        `instead. Anyone who can open your files could read it. Your other settings were saved.`,
      keep: "Don't save the key",
      plain: "Save as plain text",
    };
  }

  /** Settings' text for a key already stored as plain text; "" for one that is not. */
  function plainNotice(isPlain) {
    return isPlain ? "This key is stored as plain text, not in your secure password store. " +
      "To move it, paste the key again and press Save." : "";
  }

  /** Show the dialog. -> Promise of true only when the person chose plain text. */
  function ask(names) {
    const overlay = document.getElementById("key-refused");
    const settings = document.getElementById("settings-modal");
    const words = wording(names);
    document.getElementById("key-refused-title").textContent = words.title;
    document.getElementById("key-refused-body").textContent = words.body;
    const keep = document.getElementById("key-refused-keep");
    const plain = document.getElementById("key-refused-plain");
    keep.textContent = words.keep;
    plain.textContent = words.plain;
    const cameFrom = document.activeElement;
    return new Promise((resolve) => {
      function finish(answer) {
        document.removeEventListener("keydown", onKey, true);
        keep.removeEventListener("click", onKeep);
        plain.removeEventListener("click", onPlain);
        overlay.removeEventListener("click", onOutside);
        overlay.hidden = true;
        settings.removeAttribute("inert");
        if (cameFrom && cameFrom.isConnected) cameFrom.focus();
        resolve(answer);
      }
      const onKeep = () => finish(false);
      const onPlain = () => finish(true);
      const onOutside = (e) => { if (e.target === overlay) e.stopPropagation(); };   // outside does nothing
      function onKey(e) {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); }
        else if (e.key === "Tab") {   // the two buttons only
          e.preventDefault();
          (document.activeElement === keep ? plain : keep).focus();
        }
      }
      keep.addEventListener("click", onKeep);
      plain.addEventListener("click", onPlain);
      overlay.addEventListener("click", onOutside);
      document.addEventListener("keydown", onKey, true);
      settings.setAttribute("inert", "");
      overlay.hidden = false;
      keep.focus();
    });
  }

  return { wording, plainNotice, ask };
})();
