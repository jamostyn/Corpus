// Corpus - measures the page and keeps the window from being made too small.
//
// The numbers come from window-size.js (pure). This file is the page side:
// it measures what the top bar, the sidebar and the open pane really need,
// tells the window shell (launcher.py) the smallest size, keeps the note/PDF
// divider inside what each side needs, and shows the tab tabStrip's arrows.
// Measured again whenever the page's controls change, never typed-in guesses.

(function () {
  const Z = window.WindowSize;
  const $ = (s, r = document) => r.querySelector(s);
  const shown = (el) => !!el && !el.hidden && el.getClientRects().length > 0;
  const px = (v) => parseFloat(v) || 0;

  // Controls whose width is their own (text, padding), not the pane's.
  const CONTROLS = "button, select, .btn";

  /** Padding, border and margin between `el` and `root` (both sides). */
  function inset(el, root) {
    let t = 0;
    for (let n = el; n && n !== root.parentElement; n = n.parentElement) {
      const cs = getComputedStyle(n);
      t += px(cs.paddingLeft) + px(cs.paddingRight)
         + px(cs.borderLeftWidth) + px(cs.borderRightWidth);
      if (n === el) t += px(cs.marginLeft) + px(cs.marginRight);
      if (n === root) break;
    }
    return t;
  }

  /** Width the shown controls under `root` need: the widest one, plus
   *  the padding around it. Rows of controls wrap, so one is enough. */
  function controlsNeed(root) {
    if (!shown(root)) return 0;
    let need = 0;
    root.querySelectorAll(CONTROLS).forEach((el) => {
      if (!shown(el) || el.closest("iframe")) return;
      need = Math.max(need, el.getBoundingClientRect().width + inset(el, root));
    });
    return need;
  }

  function topbarRow() {
    const bar = $(".topbar");
    const cs = getComputedStyle(bar);
    const widths = [];
    for (const c of bar.children) {
      if (c.classList.contains("tabs") || c.classList.contains("spacer")) continue;
      if (shown(c)) widths.push(c.getBoundingClientRect().width);
    }
    // The tab tabStrip scrolls: it needs only its widest tab (and its pill).
    let widest = 0;
    bar.querySelectorAll(".tabs .tab").forEach((t) => {
      if (shown(t)) widest = Math.max(widest, t.getBoundingClientRect().width);
    });
    widths.push(widest + 16);
    widths.push(1);                       // the spacer still has gaps around it
    return { widths, gap: px(cs.columnGap) || px(cs.gap), padding: px(cs.paddingLeft) };
  }

  function sidebarNeed() {
    const side = $(".sidebar");
    if (!shown(side)) return { w: 0, h: 0 };
    let h = 0;
    for (const sel of [".sidebar-header", "#papers-sort-wrap", ".sidebar-footer"]) {
      const el = $(sel, side);
      if (shown(el)) h += el.getBoundingClientRect().height;
    }
    const row = side.querySelector("ol:not([hidden]) li");
    return { w: side.getBoundingClientRect().width,
             h: h + 3 * (row ? row.getBoundingClientRect().height : 36) };
  }

  function chromeHeight() {
    let h = 0;
    for (const sel of [".topbar", "#window-notice", "#connection-notice", "#unsaved-notice", "#update-bar", "#refresh-bar", "#job-progress"]) {
      const el = $(sel);
      if (shown(el)) h += el.getBoundingClientRect().height;
    }
    return h;
  }

  /** What the note window's two sides each need (px). */
  function paneNeeds() {
    const ws = $("#note-workspace");
    if (!shown(ws)) return null;
    const head = $("#nw-panel .nw-panel-head");
    let panel = 0;
    if (shown(head)) {
      const hs = getComputedStyle(head);
      const kids = [...head.children].filter(shown);
      panel = px(hs.paddingLeft) + px(hs.paddingRight)
            + kids.reduce((t, k) => t + (k.id === "nw-panel-title" ? 80 : k.getBoundingClientRect().width), 0)
            + Math.max(0, kids.length - 1) * px(hs.columnGap);
    }
    return {
      note: controlsNeed($("#nw-note")) || 240,
      panel: panel || 240,
      divider: shown($("#nw-split")) ? $("#nw-split").getBoundingClientRect().width : 0,
      open: ws.classList.contains("nw-open"),
    };
  }

  function measure() {
    const detached = document.body.classList.contains("corpus-detached");
    const needs = paneNeeds();
    let min;
    if (needs) {
      min = Z.noteWindowMin({ noteW: needs.note, panelW: needs.panel,
                              dividerW: needs.divider, panelOpen: needs.open, bodyH: 200 });
    } else if (detached) {
      min = { w: controlsNeed($("#main-pane")) + 24, h: 200 };
    } else {
      const side = sidebarNeed();
      min = Z.mainMin({ bar: topbarRow(), sidebarW: side.w,
                        paneW: controlsNeed($("#main-pane")) || 320,
                        chromeH: chromeHeight(), bodyH: Math.max(side.h, 240) });
    }
    return Z.fit(min, { w: screen.availWidth, h: screen.availHeight });
  }

  let last = "";
  async function report(size) {
    const key = JSON.stringify(size);
    if (key === last) return;
    last = key;
    const api = window.pywebview && window.pywebview.api;
    if (!api || !api.set_min_size) return;
    const d = window.state && window.state.detached;
    try {
      await window.pywebview.api.set_min_size(d ? detachKey(d.kind, d.id) : "", size.w, size.h,
                             window.innerWidth, window.innerHeight);
    } catch (_) { last = ""; }
  }

  // Divider limits for the note window, as CSS minimums and for the drag.
  function applySplitMins() {
    const ws = $("#note-workspace"), n = paneNeeds();
    if (!ws || !n) return;
    ws.style.setProperty("--nw-note-min", Math.ceil(n.note) + "px");
    ws.style.setProperty("--nw-panel-min", Math.ceil(n.panel) + "px");
  }

  // ---- tab tabStrip: arrows, greyed at the ends ----
  function updateArrows() {
    const tabStrip = $("#tabs"), l = $("#tabs-left"), r = $("#tabs-right");
    if (!tabStrip || !l || !r) return;
    const s = Z.scrollState(tabStrip);
    l.disabled = !s.canLeft;
    r.disabled = !s.canRight;
  }
  function showActiveTab() {
    try { _showActiveTab(); } catch (_) { /* measuring never breaks the page */ }
  }
  function _showActiveTab() {
    const tabStrip = $("#tabs"), tab = $("#tabs .tab.active");
    if (!tabStrip || !tab || !shown(tab)) return;
    const sr = tabStrip.getBoundingClientRect(), tr = tab.getBoundingClientRect();
    tabStrip.scrollLeft = Z.scrollToShow({
      scrollLeft: tabStrip.scrollLeft, clientWidth: tabStrip.clientWidth,
      left: tr.left - sr.left + tabStrip.scrollLeft, width: tr.width });
    updateArrows();
  }

  function refresh() {
    try {
      applySplitMins();
      updateArrows();
      report(measure());
    } catch (_) { /* a measuring problem must never break the page */ }
  }

  let timer = null;
  function later() { clearTimeout(timer); timer = setTimeout(refresh, 150); }

  let started = false;
  function init() {
    if (started) return;
    started = true;
    const tabStrip = $("#tabs");
    if (tabStrip) {
      tabStrip.addEventListener("scroll", updateArrows, { passive: true });
      const by = (dir) => () => tabStrip.scrollBy({ left: dir * Math.max(120, tabStrip.clientWidth * 0.6),
                                                  behavior: "smooth" });
      const l = $("#tabs-left"), r = $("#tabs-right");
      if (l) l.addEventListener("click", by(-1));
      if (r) r.addEventListener("click", by(1));
    }
    window.addEventListener("resize", later);
    if (typeof MutationObserver === "function") new MutationObserver(later).observe(document.body, {
      subtree: true, childList: true, attributes: true, attributeFilter: ["hidden", "class"] });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(later);
    showActiveTab();
    refresh();
  }

  window.WindowFit = { init, refresh, showActiveTab, paneNeeds, measure };
})();
