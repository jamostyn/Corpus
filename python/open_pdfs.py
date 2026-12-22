"""Which PDFs this running copy of Corpus has open, so that a second copy on the
same library does not open them too.

Each open PDF is a lock on one byte of the hidden file `.corpus-open-pdfs` in the
library. The system frees the lock when a program ends, however it ends, so
nothing is ever left locked and the file itself says nothing. The byte comes
from the PDF's id (paper_ids), not its name: a rename while it is open changes
nothing. A folder that can't lock files (some network drives) goes without.

Two names can stand for one byte (a copied PDF of the same size and time).
Windows refuses a second lock on a byte even to the program that has it, and
a Mac frees the byte at the first unlock, so a byte is locked once, and freed
when the last PDF that uses it is closed.

Only for other running copies. Which of this copy's own windows shows a PDF is
the launcher's business.
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading

import paper_ids
from _paths import corpus_root
from library_lock import _TAKEN

LOCK_FILE = ".corpus-open-pdfs"


def _byte_of(key: str) -> int:
    """The byte that stands for `key` ("paper:<name>" or "document:<id>")."""
    kind, _, name = key.partition(":")
    who = (paper_ids.id_of(name) if kind == "paper" else "") or key
    return int.from_bytes(hashlib.sha256(who.encode("utf-8")).digest()[:4], "big") >> 2


def _lock(fd: int, byte: int) -> None:
    """Lock one byte, or raise OSError at once. It need not exist in the file."""
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fd, byte, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, byte, os.SEEK_SET)


def _unlock(fd: int, byte: int) -> None:
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fd, byte, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.lockf(fd, fcntl.LOCK_UN, 1, byte, os.SEEK_SET)


class OpenPdfs:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._held: dict[str, int] = {}
        # One handle for the whole run: closing any handle to the file would
        # free every lock this program has on it.
        self._fd: int | None = None
        self._root = None

    def take(self, key: str) -> bool:
        """False when another running copy has this PDF open."""
        with self._guard:
            if not self._open_file():
                return True
            if key in self._held:
                return True
            byte = _byte_of(key)
            if byte not in self._held.values():
                try:
                    _lock(self._fd, byte)
                except OSError as exc:
                    return exc.errno not in _TAKEN
            self._held[key] = byte
            return True

    def keep_only(self, keys) -> None:
        """Free every PDF that is not in `keys`."""
        with self._guard:
            for key in [k for k in self._held if k not in keys]:
                byte = self._held.pop(key)
                if byte in self._held.values():
                    continue
                try:
                    _unlock(self._fd, byte)
                except OSError:
                    pass

    def renamed(self, old: str, new: str) -> None:
        with self._guard:
            if old in self._held:
                self._held[new] = self._held.pop(old)

    def _open_file(self) -> bool:
        try:
            root = corpus_root()
        except RuntimeError:                 # no library chosen
            return False
        if root != self._root:               # another library: its own file
            if self._fd is not None:
                os.close(self._fd)
            self._fd, self._root, self._held = None, root, {}
            try:
                self._fd = os.open(root / LOCK_FILE, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
            except OSError:                  # read-only or gone
                pass
        return self._fd is not None
