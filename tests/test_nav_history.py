"""Back / forward wiring in the page (the list itself: tests/src/history.test.js).

Requirement (2026-09-21): back and forward arrows navigate between
previously visited places. The list is `src/history.js`; `app.js` only
records places and applies the one returned.
"""
from __future__ import annotations

import re
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"


def _read(name: str) -> str:
    return (_SRC / name).read_text(encoding="utf-8")


def _code(name: str) -> str:
    return "\n".join(l for l in _read(name).split("\n") if not l.strip().startswith("//"))


def test_the_list_is_its_own_part_without_page_code():
    """Catches: history logic creeping back into app.js (untested alone)."""
    hist = _code("history.js")
    assert not re.search(r"\bdocument\b|\bstate\b|getElementById|querySelector", hist)
    app = _code("app.js")
    assert "slice(0, state.historyAt" not in app and "historyAt" not in app
    html = _read("index.html")
    assert html.index('<script src="history.js"></script>') < html.index('<script src="app.js"></script>')


def test_recording_happens_at_exactly_one_choke_point():
    """Catches: re-sprinkling `_recordPlace()` into individual select functions.

    The wrap over `MODES[].select` is what makes every current AND future
    navigation path record. The paper's Paper info / PDF switch is the
    one other place, because a view change is not a select."""
    app = _code("app.js")
    assert re.search(r"for \(const m of MODES\) \{\s*const raw = m\.select;", app), "the select wrap is gone"
    calls = len(re.findall(r"_recordPlace\((true)?\)", app))
    assert calls == 2, f"expected the select wrap and switchMode, found {calls}"
    assert "_recordPlace();" in _code("paper-detail.js")


def test_only_the_tab_switch_marks_its_entry():
    """Catches switchMode recording without the tab flag (the tab-then-pick
    bug returns), or the select wrap passing it."""
    app = _code("app.js")
    switch = app[app.index("function switchMode("):]
    assert "_recordPlace(true)" in switch[:switch.index("\n}\n")]
    wrap = app[app.index("const raw = m.select;"):]
    assert "_recordPlace();" in wrap[:200]


def test_a_move_records_nothing_and_remembers_the_view():
    """Catches: dropping the `navigating` guard (Back would record where it
    landed and Forward could never work), or losing Paper info / PDF."""
    app = _code("app.js")
    rec = app[app.index("function _recordPlace("):app.index("async function _goToPlace(")]
    assert "if (state.navigating) return;" in rec
    go = app[app.index("async function _goToPlace("):app.index("async function _stepHistory(")]
    assert "state.paperSubtab = p.view" in go
    assert "view: state.mode" in app[app.index("function _currentPlace("):app.index("function _placeExists(")]


def test_unsaved_typing_is_saved_before_a_move_and_a_failed_save_stays():
    """Catches: Back or Forward leaving a note with typing not yet saved."""
    app = _code("app.js")
    guard = app[app.index("async function _leaveGuard("):app.index("const _history = ")]
    assert "await flushNoteSave()" in guard and "return false;" in guard
    assert "guard: _leaveGuard" in app


def test_the_arrows_grey_from_what_can_be_reached():
    """Catches: arrows lit by position alone, so a deleted place leaves Back
    lit with nowhere to go."""
    fn = _code("app.js")
    fn = fn[fn.index("function _refreshNavArrows("):]
    fn = fn[:fn.index("\n}\n")]
    assert "!_history.canBack()" in fn and "!_history.canForward()" in fn


def test_creating_a_note_or_project_records_the_jump():
    """Catches: the create-then-select paths calling the raw function.

    `createNote` and `createProject` land you on the new thing, a
    navigation you must be able to come back from."""
    for name, mode in (("notes.js", "notes"), ("projects.js", "projects")):
        assert f"MODES_BY_ID.{mode}.select(" in _read(name), (
            f"{name} still selects without going through the wrap")
