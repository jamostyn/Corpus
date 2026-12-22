"""One editor per paper and per note, across windows — plus the viewer URL.

Three bugs reported on 2026-09-21 from the note workspace:

  * A note could be open in a pop-out and the main window at once, so two
    editors autosaved over each other.
  * A paper open in one window could also be opened in another, allowing
    double editing.
  * The PDF table of contents started out open; it should always start
    closed.

The window lock for papers lives in launcher.py's _Bridge because it is
the only process that sees every window; that part gets real behavioural
tests. The frontend parts need a DOM and are held by source assertions.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"


def _nocomments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return "\n".join(re.sub(r"//.*$", "", line) for line in src.split("\n"))


def _js(name: str) -> str:
    return _nocomments((_SRC / name).read_text(encoding="utf-8"))


# ---------- the launcher's paper lock (behaviour) ----------

@pytest.fixture
def bridge(corpus_dir):
    """As in a start of the app: a library of its own, or on Windows the PDFs
    a former test's launcher still holds would be "open in another copy"."""
    # Loaded by path, the same way test_bridge_contract.py does: launcher.py
    # is not importable as a module from the tests package.
    import importlib.util
    spec = importlib.util.spec_from_file_location("corpus_launcher_locks",
                                                  _ROOT / "launcher.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    b = mod._Bridge()
    b._told = []
    b._tell_main = lambda event, detail: b._told.append((event, detail))
    return b


def test_a_note_panel_can_claim_a_free_paper(bridge):
    """Catches the claim refusing everything, which would leave the panel
    permanently showing "already open in another window"."""
    assert bridge.set_panel_paper("note:a", "paper:doe-2025-1") == "ok"
    assert bridge._panel_holder("paper:doe-2025-1") == "note:a"


def test_a_second_note_cannot_claim_the_same_paper(bridge):
    """Catches two panels editing one paper — two highlight savers, last
    writer wins, the other's highlights gone."""
    bridge.set_panel_paper("note:a", "paper:doe-2025-1")
    assert bridge.set_panel_paper("note:b", "paper:doe-2025-1") == "busy"


def test_a_paper_popped_out_on_its_own_cannot_be_claimed(bridge):
    """Catches checking only other panels and forgetting real windows."""
    bridge._detached["paper:doe-2025-1"] = object()
    assert bridge.set_panel_paper("note:a", "paper:doe-2025-1") == "busy"


def test_a_paper_in_a_panel_cannot_be_popped_out(bridge):
    """Catches enforcing the lock in one direction only."""
    bridge.set_panel_paper("note:a", "paper:doe-2025-1")
    assert bridge.open_detached("paper:doe-2025-1", "http://x", "t") == "busy"


def test_releasing_frees_the_paper_and_tells_the_main_window(bridge):
    """Catches a paper staying locked after its panel closes, and the
    main window never learning it can un-lock its paper pane."""
    bridge.set_panel_paper("note:a", "paper:doe-2025-1")
    assert bridge.set_panel_paper("note:a", None) == "ok"
    assert bridge._panel_holder("paper:doe-2025-1") is None
    assert ("corpus-panel-paper", {"note": "note:a", "slug": None}) in bridge._told


def test_switching_papers_in_one_panel_moves_the_claim(bridge):
    """Catches a panel holding every paper it ever showed."""
    bridge.set_panel_paper("note:a", "paper:doe-2025-1")
    bridge.set_panel_paper("note:a", "paper:reed-2020")
    assert bridge._panel_holder("paper:doe-2025-1") is None
    assert bridge.set_panel_paper("note:b", "paper:doe-2025-1") == "ok"


def test_a_document_is_locked_the_same_way(bridge):
    """Catches the lock covering papers only. A document can be open in a
    note's panel or popped out (2026-09-25); both save highlights, so the
    two must refuse each other exactly as a paper's do."""
    assert bridge.set_panel_paper("note:a", "document:chapter-3") == "ok"
    assert bridge.open_detached("document:chapter-3", "http://x", "t") == "busy"
    assert bridge.set_panel_paper("note:b", "document:chapter-3") == "busy"
    # …and a paper whose slug happens to equal a document's id is a
    # different thing, not a collision.
    assert bridge.set_panel_paper("note:b", "paper:chapter-3") == "ok"


# ---------- moving a PDF between windows (behaviour) ----------

class Win:
    """A pywebview window: events that call back at once, and a page that
    answers `giveUp` as told ("ok", "refused", or None for one that hangs)."""

    class Events:
        class Event:
            def __init__(self): self.calls = []
            def __iadd__(self, fn): self.calls.append(fn); return self
            def fire(self): [fn() for fn in self.calls]

        def __init__(self):
            self.closed, self.minimized, self.restored = self.Event(), self.Event(), self.Event()

    def __init__(self, title="", page="ok", breaks=False):
        self.title, self.page, self.breaks = title, page, breaks
        self.events, self.did, self.js = self.Events(), [], []

    def show(self):
        if self.breaks:
            raise RuntimeError("no such window")
        self.did.append("show")

    def restore(self): self.did.append("restore")
    def set_title(self, t): self.title = t

    def destroy(self):
        self.did.append("destroy")
        self.events.closed.fire()

    def evaluate_js(self, script, callback=None):
        self.js.append(script)
        if callback and self.page:
            callback({"ok": self.page == "ok", "page": 7})


@pytest.fixture
def windows(bridge, monkeypatch):
    """The bridge with a main window, making stand-in windows."""
    import sys
    import types
    made = []

    def create_window(title, url, **how):
        made.append(Win(title))
        made[-1].how = how
        return made[-1]
    screen = types.SimpleNamespace(height=768)
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=create_window, screens=[screen]))
    monkeypatch.setattr(bridge, "_ANSWER_S", 0.05)
    bridge._set_main_window(Win("Corpus"))
    return made


