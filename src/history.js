// Corpus - Back and Forward: the list of places a person has been (no DOM).
//
// A place is {mode, id, view}: the tab, the selected item in it, and the
// view of that item (a paper's "info" or "pdf"). The page records places
// and applies the one this returns; it holds no history logic itself.
//
// - A new place after Back drops the old Forward steps, like a browser.
// - Back and Forward only move; places that no longer exist are skipped
//   (and dropped when a move passes them).
// - A `guard` runs before every move (the page saves unsaved typing in it)
//   and can cancel the move.
// - A tab visited with nothing picked is replaced by the next pick in that
//   same tab: opening a tab and choosing in it is one move.

(function () {
  const norm = (p) => ({ mode: p.mode, id: p.id == null ? null : p.id,
                         view: p.view == null ? null : p.view,
                         viaTab: !!p.viaTab });
  const same = (a, b) => !!a && !!b && a.mode === b.mode && a.id === b.id && a.view === b.view;

  function create({ max = 50, exists = () => true, guard = null } = {}) {
    let items = [];
    let at = -1;

    // Nearest place in direction `dir` that still exists and is somewhere else.
    function find(dir) {
      const here = items[at];
      for (let i = at + dir; i >= 0 && i < items.length; i += dir) {
        if (!same(items[i], here) && exists(items[i])) return i;
      }
      return -1;
    }

    /** Record a place the person went to. Returns false when it is where
     *  they already are. */
    function record(place, { viaTab = false } = {}) {
      const p = norm(place);
      const cur = items[at];
      if (same(cur, p)) return false;
      items = items.slice(0, at + 1);
      if (cur && cur.viaTab && cur.mode === p.mode && cur.id !== p.id) items.pop();
      if (viaTab) p.viaTab = true;
      items.push(p);
      if (items.length > max) items.shift();
      at = items.length - 1;
      return true;
    }

    const canBack = () => find(-1) >= 0;
    const canForward = () => find(1) >= 0;

    /** Move one place back (-1) or forward (+1). Resolves to the place to
     *  show, or null when there is nowhere to go or the guard said no. */
    async function step(dir) {
      if (find(dir) < 0) return null;
      if (guard && (await guard()) === false) return null;
      const j = find(dir);               // the page may have changed meanwhile
      if (j < 0) return null;
      // Places this move passed over (gone, or the same place again) are dropped.
      const target = items[j];
      const lo = Math.min(at, j), hi = Math.max(at, j);
      items = items.filter((_, i) => i <= lo || i >= hi);
      at = items.indexOf(target);
      return { mode: target.mode, id: target.id, view: target.view };
    }

    return { record, canBack, canForward, step,
             current: () => items[at] || null,
             snapshot: () => ({ items: items.map((x) => ({ ...x })), at }) };
  }

  /** Which way a key press steps, if at all: -1 Back, +1 Forward, 0 neither.
   *  Cmd+[ and Cmd+] on a Mac, Alt+Left and Alt+Right elsewhere; never
   *  while the person is typing (the keys belong to the text then).
   *  `e` is {key, metaKey, ctrlKey, altKey, shiftKey, typing}. */
  function shortcut(e, isMac) {
    if (e.typing || e.shiftKey) return 0;
    if (isMac) {
      if (!e.metaKey || e.ctrlKey || e.altKey) return 0;
      return e.key === "[" ? -1 : e.key === "]" ? 1 : 0;
    }
    if (!e.altKey || e.ctrlKey || e.metaKey) return 0;
    return e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
  }

  window.HistoryNav = { create, shortcut };
})();
