"""Corpus launcher — boots the Flask server + opens a pywebview window.

Falls back to a browser tab if pywebview isn't installed (or fails on
this platform). Ctrl-C stops the server.

Run:
    python3 launcher.py
"""
from __future__ import annotations

import json
import logging
import os
import queue
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

# In a PyInstaller bundle, sys.frozen is True and sys._MEIPASS points
# to the unpacked resources dir. The Python code lives inside the pyz
# archive PyInstaller builds, so we don't need to touch sys.path —
# PyInstaller wires it up for us. server.py adds its own extract/
# path insert either way.
if not getattr(sys, "frozen", False):
    _HERE = Path(__file__).resolve().parent
    sys.path.insert(0, str(_HERE / "python"))

# The updater's two ways of starting this program, without a window. Both run before the server is
# imported: the check must first put up made-up folders, and the helper needs none of the app.
if __name__ == "__main__" and sys.argv[1:2]:
    if sys.argv[1] in ("--self-test", "--self-test-build"):
        import app_selftest
        raise SystemExit(app_selftest.run(sys.argv[2:], every_window_part=sys.argv[1] == "--self-test-build"))
    if sys.argv[1] == "--apply-update":
        import release_install
        raise SystemExit(release_install.helper_main(sys.argv[2:]))

import server as srv  # noqa: E402
import app_platform  # noqa: E402
import open_pdfs  # noqa: E402
import release_install  # noqa: E402
import slug_migration  # noqa: E402
import updates  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402


def _address_recorder():
    """`dev_only.server_address`, or None in a shipped build.

    Imported lazily and guarded twice — by IS_DEV and by ImportError —
    because PyInstaller strips the package it lives in, and a missing
    convenience file must never stop the app from starting.
    """
    if not getattr(srv, "IS_DEV", False):
        return None
    try:
        from dev_only import server_address
        return server_address
    except Exception:
        return None