PAN = "paper:doe-2025-1"


def test_opening_a_pdf_twice_makes_one_window_and_raises_it(bridge, windows):
    """Catches a second window for a PDF that has one, a minimized one left down, and a window taller
    than a small screen."""
    assert bridge.open_detached(PAN, "http://x", "Corpus — pan") == "opened"
    assert windows[0].how["height"] <= 768 - 100
    assert bridge.open_detached(PAN, "http://x", "Corpus — pan") == "focused"
    windows[0].events.minimized.fire()
    assert bridge.raise_pdf(PAN, "h_1") == {"ok": True, "title": "Corpus — pan", "where": "window"}
    assert windows[0].did == ["show", "restore", "show"] and len(windows) == 1
    assert "h_1" in windows[0].js[-1] and "OpenPdfs.show" in windows[0].js[-1]


def test_a_window_that_cannot_be_raised_is_named(bridge, windows):
    """Catches a raise that fails in silence: the page needs to say which window to look for."""
    bridge.open_detached(PAN, "http://x", "Corpus — pan")
    windows[0].breaks = True
    said = bridge.raise_pdf(PAN)
    assert (said["ok"], said["title"]) == (False, "Corpus — pan")
    assert bridge.raise_pdf("paper:nobody")["gone"] is True


def test_the_main_window_saves_before_a_note_panel_gets_its_pdf(bridge, windows):
    """Catches handing the PDF over while the main window still has unsaved highlights, and a refusal that
    leaves the note holding it or having lost the PDF it had."""
    bridge.set_panel_paper("note:a", "paper:old")
    assert bridge.claim_pdf("papers", PAN) == "ok"
    for page in ("refused", None):
        bridge._main_window.page = page
        assert bridge.set_panel_paper("note:a", PAN) == "unsaved"
        assert bridge._panel_papers == {"note:a": "paper:old"} and bridge._main_pdfs == {"papers": PAN}
        assert bridge.raise_pdf(PAN)["where"] == "main"
    bridge._main_window.page = "ok"
    assert bridge.set_panel_paper("note:a", PAN) == "ok"
    assert bridge._main_pdfs == {} and bridge.claim_pdf("papers", PAN) == "elsewhere"


@pytest.mark.parametrize("page, why", [("refused", "unsaved"), (None, "no_answer")])
def test_show_it_here_closes_nothing_that_did_not_save(bridge, windows, page, why):
    """Catches closing a window whose last highlights could not be saved, or that does not answer."""
    bridge.open_detached(PAN, "http://x", "t")
    windows[0].page = page
    assert bridge.take_pdf(PAN) == {"ok": False, "why": why}
    assert "destroy" not in windows[0].did and PAN in bridge._detached


