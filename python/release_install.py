"""Putting a downloaded version in place of the running packaged app, safely.

The running app cannot replace itself, so the work is done by a helper: the NEW version's own program,
started with ``--apply-update`` just before the old app quits. The order, and what protects each step:

  while the old app runs   unpack; run the new version's ``--self-test``; copy it beside the installed
                           app (``<name>.new``). A failure here (a full disk, no permission, a broken
                           build) changes nothing and the app just says so.
  after the old app quit   the helper renames the old app to ``<name>.previous`` and the new one into
                           its place, runs ``--self-test`` again there, and renames back if it fails.
                           Then it starts the app and leaves a note that the next start shows.

Nothing here reads or writes the library or ``~/.corpus``.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

import app_platform
from app_platform import UpdateError

BACKUP_SUFFIX = ".previous"
INCOMING_SUFFIX = ".new"
SELF_TEST_TIMEOUT_S = 180   # a virus scanner reads every file of a new app first
QUIT_TIMEOUT_S = 60         # how long the helper waits for the old app to close
HELPER_START_TIMEOUT_S = 60 # the same scanner, on the helper's first start
HELPER_LIFETIME_S = 600     # longer than all of the above: an older unfinished note is a dead helper's
WORKING = ("pending", "waiting")   # a note's status while the helper hasn't finished


def note_path(folder: Path) -> Path:
    return folder / "note.json"


# ---------- while the old app runs: unpack, test, copy beside ----------

def check_can_replace(app: Path, kept_folders: list[Path] = ()) -> None:
    """UpdateError, with what to do about it, when the app can't be replaced where it is.
    ``kept_folders``: the person's library and settings, which must not sit inside what is replaced."""
    if "AppTranslocation" in str(app):   # a Mac runs a just-downloaded app from a read-only copy
        raise UpdateError("Drag Corpus from Downloads into Applications, open it from there, then "
                          "try again.")
    for installed, _ in app_platform.swap_pairs(app, app):
        for folder in kept_folders:
            if folder.resolve().is_relative_to(installed.resolve()):
                raise UpdateError(f"Your library is inside the Corpus program itself ({folder}). Move "
                                  "it to a folder of your own and choose it in Settings, then try again.")
    try:
        with tempfile.TemporaryFile(dir=app.parent):
            pass
    except OSError:
        raise UpdateError(f"Corpus is in a place this account can't change ({app.parent}). Move it to "
                          "Applications (Mac) or a folder you own (Windows), open it from there, then "
                          "try again.") from None


def stage(download: Path, folder: Path) -> Path:
    """Unpack the downloaded zip into an empty ``folder``. -> the new app, as ``app_location()`` names
    an app. The zip must hold exactly what a release holds."""
    remove(folder)
    folder.mkdir(parents=True)
    try:
        app_platform.unzip_app(download, folder)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise UpdateError(f"The downloaded update couldn't be unpacked ({exc}).") from None
    if app_platform.IS_WIN:
        app, whole = folder / "Corpus" / app_platform.WINDOWS_PROGRAM, folder / "Corpus"
        expected = {app_platform.WINDOWS_PROGRAM, app_platform.WINDOWS_PAYLOAD}
        good = whole.is_dir() and {p.name for p in whole.iterdir()} == expected
    else:
        app, good = folder / "Corpus.app", True
    if not good or [p.name for p in folder.iterdir()] != [app.relative_to(folder).parts[0]] \
            or not app_platform.app_executable(app).is_file():
        raise UpdateError("The downloaded update doesn't hold the Corpus app, so it was refused.")
    return app


