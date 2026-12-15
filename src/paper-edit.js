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
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(detailsPayload(values)),
        });
        close();
        state.selectedSlug = res.slug;
        toast(res.renamed ? `saved, renamed → ${res.slug}` : "saved", "ok");
        await loadPapers();
        await loadPaperDetail(res.slug);
      } catch (e) {
        save.disabled = false;
        const err = $m("#pe-error");
        err.textContent = errorText(e);
        err.hidden = false;
      }
    });
    $m("#pe-doi").focus();
  }

  async function deletePaper(slug, title) {
    if (!confirm(`Delete "${title || slug}"? Its files move to the library's trash folder. `
                 + `Note links to it move to an identical copy if there is one; otherwise they become plain text.`)) return;
    let res;
    try {
      res = await api(`/api/paper/${encodeURIComponent(slug)}`, { method: "DELETE" });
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
  }

  return { openEdit, deletePaper, detailsPayload, errorText };
})();
window.PaperEdit = PaperEdit;