def test_show_it_here_frees_the_pdf_at_the_page_being_read(bridge, windows):
    """Catches the PDF staying taken after its window closed, a closed note instead of a closed panel, and
    a dead end when the other window is gone already."""
    bridge.open_detached(PAN, "http://x", "t")
    assert bridge.take_pdf(PAN) == {"ok": True, "page": 7}
    assert windows[0].did == ["destroy"]
    assert bridge.claim_pdf("papers", PAN) == "ok"
    assert [e for e, _ in bridge._told].count("corpus-detached-closed") == 1
    bridge.open_detached("note:a", "http://x", "n")
    bridge.set_panel_paper("note:a", "document:ch")
    assert bridge.take_pdf("document:ch") == {"ok": True, "page": 7}
    assert "destroy" not in windows[1].did and bridge._panel_papers == {}
    assert bridge.take_pdf("document:ch") == {"ok": True, "page": None}


def test_closing_a_window_frees_what_it_had(bridge, windows):
    """Catches a PDF that stays locked after its window, or the note it was beside, was closed."""
    bridge.open_detached(PAN, "http://x", "t")
    bridge.open_detached("note:a", "http://x", "n")
    bridge.set_panel_paper("note:a", "paper:old")
    for w in list(windows):
        w.events.closed.fire()
    assert bridge._detached == {} and bridge._panel_papers == {}
    assert bridge.set_panel_paper("note:b", PAN) == "ok"


@pytest.fixture
def windows_locks(monkeypatch):
    """Windows' rule for file locks, on any system: a lock belongs to the open
    file, not the program, and a byte is locked once, also for its owner."""
    import errno
    import os
    import sys
    import types

    import open_pdfs
    if sys.platform == "win32":
        return
    held = {}

    def locking(fd, mode, count):
        st, refused = os.fstat(fd), PermissionError(errno.EACCES, "Permission denied")
        at = (st.st_ino, os.lseek(fd, 0, os.SEEK_CUR))
        if mode == "unlock":
            if held.get(at) != fd:
                raise refused
            del held[at]
        elif held.setdefault(at, None) is not None:
            raise refused
        else:
            held[at] = fd
    monkeypatch.setitem(sys.modules, "msvcrt",
                        types.SimpleNamespace(LK_NBLCK="lock", LK_UNLCK="unlock", locking=locking))
    monkeypatch.setattr(open_pdfs, "sys", types.SimpleNamespace(platform="win32"))


def test_two_names_for_the_same_pdf_are_one_lock(corpus_dir, windows_locks):
    """Catches a copied PDF (same size and time) said to be open in another running copy because this one has
    its twin open, and closing one of the two freeing the other."""
    import os

    import open_pdfs
    for name in ("doe-2025", "doe-2025-1"):
        (corpus_dir / "papers" / f"{name}.pdf").write_bytes(b"%PDF-1.4 pan")
        os.utime(corpus_dir / "papers" / f"{name}.pdf", ns=(10**18, 10**18))
    mine, other = open_pdfs.OpenPdfs(), open_pdfs.OpenPdfs()
    assert mine.take("paper:doe-2025") and mine.take("paper:doe-2025-1")
    mine.keep_only({"paper:doe-2025-1"})
    assert not other.take("paper:doe-2025")
    mine.keep_only(())
    assert other.take("paper:doe-2025")


def test_a_renamed_paper_stays_open_in_one_place(bridge, windows, windows_locks):
    """Catches a rename or renumbering freeing the new name (the PDF would open twice), and a deleted
    paper's window blocking the next paper that takes over its name."""
    bridge.open_detached(PAN, "http://x", "t")
    bridge._paper_renamed("doe-2025-1", "doe-2025")
    assert bridge.claim_pdf("papers", "paper:doe-2025") == "elsewhere"
    assert bridge.claim_pdf("papers", PAN) == "ok"
    bridge._news.join()
    assert windows[0].title == "Corpus — doe-2025" and '"new": "paper:doe-2025"' in windows[0].js[-1]
    bridge._paper_deleted("doe-2025", None, None)
    assert bridge.claim_pdf("papers", "paper:doe-2025") == "ok"
    bridge._news.join()
    window_key = f"deleted:{id(windows[0])}"
    assert window_key in windows[0].js[-1]
    assert bridge.close_detached(window_key) is True and bridge._detached == {}


OTHER_COPY = """
import sys
sys.path[:0] = {path!r}
import _paths, open_pdfs, paper_ids
from pathlib import Path
open_pdfs.corpus_root = lambda: Path({lib!r})
paper_ids.papers_dir = lambda: Path({lib!r}) / "papers"
mine = open_pdfs.OpenPdfs()
print(mine.take("paper:{slug}"), flush=True)
sys.stdin.readline()
"""