def self_test(app: Path, version: str) -> str | None:
    """Run the app's own headless check (app_selftest.py). -> None when it passes and is the version it
    should be, else a short reason."""
    program = app_platform.app_executable(app)
    with tempfile.TemporaryDirectory(prefix="corpus-check-", ignore_cleanup_errors=True) as scratch:
        # A windowed Windows program has nowhere to print to, so the answer comes in a file.
        report = Path(scratch) / "report.txt"
        try:
            done = subprocess.run([str(program), "--self-test", str(report)], capture_output=True,
                                  timeout=SELF_TEST_TIMEOUT_S, stdin=subprocess.DEVNULL, cwd=scratch,
                                  env=app_platform.child_environment(), **app_platform.NO_CONSOLE)
        except (OSError, subprocess.SubprocessError) as exc:
            return f"it didn't start ({exc})"
        try:
            said = report.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            said = ""
    if done.returncode:
        return (said or f"it stopped with code {done.returncode}")[-300:]
    if said != f"OK {version}":
        return f"it isn't version {version}"
    return None


def prepare(staged: Path, app: Path) -> None:
    """Copy the new version beside the installed one, where a rename puts it in place. UpdateError
    (and no leftovers) when that fails."""
    try:
        for installed, new in app_platform.swap_pairs(app, staged):
            incoming = beside(installed, INCOMING_SUFFIX)
            remove(incoming)
            app_platform.copy_app(new, incoming)
    except OSError as exc:   # shutil's own error is one too
        clean_beside(app)
        raise UpdateError(f"The new version couldn't be copied next to Corpus ({exc}). Nothing was "
                          "changed.") from None


# ---------- the swap ----------

