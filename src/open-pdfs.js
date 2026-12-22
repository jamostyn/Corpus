// Corpus — one place per PDF: where a PDF is open, and moving it.
//
// A PDF can show in the main window (paper pane, document pane), in a window
// of its own, and in the panel of a note's window. Each is an editor
// (highlights and their notes save from it), so a PDF is in one of them at a
// time. The launcher decides, being the one that sees every window; it also
// asks whether another running copy of Corpus has the PDF. When Corpus runs in
// a browser there is no launcher: the browser's own locks (Web Locks) decide,
// which it frees when a tab closes or crashes.
//
// Moving always goes the same way: the window that has the PDF saves
// (SaveGuard.settle), lets go, and only then the other one shows it. When
// something can't be saved, nothing moves.
//
// Depends at call time on app.js globals (state, api, escHtml, escAttr, tt,
// detachKey, isDetachedElsewhere, _panelHolderOf, _hasPywebviewBridge,
// _afterDetachChange), paper-detail.js, note-workspace.js and save-guard.js.

const OpenPdfs = (() => {
  const TAB_WAIT_MS = 4000;
  // The launcher waits 8 s for a window to let go (launcher.py, _ANSWER_S), another tab TAB_WAIT_MS. A
  // window that took longer keeps its PDF: the one that asked has said that nothing moved.
  const LET_GO_MS = 7000;

  // ---------- what the person reads ----------

  const WORDS = {
    window: "This PDF is open in its own window.",
    panel:  "This PDF is open in a note's PDF panel.",
    main:   "This PDF is open in the main window.",
    copy:   "This PDF is open in another copy of Corpus. Close it there, then click Try again.",
    tab:    "This PDF is open in another browser tab or window. Corpus can't bring a tab to the front.",
  };
  const NOT_MOVED = {
    unsaved: "Nothing moved. The latest highlights or note cards couldn't be saved. The window that has the PDF says why.",
    no_answer: "Nothing moved. The window that has the PDF isn't answering. Close that window, then try again.",
  };

  const said = new Map();                    // key -> what went wrong last, also for words drawn later

  /** Shown where the PDF would be. `where`: a key of WORDS. */
  function placeholderHtml(key, where) {
    const k = escAttr(key);
    const front = `<button class="btn primary" data-pdf-raise="${k}">Bring to front</button>`;
    const here = `<button class="btn${where === "tab" ? " primary" : ""}" data-pdf-here="${k}" ` +
                 `title="${escAttr(tt(`btn.show_pdf_here_${where}`))}">Show it here</button>`;
    const again = `<button class="btn primary" data-pdf-again="${k}" title="${escAttr(tt("btn.pdf_try_again"))}">Try again</button>`;
    return `
    <div class="pd-detached-full" data-pdf-elsewhere="${k}">
      <div class="pdf-detached-placeholder">
        <p class="pdf-elsewhere-where">${WORDS[where]}</p>
        <p class="pdf-elsewhere-msg" role="alert" ${said.get(key) ? "" : "hidden"}>${escHtml(said.get(key) || "")}</p>
        <div class="pdf-detached-actions">${where === "copy" ? again : where === "tab" ? here : front + here}</div>
      </div>
    </div>`;
  }

  /** "window", "panel", or null: where the launcher said this PDF is, as far
   *  as the main window has been told. */
  function whereKnown(kind, id) {
    if (!isDetachedElsewhere(kind, id)) return null;
    return _panelHolderOf(kind, id) ? "panel" : "window";
  }

  function say(key, words) {
    said.set(key, words);
    document.querySelectorAll(`[data-pdf-elsewhere="${CSS.escape(key)}"] .pdf-elsewhere-msg`).forEach(p => {
      p.textContent = words;
      p.hidden = !words;
    });
  }

  /** The main window kept the PDF: it could not save, or did not answer. */
  function notMoved(key) { say(key, NOT_MOVED.unsaved); }

  function frameOf(key) {
    return document.querySelector(`iframe.pdf-viewer[data-pdf-key="${CSS.escape(key)}"]`);
  }

  /** The page being read in a viewer, or null. */
  function pageIn(frame) {
    try { return frame.contentWindow.PDFViewerApplication.page || null; } catch (_) { return null; }
  }

  // ---------- who has it: browser only ----------

  const tabHeld = new Map();                 // pane -> {key, free}
  const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("corpus-pdfs") : null;

  function tabFree(pane) {
    const h = tabHeld.get(pane);
    tabHeld.delete(pane);
    if (h) h.free();
  }

  /** Try for the lock `ms` long: a tab that is opening may be a moment ahead
   *  of the one that lets go. */
  async function tabClaim(pane, key, ms) {
    if (tabHeld.get(pane) && tabHeld.get(pane).key === key) return "ok";
    tabFree(pane);
    if (!key || !(navigator.locks && navigator.locks.request)) return "ok";
    const until = Date.now() + (ms || 0);
    for (;;) {
      const got = await new Promise((answer) => {
        navigator.locks.request(`corpus-pdf:${key}`, { ifAvailable: true }, (lock) => {
          if (!lock) { answer(false); return undefined; }
          return new Promise((free) => { tabHeld.set(pane, { key, free }); answer(true); });
        }).catch(() => answer(true));        // no locks here: go without
      });
      if (got) return "ok";
      if (Date.now() >= until) return "other_tab";
      await new Promise(r => setTimeout(r, 100));
    }
  }

  function askTabs(key) {
    if (!channel) return Promise.resolve({ ok: false, why: "no_answer" });
    const id = `${Date.now()}-${Math.random()}`;
    return new Promise((done) => {
      const hear = (e) => {
        if (!e.data || e.data.type !== "gave" || e.data.id !== id) return;
        finish(e.data);
      };
      const finish = (r) => { clearTimeout(t); channel.removeEventListener("message", hear); done(r); };
      const t = setTimeout(() => finish({ ok: false, why: "no_answer" }), TAB_WAIT_MS);
      channel.addEventListener("message", hear);
      channel.postMessage({ type: "give", key, id });
    });
  }

  if (channel) channel.addEventListener("message", async (e) => {
    const d = e.data || {};
    if (d.type === "show" && frameOf(d.key)) { window.focus(); show(d.key, d.highlight); }
    if (d.type !== "give" || ![...tabHeld.values()].some(h => h.key === d.key)) return;
    const r = await giveUp(d.key, TAB_WAIT_MS - 500);
    if (r.ok) for (const [pane, h] of [...tabHeld]) if (h.key === d.key) tabFree(pane);
    channel.postMessage({ type: "gave", id: d.id, ok: r.ok, page: r.page, why: r.ok ? null : "unsaved" });
    if (!r.ok) return;
    if (state.detached && state.detached.kind !== "note") window.close();
    else if (!state.detached) putAway(d.key, "tab");
  });

  // ---------- claiming ----------

  // One after the other: an answer for a paper already left must not count.
  let queue = Promise.resolve();

  /** The main window's `pane` ("papers", "documents") now shows `key`, or
   *  null. Where it may not, the viewer is taken out again. */
  function claimPane(pane, key) {
    const own = state.detached;              // a window of its own was given its PDF by the launcher
    if (own && _hasPywebviewBridge()) return queue;
    queue = queue.then(async () => {
      if (key && !frameOf(key)) return;      // moved on meanwhile
      let r;
      try {
        r = _hasPywebviewBridge() ? await window.pywebview.api.claim_pdf(pane, key || null)
                                  : await tabClaim(pane, key, own ? 1500 : 300);
      } catch (_) { return; }
      const where = { elsewhere: "window", other_copy: "copy", other_tab: "tab" }[r];
      if (where && key && frameOf(key)) putAway(key, whereKnown(...split(key)) || where);
    });
    return queue;
  }

  /** Put the words in place of this window's viewer of `key`. */
  function putAway(key, where) {
    const frame = frameOf(key);
    if (!frame) return;
    SaveGuard.close(frame);
    const pane = frame.closest(".pd-subpane-pdf") || frame.parentElement;
    pane.innerHTML = placeholderHtml(key, where);
    const own = document.querySelector(key.startsWith("paper:") ? "#paper-detail #btn-pop-out" : "[data-doc-popout]");
    if (own) own.hidden = true;
  }

  function split(key) {
    const i = key.indexOf(":");
    return [key.slice(0, i), key.slice(i + 1)];
  }

  // ---------- moving ----------

  /** This window saves what is unsaved in its viewer of `key` and lets go.
   *  Asked by the launcher or another tab. {ok, page}. */
  async function giveUp(key, within = LET_GO_MS) {
    const asked = Date.now();
    const frame = frameOf(key);
    if (!frame) return { ok: true, page: null };
    const page = pageIn(frame);
    if (!(await SaveGuard.settle(frame))) return { ok: false, page };
    if (Date.now() - asked > within) { SaveGuard.reopen(frame); return { ok: false, page }; }
    if (state.detached && state.detached.kind === "note") NoteWorkspace.dropPdf();
    else if (_hasPywebviewBridge()) frame.remove();     // the launcher tells this page where it went
    return { ok: true, page };
  }

  /** Scroll this window's viewer of `key` to a highlight (another window
   *  was asked for it and sent the person here). */
  function show(key, highlight) {
    const [kind, id] = split(key);
    if (state.detached && state.detached.kind === "note") {
      if (highlight) NoteWorkspace.showPdf(kind, id, highlight);
      return;
    }
    const tab = document.querySelector('#paper-detail .pd-subtab[data-subtab="pdf"]');
    if (kind === "paper" && tab) tab.click();
    if (highlight) _scrollPaperPaneToHighlight(highlight);
  }

  /** Bring the window that has `key` to the front. Only for a click that
   *  asks for the PDF; never while stepping through a list or Back. */
  async function raise(key, highlight) {
    say(key, "");
    if (!_hasPywebviewBridge()) {
      const w = state.detachedWindows.get(key);
      if (w && w !== true && !w.closed) w.focus();
      if (channel) channel.postMessage({ type: "show", key, highlight: highlight || null });
      return;
    }
    let r;
    try { r = await window.pywebview.api.raise_pdf(key, highlight || null); }
    catch (_) { r = { ok: false, title: "" }; }
    if (r.gone) { forget(key); return; }
    if (r.where) {                           // a note's window is not told which of the two it is
      document.querySelectorAll(`[data-pdf-elsewhere="${CSS.escape(key)}"]`).forEach(p => {
        p.querySelector(".pdf-elsewhere-where").textContent = WORDS[r.where];
        p.querySelector("[data-pdf-here]").title = tt(`btn.show_pdf_here_${r.where}`);
      });
    }
    if (!r.ok) {
      say(key, `Corpus couldn't bring ${r.title ? `“${r.title}”` : "that window"} to the front. ` +
               "Switch to it yourself, or click Show it here.");
    }
  }

  /** The PDF is nowhere any more, whatever this window had been told. */
  function forget(key) {
    said.delete(key);
    state.detachedWindows.delete(key);
    for (const [note, k] of [...state.panelPapers]) if (k === key) state.panelPapers.delete(note);
    if (state.detached && state.detached.kind === "note") NoteWorkspace.showPdf(...split(key));
    else _afterDetachChange(...split(key));
  }

  const moving = new Set();

  /** "Show it here": the other window saves and closes it, then it opens here
   *  at the same page. */
  async function here(key) {
    if (moving.has(key)) return;
    moving.add(key);
    say(key, "");
    let r;
    try {
      r = _hasPywebviewBridge() ? await window.pywebview.api.take_pdf(key) : await askTabs(key);
    } catch (_) { r = { ok: false, why: "no_answer" }; }
    moving.delete(key);
    if (!r.ok) { say(key, NOT_MOVED[r.why] || NOT_MOVED.no_answer); return; }
    state.openAt = { key, page: r.page || null };
    forget(key);
  }

  /** The page a PDF should open at, once. */
  function takePage(key) {
    const at = state.openAt;
    if (!at || at.key !== key) return null;
    state.openAt = null;
    return at.page;
  }

  // ---------- renamed or deleted while open ----------

  window.addEventListener("corpus-paper-moved", (e) => {
    const { old, new: now, window: own } = e.detail || {};
    if (!old) return;
    const frame = frameOf(old);
    const ownPaper = state.detached && state.detached.kind === "paper" && `paper:${state.detached.id}` === old;
    if (now) {
      if (state.detachedWindows.has(old)) {
        state.detachedWindows.set(now, state.detachedWindows.get(old));
        state.detachedWindows.delete(old);
      }
      for (const [note, k] of state.panelPapers) if (k === old) state.panelPapers.set(note, now);
      if (frame) { SaveGuard.renamed(frame, split(now)[1]); frame.dataset.pdfKey = now; }
      if (state.panelSlug === old) state.panelSlug = now;
      const words = document.querySelector(`#paper-detail [data-pdf-elsewhere="${CSS.escape(old)}"]`);
      if (words && !state.detached && state.selectedSlug === split(old)[1]) selectPaper(split(now)[1]);
      if (ownPaper) {                          // its own page names the paper everywhere: open it anew
        state.detached.id = split(now)[1];
        state.openAt = { key: now, page: frame && pageIn(frame) };
        selectPaper(state.detached.id);
      }
      return;
    }
    state.detachedWindows.delete(old);
    for (const [note, k] of [...state.panelPapers]) if (k === old) state.panelPapers.delete(note);
    if (frame) SaveGuard.close(frame);
    if (ownPaper) {
      state.detached.id = null;
      document.getElementById("paper-detail").innerHTML = goneHtml(
        `<button class="btn primary" data-detach-close="${escAttr(own || "")}">Close window</button>`);
    } else if (state.panelSlug === old) {
      document.getElementById("nw-panel-body").innerHTML = goneHtml(
        `<button class="btn primary" data-pdf-close-panel>Close panel</button>`);
    }
  });

  function goneHtml(button) {
    return `<div class="pd-detached-full"><div class="pdf-detached-placeholder">
      <p>This paper was deleted.</p><div class="pdf-detached-actions">${button}</div></div></div>`;
  }

  // ---------- the buttons ----------

  document.addEventListener("click", (e) => {
    const b = e.target.closest && e.target.closest(
      "[data-pdf-raise],[data-pdf-here],[data-pdf-again],[data-pdf-close-panel]");
    if (!b) return;
    if (b.hasAttribute("data-pdf-raise")) raise(b.getAttribute("data-pdf-raise"));
    else if (b.hasAttribute("data-pdf-here")) here(b.getAttribute("data-pdf-here"));
    else if (b.hasAttribute("data-pdf-again")) forget(b.getAttribute("data-pdf-again"));
    else NoteWorkspace.closePanel();
  });

  return { placeholderHtml, whereKnown, claimPane, tabClaim, tabFree, giveUp, show, raise, putAway, notMoved, takePage, frameOf, pageIn,
           isMoving: (key) => moving.has(key) };
})();
window.OpenPdfs = OpenPdfs;
