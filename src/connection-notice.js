// A service that could not prove who it is — window.ConnectionNotice.
//
// Corpus checks the certificate of every service it asks and sends nothing
// when the check fails (python/certificates.py). Every answer of the server
// names the services that failed it, in `X-Corpus-Unconfirmed`; this bar says
// so in the main window until they pass, or until it is dismissed.

window.ConnectionNotice = (function () {
  "use strict";

  const NAMES = {
    "api.crossref.org": "Crossref", "api.openalex.org": "OpenAlex",
    "api.semanticscholar.org": "Semantic Scholar",
    "api.github.com": "GitHub", "github.com": "GitHub",
  };
  let shown = "";
  let dismissed = "";

  /** The bar's words for a comma list of host names, or "" for none. */
  function text(hosts) {
    const names = [...new Set(String(hosts || "").split(",").filter(Boolean).map(h => NAMES[h] || h))];
    if (!names.length) return "";
    const list = names.length === 1 ? names[0]
      : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
    return `Corpus couldn't confirm it was talking to ${list}, so it sent nothing. ` +
           (names.some(n => n !== "GitHub") ? "Lookups will miss details until this is fixed. " : "") +
           "Check this computer's date and time. A public Wi-Fi sign-in page or security software can also cause this.";
  }

  /** Called with the header of every answer (null when there is none). */
  function heard(hosts) {
    if (hosts == null || hosts === shown) return;
    shown = hosts;
    if (!hosts) dismissed = "";
    draw();
  }

  function draw() {
    const bar = document.getElementById("connection-notice");
    if (!bar || document.body.classList.contains("corpus-detached")) return;
    const words = shown === dismissed ? "" : text(shown);
    bar.hidden = !words;
    bar.querySelector(".wn-text").textContent = words;
  }

  function init() {
    const on = (id, fn) => { const b = document.getElementById(id); if (b) b.addEventListener("click", fn); };
    on("cn-dismiss", () => { dismissed = shown; draw(); });
    on("cn-copy", async () => {
      try { await navigator.clipboard.writeText(text(shown)); toast("copied", "ok"); }
      catch (e) { toast("copy failed: " + e.message, "err"); }
    });
  }

  return { text, heard, init };
})();
ConnectionNotice.init();