def beside(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def swap(app: Path, passes) -> tuple[str, str]:
    """Put the prepared copies in place, keeping the old ones as ``<name>.previous``.
    ``passes(app)`` -> None when the new version works there, else why not. -> (status, reason):
    "ok"; "rolled_back" (the old version is back); "failed" (the old version never left);
    "stuck" (the new version failed its check but couldn't be moved out again)."""
    installed = [pair[0] for pair in app_platform.swap_pairs(app, app)]
    if not all(beside(path, INCOMING_SUFFIX).exists() for path in installed):
        return "failed", "the new version is no longer there"
    moved: list[Path] = []
    try:
        for path in installed:
            remove(beside(path, BACKUP_SUFFIX))
        for path in installed:
            app_platform.rename(path, beside(path, BACKUP_SUFFIX))
            try:
                app_platform.rename(beside(path, INCOMING_SUFFIX), path)
            except OSError:
                app_platform.rename(beside(path, BACKUP_SUFFIX), path)
                raise
            moved.append(path)
    except OSError as exc:
        reason = f"the old version couldn't be replaced ({exc})"
        return ("failed", reason) if put_back(moved) else ("stuck", reason)
    try:
        reason = passes(app)
    except Exception as exc:   # whatever went wrong, the old version comes back
        reason = f"it couldn't be checked ({exc})"
    if reason is None:
        return "ok", ""
    return ("rolled_back", reason) if put_back(moved) else ("stuck", reason)


def put_back(moved: list[Path]) -> bool:
    """Old versions back in place, hardest first, all or none: a mixture of two versions would not
    start. -> False when the new ones had to stay."""
    done: list[Path] = []
    try:
        for path in moved:
            app_platform.rename(path, beside(path, INCOMING_SUFFIX))
            try:
                app_platform.rename(beside(path, BACKUP_SUFFIX), path)
            except OSError:
                app_platform.rename(beside(path, INCOMING_SUFFIX), path)
                raise
            done.append(path)
    except OSError:
        for path in done:
            app_platform.rename(path, beside(path, BACKUP_SUFFIX))
            app_platform.rename(beside(path, INCOMING_SUFFIX), path)
        return False
    return True


# ---------- the note the next start shows ----------

def write_note(path: Path, **fields) -> None:
    """Written whole or not at all: the app and the helper both read it while the other works."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = beside(path, f".{os.getpid()}")
        draft.write_text(json.dumps({"at": time.time(), **fields}), encoding="utf-8")
        os.replace(draft, path)
    except OSError:
        pass


def read_note(path: Path) -> dict:
    try:
        note = json.loads(path.read_text(encoding="utf-8"))
        return note if isinstance(note, dict) else {}
    except (OSError, ValueError):
        return {}


def helper_is_working(path: Path) -> bool:
    """Whether a helper is replacing the app right now (it opens the app itself when done)."""
    note = read_note(path)
    try:
        return (note["status"] in WORKING and 0 <= time.time() - note["at"] < HELPER_LIFETIME_S
                and not app_platform.wait_for_exit(int(note["helper"]), 0))
    except (KeyError, TypeError, ValueError):
        return False


def take_note(path: Path, running: str) -> dict | None:
    """The one-time message about the last update, {"ok", "text", "news"}, or None. Deletes it."""
    note = read_note(path)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    status, version = note.get("status"), note.get("version", "?")
    reason = str(note.get("reason") or "")
    if status == "ok":
        return {"ok": True, "text": f"Updated to version {version}.", "news": note.get("news") or []}
    if status == "rolled_back":
        text = f"The update to version {version} didn't work and was undone."
    elif status == "stuck":
        text = (f"The update to version {version} went in but didn't pass its check, and the version "
                "before couldn't be put back. If Corpus doesn't work, download it again from GitHub.")
    elif status in ("failed", *WORKING):
        text = f"The update to version {version} didn't happen; nothing was changed."
    else:
        return None
    if status != "stuck":
        text += f" You are still on version {running}."
    return {"ok": False, "text": text + (f" Reason: {reason}" if reason else ""), "news": []}


# ---------- starting the helper, and being the helper ----------

def start_helper(staged: Path, app: Path, note: Path, version: str, news: list[str],
                 start=subprocess.Popen, patience_s: float = HELPER_START_TIMEOUT_S) -> None:
    """Start the new version's helper and wait until it says it is there; only then may the app quit.
    UpdateError (the app stays open, nothing changed) when it doesn't."""
    write_note(note, status="pending", version=version, news=news)
    command = [str(app_platform.app_executable(staged)), "--apply-update", "--target", str(app),
               "--wait-pid", str(os.getpid()), "--note", str(note)]
    try:
        # cwd: never the installed app's folder, which Windows then wouldn't let anyone move.
        helper = start(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, cwd=note.parent,
                       env=app_platform.child_environment(), **app_platform.DETACHED)
    except OSError as exc:
        note.unlink(missing_ok=True)
        raise UpdateError(f"The update couldn't be started ({exc}). Nothing was changed.") from None
    until = time.monotonic() + patience_s
    while read_note(note).get("status") != "waiting":
        if helper.poll() is not None or time.monotonic() >= until:
            helper.kill()
            note.unlink(missing_ok=True)
            raise UpdateError("The update couldn't be started. Nothing was changed.")
        time.sleep(0.1)


def helper_main(argv: list[str], relaunch=app_platform.launch_app, wait=app_platform.wait_for_exit,
                check=self_test) -> int:
    """``--target APP --wait-pid N --note FILE``: wait for the old app to quit, swap, start the app."""
    args = dict(zip(argv[::2], argv[1::2]))
    app, note = Path(args["--target"]), Path(args["--note"])
    details = read_note(note)
    version, news = details.get("version", "?"), details.get("news", [])
    write_note(note, status="waiting", version=version, news=news, helper=os.getpid())
    if not wait(int(args["--wait-pid"]), QUIT_TIMEOUT_S):
        # Still open: swapping under it could lose work. It carries on as it was.
        write_note(note, status="failed", version=version, reason="Corpus was still open.")
        return 1
    try:
        status, reason = swap(app, lambda target: check(target, version))
    except Exception as exc:   # the person must get their app back whatever happens here
        status, reason = "failed", f"{type(exc).__name__}: {exc}"
    write_note(note, status=status, version=version, news=news, reason=reason)
    relaunch(app)
    return 0 if status == "ok" else 1


# ---------- cleaning up ----------

def clean_beside(app: Path) -> None:
    """Remove copies that never went in. ``<name>.previous`` stays: the way back."""
    for installed, _ in app_platform.swap_pairs(app, app):
        shutil.rmtree(beside(installed, INCOMING_SUFFIX), ignore_errors=True)
        try:
            beside(installed, INCOMING_SUFFIX).unlink(missing_ok=True)
        except OSError:
            pass
