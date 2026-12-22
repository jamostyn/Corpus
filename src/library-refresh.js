// Papers an update made old — window.LibraryRefresh. A bar says how many of how many papers lack details
// this version of Corpus keeps, and what Refresh does; nothing starts without a click. The server counts,
// looks up and writes (python/record_refresh.py); this file shows it: the bar, the Settings field and one
// dialog (before, running, after). The words are pure functions, tested.

window.LibraryRefresh = (function () {
  "use strict";

  const URL_ = "/api/library/refresh";
  const POLL_MS = 1000;
  const BUSY = "Corpus is refreshing papers. Try again when it finishes, or click Stop.";
  const SERVICES = { crossref: "Crossref", openalex: "OpenAlex" };

  let s = null;          // the server's last answer
  let problem = "";      // why the last click was refused
  let timer = null;
  let dialog = null;     // the open dialog's {overlay, show}

  // ---------- Words (no page access, so tests can read them) ----------

  const html = (v) => String(v == null ? "" : v).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const papers = (n) => plural(n, "paper", "papers");
  const both = (list) => list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;
  const named = (list) => both((list || []).map(x => SERVICES[x] || x));

  function duration(seconds) {
    return seconds < 60 ? "less than a minute" : `about ${plural(Math.ceil(seconds / 60), "minute", "minutes")}`;
  }

  const countLine = (st) => `${st.behind} of ${papers(st.total)} ${st.behind === 1 ? "is" : "are"} out of date after an update.`;

  /** What Refresh does, said wherever its button is. */
  function whatItDoes(st) {
    const out = [];
    if (st.services.length) {
      out.push(`Looks up ${both(st.fills)} at ${named(st.services)} (sends DOI or title), ${duration(st.seconds)}.`);
    }
    if (st.copies) out.push(`Removes wrongly copied affiliation names from ${papers(st.copies)}.`);
    out.push("Changed files are backed up first.");
    return out.join(" ");
  }

  /** How the last run ended, with its counts. */
  function endedLine(st) {
    const r = st.result, done = r.filled.length + r.not_found.length + r.failed.length;
    const counts = `${r.filled.length} filled in, ${r.not_found.length} not found, ${r.failed.length} failed` +
      (r.failed.length ? " (still to do)" : "");
    if (r.ended === "stopped") return `Refresh stopped: ${counts}. ${st.behind} left.`;
    if (r.ended === "no_answer") {
      const who = [...new Set(r.failed.flatMap(f => f.services || []))];
      return `${named(who)} did not answer or refused. ${papers(st.behind)} still to do.`;
    }
    if (r.ended === "disk_full") return `The disk is full. ${papers(st.behind)} still to do.`;
    if (r.ended === "library_gone") return `The library folder couldn't be reached, so the refresh ended after ${papers(done)}.`;
    if (r.ended) return `The refresh broke off after ${papers(done)}. ${papers(st.behind)} still to do.`;
    return `Refresh finished: ${counts}.`;
  }

  /** What else the person should know after a run. */
  function endedDetail(st) {
    const r = st.result;
    if (r.ended === "no_answer") return "This computer may be offline, or a daily limit is reached. Papers done so far stay done.";
    if (r.ended === "library_gone") {
      return "Papers done so far stay done." + (st.behind ? "" : " Connect the drive or network folder again, then click Try again.");
    }
    if (r.searches_left) {
      return `${papers(r.searches_left)} without a DOI ${r.searches_left === 1 ? "was" : "were"} not searched for: ` +
        "OpenAlex allows a limited number of title searches a day. Try again tomorrow, or add a free OpenAlex key in Settings.";
    }
    return "";
  }

  const refreshButton = (st) => ["start", `Refresh ${papers(st.behind)}`];

  /** The bar for one state: {text, detail, alert, buttons: [[action, label]]}, or null. */
  function bar(st, refused) {
    if (refused) return { text: refused, detail: "", alert: true, buttons: [["clear", "Dismiss"]] };
    if (!st) return null;
    if (st.running) {
      const r = st.running;
      return r.stopping ? { text: "Stopping after this paper…", detail: "", buttons: [] }
        : { text: `Refreshing papers: ${r.done} of ${r.total}`, detail: "", buttons: [["details", "Details"], ["stop", "Stop"]] };
    }
    if (st.result && !st.result_seen) {
      return { text: endedLine(st), detail: endedDetail(st), alert: Boolean(st.result.ended && st.result.ended !== "stopped"),
        buttons: [...(st.behind ? [refreshButton(st)] : st.result.ended === "library_gone" ? [["again", "Try again"]] : []), ["results", "See results"], ["dismiss", "Dismiss"]] };
    }
    if (!st.behind || st.dismissed) return null;
    return { text: countLine(st), detail: whatItDoes(st),
      buttons: [refreshButton(st), ["details", "Details"], ["dismiss", "Not now"]] };
  }

  /** The Settings field: {line, buttons}. */
  function settings(st) {
    if (!st) return { line: "", buttons: [] };
    if (st.running) return { line: `Refreshing: ${st.running.done} of ${st.running.total}`, buttons: [["details", "Details"], ["stop", "Stop"]] };
    const last = st.result ? [["results", "See last results"]] : [];
    if (!st.behind) return { line: st.total ? "All papers are up to date." : "", buttons: last };
    return { line: countLine(st), buttons: [refreshButton(st), ["details", "Details"], ...last] };
  }

  const TIPS = { start: "btn.refresh_papers", details: "btn.refresh_details", stop: "btn.refresh_stop", dismiss: "btn.refresh_dismiss" };
  const buttonsHtml = (buttons) => buttons.map(([act, label]) =>
    `<button type="button" class="btn${act === "start" ? " primary" : ""}" data-refresh="${act}"` +
    `${TIPS[act] ? ` title="${html(tt(TIPS[act]))}"` : ""}>${html(label)}</button>`).join("");

  // ---------- The lists, one model for the screen and for Copy report ----------

  const UNREADABLE = {
    not_utf8: "the file is not plain text",
    no_front_matter: "the paper's details block is missing",
    author_list_not_found: "the author list could not be found",
    author_list_twice: "the author list appears twice",
    author_line_broken: "an author line is broken",
    list_not_closed: "an author line is broken",
    openalex_list_unreadable: "the OpenAlex author list could not be read",
    unreadable: "the file could not be opened",
  };
  const WHY = {
    changed: "changed while it was being looked up; left as it was",
    busy: "another change was still being saved; left as it was",
    read_only: "the file is read-only",
    disk_full: "the disk is full; left as it was",
    not_saved: "the file could not be saved; left as it was",
    no_doi_or_title: "no DOI, and not enough details to search for it",
    not_there: "not found, or found without these details",
    nothing_new: "found without these details",
    uncertain: "no sure match, so nothing was filled in",
  };
  function whyText(row) {
    if (row.why === "no_answer") return `${named(row.services)} did not answer or refused`;
    return WHY[row.why] || UNREADABLE[row.why] || "the file could not be changed safely; left as it was";
  }

  const copiedText = (r) => r.why === "own_record" ? "also in this author's own OpenAlex or Semantic Scholar entry"
    : `copied from ${r.from ? r.from + "'s" : "another author's"} entry`;

  function nameLines(authors, kept) {
    return authors.flatMap(a => [
      ...a.removed.map(r => `${a.name}: "${r.name}", ${copiedText(r)}`),
      `${a.name}, ${kept}: ${a.kept.length ? a.kept.join("; ") : "no affiliation"}`]);
  }

  const REEXTRACT_HINT = "The authors could not be matched to their OpenAlex or Semantic Scholar entries, so Corpus " +
    "can't tell whose names these are. Re-extract on the paper's page replaces them.";
  const row = (p, ...lines) => ({ slug: p.slug, title: p.title || p.slug, lines });

  /** Sections before a run: [{title, hint, rows: [{slug, title, lines}], open}]. Empty ones left out. */
  function beforeSections(d) {
    const rep = d.affiliations;
    return [
      { title: "Papers to look up", rows: d.papers.filter(p => p.lacks.length).map(p =>
        row(p, `missing: ${p.lacks.join(", ")}${p.by_title ? " (no DOI, searched by title)" : ""}`)) },
      { title: "Affiliation names to remove", hint: "Older versions copied these names between authors. Corpus already hides them on screen.",
        rows: rep.fix.map(p => row(p, ...nameLines(p.authors, "left after"))) },
      { title: "Affiliations that need Re-extract", hint: REEXTRACT_HINT,
        rows: rep.unsure.map(p => row(p, ...p.authors.filter(a => a.unsure).map(a => `${a.name}: ${a.unsure.join("; ")}`))) },
      { title: "Could not be read (left alone)", rows: [...rep.damaged.map(p => row(p, whyText({ why: p.reason }))),
        ...d.unreadable.map(slug => row({ slug }, UNREADABLE.no_front_matter))] },
      { title: "Details typed by you (left alone)", rows: d.typed.map(p => row(p)) },
    ].filter(x => x.rows.length);
  }

  /** Sections after a run, what needs attention first. */
  function afterSections(r) {
    const everyone = [...r.filled, ...r.not_found];
    return [
      { title: "Failed (still to do)", open: true, rows: r.failed.map(p => row(p, whyText(p))) },
      { title: "Need Re-extract", hint: REEXTRACT_HINT,
        rows: everyone.filter(p => p.unsure).map(p => row(p, ...p.unsure.map(a => `${a.name}: ${a.names.join("; ")}`))) },
      { title: "Not found", rows: r.not_found.map(p => row(p, whyText(p))) },
      { title: "Filled in", rows: r.filled.map(p => row(p, ...[
        p.added.length ? `added: ${p.added.join(", ")}` : "", p.names ? "copied affiliation names removed" : "",
        p.lacking.length ? `not found: ${p.lacking.join(", ")}` : ""].filter(Boolean))) },
      { title: "Affiliation names removed", rows: r.filled.filter(p => p.names).map(p => row(p, ...nameLines(p.names, "left"))) },
    ].filter(x => x.rows.length);
  }

  const UNDO = "To undo, copy a file from its summaries folder back into the library's summaries folder. " +
    "First check that the title in the copy is still the title of the paper with that name: deleting or renaming " +
    "a paper can give its name to another one, and the copies keep the old names.";
  const backupLine = (r) => `Backup: ${r.backup}, in your library folder`;

  function reportText(lines, sections) {
    const out = ["Refresh papers", ...lines];
    for (const x of sections) {
      out.push("", `${x.title}: ${x.rows.length}`);
      for (const p of x.rows) out.push(p.title + (p.title === p.slug ? "" : ` (${p.slug})`), ...p.lines.map(l => "  " + l));
    }
    return out.join("\n");
  }

  const sectionHtml = (x, i) => `<details class="rp-list" data-list="${i}"${x.open ? " open" : ""}>` +
    `<summary>${html(x.title)}: ${x.rows.length}</summary></details>`;
  const rowsHtml = (x) => (x.hint ? `<p class="hint">${html(x.hint)}</p>` : "") + "<ul>" + x.rows.map(p =>
    `<li><a href="#" data-open-paper="${html(p.slug)}">${html(p.title)}</a>` +
    (p.lines.length ? `<ul>${p.lines.map(l => `<li>${html(l)}</li>`).join("")}</ul>` : "") + "</li>").join("") + "</ul>";

  // ---------- On the page ----------

  const el = (id) => document.getElementById(id);

  /** Buttons are replaced only when they change: a click or the keyboard's place is not lost to a new number. */
  function setButtons(box, buttons) {
    const inner = buttonsHtml(buttons);
    if (box.dataset.shown !== inner) { box.innerHTML = inner; box.dataset.shown = inner; }
  }

  function show() {
    const strip = el("refresh-bar"), b = bar(s, problem);
    strip.hidden = !b;
    if (b) {
      el("refresh-bar-text").textContent = b.text;
      el("refresh-bar-detail").textContent = b.detail;
      el("refresh-bar-detail").hidden = !b.detail;
      setButtons(el("refresh-bar-buttons"), b.buttons);
    }
    strip.setAttribute("role", b && b.alert ? "alert" : "status");
    const f = settings(s);
    el("cfg-refresh-line").textContent = f.line;
    setButtons(el("cfg-refresh-buttons"), f.buttons);
    if (dialog) dialog.show();
    clearTimeout(timer);
    if (s && s.running) timer = setTimeout(look, POLL_MS);
  }

  /** Ask the server how things stand. Called once the paper list is on screen, so opening is not slowed. */
  async function look() {
    try { s = await api(URL_); }
    catch (e) {
      if (s && s.running) { timer = setTimeout(look, POLL_MS); return; }   // a missed answer; ask again
      s = null;
    }
    show();
  }

  async function tell(action) {
    problem = "";
    try { s = await api(`${URL_}/${action}`, { method: "POST", headers: { "X-Corpus-Page": "1" } }); }
    catch (e) { problem = e.message; }
    show();
  }

  const ACTIONS = {
    start: () => tell("start"), stop: () => tell("stop"), again: look, dismiss: () => tell("dismiss"),
    clear: () => { problem = ""; show(); }, details: () => open("details"), results: () => open("results"),
  };
  function onClick(e) {
    const b = e.target.closest("[data-refresh]");
    if (b) ACTIONS[b.dataset.refresh]();
  }

  /** True (and says so) while a refresh keeps imports out. */
  function refuses() {
    if (!(s && s.running)) return false;
    toast(BUSY);
    return true;
  }

  // ---------- The dialog ----------

  async function copy(text, btn) {
    try { await navigator.clipboard.writeText(text); btn.textContent = "Copied"; }
    catch (_) { btn.textContent = "Could not copy"; }
    setTimeout(() => { btn.textContent = "Copy report"; }, 1500);
  }

  function open(view) {
    if (dialog) return;
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay refresh-papers";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", "Refresh papers");
    overlay.innerHTML = `
      <div class="modal">
        <header class="modal-header"><h2>Refresh papers</h2>
          <button class="btn ghost" data-rp-close aria-label="Close">✕</button></header>
        <div class="modal-body rp-body"></div>
        <footer class="modal-footer">
          <span class="rp-actions"></span>
          <button type="button" class="btn" data-rp-copy hidden>Copy report</button>
          <button type="button" class="btn" data-rp-close>Close</button>
        </footer>
      </div>`;
    document.body.appendChild(overlay);
    const body = overlay.querySelector(".rp-body"), copyBtn = overlay.querySelector("[data-rp-copy]");
    const actions = overlay.querySelector(".rp-actions");
    let shown = "", sections = [], report = "";

    const close = () => { dialog = null; overlay.remove(); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };

    function fill(lines, list, buttons) {
      sections = list;
      report = reportText(lines, list);
      body.innerHTML = lines.map(l => `<p>${html(l)}</p>`).join("") + list.map(sectionHtml).join("");
      for (const d of body.querySelectorAll("details[open]")) build(d);
      copyBtn.hidden = false;
      setButtons(actions, buttons);
    }
    /** A list's rows are made when it is opened: a library can have a thousand. */
    function build(d) {
      if (d.open && d.children.length === 1) d.insertAdjacentHTML("beforeend", rowsHtml(sections[Number(d.dataset.list)]));
    }

    async function preview() {
      body.innerHTML = "<p>Listing the papers…</p>";
      copyBtn.hidden = true;
      setButtons(actions, []);
      try {
        const d = await api(`${URL_}/details`);
        if (shown === "details") fill([countLine(s), whatItDoes(s), "Nothing changes until you click Refresh."], beforeSections(d), [refreshButton(s)]);
      } catch (e) {
        if (shown === "details") body.innerHTML = `<p class="err">${html("The papers could not be listed: " + e.message)}</p>`;
      }
    }

    function showNow() {
      const next = s && s.running ? "running" : shown === "running" || view === "results" ? "results" : "details";
      if (next === "running") {
        if (shown !== "running") {
          body.innerHTML = `<p class="rp-count" role="status"></p><p>Closing this does not stop the refresh.</p>`;
          copyBtn.hidden = true;
        }
        body.querySelector(".rp-count").textContent = bar(s).text;
        setButtons(actions, s.running.stopping ? [] : [["stop", "Stop"]]);
      } else if (next !== shown && next === "results" && s && s.result) {
        const r = s.result;
        fill([endedLine(s), endedDetail(s), r.backup ? backupLine(r) : "", r.backup ? UNDO : ""].filter(Boolean),
          afterSections(r), s.behind ? [refreshButton(s)] : []);
      } else if (next !== shown && next === "details" && s) {
        shown = next;
        preview();
      }
      shown = next;
      if (problem) body.insertAdjacentHTML("afterbegin", `<p class="err" role="alert">${html(problem)}</p>`);
    }

    document.addEventListener("keydown", onKey);
    body.addEventListener("toggle", (e) => build(e.target), true);
    overlay.addEventListener("click", (e) => {
      if (e.target.closest("[data-rp-copy]")) { copy(report, copyBtn); return; }
      if (e.target === overlay || e.target.closest("[data-rp-close]")) { close(); return; }
      // A paper link opens through the app's own link handler (it bubbles on to document);
      // this dialog and Settings get out of the way so the paper is not hidden behind them.
      if (e.target.closest("a[data-open-paper]")) { close(); if (typeof closeSettings === "function") closeSettings(); return; }
      onClick(e);
    });
    dialog = { show: showNow };
    showNow();
    overlay.querySelector("footer [data-rp-close]").focus();
  }

  /** Once, in the main window. */
  function wire() {
    el("refresh-bar").addEventListener("click", onClick);
    el("cfg-refresh-buttons").addEventListener("click", onClick);
  }

  return { bar, settings, whatItDoes, endedLine, beforeSections, afterSections, reportText, whyText, look, wire, refuses };
})();
