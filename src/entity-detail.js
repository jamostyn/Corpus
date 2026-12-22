// Corpus — shared entity-detail render skeleton.
//
// Author / Institution / Journal detail panes all follow the same
// visual shape:
//
//   <div class="pd-header">
//     <h1>{display name}</h1>
//     <p class="pd-authors">{subtitle}</p>
//   </div>
//   <dl class="pd-meta">{ meta rows }</dl>
//   {optional refresh bar}
//   {side blocks in order}
//   {coverage matrix}
//
// This module renders that skeleton. Callers (author-detail.js,
// institution-detail.js, journal-detail.js) compute the entity-
// specific parts and pass them in as a descriptor.
//
// Loaded AFTER provenance.js (uses Coverage.renderTable) and BEFORE
// the three detail modules. Callers use `EntityDetail.render(desc)`.
//
// "Possibly the same as": `desc.sameness = {kind, rec}` adds a small
// block under the header with the server's suggestions and the
// person's earlier answers (each with Undo). Buttons carry
// `data-entity-choice` / `data-entity-undo`; the click handler is below.
// `EntityDetail.showChoice(pane, kind, reply)` renders a pick list when
// an old key (from a note link) now names several entries.
//
// Refresh-button contract: emits ONE attribute pattern —
// `data-refresh-entity="<entity>" data-refresh-key="<key>"` — that
// the shared click handler in app.js catches. No more three-way
// per-entity branches.

(function () {
  function render(desc) {
    return `
      <div class="pd-header">
        <h1>${escHtml(desc.h1 || "")}</h1>
        ${desc.subtitle ? `<p class="pd-authors">${desc.subtitle}</p>` : ""}
      </div>
      <dl class="pd-meta">
        ${(desc.metaRows || []).map(([k, v]) =>
          `<dt>${escHtml(k)}</dt><dd>${v}</dd>`
        ).join("")}
      </dl>
      ${_renderSameness(desc.sameness)}
      ${_renderRefresh(desc.refresh)}
      ${(desc.sideBlocks || []).filter(Boolean).join("")}
      ${Coverage.renderTable(desc.coverage || [])}
    `;
  }

  // Refresh bar. `desc.refresh` is:
  //   null / undefined   → no refresh bar (entity has no enrichable id)
  //   {entity, key, fetchedAt} → "OpenAlex enrichment fetched X ago"
  //     + "Refresh from source" button. entity in
  //     {"author", "institution", "journal"}; the click handler in
  //     app.js dispatches on data-refresh-entity.
  function _renderRefresh(r) {
    if (!r) return "";
    const label = r.fetchedAt
      ? `<span class="muted" title="${escAttr(r.fetchedAt)}">OpenAlex enrichment fetched ${escHtml(_relativeTime(r.fetchedAt))}</span>`
      : `<span class="muted">no OpenAlex enrichment cached yet</span>`;
    return `
      <div class="pd-refresh">
        ${label}
        <button class="btn ghost" data-refresh-entity="${escAttr(r.entity)}" data-refresh-key="${escAttr(r.key)}">Refresh from source</button>
      </div>`;
  }

  const NOUN = { author: "author", institution: "institution", journal: "journal" };
  const PLURAL = { author: "authors", institution: "institutions", journal: "journals" };

  function _openLink(kind, key, name) {
    return `<a href="#" data-open-${kind}="${escAttr(key)}">${escHtml(name || key)}</a>`;
  }

  function _renderSameness(sn) {
    if (!sn || !sn.rec) return "";
    const { kind, rec } = sn;
    const lines = [];
    if (rec.answers_state && rec.answers_state !== "ok") {
      lines.push(`<p class="err">Your earlier answers about which ${PLURAL[kind]} are the same can't be read
        (the file entity_aliases.json in your library folder is ${rec.answers_state === "newer"
          ? "from a newer version of Corpus" : "damaged"}). Nothing is joined, and new answers can't be saved until it is fixed.</p>`);
    }
    for (const o of rec.possibly_same || []) {
      const papers = `${o.num_papers} paper${o.num_papers === 1 ? "" : "s"}`;
      const titles = (o.titles || []).join("\n");
      lines.push(`<p class="pd-same-row">Possibly the same as ${_openLink(kind, o.key, o.name)}
        <span class="muted" title="${escAttr(titles)}">· ${escHtml(papers)} · ${escHtml(o.why || "")}</span>
        <button class="btn ghost" data-entity-choice="same" data-kind="${escAttr(kind)}"
          data-key="${escAttr(rec.key)}" data-other="${escAttr(o.key)}"
          title="Join the two into this entry; you can separate them again here.">Same ${NOUN[kind]}</button>
        <button class="btn ghost" data-entity-choice="different" data-kind="${escAttr(kind)}"
          data-key="${escAttr(rec.key)}" data-other="${escAttr(o.key)}"
          title="Keep them apart and stop suggesting it.">Different ${PLURAL[kind]}</button></p>`);
    }
    for (const j of rec.joined_by_you || []) {
      lines.push(`<p class="pd-same-row muted">You joined ${escHtml(j.name || j.key)} into this entry.
        <button class="btn ghost" data-entity-undo="${escAttr(j.id)}" data-kind="${escAttr(kind)}"
          data-key="${escAttr(rec.key)}">Separate</button></p>`);
    }
    for (const k of rec.kept_apart || []) {
      lines.push(`<p class="pd-same-row muted">You kept this apart from ${_openLink(kind, k.key, k.name)}.
        <button class="btn ghost" data-entity-undo="${escAttr(k.id)}" data-kind="${escAttr(kind)}"
          data-key="${escAttr(rec.key)}">Undo</button></p>`);
    }
    return lines.length ? `<div class="pd-same">${lines.join("")}</div>` : "";
  }

  function showChoice(pane, kind, reply) {
    if (!reply || !Array.isArray(reply.choose)) return false;
    pane.innerHTML = `
      <div class="pd-header"><h1>Which ${NOUN[kind]}?</h1>
        <p class="pd-authors">This link was saved by an earlier version and now fits more than one entry.</p></div>
      <ul>${reply.choose.map(c => `<li>${_openLink(kind, c.key, c.name)}</li>`).join("")}</ul>`;
    return true;
  }

  const MODE_OF = { author: "authors", institution: "institutions", journal: "journals" };

  async function _afterAnswer(kind, keepKey) {
    const m = MODES_BY_ID[MODE_OF[kind]];
    await m.load();
    m.select(keepKey);
  }

  document.addEventListener("click", async (e) => {
    const pick = e.target.closest("button[data-entity-choice]");
    const undo = e.target.closest("button[data-entity-undo]");
    const btn = pick || undo;
    if (!btn) return;
    e.preventDefault();
    btn.disabled = true;
    const kind = btn.dataset.kind;
    const body = pick
      ? { kind, key: btn.dataset.key, other: btn.dataset.other, choice: btn.dataset.entityChoice }
      : { undo: btn.dataset.entityUndo };
    try {
      const got = await api("/api/entity-choice", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      await _afterAnswer(kind, (got && got.key) || btn.dataset.key);
    } catch (err) {
      btn.disabled = false;
      toast(err.status === 409
        ? "Your answers file can't be read, so this answer wasn't saved."
        : "couldn't save the answer: " + err.message, "err");
    }
  });

  window.EntityDetail = { render, showChoice };
})();