def _pick_ephemeral_port() -> int:
    """Ask the OS for a free port. Race-free enough for a single-user app."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Bridge:
    """pywebview `js_api` — methods here become callable from browser JS as
    `window.pywebview.api.<method>()`. Used for native OS dialogs the
    browser sandbox can't do (folder picker) + multi-window management
    for the Pop-out feature."""

    # How long a window may take to save and let go of its PDF.
    _ANSWER_S = 8.0

    def __init__(self) -> None:
        self._main_window = None
        # "<kind>:<id>" → pywebview Window of a popped-out paper, document or
        # note; None while it is being made. Kept here (not in the browser JS)
        # so we can detect close from the Cocoa side and notify the main
        # window's JS to re-render.
        self._detached: dict[str, object] = {}
        # note key ("note:<id>") -> the "<kind>:<id>" shown in that note
        # window's PDF panel. The panel is an editor (highlights save from
        # it), so a PDF in a panel must not also be open anywhere else.
        #
        # Kept HERE because this is the only process that sees every
        # window. Each window's JS state is private to that window — the
        # note window cannot see what the main window has open, nor the
        # reverse — so a lock held in any one window's JS protects nothing.
        self._panel_papers: dict[str, str] = {}
        # pane of the main window ("papers", "documents") -> the PDF in it.
        # Never in the way of the other two: they take it over.
        self._main_pdfs: dict[str, str] = {}
        # Every one of the above is also locked against a second running copy.
        self._open = open_pdfs.OpenPdfs()
        self._minimized: set[int] = set()
        # Held for looking and changing, never while waiting for a window.
        self._guard = threading.RLock()
        # Pages are told about renames one after the other, away from the
        # request that renamed.
        self._news: queue.Queue = queue.Queue()
        self._newsreader: threading.Thread | None = None

    def _set_main_window(self, w) -> None:
        self._main_window = w

    def _tell_main(self, event: str, detail: dict) -> None:
        """Dispatch a CustomEvent in the main window's JS."""
        mw = self._main_window
        if mw is None:
            return
        js = (f"window.dispatchEvent(new CustomEvent({json.dumps(event)}, "
              f"{{detail: {json.dumps(detail)}}}))")
        try:
            mw.evaluate_js(js)
        except Exception:
            pass

    # ---- One place per PDF -------------------------------------------

    def _panel_holder(self, key: str) -> str | None:
        """The note key whose panel is showing `key` ("<kind>:<id>"), if any.

        Private on purpose: pywebview exposes every public method to JS,
        and tests/test_bridge_contract.py pins that surface exactly."""
        for note_key, k in self._panel_papers.items():
            if k == key:
                return note_key
        return None

    def _sync_open(self) -> None:
        """Free what no window shows any more, for other running copies."""
        self._open.keep_only({*self._detached, *self._panel_papers.values(), *self._main_pdfs.values()})

    def _ask_to_let_go(self, window, key: str) -> dict | None:
        """Have a window save and let go of its PDF: {"ok", "page"}, or None
        when it does not answer. "ok" is false when something could not be
        saved; the window then keeps the PDF."""
        answered, said = threading.Event(), []

        def on_answer(value):
            said.append(value)
            answered.set()
        try:
            window.evaluate_js(f"window.OpenPdfs.giveUp({json.dumps(key)})", on_answer)
        except Exception:
            return None
        answered.wait(self._ANSWER_S)
        return said[0] if said and isinstance(said[0], dict) and "ok" in said[0] else None

    def claim_pdf(self, pane: str, key: str | None) -> str:
        """The main window's `pane` now shows `key` (None: no PDF).
        "elsewhere" when one of this copy's other windows has it,
        "other_copy" when another running copy of the app has."""
        with self._guard:
            self._main_pdfs.pop(pane, None)
            answer = "ok"
            if key and (key in self._detached or self._panel_holder(key)):
                answer = "elsewhere"
            elif key and not self._open.take(key):
                answer = "other_copy"
            elif key:
                self._main_pdfs[pane] = key
            self._sync_open()
            return answer

    def set_panel_paper(self, note_key: str, key: str | None) -> str:
        """Claim (or release, with key=None) a PDF for a note's panel.

        `key` is the same opaque "<kind>:<id>" as a pop-out window's —
        "paper:doe-2025-1" or "document:chapter-3".

        "busy" when that PDF is in its own window or in ANOTHER note's
        panel, "other_copy" when another running copy has it. In the main
        window it is only on the way: that window saves and hands it over,
        or the answer is "unsaved" and it stays there.

        The main window is told either way, so its pane can follow. (The
        event field is still called `slug`; it carries the key.)
        """
        if not note_key:
            return "busy"
        with self._guard:
            before = self._panel_papers.get(note_key)
            if key and (key in self._detached or self._panel_holder(key) not in (None, note_key)):
                return "busy"
            if key and not self._open.take(key):
                return "other_copy"
            if key:
                self._panel_papers[note_key] = key      # taken before asking, so no one else gets it
            else:
                self._panel_papers.pop(note_key, None)
            in_main = bool(key) and key in self._main_pdfs.values()
        if in_main:
            said = self._ask_to_let_go(self._main_window, key)
            if not (said and said["ok"]):
                with self._guard:
                    if before:
                        self._panel_papers[note_key] = before
                    else:
                        self._panel_papers.pop(note_key, None)
                    self._sync_open()
                return "unsaved"
        with self._guard:
            self._main_pdfs = {p: k for p, k in self._main_pdfs.items() if k != key}
            self._sync_open()
        self._tell_main("corpus-panel-paper", {"note": note_key, "slug": key or None})
        return "ok"

    def raise_pdf(self, key: str, highlight: str | None = None) -> dict:
        """Bring the window that has this PDF to the front, at `highlight`
        when one is given. {"ok", "title"}; "gone" when no window has it."""
        with self._guard:
            holder = key if key in self._detached else self._panel_holder(key)
            where, w = "window" if holder == key else "panel", self._detached.get(holder)
            if holder is None and key in self._main_pdfs.values():
                holder, where, w = "main", "main", self._main_window
        if holder is None:
            return {"ok": False, "gone": True, "title": ""}
        ok = self._to_front(w)
        if ok and highlight:
            try:
                w.evaluate_js(f"window.OpenPdfs.show({json.dumps(key)}, {json.dumps(str(highlight))})")
            except Exception:
                pass                    # in front, only not scrolled
        return {"ok": ok, "title": str(getattr(w, "title", "") or ""),
                "where": where}

    def take_pdf(self, key: str) -> dict:
        """Free this PDF for the window that asks: the one that has it saves
        first, then a window of its own closes and a note's panel closes (the
        note stays). {"ok": True, "page"} or {"ok": False, "why"}:
        "unsaved", or "no_answer" from a window that hangs."""
        with self._guard:
            note = None if key in self._detached else self._panel_holder(key)
            if key not in self._detached and note is None:
                return {"ok": True, "page": None}       # already closed
            w = self._detached.get(note or key)
        said = self._ask_to_let_go(w, key) if w is not None else None
        if not (said and said["ok"]):
            return {"ok": False, "why": "unsaved" if said else "no_answer"}
        if note:
            self.set_panel_paper(note, None)
        else:
            self._forget_window(w)
            try:
                w.destroy()
            except Exception:
                pass
        return {"ok": True, "page": said.get("page")}

    def _to_front(self, w) -> bool:
        if w is None:
            return False
        try:
            if id(w) in self._minimized:        # only then: it would also shrink a maximized window
                w.restore()
            w.show()
            return True
        except Exception:
            return False

    # ---- A paper renamed or deleted while a window shows it ----------

    def _paper_renamed(self, old: str, new: str) -> None:
        """slug_migration hook. The window keeps the PDF under its new name."""
        a, b = f"paper:{old}", f"paper:{new}"
        with self._guard:
            if a in self._detached:
                w = self._detached[b] = self._detached.pop(a)
                self._later(lambda: w.set_title(f"Corpus — {new}"))
            for held in (self._panel_papers, self._main_pdfs):
                for place, k in list(held.items()):
                    if k == a:
                        held[place] = b
            self._open.renamed(a, b)
        self._tell_every_window({"old": a, "new": b})

    def _paper_deleted(self, slug: str, *_) -> None:
        """slug_migration hook. Its name is free at once: the next paper of the
        same author and year may take it. The window says what happened."""
        key = f"paper:{slug}"
        with self._guard:
            left = None
            if key in self._detached:
                w = self._detached.pop(key)
                left = f"deleted:{id(w)}"
                self._detached[left] = w
            for held in (self._panel_papers, self._main_pdfs):
                for place, k in list(held.items()):
                    if k == key:
                        del held[place]
            self._sync_open()
        self._tell_every_window({"old": key, "new": None, "window": left})

    def _tell_every_window(self, detail: dict) -> None:
        js = f"window.dispatchEvent(new CustomEvent('corpus-paper-moved', {{detail: {json.dumps(detail)}}}))"
        with self._guard:
            windows = [w for w in (self._main_window, *self._detached.values()) if w is not None]
        for w in windows:
            self._later(lambda w=w: w.evaluate_js(js))

    def _later(self, job) -> None:
        self._news.put(job)
        if self._newsreader is None:
            self._newsreader = threading.Thread(target=self._read_news, daemon=True)
            self._newsreader.start()

    def _read_news(self) -> None:
        while True:
            try:
                self._news.get()()
            except Exception:
                pass                    # a window that has just closed
            finally:
                self._news.task_done()

    def pick_folder(self) -> str | None:
        try:
            import webview
            wins = webview.windows
            if not wins:
                return None
            # pywebview 6+ uses FileDialog.FOLDER; falls back to the old
            # FOLDER_DIALOG int for older releases.
            dialog_kind = getattr(getattr(webview, "FileDialog", None), "FOLDER",
                                  getattr(webview, "FOLDER_DIALOG", 20))
            result = wins[0].create_file_dialog(dialog_kind)
            if result:
                return result[0]
        except Exception:
            pass
        return None

    def save_text_file(self, filename: str, content: str) -> str:
        """Ask where to save `content` (a project's exported references),
        then write it. Returns "saved", "cancelled" or "failed".

        The window's webview cannot download a file itself, so the save
        dialog and the write happen here, in the one process that may
        touch the user's disk outside the corpus."""
        try:
            import webview
            wins = webview.windows
            if not wins:
                return "failed"
            kind = getattr(getattr(webview, "FileDialog", None), "SAVE",
                           getattr(webview, "SAVE_DIALOG", 30))
            name = Path(str(filename or "references.txt")).name or "references.txt"
            result = wins[0].create_file_dialog(kind, save_filename=name)
            if not result:
                return "cancelled"
            target = result if isinstance(result, str) else result[0]
            Path(target).write_text(str(content), encoding="utf-8")
            return "saved"
        except Exception:
            return "failed"

    # ---- Pop-out: multi-window management -----------------------------

    def open_detached(self, slug: str, url: str, title: str) -> str:
        """Create a window of its own for a paper, document or note.
        'opened'; 'focused' if it was already open (that window comes to the
        front); 'busy' when a note's panel has it; 'other_copy' when another
        running copy of the app has; 'error' on failure.

        The main window saves and lets go of its own view before it asks. It
        gets a `corpus-detached-closed` event when the window closes."""
        if not slug:
            return "error"
        with self._guard:
            # A paper already showing in a note window's panel is being edited
            # there; popping it out as well would give it two editors.
            if self._panel_holder(slug):
                return "busy"
            if slug in self._detached:
                w, known = self._detached[slug], True
            else:
                if not slug.startswith("note:") and not self._open.take(slug):
                    return "other_copy"
                # Taken before the window exists: a double click makes one.
                w, known = None, False
                self._detached[slug] = None
        if known:
            self._to_front(w)
            return "focused"
        try:
            import webview
            w = webview.create_window(
                title, url, js_api=self,
                width=1200, height=self._window_height(webview), resizable=True, text_select=True,
            )
        except Exception:
            with self._guard:
                self._detached.pop(slug, None)
                self._sync_open()
            return "error"
        with self._guard:
            self._detached[slug] = w
            self._main_pdfs = {p: k for p, k in self._main_pdfs.items() if k != slug}
        self._watch(w)
        return "opened"

    def _watch(self, w) -> None:
        try:
            w.events.closed += lambda: self._forget_window(w)
            w.events.minimized += lambda: self._minimized.add(id(w))
            w.events.restored += lambda: self._minimized.discard(id(w))
        except Exception:
            pass

    @staticmethod
    def _window_height(webview) -> int:
        """900, or what fits on a smaller screen under its menu or task bar."""
        try:
            return max(500, min(900, webview.screens[0].height - 120))
        except Exception:
            return 900

    def _forget_window(self, w) -> None:
        """A window closed, or is about to: free what it had, tell the main
        window. Found by the window, not by the name it opened with: a paper
        can be renamed meanwhile. The second call finds nothing."""
        with self._guard:
            key = next((k for k, known in self._detached.items() if known is w), None)
            if key is None:
                return
            del self._detached[key]
            self._minimized.discard(id(w))
            # A closing note window releases whatever paper its panel
            # held — otherwise that paper stays locked until restart.
            panel = self._panel_papers.pop(key, None)
            self._sync_open()
        if panel:
            self._tell_main("corpus-panel-paper", {"note": key, "slug": None})
        self._tell_main("corpus-detached-closed", {"slug": key})

    def focus_detached(self, slug: str) -> bool:
        """Bring an already-popped-out window to the front. On macOS
        pywebview .show() raises + activates the window."""
        return self._to_front(self._detached.get(slug))

    def set_min_size(self, key: str, w, h, cur_w=None, cur_h=None) -> bool:
        """The page says how small its window may be made (window-fit.js):
        `key` names a popped-out window, "" is the main one."""
        from window_min import set_min_size
        win = self._detached.get(key) if key else self._main_window
        return set_min_size(win, w, h, cur_w, cur_h)

    def close_detached(self, slug: str) -> bool:
        """Programmatically close a popped-out window. The window's
        `closed` event will then fire `_forget_window`, which cleans up
        state and posts the close event to the main window's JS."""
        w = self._detached.get(slug)
        if w is None:
            return False
        try:
            w.destroy()
            return True
        except Exception:
            return False


