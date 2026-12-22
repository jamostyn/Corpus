"""Replace a saved summary with a corrected one, for clean-ups that go over
the whole library (`record_refresh`).

Stricter than `safe_write`, because nobody looks at each file: the old
bytes are first copied to `<library>/backups/<name>-<UTC time>[-n]/summaries/`
(a new folder every run) and read back; the new text goes to a synced
hidden `.part` and is read back; and the switch happens only if the file
still holds exactly the bytes the new text was made from. That last look
and the switch are one hold of `library_lock`, which every other writer of
summaries takes, so no save can fall between them. Any failure leaves the
file as it was, and takes its copy away again: the folder holds only papers
that were changed, so copying it back undoes nothing else.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from library_lock import writing
from safe_write import check_may_change, keep_look, real_file, switch


class Unsafe(Exception):
    """This file can't be edited safely; it is left as it is."""


def _write_new(path: Path, data: bytes) -> None:
    """Write a file that must not exist yet, synced."""
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


class CheckedWrites:
    """One run's replacements and its backup folder."""

    def __init__(self, library: Path, name: str, now: datetime | None = None) -> None:
        self._root = library / "backups"
        self._stem = f"{name}-{(now or datetime.now(timezone.utc)).strftime('%Y%m%dT%H%M%SZ')}"
        self._folder: Path | None = None

    def _copies(self) -> Path:
        """This run's folder, made at the first copy (and again when someone
        took it away); an earlier run's is never reused. A library that is
        gone is an error, never made anew."""
        if self._folder is None or not (self._folder / "summaries").is_dir():
            self._root.mkdir(exist_ok=True)
            n = 1
            while True:
                p = self._root / (self._stem if n == 1 else f"{self._stem}-{n}")
                try:
                    p.mkdir()
                    break
                except FileExistsError:
                    n += 1
            (p / "summaries").mkdir()
            self._folder = p
        return self._folder / "summaries"

    def replace(self, md: Path, seen: bytes, new: bytes) -> bool:
        """True once `new` is in place; False when the file no longer holds
        `seen` (saved, renamed or deleted meanwhile). Raises OSError,
        Unsafe or SaveRefused with the file as it was."""
        target = real_file(md)                 # a link stays a link
        check_may_change(target)
        copy = self._copies() / md.name
        part = target.with_name(f".{target.name}.{uuid.uuid4().hex[:10]}.part")
        made, done = not copy.exists(), False
        try:
            if made:
                _write_new(copy, seen)
            if copy.read_bytes() != seen:
                raise Unsafe("backup_differs")
            _write_new(part, new)
            if part.read_bytes() != new:
                raise Unsafe("new_text_differs")
            keep_look(target, part)
            with writing():
                if not md.exists() or md.read_bytes() != seen:
                    return False
                switch(part, target)
                done = True
            return True
        finally:
            for left, drop in ((part, not done), (copy, made and not done)):
                try:
                    if drop:
                        left.unlink(missing_ok=True)
                except OSError:                # the folder went away; the first error says so
                    pass

    def close(self) -> str:
        """The backup folder, or "" when nothing was copied (none is left
        behind) or the folder is gone."""
        if self._folder is None or not (self._folder / "summaries").is_dir():
            return ""
        if not any((self._folder / "summaries").iterdir()):
            (self._folder / "summaries").rmdir()
            self._folder.rmdir()
            return ""
        return str(self._folder)
