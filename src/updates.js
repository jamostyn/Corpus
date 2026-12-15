// New versions of Corpus — window.Updates.
//
// The server does the work (python/updates.py) and says where it stands:
// GET /api/update gives {supported, version, phase, percent, found, error,
// note, may_ask_password}. This file shows it: a bar at the top of the main
// window and the Updates field in Settings. Nothing is downloaded and
// nothing restarts without a click.
//
// Before a restart the page writes down whatever is still waiting for its
// short save delay (notes 0.8s, projects 0.5s, highlight notes 0.6s + 0.2s)
// behind a cover that takes no typing.

window.Updates = (function () {
  "use strict";

  const BUSY = ["checking", "downloading", "testing", "restarting"];
  const POLL_MS = 500;
  const QUIET_CHECK_MS = 60 * 60 * 1000;  // asks the server hourly; the server asks GitHub once a day
  const SAVE_DELAY_MS = 1500;             // longer than every save delay named above

  let s = null;            // the server's last answer
  let laterVersion = null; // put off until the next start (or until Settings is opened)
  let problem = "";        // why the last click was refused
  let asked = false;       // Check for updates was clicked, so "newest version" is worth saying
  let timer = null;

  // ---------- What to show (no page access, so tests can read it) ----------

  /** The bar for one state: {text, detail, percent, alert, buttons: [[action, label]]}, or null. */
  function bar(st, later, refused) {
    if (!st || !st.supported) return null;
    if (refused) return { text: refused, alert: true, buttons: [["dismiss", "Dismiss"]] };
    if (st.note) return {
      text: st.note.text, alert: !st.note.ok,
      buttons: [...(st.note.news.length ? [["news", "What's new"]] : []), ["dismiss", "Dismiss"]],
    };
    if (!st.found) return null;   // a failed check is said in Settings, where it was asked for
    if (st.error) return { text: st.error, alert: true, buttons: [["dismiss", "Dismiss"]] };
    const v = `version ${st.found.version}`;
    if (st.phase === "downloading") return { text: `Downloading ${v}…`, percent: st.percent,
                                             buttons: [["cancel", "Cancel"]] };
    if (st.phase === "testing") return { text: `Checking ${v}…`, buttons: [] };
    if (later === st.found.version) return null;
    if (st.phase === "found") return { text: `Corpus ${v} is available.`,
      buttons: [["news", "What's new"], ["download", "Update"], ["later", "Later"]] };
    if (st.phase === "ready") return { text: `Corpus ${v} is ready.`,
      detail: st.may_ask_password
        ? "After the update your Mac may ask for your login password, so Corpus can read your saved API keys." : "",
      buttons: [["news", "What's new"], ["restart", "Restart and update"], ["later", "Later"]] };
    return null;
  }

  function barHtml(b) {
    if (!b) return "";
    const pct = b.percent == null ? "" : ` <span aria-hidden="true">${b.percent}%</span>`;
    const detail = b.detail ? `<div class="ub-detail">${escHtml(b.detail)}</div>` : "";
    const buttons = b.buttons.map(([act, label]) => {
      const main = act === "download" || act === "restart" ? " primary" : "";
      return `<button type="button" class="btn${main}" data-update="${act}">${escHtml(label)}</button>`;
    }).join("");
    return `<div class="ub-text">${escHtml(b.text)}${pct}${detail}</div><div class="ub-buttons">${buttons}</div>`;
  }

  /** The line beside the button in Settings. */
  function settingsLine(st, wasAsked) {
    if (!st) return "";
    if (!st.supported) return st.why_not;
    if (st.phase === "checking") return "Checking…";
    if (st.error) return st.error;
    if (st.found) {
      return st.phase === "ready"
        ? `Version ${st.found.version} is ready. Close Settings and click Restart and update.`
        : st.phase === "found"
          ? `Version ${st.found.version} is available. Close Settings and click Update.`
          : `Version ${st.found.version} is being downloaded.`;
    }
    return wasAsked ? "You have the newest version." : "";
  }

  // ---------- On the page ----------

  const el = (id) => document.getElementById(id);

  function show() {
    const strip = el("update-bar");
    const b = bar(s, laterVersion, problem);
    const inner = barHtml(b);
    if (strip.dataset.shown !== inner) {
      // Only the number changes while downloading; replacing the Cancel
      // button twice a second would lose a click and the keyboard's place.
      const pct = strip.querySelector("[aria-hidden]");
      const sameButNumber = pct && b && b.percent != null &&
        strip.dataset.shown.replace(/>\d+%</, "><") === inner.replace(/>\d+%</, "><");
      if (sameButNumber) pct.textContent = `${b.percent}%`;
      else strip.innerHTML = inner;
      strip.dataset.shown = inner;
    }
    strip.setAttribute("role", b && b.alert ? "alert" : "status");
    strip.hidden = !inner;

    el("cfg-version").textContent = s ? `Corpus ${s.version}` : "";
    el("cfg-check-updates").hidden = !(s && s.supported);
    el("cfg-check-updates").disabled = !s || !["idle", "found"].includes(s.phase);
    el("cfg-update-status").textContent = settingsLine(s, asked);

    if (s && s.phase !== "restarting") cover(false);
    clearTimeout(timer);
    if (s && BUSY.includes(s.phase)) timer = setTimeout(refresh, POLL_MS);
  }

  async function refresh() {
    try { s = await api("/api/update"); }
    catch (_) {
      // While restarting, silence means Corpus has closed. The cover stays.
      if (s && s.phase === "restarting") {
        el("update-cover-text").textContent = "Corpus is being updated and opens again by itself.";
        timer = setTimeout(refresh, POLL_MS);
        return;
      }
    }
    show();
  }

  async function tell(action, body) {
    problem = "";
    try {
      s = await api(`/api/update/${action}`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}),
      });
    } catch (e) {
      if (!(body && body.quiet)) { problem = e.message; cover(false); }
    }
    show();
  }

  /** Cover the window and take no typing or clicks, or stop doing so. */
  function cover(on) {
    const c = el("update-cover");
    if (c.hidden === !on) return;
    for (const other of document.body.children) if (other !== c) other.inert = on;
    c.hidden = !on;
    if (on) { el("update-cover-text").textContent = "Saving and restarting…"; c.focus(); }
  }

  function refuse(why) { problem = why; cover(false); show(); }

  async function restart() {
    if (Modals.anyOpen()) return refuse("Close the open dialog first, so nothing typed in it is lost.");
    if ([...state.detachedWindows.values()].some(w => w === true || !w.closed)) {
      return refuse("Close the papers or notes open in their own windows first, so nothing typed there is lost.");
    }
    cover(true);
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    await flushNoteSave();
    await new Promise(done => setTimeout(done, SAVE_DELAY_MS));
    const note = el("note-save-status");
    if (note && ["not saved", "save failed"].includes(note.textContent)) {
      return refuse("The open note couldn't be saved. Save it first, then restart.");
    }
    await tell("restart");
  }

  // ---------- The release notes ----------

  let cameFrom = null;

  function openNews() {
    const of = (s.note && s.note.news.length) ? s.note : s.found;
    if (!of) return;
    cameFrom = document.activeElement;
    el("update-news-list").innerHTML = of.news.map(line => `<li>${escHtml(line)}</li>`).join("");
    el("update-news").hidden = false;
    el("update-news-close").focus();
  }

  function closeNews() {
    el("update-news").hidden = true;
    if (cameFrom && cameFrom.isConnected) cameFrom.focus();
  }

  const CLICKS = {
    news: openNews,
    download: () => tell("download"),
    cancel: () => tell("cancel"),
    restart,
    later: () => { laterVersion = s.found.version; show(); },
    dismiss: () => { if (problem) { problem = ""; show(); } else tell("dismiss"); },
  };

  /** Settings shows where things stand, and brings back a version put off with Later. */
  function settingsOpened() { laterVersion = null; refresh(); }

  /** Once, in the main window. */
  function start() {
    el("update-bar").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-update]");
      if (btn) CLICKS[btn.dataset.update]();
    });
    el("cfg-check-updates").addEventListener("click", () => { asked = true; tell("check"); });
    el("update-news-close").addEventListener("click", closeNews);
    el("update-news").addEventListener("click", (e) => { if (e.target === el("update-news")) closeNews(); });
    document.addEventListener("keydown", (e) => {
      if (!el("update-cover").hidden) { e.preventDefault(); e.stopPropagation(); return; }
      if (el("update-news").hidden) return;
      if (e.key === "Escape") closeNews();
      if (e.key === "Tab") { e.preventDefault(); el("update-news-close").focus(); }  // its only control
    }, true);
    const quietly = () => tell("check", { quiet: true });
    refresh().then(quietly);
    setInterval(() => { if (!problem) quietly(); }, QUIET_CHECK_MS);
  }

  return { bar, barHtml, settingsLine, settingsOpened, start };
})();
