// window-size.js: the smallest window, the divider's limits, the tab arrows.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { loadInVM } = require("./harness");
const Z0 = loadInVM(["window-size.js"]).WindowSize;
// The module runs in its own context; plain copies compare cleanly with deepEqual.
const plain = (f) => (...a) => JSON.parse(JSON.stringify(f(...a)));
const Z = { ...Z0, fit: plain(Z0.fit), splitLimits: plain(Z0.splitLimits),
            scrollState: plain(Z0.scrollState), mainMin: plain(Z0.mainMin), noteWindowMin: plain(Z0.noteWindowMin) };

test("a row needs its controls, the gaps between them and both paddings", () => {
  // Catches: a minimum that forgets the gaps, so the last button is cut off.
  assert.equal(Z.rowWidth({ widths: [100, 50, 0, 30], gap: 10, padding: 14 }), 28 + 180 + 20);
});

test("the main window needs the wider of the bar and the two panes", () => {
  const bar = { widths: [60, 170, 300], gap: 10, padding: 14 };
  assert.equal(Z.mainMin({ bar, sidebarW: 340, paneW: 200, chromeH: 50, bodyH: 300 }).w, 28 + 530 + 20);
  assert.equal(Z.mainMin({ bar, sidebarW: 340, paneW: 900, chromeH: 50, bodyH: 300 }).w, 1240);
  assert.equal(Z.mainMin({ bar, sidebarW: 340, paneW: 900, chromeH: 50, bodyH: 300 }).h, 350);
});

test("a note window needs the PDF side and the divider only while the panel is open", () => {
  const a = { noteW: 300, panelW: 250, dividerW: 7, bodyH: 200 };
  assert.equal(Z.noteWindowMin({ ...a, panelOpen: false }).w, 300);
  assert.equal(Z.noteWindowMin({ ...a, panelOpen: true }).w, 557);
});

test("never larger than the usable screen, and says so when it had to cut", () => {
  // Catches: a minimum bigger than the screen, which would put controls out of reach.
  assert.deepEqual(Z.fit({ w: 900.2, h: 500 }, { w: 1440, h: 800 }), { w: 901, h: 500, capped: false });
  assert.deepEqual(Z.fit({ w: 2000, h: 500 }, { w: 1440, h: 800 }), { w: 1440, h: 500, capped: true });
});

test("the divider stops at what each side needs, not at fixed percents", () => {
  const fb = { min: 20, max: 80 };
  const l = Z.splitLimits({ total: 1000, minNote: 300, minPanel: 250, dividerW: 7, fallback: fb });
  assert.equal(l.min, 30);
  assert.ok(Math.abs(l.max - 74.3) < 1e-9);
  assert.equal(Z.clampPercent(10, l), 30);
  assert.equal(Z.clampPercent(95, l), 74.3);
});

test("unknown widths fall back; too narrow for both keeps the note whole", () => {
  const fb = { min: 20, max: 80 };
  assert.deepEqual(Z.splitLimits({ total: 0, minNote: 300, minPanel: 250, fallback: fb }), fb);
  assert.deepEqual(Z.splitLimits({ total: 1000, minNote: 0, minPanel: 250, fallback: fb }), fb);
  const l = Z.splitLimits({ total: 500, minNote: 300, minPanel: 250, dividerW: 7, fallback: fb });
  assert.equal(l.min, 60);
  assert.equal(l.max, 60);
});

test("the tab strip says which way it can still scroll", () => {
  // Catches: no cue that a tab is out of view.
  assert.deepEqual(Z.scrollState({ scrollLeft: 0, clientWidth: 400, scrollWidth: 400 }), { canLeft: false, canRight: false });
  assert.deepEqual(Z.scrollState({ scrollLeft: 0, clientWidth: 400, scrollWidth: 700 }), { canLeft: false, canRight: true });
  assert.deepEqual(Z.scrollState({ scrollLeft: 150, clientWidth: 400, scrollWidth: 700 }), { canLeft: true, canRight: true });
  assert.deepEqual(Z.scrollState({ scrollLeft: 300, clientWidth: 400, scrollWidth: 700 }), { canLeft: true, canRight: false });
});

test("the active tab is scrolled into view only when it is out of view", () => {
  const v = { scrollLeft: 100, clientWidth: 400 };
  assert.equal(Z.scrollToShow({ ...v, left: 200, width: 80 }), 100);
  assert.equal(Z.scrollToShow({ ...v, left: 50, width: 80 }), 50);
  assert.equal(Z.scrollToShow({ ...v, left: 480, width: 80 }), 160);
});