def test_a_second_running_copy_is_refused_until_the_first_lets_go(bridge, windows, corpus_dir):
    """Catches two running copies opening one PDF, a rename getting round that, and a copy that crashed
    keeping it locked."""
    import subprocess
    import sys
    (corpus_dir / "papers" / "doe-2025-1.pdf").write_bytes(b"%PDF-1.4 pan")
    code = OTHER_COPY.format(path=[p for p in sys.path if p], lib=str(corpus_dir), slug="doe-2025-1")

    def other_copy():
        p = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        return p, p.stdout.readline().strip()

    other, got = other_copy()
    try:
        assert got == "True"
        (corpus_dir / "papers" / "doe-2025-1.pdf").rename(corpus_dir / "papers" / "doe-2025.pdf")
        assert bridge.claim_pdf("papers", "paper:doe-2025") == "other_copy"
        assert bridge.open_detached("paper:doe-2025", "http://x", "t") == "other_copy" and windows == []
        assert bridge.set_panel_paper("note:a", "paper:doe-2025") == "other_copy"
        assert bridge.claim_pdf("papers", "paper:someone-else") == "ok"
    finally:
        other.kill()                      # as a crash would end it
        other.communicate()
    assert bridge.claim_pdf("papers", "paper:doe-2025") == "ok"
    (corpus_dir / "papers" / "doe-2025.pdf").rename(corpus_dir / "papers" / "doe-2025-1.pdf")
    for expected in ("False", "True"):    # held by this copy, then let go
        other, got = other_copy()
        other.communicate("\n")
        assert got == expected
        bridge.claim_pdf("papers", None)


# ---------- the main window honours it (source) ----------

def test_the_paper_pane_treats_a_panel_held_paper_as_open_elsewhere():
    """Catches the main window ignoring the launcher's answer — the paper
    pane would stay editable while a note panel edits the same paper."""
    app = _js("app.js")
    fn = app[app.index("function isDetachedElsewhere"):]
    fn = fn[:fn.index("\n}\n")]
    # Keyed by kind since documents can sit in the panel too (2026-09-25).
    assert "_panelHolderOf(kind, id)" in fn
    assert 'addEventListener("corpus-panel-paper"' in app


def test_a_popped_out_note_is_locked_in_the_main_window():
    """Catches the reported bug: notes never had the placeholder papers
    had, so one note had two live editors autosaving over each other."""
    notes = _js("notes.js")
    fn = notes[notes.index("function renderNoteDetail"):]
    lock = fn.index('isDetachedElsewhere("note", n.id)')
    editor = fn.index("pane.innerHTML = `")
    assert lock < editor, "the lock must run before the editor is built"


def test_popping_a_note_out_lands_pending_edits_first():
    """Catches losing the last ~800ms of typing: the pop-out reads the
    note immediately, before the main window's debounced save fires."""
    app = _js("app.js")
    fn = app[app.index("async function openDetached"):]
    assert fn.index("flushNoteSave()") < fn.index("detachKey(kind, id)")


def test_placeholder_buttons_send_the_full_window_key():
    """Catches the bare-slug lookup that made Bring to front / Close that
    window do nothing: launcher.py registers windows as "paper:<slug>"."""
    pd = _js("paper-detail.js")
    assert "focus_detached(slug)" not in pd and "close_detached(slug)" not in pd
    app = _js("app.js")
    assert 'data-detach-focus="${escAttr(key)}"' in app
    assert "const key = detachKey(kind, id);" in app[app.index("function detachedPlaceholderHtml"):]


# ---------- the viewer URL ----------

def test_every_pdf_viewer_is_built_by_one_function():
    """Catches a new viewer building its own URL again.

    Three copies had drifted: only the paper pane passed pagemode=none,
    so the note panel opened with its table of contents out."""
    for f in list(_SRC.glob("*.js")) + list((_SRC / "dev_only").glob("*.js")):
        src = _nocomments(f.read_text(encoding="utf-8"))
        if f.name == "app.js":
            src = src.replace(src[src.index("function pdfViewerSrc"):
                                  src.index("window.pdfViewerSrc")], "")
        assert "viewer.html" not in src, f"{f.name} builds its own viewer URL"


def test_the_viewer_starts_with_its_sidebar_closed():
    """Catches dropping pagemode=none from the one builder."""
    app = _js("app.js")
    fn = app[app.index("function pdfViewerSrc"):app.index("window.pdfViewerSrc")]
    assert "pagemode=none" in fn

