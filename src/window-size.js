// Corpus - window sizes from what the content needs (pure arithmetic, no DOM).
//
// Requirement: a window can never be made so small that a control is
// hidden, cut off or overlapped. The page measures its own controls
// (window-fit.js) and these functions turn the measurements into
// numbers: the smallest window, the limits of the note/PDF divider, and
// which way the tab strip can still scroll.

(function () {
  const num = (v) => (typeof v === "number" && isFinite(v) && v > 0 ? v : 0);
  const sum = (a) => (a || []).reduce((t, v) => t + num(v), 0);

  /** Width a row of controls needs: padding both sides, every control,
   *  and the gaps between them. `widths` are the controls that are shown. */
  function rowWidth({ widths, gap = 0, padding = 0 }) {
    const w = (widths || []).map(num).filter(Boolean);
    return num(padding) * 2 + sum(w) + Math.max(0, w.length - 1) * num(gap);
  }

  /** Smallest content size of the main window. `bar` is the top bar's row
   *  (its tab strip gets only `tabsMin`: it scrolls), `sidebarW` and
   *  `paneW` are the widths the two panes need side by side; `chromeH`
   *  is every bar above the panes, `bodyH` what the panes need. */
  function mainMin({ bar, sidebarW, paneW, chromeH, bodyH }) {
    return {
      w: Math.max(rowWidth(bar), num(sidebarW) + num(paneW)),
      h: num(chromeH) + num(bodyH),
    };
  }

  /** A note window: the note, the divider, and the PDF panel when open. */
  function noteWindowMin({ noteW, panelW, dividerW, panelOpen, bodyH }) {
    return {
      w: num(noteW) + (panelOpen ? num(dividerW) + num(panelW) : 0),
      h: num(bodyH),
    };
  }

  /** Never larger than the usable screen (the part the Dock or task bar
   *  leaves). `capped` is true when the content needs more than that:
   *  the page then wraps or scrolls instead. */
  function fit(min, screen) {
    const sw = num(screen && screen.w), sh = num(screen && screen.h);
    const w = Math.ceil(sw ? Math.min(min.w, sw) : min.w);
    const h = Math.ceil(sh ? Math.min(min.h, sh) : min.h);
    return { w, h, capped: (sw && min.w > sw) || (sh && min.h > sh) ? true : false };
  }

  /** Limits (percent of the workspace) for the note's share, so neither
   *  side is narrower than its controls. Falls back to `fallback`
   *  ({min, max}) when the width or the needs are unknown. When both
   *  cannot fit, the note keeps its need and the panel gets the rest. */
  function splitLimits({ total, minNote, minPanel, dividerW = 0, fallback }) {
    const t = num(total), a = num(minNote), b = num(minPanel);
    if (!t || !a || !b) return { min: fallback.min, max: fallback.max };
    const min = (a / t) * 100;
    const max = ((t - num(dividerW) - b) / t) * 100;
    if (max < min) return { min, max: min };
    return { min, max };
  }

  /** The note's share for a pointer at `x`, within `limits`. */
  function clampPercent(pct, limits) {
    return Math.round(Math.min(limits.max, Math.max(limits.min, pct)) * 10) / 10;
  }

  /** Which ways a scrolling strip can still go. */
  function scrollState({ scrollLeft, clientWidth, scrollWidth }) {
    const max = Math.max(0, num(scrollWidth) - num(clientWidth));
    const at = Math.max(0, scrollLeft || 0);
    return { canLeft: at > 1, canRight: max - at > 1 };
  }

  /** New scrollLeft that brings the child [left, left+width] fully into a
   *  strip showing [scrollLeft, scrollLeft+clientWidth]; unchanged if in view. */
  function scrollToShow({ scrollLeft, clientWidth, left, width }) {
    if (left < scrollLeft) return Math.max(0, left);
    if (left + width > scrollLeft + clientWidth) return left + width - clientWidth;
    return scrollLeft;
  }

  window.WindowSize = { rowWidth, mainMin, noteWindowMin, fit, splitLimits,
                        clampPercent, scrollState, scrollToShow };
})();
