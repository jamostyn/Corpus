// Corpus — Edit details and Delete for one paper (python/paper_edit_api.py).
//
// Kept out of paper-detail.js, which renders a paper; this file changes
// which paper an entry is. Both actions end by reloading the list,
// because either can change or remove the selected slug.
//
// Edit details: with a DOI, the server looks the paper up by that DOI;
// with the DOI field empty, the typed title / year / authors / venue are
// used as they are. The server owns both rules and the field formats
// (GET …/details returns the starting values in the shapes it reads).
// Both send the paper's id (save-guard.js): the name may be another paper's by now.

const PaperEdit = (() => {
  // What the form sends: a DOI alone, or the typed details without one.
  function detailsPayload(v) {
    const doi = (v.doi || "").trim();
    if (doi) return { doi };
    return { title: v.title || "", year: v.year || "", authors: v.authors || "", venue: v.venue || "" };
  }

  // The message the server wrote for the form, else the HTTP error.
  function errorText(e) {
    return (e && e.body && e.body.message) || (e && e.message) || "Save failed.";
  }

  const FIELDS = [
    ["doi", "DOI", "Leave empty to enter the details below by hand."],
    ["title", "Title", ""],
    ["year", "Year", ""],
    ["authors", "Authors", "Family, Given; Family, Given"],
    ["venue", "Journal or proceedings", ""],
  ];

  function formHtml(cur) {
    const rows = FIELDS.map(([k, label, hint]) => `
        <div class="field">
          <label for="pe-${k}">${label}</label>
          <input type="text" id="pe-${k}" value="${escAttr(cur[k] || "")}">
          ${hint ? `<p class="hint">${escHtml(hint)}</p>` : ""}
        </div>`).join("");
    return `
    <div class="modal-overlay" id="paper-edit-modal">
      <div class="modal">
        <header class="modal-header">
          <h2>Edit details</h2>
          <button class="btn ghost" id="pe-close">✕</button>
        </header>
        <div class="modal-body">${rows}
          <p class="err" id="pe-error" hidden></p>
        </div>
        <footer class="modal-footer">
          <button class="btn" id="pe-cancel">Cancel</button>
          <button class="btn primary" id="pe-save">Save</button>
        </footer>
      </div>
    </div>`;
  }

  async function openEdit(slug) {
    let cur;
    try {
      cur = await api(`/api/paper/${encodeURIComponent(slug)}/details`);
    } catch (e) {
      toast("couldn't open details: " + errorText(e), "err");
      return;
    }
    document.body.insertAdjacentHTML("beforeend", formHtml(cur));
    const modal = document.getElementById("paper-edit-modal");
    const $m = (sel) => modal.querySelector(sel);
    const close = () => { modal.remove(); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", onKey);
    $m("#pe-close").addEventListener("click", close);
    $m("#pe-cancel").addEventListener("click", close);
    $m("#pe-save").addEventListener("click", async () => {
      const values = {};
      FIELDS.forEach(([k]) => { values[k] = $m(`#pe-${k}`).value; });
      const save = $m("#pe-save");
      save.disabled = true;
      try {
        const res = await api(`/api/paper/${encodeURIComponent(slug)}/details`, {
          method: "POST",
          headers: SaveGuard.headers(cur.paper_id, { "Content-Type": "application/json" }),
          // `base`: which saved text the form was filled from.
          body: JSON.stringify({ ...detailsPayload(values), base: cur.version }),
        });
        close();
        state.selectedSlug = res.slug;
        toast(res.renamed ? `saved, renamed → ${res.slug}` : "saved", "ok");
        sayKeptCopy(res);
        await loadPapers();
        await loadPaperDetail(res.slug);
        await refreshOpenNote();
      } catch (e) {
        save.disabled = false;
        const err = $m("#pe-error");
        err.textContent = errorText(e);
        err.hidden = false;
      }
    });
    $m("#pe-doi").focus();
  }

  // The old summary held the person's own text; it is replaced, a copy is kept.
  // Takes one answer, or the list an import gives.
  function sayKeptCopy(res) {
    const kept = [].concat(res || []).map(r => r.kept_copy).filter(Boolean);
    if (kept.length) {
      alert("An old summary held text or fields Corpus does not write itself. It was replaced; " +
            "the whole old file is kept in your library folder as:\n" + kept.join("\n"));
    }
  }

  async function deletePaper(slug, title, paperId) {
    if (!confirm(`Delete "${title || slug}"? Its files move to the library's trash folder. `
                 + `Note links to it move to an identical copy if there is one; otherwise they become plain text.`)) return;
    let res;
    try {
      res = await api(`/api/paper/${encodeURIComponent(slug)}`, { method: "DELETE", headers: SaveGuard.headers(paperId) });
    } catch (e) {
      toast("delete failed: " + errorText(e), "err");
      return;
    }
    if (state.selectedSlug === slug) {
      state.selectedSlug = null;
      state.detail = null;
      const pane = $("#paper-detail");
      pane.innerHTML = "";
      pane.hidden = true;
    }
    toast(res && res.duplicate_of
      ? `deleted duplicate; links now open ${res.duplicate_of}`
      : "paper deleted", "ok");
    await loadPapers();
    await refreshOpenNote();
  }

  return { openEdit, deletePaper, detailsPayload, errorText, sayKeptCopy };
})();
window.PaperEdit = PaperEdit;
