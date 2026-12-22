// Corpus — proving which paper a window shows, and saying when a save was refused.
//
// Papers of one author and year are numbered, and deleting one moves the
// later ones down, so the name a window holds can come to mean another
// paper. The server gives every paper an id (`paper_id`, python/paper_ids.py);
// every save that names a paper sends it back in a header, and the server
// refuses a save whose paper no longer has that name.
//
// The PDF viewer saves highlights itself, from inside its frame, and says
// nothing when a save fails. `guard` wraps that frame's `fetch` once it has
// loaded. The viewer sends its whole list; what goes to the server instead is
// what changed in it, so a highlight the viewer never showed (its list could
// not be read when the PDF opened) is never taken for a deleted one. A save
// that was refused or failed shows a bar above the PDF and is tried again.
//
// The viewer waits a moment before each save. `settle` saves what is still
// waiting, before a PDF moves to another window, and says whether that worked;
// `letGo` does it for a viewer that goes in any case: what could not be saved
// is then kept in this page, named in a bar of its own (#unsaved-notice), and
// tried again until it is saved or the window closes. `sendLast` is for a
// window that is closing. All compare the list the viewer last reported with
// what is known to be stored.
//
// Depends on nothing at load time; loaded before the modules that save.

const SaveGuard = (() => {
  const HEADER = "X-Corpus-Paper";

  /** `headers` plus the paper's id (left out when there is none). */
  function headers(paperId, more) {
    return paperId ? { ...(more || {}), [HEADER]: paperId } : { ...(more || {}) };
  }

  /** {api, paperId} for a viewer frame's address, or null when it is not a
   *  paper's or document's PDF. */
  function targetOf(viewerSrc) {
    const query = String(viewerSrc || "").split("#")[0].split("?").slice(1).join("?");
    const file = new URLSearchParams(query).get("file") || "";
    const [path, fileQuery] = file.split("?");
    const m = path.match(/^\/(?:pdf\/([^/]+)|document\/([^/]+)\/pdf)$/);
    if (!m) return null;
    return { api: m[1] ? `/api/paper/${m[1]}/highlights` : `/api/document/${m[2]}/highlights`,
             paperId: new URLSearchParams(fileQuery || "").get("paper") || "" };
  }

  function barText(body) {
    return `${(body && body.description) || "Your last change to the highlights could not be saved."} ` +
           "Your highlights and their notes stay on screen here, and Corpus tries again by itself.";
  }

  const UNREADABLE = "This PDF's saved highlights can't be read right now, so none are shown. Their file is left as it is. " +
                     "New highlights stay on screen here, and Corpus saves them once the file can be read.";
  const NOT_SHOWN = "Some highlights saved earlier are not shown here, because they could not be read when this PDF opened. " +
                    "They are still saved, and new ones are added to them. Open the PDF again to see them.";

  function hostOf(frame) {
    return frame.closest(".pdf-frame-and-gutter") || frame;
  }

  function hideBar(frame) {
    const prev = hostOf(frame).previousElementSibling;
    if (prev && prev.classList.contains("save-refused")) prev.remove();
  }

  function showBar(frame, text) {
    hideBar(frame);
    const bar = document.createElement("div");
    bar.className = "note-conflict save-refused";
    bar.setAttribute("role", "alert");
    const words = document.createElement("span");
    words.textContent = text;
    bar.appendChild(words);
    hostOf(frame).before(bar);
  }

  // ---------- what is not saved yet ----------

  // frame -> { api, paperId, real (its own fetch), saved (id -> text of what
  // is stored), latest (the viewer's list), seen (every id it ever listed),
  // sent (note cards it was given but has not listed back), busy (its saves
  // under way, one after the other), touched (when a click, key or message
  // last could have changed something), closed (settle saves for it),
  // readable (whether the stored list could be read when it opened; null
  // before that is known), partial (it does not show all that is stored),
  // failing (its last save failed), retry (timer) }
  const frames = new WeakMap();
  // The first list each viewer reports is what it read; it may come before
  // the frame has loaded and is in `frames`. viewer window -> list
  const early = new WeakMap();

  // The viewer waits 200 ms before it saves, and lists its highlights only
  // then: this long after a touch, nothing of it is still unheard of.
  const QUIET_MS = 300;
  const RETRY_MS = 15000;

  function later(fn, ms) {
    const t = setTimeout(fn, ms);
    if (t && t.unref) t.unref();
    return t;
  }

  /** One highlight as stored, as text to compare; without the screen
   *  position the viewer adds for the page. */
  function asStored(h) {
    const { id, page, color, text, rects, created_at, note } = h;
    return JSON.stringify({ id, page, color, text,
      rects: (rects || []).map(({ x, y, width, height }) => ({ x, y, width, height })),
      created_at, ...(typeof note === "string" ? { note } : {}) });
  }

  const mapOf = (list) => new Map((list || []).map(h => [h.id, asStored(h)]));

  const GONE = [];                           // `latest` of a viewer whose saves no longer count

  /** The viewer said what it has. */
  function listed(rec, list) {
    rec.latest = list.map(h => ({ ...h }));
    rec.latest.forEach(h => rec.seen.add(h.id));
    for (const [id, note] of rec.sent) {
      const h = rec.latest.find(x => x.id === id);
      if (!h || h.note === note) rec.sent.delete(id);
      else h.note = note;                    // a list from before the card reached the viewer
    }
  }

  /** {changes, removed} still to be saved, or null. Only a highlight the
   *  viewer has itself listed before can count as removed: a viewer that
   *  never got its list must not empty the file. */
  function unsaved(rec, edits) {
    if (!rec.latest || rec.latest === GONE) return null;
    for (const { id, note } of edits || []) {
      const h = rec.latest.find(x => x.id === id);
      if (h) h.note = note;
    }
    const changes = rec.latest.filter(h => rec.saved.get(h.id) !== asStored(h)).map(h => JSON.parse(asStored(h)));
    const now = new Set(rec.latest.map(h => h.id));
    const removed = [...rec.saved.keys()].filter(id => rec.seen.has(id) && !now.has(id));
    return changes.length || removed.length ? { changes, removed } : null;
  }

  const request = (paperId, body, more) => ({
    method: "POST", body: JSON.stringify(body), ...more, headers: headers(paperId, { "content-type": "application/json" }) });

  /** Send one set of changes and remember what is stored then. */
  async function store(rec, body) {
    if (trying) await trying;                // an older version of the same highlight must not land last
    overtake(rec, body);
    let r = null;
    try { r = await rec.real(rec.api, request(rec.paperId, body)); } catch (_) { /* said in the bar */ }
    if (!r || !r.ok) return { ok: false, said: r && await r.json().catch(() => null) };
    for (const h of body.changes) rec.saved.set(h.id, asStored(h));
    for (const id of body.removed) rec.saved.delete(id);
    if (kept.length) saveKept();             // saving works again
    return { ok: true };
  }

  function failed(frame, rec, said) {
    showBar(frame, barText(said));
    rec.failing = true;
    clearTimeout(rec.retry);
    rec.retry = later(() => { if (frames.get(frame) === rec && frame.isConnected !== false) saveSoon(frame, rec); }, RETRY_MS);
  }

  async function saved(frame, rec) {
    rec.failing = false;
    if (rec.readable === false) {            // it can be written now, so it can be read
      const stored = await storedList(rec);
      if (stored) { rec.readable = true; rec.partial = stored.some(h => !rec.seen.has(h.id)); }
    }
    if (rec.partial) showBar(frame, NOT_SHOWN);
    else hideBar(frame);
  }

  /** What is stored now, or null when it can't be read. */
  async function storedList(rec) {
    try {
      const r = await rec.real(rec.api);
      const d = r.ok ? await r.json() : { unreadable: true };
      return d.unreadable ? null : d.highlights || [];
    } catch (_) { return null; }
  }

  /** Save what this viewer changed, after the saves already under way. */
  function saveSoon(frame, rec) {
    rec.busy = rec.busy.then(async () => {
      if (rec.closed) return;                // settle saves it
      const body = unsaved(rec);
      const { ok, said } = body ? await store(rec, body) : { ok: true };
      if (ok) { if (body || rec.failing) await saved(frame, rec); }
      else failed(frame, rec, said);
    });
    return rec.busy;
  }

  // Note cards typed in the page and not sent to the viewer yet (app.js).
  const cardEdits = (frame) => (window.takeNoteCardEdits ? window.takeNoteCardEdits(frame) : []);

  /** Save everything of this viewer that is still waiting. True when all of
   *  it is stored: the viewer may go, and its own saves stop. False: it stays
   *  as it was, and the bar above it says why. */
  async function settle(frame) {
    const rec = frames.get(frame);
    if (!rec) return true;
    rec.closed = true;                       // from here its own saves only tell us the list
    const wait = rec.touched + QUIET_MS - Date.now();
    if (wait > 0) await new Promise(ok => setTimeout(ok, wait));
    await rec.busy;
    for (let body; (body = unsaved(rec, cardEdits(frame)));) {
      const { ok, said } = await store(rec, body);
      if (!ok) {
        rec.closed = false;
        failed(frame, rec, said);
        return false;
      }                                      // and look again: more may have been marked meanwhile
    }
    return true;
  }

  /** settle for a viewer that is taken away next, whatever comes of it: call
   *  it last thing before. What can't be saved is kept in this page. */
  async function letGo(frame) {
    if (await settle(frame)) return;
    const rec = frames.get(frame);
    keep(rec, unsaved(rec));
    rec.closed = true;
  }

  /** letGo for every viewer inside `root`, which is about to be drawn anew
   *  because the person went on to something else. */
  async function settleIn(root) {
    // First what an earlier viewer left, so that a PDF opened again shows it.
    if (kept.length) await Promise.race([saveKept(), new Promise(ok => setTimeout(ok, KEPT_WAIT_MS))]);
    for (const f of root ? root.querySelectorAll("iframe.pdf-viewer") : []) await letGo(f);
  }

  // ---------- changes whose viewer is gone ----------

  const KEPT_WAIT_MS = 1500;                 // a PDF is not held up longer than this
  const kept = [];                           // { api, paperId, changes (id -> highlight), removed (ids), why }
  let trying = null, keptTimer = null, dismissed = false;

  function keep(rec, body) {
    if (!body) return;
    let k = kept.find(x => x.api === rec.api && x.paperId === rec.paperId);
    if (!k) kept.push(k = { api: rec.api, paperId: rec.paperId, changes: new Map(), removed: new Set(), why: "" });
    for (const h of body.changes) { k.changes.set(h.id, h); k.removed.delete(h.id); }
    for (const id of body.removed) { k.removed.add(id); k.changes.delete(id); }
    dismissed = false;
    drawKept();
  }

  /** A viewer sends something newer for these highlights. */
  function overtake(rec, body) {
    if (!kept.length) return;
    for (const k of kept.filter(x => x.api === rec.api && x.paperId === rec.paperId)) {
      for (const id of [...body.changes.map(h => h.id), ...body.removed]) { k.changes.delete(id); k.removed.delete(id); }
    }
    drawKept();
  }

  /** Try again to save what was kept. One try at a time. */
  function saveKept() {
    if (!trying) trying = tryKept().finally(() => { trying = null; drawKept(); });
    return trying;
  }

  async function tryKept() {
    for (const k of [...kept]) {
      const changes = [...k.changes.values()], removed = [...k.removed];
      let r = null;
      try { r = await fetch(k.api, request(k.paperId, { changes, removed })); } catch (_) { /* tried again later */ }
      if (!r || !r.ok) {
        const said = r && await r.json().catch(() => null);
        k.why = (said && said.description) || "";
        continue;
      }
      for (const h of changes) if (k.changes.get(h.id) === h) k.changes.delete(h.id);
      removed.forEach(id => k.removed.delete(id));
    }
  }

  function nameOf(api) {
    const [, kind, id] = api.match(/^\/api\/(paper|document)\/([^/]+)\//).map(decodeURIComponent);
    const doc = kind === "document" && typeof state !== "undefined" && (state.documents || []).find(d => d.id === id);
    return `“${(doc && doc.title) || id}”`;
  }

  function keptText() {
    const why = [...new Set(kept.map(k => k.why).filter(Boolean))].join(" ");
    return `The last highlights or note cards of ${kept.map(k => nameOf(k.api)).join(", ")} are not saved yet. ${why ? why + " " : ""}` +
           "Corpus keeps them until this window closes and tries again by itself.";
  }

  function drawKept() {
    for (let i = kept.length; i--;) if (!kept[i].changes.size && !kept[i].removed.size) kept.splice(i, 1);
    clearTimeout(keptTimer);
    if (kept.length) keptTimer = later(saveKept, RETRY_MS);
    const bar = document.getElementById("unsaved-notice");
    if (!bar) return;
    bar.hidden = !kept.length || dismissed;
    if (kept.length) bar.querySelector(".wn-text").textContent = keptText();
  }

  document.addEventListener("click", (e) => {
    const b = e.target && e.target.closest && e.target.closest("#unsaved-now, #unsaved-dismiss");
    if (!b) return;
    if (b.id === "unsaved-now") saveKept();
    else { dismissed = true; drawKept(); }
  });

  window.addEventListener("corpus-paper-moved", (e) => {
    const { old, new: now } = e.detail || {};
    const api = (key) => `/api/paper/${encodeURIComponent(key.slice("paper:".length))}/highlights`;
    if (!old) return;
    for (const k of kept.filter(x => x.api === api(old))) {
      if (now) k.api = api(now);
      else { k.changes.clear(); k.removed.clear(); }     // the paper was deleted
    }
    drawKept();
  });

  /** The move did not happen after all: the viewer saves for itself again. */
  function reopen(frame) {
    const rec = frames.get(frame);
    if (!rec) return;
    rec.closed = false;
    saveSoon(frame, rec);                    // what was marked while it was on its way
  }

  /** Its saves no longer count (the paper is gone, or open elsewhere). */
  function close(frame) {
    const rec = frames.get(frame);
    if (rec) { rec.closed = true; rec.latest = GONE; }
  }

  /** A closing window: one request that outlives it, with only what changed
   *  (browsers limit how much such a request may hold). */
  function sendLast(frame) {
    const rec = frames.get(frame);
    const body = rec && unsaved(rec, cardEdits(frame));
    if (!body) return;
    rec.closed = true;
    try { rec.real(rec.api, request(rec.paperId, body, { keepalive: true })).catch(() => {}); } catch (_) { /* closing */ }
  }
  window.addEventListener("pagehide", () => {
    for (const k of kept) {
      const body = { changes: [...k.changes.values()], removed: [...k.removed] };
      try { fetch(k.api, request(k.paperId, body, { keepalive: true })).catch(() => {}); } catch (_) { /* closing */ }
    }
    document.querySelectorAll("iframe.pdf-viewer").forEach(sendLast);
  });

  /** The paper this viewer shows got another name; it is still that paper. */
  function renamed(frame, slug) {
    const rec = frames.get(frame);
    if (rec) rec.api = `/api/paper/${encodeURIComponent(slug)}/highlights`;
  }

  window.addEventListener("message", (e) => {
    const d = e && e.data;
    if (!d || d.source !== "corpus-highlights" || d.type !== "highlights" || !Array.isArray(d.highlights)) return;
    const frame = [...document.querySelectorAll("iframe.pdf-viewer")].find(f => f.contentWindow === e.source);
    const rec = frame && frames.get(frame);
    if (!early.has(e.source)) early.set(e.source, d.highlights);
    if (!rec || rec.latest === GONE) return;
    const first = !rec.latest;
    listed(rec, d.highlights);
    if (first) compare(frame, rec);
  });

  /** Once both are known: what the viewer read, and what is stored. */
  function compare(frame, rec) {
    const first = early.get(frame.contentWindow);
    if (rec.readable === null || !first) return;
    if (!rec.readable && first.length) {     // only the page's own look failed
      rec.readable = true;
      rec.saved = mapOf(first);
      hideBar(frame);
    }
    rec.partial = [...rec.saved.keys()].some(id => !rec.seen.has(id));
    if (rec.partial) showBar(frame, NOT_SHOWN);
  }

  /** The page sent the viewer a note card's words, or took a note away. It
   *  reports them back only when it saves. */
  function cardSent(frame, { type, id, note }) {
    const rec = frames.get(frame);
    if (!rec || rec.latest === GONE) return;
    if (type === "delete-note") {
      rec.sent.delete(id);
      rec.touched = Date.now();
    }
    if (type !== "update-note") return;
    rec.sent.set(id, note);
    const h = (rec.latest || []).find(x => x.id === id);
    if (h) h.note = note;
  }

  /** Wrap the frame's fetch. Returns a promise that settles once the first
   *  look at the stored highlights is done. */
  async function guard(frame) {
    const target = targetOf(frame.getAttribute("src"));
    const win = frame.contentWindow;
    if (!target || !win || win.corpusSaveGuard) return;
    win.corpusSaveGuard = true;
    const real = win.fetch.bind(win);
    const rec = { api: target.api, paperId: target.paperId, real, saved: new Map(), latest: null, seen: new Set(), sent: new Map(), touched: 0,
                  busy: null, closed: false, readable: null, partial: false, failing: false, retry: null };
    frames.set(frame, rec);
    const first = early.get(win);
    if (first) listed(rec, first);
    for (const type of win.addEventListener ? ["pointerup", "keydown", "click"] : []) {
      win.addEventListener(type, () => { rec.touched = Date.now(); }, true);
    }
    win.fetch = async (url, opts) => {
      if (String(url) !== target.api || !opts || opts.method !== "POST") return real(url, opts);
      const list = JSON.parse(opts.body).highlights;
      if (list && rec.latest !== GONE) listed(rec, list);
      await saveSoon(frame, rec);
      return { ok: true };                   // the viewer does not look at the answer
    };
    // Every save waits for this look: what changed is told from what is stored.
    rec.busy = storedList(rec).then((stored) => {
      rec.readable = stored !== null;
      if (stored) rec.saved = mapOf(stored);
      else showBar(frame, UNREADABLE);
      compare(frame, rec);
    });
    await rec.busy;
  }

  // `load` does not bubble; capturing it here covers every viewer, whichever
  // pane drew it.
  document.addEventListener("load", (e) => {
    const t = e.target;
    if (t && t.matches && t.matches("iframe.pdf-viewer")) guard(t);
  }, true);

  return { headers, targetOf, barText, guard, settle, letGo, settleIn, saveKept, reopen, close, sendLast, renamed, cardSent };
})();
window.SaveGuard = SaveGuard;
