// Export PDF — window.ExportPdf. Saves a copy of a paper's PDF outside the library: one click into the
// default folder, or a folder chosen in the native dialog (opened by the server, so no path comes from this page).
// In a normal browser (no folder dialog) the same button downloads the file.

window.ExportPdf = (function () {
  "use strict";

  const HEAD = { "Content-Type": "application/json", "X-Corpus-Page": "1" };
  const post = (url, body) => fetch(url, { method: "POST", headers: HEAD, body: JSON.stringify(body || {}) })
    .then(r => r.json());
  const $id = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const DEFAULT_INTRO = "Pick a folder to save a copy of this paper in. The paper in your library is not changed.";
  let clearTimer = null;

  /** The two buttons, side by side (they wrap rather than overlap). */
  function buttonsHtml(slug) {
    const s = esc(slug);
    return `<div class="pd-export-row" role="group" aria-label="Export PDF">
      <button type="button" class="btn" data-export="default" data-slug="${s}" title="${esc(tt("btn.export_pdf"))}">Export PDF</button>
      <button type="button" class="btn" data-export="choose" data-slug="${s}" title="${esc(tt("btn.export_to"))}">Export to…</button>
    </div>`;
  }

  /** What the in-page message says for a server answer. -> {kind, text, lines} */
  function messageFor(r) {
    if (r.status === "saved") return { kind: "ok", text: "Saved a copy of the PDF.", lines: [r.folder, r.name] };
    if (r.status === "failed") return { kind: "err", text: "The PDF was not exported. " + (r.message || ""), lines: [] };
    return null;
  }

  const _papers = (n) => `${n} paper${n === 1 ? "" : "s"}`;

  /** What the page says after a note's batch export (answer of /api/note/<id>/export-pdfs).
   *  Plain lines so they can be selected and copied. -> {kind, text, lines, sticky} or null. */
  function noteMessageFor(r) {
    if (r.status === "no_papers") return { kind: "ok", text: "This note links no papers.", lines: [] };
    if (r.status !== "done") return null;
    const n = r.saved.length;
    const lines = [r.folder];
    r.saved.forEach(p => lines.push(`Saved: ${p.name}`));
    r.skipped.forEach(p => lines.push(p.reason === "no_pdf"
      ? `Skipped, no PDF: ${p.title}` : `Skipped, no longer in the library: ${p.title}`));
    r.failed.forEach(p => lines.push(`Failed: ${p.title}: ${p.message}`));
    if (r.not_tried) lines.push(`Not tried: ${_papers(r.not_tried)} more (the folder could not be used).`);
    const bits = [`Saved ${n} PDF${n === 1 ? "" : "s"}`];
    if (r.skipped.length) bits.push(`${r.skipped.length} skipped`);
    if (r.failed.length) bits.push(`${r.failed.length} failed`);
    return { kind: r.failed.length ? "err" : "ok", text: bits.join(", ") + ".", lines, sticky: true };
  }

  /** Message strip in the page flow under the paper's header (nothing is covered). */
  function show(host, msg) {
    const box = host.querySelector(".pd-export-msg");
    if (!box) return;
    clearTimeout(clearTimer);
    box.className = "pd-export-msg " + msg.kind;
    box.setAttribute("role", msg.kind === "err" ? "alert" : "status");
    box.innerHTML = `<div class="pd-export-text"><div>${esc(msg.text)}</div>` +
      msg.lines.map(l => `<div class="pd-export-line">${esc(l)}</div>`).join("") +
      `</div><button type="button" class="btn ghost pd-export-close" aria-label="Close message">✕</button>`;
    box.hidden = false;
    box.querySelector(".pd-export-close").onclick = () => { box.hidden = true; };
    if (msg.kind === "ok" && !msg.sticky) clearTimer = setTimeout(() => { box.hidden = true; }, 8000);
  }

  /** Ask for a folder. -> Promise of {tick} or null (cancelled). `note` is the line above the choices. */
  function ask(note, tickDefault, intro) {
    const overlay = $id("export-dialog"), tick = $id("export-tick"), go = $id("export-go"), no = $id("export-cancel");
    const noteEl = $id("export-note");
    noteEl.textContent = note || "";
    noteEl.hidden = !note;
    tick.checked = tickDefault;
    $id("export-intro").textContent = intro || DEFAULT_INTRO;
    const cameFrom = document.activeElement;
    return new Promise((resolve) => {
      const stops = [tick, no, go];
      function finish(answer) {
        document.removeEventListener("keydown", onKey, true);
        go.onclick = no.onclick = overlay.onclick = null;
        overlay.hidden = true;
        document.querySelector("main")?.removeAttribute("inert");
        if (cameFrom && cameFrom.isConnected) cameFrom.focus();
        resolve(answer);
      }
      function onKey(e) {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(null); }
        else if (e.key === "Tab") {   // three stops only; the page behind is out of reach
          e.preventDefault();
          const i = stops.indexOf(document.activeElement);
          stops[(i + (e.shiftKey ? stops.length - 1 : 1)) % stops.length].focus();
        }
      }
      go.onclick = () => finish({ tick: tick.checked });
      no.onclick = () => finish(null);
      overlay.onclick = (e) => { if (e.target === overlay) finish(null); };
      document.addEventListener("keydown", onKey, true);
      document.querySelector("main")?.setAttribute("inert", "");
      overlay.hidden = false;
      go.focus();
    });
  }

  /** Browser: the PDF as a download with the export name. */
  function download(slug) {
    const a = document.createElement("a");
    a.href = `/api/paper/${encodeURIComponent(slug)}/export-pdf/file`;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  async function run(host, slug, where) {
    let r;
    try {
      if (where === "default") r = await post(`/api/paper/${encodeURIComponent(slug)}/export-pdf`, { where: "default" });
      else r = { status: "need_folder", reason: "choose" };
      let note = "", tickDefault = false;
      while (r.status === "need_folder") {
        if (r.reason === "missing") note = `The folder ${r.folder} is not there. Choose another one.`;
        else note = "";
        tickDefault = where === "default";
        const answer = await ask(note, tickDefault);
        if (!answer) return;
        r = await post(`/api/paper/${encodeURIComponent(slug)}/export-pdf`, { where: "choose", make_default: answer.tick });
      }
    } catch (e) {
      show(host, { kind: "err", text: "The PDF was not exported. Corpus could not be reached.", lines: [] });
      return;
    }
    if (r.status === "no_dialog") { download(slug); return; }
    if (r.status === "cancelled") return;
    const m = messageFor(r);
    if (m) show(host, m);
  }

  /** A note's "Export linked papers…" button: ask, then one request saves every linked paper.
   *  `host` holds the message strip; `beforeRun` lands pending note edits first. */
  function wireNote(button, host, noteId, beforeRun) {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        if (beforeRun) await beforeRun();
        const answer = await ask("", false,
          "Pick a folder to save a copy of the PDF of every paper this note links. Your library is not changed.");
        if (!answer) return;
        const r = await post(`/api/note/${encodeURIComponent(noteId)}/export-pdfs`, { make_default: answer.tick });
        if (r.status === "no_dialog") {
          show(host, { kind: "err", text: "Exporting all linked papers needs the Corpus app window; in a browser, use Export PDF on each paper.", lines: [] });
          return;
        }
        const m = noteMessageFor(r);
        if (m) show(host, m);
      } catch (e) {
        show(host, { kind: "err", text: "The PDFs were not exported. Corpus could not be reached.", lines: [] });
      } finally {
        button.disabled = false;
      }
    });
  }

  /** Wire the buttons inside `host` (the paper page). */
  function wire(host) {
    host.querySelectorAll("[data-export]").forEach(b =>
      b.addEventListener("click", () => run(host, b.dataset.slug, b.dataset.export)));
  }

  // ---- Settings row: acts at once, apart from Save and Cancel ----

  async function refreshSettings() {
    const path = $id("cfg-export-dir"), choose = $id("cfg-export-choose"), clear = $id("cfg-export-clear");
    const note = $id("cfg-export-note");
    note.textContent = "";
    let s;
    try { s = await (await fetch("/api/export/state", { headers: { "X-Corpus-Page": "1" } })).json(); }
    catch (_) { s = { has_dialog: false, default_dir: "" }; }
    path.textContent = s.default_dir || "None chosen";
    choose.disabled = !s.has_dialog;
    clear.disabled = !s.default_dir;
    $id("cfg-export-browser").hidden = !!s.has_dialog;
  }

  function wireSettings() {
    $id("cfg-export-choose").addEventListener("click", async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      try { await post("/api/export/default", { action: "choose" }); }
      catch (_) { $id("cfg-export-note").textContent = "Corpus could not be reached."; }
      await refreshSettings();
    });
    $id("cfg-export-clear").addEventListener("click", async () => {
      try { await post("/api/export/default", { action: "clear" }); } catch (_) {}
      await refreshSettings();
    });
  }

  return { buttonsHtml, messageFor, noteMessageFor, wireNote, wire, refreshSettings, wireSettings };
})();
