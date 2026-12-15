"""Where updating stands, and the slow work, on a thread of its own. No Flask, no window.

The page (src/updates.js) asks for the state through updates_api.py and shows it. Finding and checking
releases is release_update.py; replacing the app is release_install.py. Nothing is downloaded without a
click, and the app only closes after a second one. From source there is nothing to replace: the state
says so and every action is refused.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

import app_platform
import progress
import release_install
import release_update
from _version import __version__
from app_platform import UpdateError
from open_writes import OpenWrites

logger = logging.getLogger("corpus.updates")

FROM_SOURCE = "This copy runs from source, so it doesn't update itself."
SAVE_PATIENCE_S = 30   # how long closing waits for a save that is being written
CLOSE_PATIENCE_S = 15  # windows normally close at once; after this the program ends itself

WRITES = OpenWrites()


class Cancelled(Exception):
    pass


class Updater:
    """phase: idle -> checking -> found -> downloading -> testing -> ready -> restarting."""

    def __init__(self, app: Path | None, folder: Path, kept_folders=lambda: [],
                 keys_saved=lambda: False) -> None:
        """``app``: what to replace, None from source. ``folder``: the updater's own files.
        ``kept_folders()``: the person's library and settings, only to refuse an app that holds them.
        ``keys_saved()``: whether API keys are in use."""
        self.app, self.folder = app, folder
        self.kept_folders, self.keys_saved = kept_folders, keys_saved
        self.phase, self.percent = "idle", 0
        self.release: release_update.Release | None = None
        self.error: str | None = None
        self.note: dict | None = None
        self.later = False       # the person put this version off until the next start
        self.staged: Path | None = None
        self.close = None        # set by launcher.py, which owns the windows
        self.open_windows = lambda: 0
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    @property
    def stamp(self) -> Path:
        return self.folder / "check.json"

    def state(self) -> dict:
        return {
            "supported": self.app is not None,
            "why_not": None if self.app else FROM_SOURCE,
            "version": __version__,
            "phase": self.phase,
            "percent": self.percent,
            "found": {"version": self.release.version, "news": self.release.news} if self.release else None,
            "later": self.later,
            "error": self.error,
            "note": self.note,
            # A Mac ties saved keys to the exact build that saved them, and asks again for a new one.
            "may_ask_password": app_platform.IS_MAC and self.keys_saved(),
        }

    def start(self) -> None:
        """At the app's start: what happened to the last update, what was found before, clean up."""
        if self.app is None:
            return
        # Called a second time when the window can't open and the browser takes over: keep the note.
        self.note = self.note or release_install.take_note(release_install.note_path(self.folder), __version__)
        self.release = release_update.remembered(self.stamp)
        self.phase = "found" if self.release else "idle"
        threading.Thread(target=self._clean, daemon=True).start()

    def _clean(self) -> None:
        release_install.clean_beside(self.app)
        leftovers = [self.folder / "new"] + ([] if self.release else [self.folder / "download"])
        for path in leftovers:
            try:
                release_install.remove(path)
            except OSError:
                pass   # the helper's own program may still be closing; the next start removes it

    def _begin(self, phase: str, allowed: tuple[str, ...], work) -> None:
        """Move to ``phase`` and do ``work`` on a thread. UpdateError when this isn't the moment."""
        if self.app is None:
            raise UpdateError(FROM_SOURCE)
        with self._lock:
            if self.phase not in allowed:
                raise UpdateError("Corpus is already busy with an update.")
            before, self.phase, self.error = self.phase, phase, None

        def job():
            try:
                after = work()
            except Cancelled:
                after = before
            except UpdateError as exc:
                self.error, after = str(exc), before
                logger.info("update_failed phase=%s reason=%s", phase, exc)
            except Exception as exc:   # shown, never left hanging in the middle of a phase
                self.error, after = f"Something went wrong, and nothing was changed ({exc}).", before
                logger.warning("update_failed phase=%s", phase, exc_info=True)
            self.phase = after
        threading.Thread(target=job, daemon=True).start()

    def check(self, quiet: bool) -> None:
        """Ask GitHub. ``quiet``: only once a day, and a problem is not shown."""
        if quiet and (self.app is None or self.phase not in ("idle", "found")
                      or not release_update.check_is_due(self.stamp)):
            return

        def work():
            try:
                found = release_update.newer_release()
            except UpdateError:
                if quiet:
                    return "found" if self.release else "idle"
                raise
            release_update.record_check(self.stamp, found)   # only when GitHub answered
            if not quiet or (found and found != self.release):
                self.later = False
            self.release = found
            return "found" if found else "idle"
        self._begin("checking", ("idle", "found"), work)

    def download(self) -> None:
        def progressed(done, total):
            if self._cancel.is_set():
                raise Cancelled
            self.percent = int(100 * done / total)

        def work():
            release_install.check_can_replace(self.app, self.kept_folders())
            archive = release_update.download(self.release, self.folder / "download", progressed)
            self.phase = "testing"
            staged = release_install.stage(archive, self.folder / "new")
            reason = release_install.self_test(staged, self.release.version)
            if reason:
                raise UpdateError("The new version doesn't work on this computer, so nothing was "
                                  f"changed. Reason: {reason}")
            self.staged, self.later = staged, False
            return "ready"
        self._cancel.clear()
        self.percent = 0
        self._begin("downloading", ("found",), work)

    def cancel(self) -> None:
        self._cancel.set()

    def restart(self) -> None:
        """Copy the new version beside the app, start the helper, close. Refused while anything could
        be lost; the page has saved its own edits before asking."""
        running = progress.snapshot()
        if running["active"] and not running["finished"]:
            raise UpdateError(f"Corpus is still working ({running['job']}). Restart when that has finished.")
        if self.open_windows():
            raise UpdateError("Close the papers or notes open in their own windows first, so nothing "
                              "typed there is lost.")
        if self.close is None:
            raise UpdateError("Corpus can't close itself here.")

        def work():
            if not WRITES.wait_until_none(SAVE_PATIENCE_S):
                raise UpdateError("Corpus is still saving something. Try again in a moment.")
            release_install.check_can_replace(self.app, self.kept_folders())
            release_install.prepare(self.staged, self.app)
            release_install.start_helper(self.staged, self.app, release_install.note_path(self.folder),
                                         self.release.version, self.release.news)
            WRITES.wait_until_none(SAVE_PATIENCE_S)
            threading.Thread(target=self._end, daemon=True).start()
            return "restarting"
        self._begin("restarting", ("ready",), work)

    def _end(self) -> None:
        logger.info("app_closing reason=update")
        time.sleep(0.5)   # the page's last question gets its answer
        try:
            self.close()
        finally:
            # Closing the windows ends the program. If a window hangs, end it here: everything is
            # saved, and the helper is waiting.
            time.sleep(CLOSE_PATIENCE_S)
            os._exit(0)

    def dismiss(self) -> None:
        """The person has read the bar: forget a note or problem; put a found version off."""
        if self.note or self.error:
            self.note = self.error = None
        else:
            self.later = True
