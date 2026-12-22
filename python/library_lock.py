"""One lock for everything that writes, renames or removes the person's files.

A save reads a summary, works out the new text and writes it. Two saves at
once (or a save and Refresh papers, which checks a file and then
switches it) could each read the old file, and the later write would undo
the earlier one. Renaming or deleting a paper also rewrites notes, projects
and highlights. So every writer of `<library>/summaries`, `notes`,
`projects`, `highlights` and `documents` does its last read, its check and
its write inside `with writing():`.

One lock for the library rather than one per file: a rename touches several
names at once (the old one, the new one, the renumbered same-author-same-year
group), and per-file locks taken in different orders could wait for each
other for ever.

Rules for a caller:
  * No network request and no PDF reading while holding it.
  * It may be taken again by the thread that holds it.
  * Never take another lock first and then this one.

A second running copy of the app on the same computer waits too: the
outermost hold also locks the hidden file `.corpus-lock` in the library,
which the system frees when a program ends, however it ends. A folder that
can't lock files (some network drives) goes without. A sync service, a text
editor or a version from before this file does not wait.

No Flask here; server.py turns `SaveRefused` into a 409 with its words.
"""
from __future__ import annotations

import errno
import sys
import threading
import time
from contextlib import contextmanager

from _paths import corpus_root

# Longer than any one save takes, short enough that nobody thinks the app hangs.
WAIT_S = 10.0

_LOCK = threading.RLock()
_depth = 0          # how often the holding thread has taken it; only touched while held
LOCK_FILE = ".corpus-lock"
_TAKEN = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}


class SaveRefused(Exception):
    """A save that was not made. `error` is the code, the text is for the person."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error
        self.description = description


def _try_lock(f) -> None:
    """Lock the open file, or raise OSError at once."""
    if sys.platform == "win32":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _lock_file(until: float):
    """The library's lock file, open and locked (closing it frees it), or
    None where files can't be locked. Raises SaveRefused when another copy
    of the app holds it past `until`."""
    try:
        f = open(corpus_root() / LOCK_FILE, "ab")
    except (OSError, RuntimeError):         # no library chosen, or it can't be written
        return None
    while True:
        try:
            _try_lock(f)
            return f
        except OSError as exc:
            if exc.errno not in _TAKEN:
                f.close()
                return None
            if time.monotonic() >= until:
                f.close()
                raise SaveRefused("busy", "Another copy of Corpus is changing this library. Nothing was changed; "
                                          "close the other copy, or try again in a moment.") from None
        time.sleep(0.05)


@contextmanager
def writing():
    """Hold the library. Raises SaveRefused("busy") if another save still
    holds it after WAIT_S; the caller has written nothing yet."""
    global _depth
    until = time.monotonic() + WAIT_S
    if not _LOCK.acquire(timeout=WAIT_S):
        raise SaveRefused("busy", "Another change to the library is still being saved. "
                                  "Nothing was changed; try again in a moment.")
    try:
        file = _lock_file(until) if _depth == 0 else None
        _depth += 1
        try:
            yield
        finally:
            _depth -= 1
            if file is not None:
                file.close()
    finally:
        _LOCK.release()