def _disable_window_tabbing() -> bool:
    """macOS only: keep every Corpus window a window, never a tab.

    With automatic tabbing on (the default in full screen, or with
    "Prefer tabs when opening documents" set), macOS merged a popped-out
    note or paper into the main window as a tab, under a tab bar Corpus
    cannot style. A pop-out exists to sit beside the main window, so
    tabbing is switched off for the whole app before any window opens.
    Returns whether it was switched off."""
    if sys.platform != "darwin":
        return False
    try:
        import AppKit
        AppKit.NSWindow.setAllowsAutomaticWindowTabbing_(False)
        return True
    except Exception:
        return False


def _run_server(port: int, ws) -> None:
    """Serve Flask in a daemon thread."""
    ws.serve_forever()


def _close_every_window() -> None:
    """Close for an update; webview.start() then returns and main() ends as usual."""
    import webview
    for window in list(webview.windows):
        window.destroy()


def _update_under_way() -> bool:
    """Whether a helper is replacing the app right now. Someone who opens Corpus in those seconds
    would hold on to files that are being replaced; the helper opens it itself when it is done."""
    if not app_platform.IS_FROZEN:
        return False
    return release_install.helper_is_working(release_install.note_path(app_platform.updates_folder()))


def main() -> int:
    if _update_under_way():
        return 0
    # Initialize server state (reads persisted config, applies to env,
    # sets corpus root). Explicit call — used to be an import-time
    # side effect, but that leaked user config into tests.
    srv.init_app()
    port = _pick_ephemeral_port()
    ws = make_server("127.0.0.1", port, updates.WRITES.counted(srv.app), threaded=True)
    t = threading.Thread(target=_run_server, args=(port, ws), daemon=True)
    t.start()

    url = f"http://127.0.0.1:{port}"

    # Write the address down so anything outside the window can reach
    # the API — `/api/progress` in particular, which knows exactly which
    # phase a long import is on. The port is ephemeral and was recorded
    # nowhere before this, so that endpoint was unreachable in practice.
    # Dev only: `python/dev_only/` is stripped from the ship.
    _addr = _address_recorder()
    if _addr:
        _addr.write(port)

    # Try pywebview first (native shell). If it's not installed / fails,
    # fall back to opening the URL in the user's default browser.
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # Programs started from here (the window's own browser parts) inherit the working folder, and
        # Windows won't let an update move a folder someone works in.
        os.chdir(Path.home())
        # Must run before pywebview loads its .NET bridge (window_fallback.py).
        from window_fallback import unblock_downloaded_files
        unblock_downloaded_files(Path(sys.executable).parent)
    try:
        import webview
        _disable_window_tabbing()
        bridge = _Bridge()
        srv.set_bridge(bridge)
        main_win = webview.create_window(
            "Corpus",
            url,
            width=1200,
            height=800,
            resizable=True,
            js_api=bridge,
            # pywebview defaults text_select to False, which disables
            # selection in the WKWebView across the entire app —
            # abstracts, refs, metadata all become uncopyable. Turn it
            # on so users can select + copy anything. Individual
            # elements that shouldn't be selectable (topbar, sidebar
            # rows) still opt out via `user-select: none` in styles.css.
            text_select=True,
        )
        # Give the bridge a handle back to the main window so it can
        # evaluate JS in it when a popped-out window closes (see
        # `_Bridge._forget_window`).
        bridge._set_main_window(main_win)
        slug_migration.RENAME_HOOKS.append(bridge._paper_renamed)
        slug_migration.DELETE_HOOKS.append(bridge._paper_deleted)
        srv.start_updates(close=_close_every_window, open_windows=lambda: len(bridge._detached))
        webview.start()
        # webview.start() returns when the last window closes.
        ws.shutdown()
        if _addr:
            _addr.clear()
        return 0
    except Exception as e:
        # Browser fallback path.
        print(f"[launcher] pywebview unavailable ({type(e).__name__}: {e})", file=sys.stderr)
        # Before the browser opens, so its first config read can say why.
        from window_fallback import window_error_notice
        notice = window_error_notice(e)
        srv.set_window_error(notice)
        logging.getLogger("corpus.launcher").info("window_fallback reason=%s", notice["reason"])
        print(f"[launcher] opening in default browser: {url}", file=sys.stderr)
        stop = threading.Event()
        srv.start_updates(close=stop.set, open_windows=lambda: 0)
        # Small delay so Flask is definitely serving before the browser hits it.
        time.sleep(0.3)
        try:
            webbrowser.open(url)
        except Exception:
            pass
        print(f"Corpus running at {url}  — Ctrl-C to stop", flush=True)
        try:
            while not stop.wait(1):
                pass
        except KeyboardInterrupt:
            print("\n[launcher] shutting down", flush=True)
        ws.shutdown()
        if _addr:
            _addr.clear()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
