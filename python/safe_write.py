"""The one way Corpus writes the person's files: whole or not at all.

`write_bytes` / `write_json` write a hidden `.<name>.<random>.part` beside
the file, flush it to disk, then switch it in. A full disk, a crash or a
power cut leaves the old file, never half a new one. A symbolic link is
followed, and the file keeps its permissions and (Mac) its Finder tags. A
read-only file is refused, not replaced.

`Changes` is for actions that touch many files at once (deleting or
renaming a paper moves files and rewrites notes and projects). Everything
is read, written, moved and removed through it first; reads answer as if
the earlier steps had happened, but nothing on disk changes until
`commit()`. That writes every new text to a `.part` (where a full disk
shows up), checks each file may be changed, and only then moves and
switches. If a step fails, the earlier ones are undone in reverse. If the
program is killed among those last steps the names may be half changed,
but every file is whole and somewhere in the library.

No Flask and no knowledge of papers or notes here.
"""
from __future__ import annotations

import ctypes
import errno
import json
import logging
import os
import shutil
import stat
import sys
import time
import uuid
from pathlib import Path

logger = logging.getLogger("corpus.safe_write")

# A virus scanner or sync client on Windows may hold a file for a moment.
PATIENCE_S = 2.0 if sys.platform == "win32" else 0.0


def json_bytes(data) -> bytes:
    return json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")


def _patiently(step, *args) -> None:
    until = time.monotonic() + PATIENCE_S
    while True:
        try:
            return step(*args)
        except PermissionError:
            if time.monotonic() >= until:
                raise
            time.sleep(0.1)


def real_file(path: Path) -> Path:
    """The file itself when `path` is a symbolic link to one."""
    return Path(os.path.realpath(path)) if os.path.islink(path) else Path(path)


def check_may_change(path: Path) -> None:
    """A switch would replace even a read-only file, so ask first."""
    if path.exists() and not os.access(path, os.W_OK):
        raise PermissionError(errno.EACCES, "The file is read-only", str(path))


def keep_look(old: Path, new: Path) -> None:
    """Give `new` the permissions and (Mac) extended attributes of `old`.
    Attributes are a nicety: a disk that can't hold them stops nothing."""
    try:
        os.chmod(new, stat.S_IMODE(os.stat(old).st_mode))
        if sys.platform == "darwin":
            copyfile_xattr = 1 << 2
            ctypes.CDLL(None).copyfile(os.fsencode(old), os.fsencode(new), None,
                                       ctypes.c_uint32(copyfile_xattr))
    except (OSError, AttributeError):
        logger.debug("file_look_not_kept path=%s", old.name)


def _hidden(path: Path) -> Path:
    return path.with_name(f".{path.name}.{uuid.uuid4().hex[:10]}.part")


def _stage(target: Path, data: bytes, looks_like: Path | None) -> Path:
    """`data` in a synced hidden file beside `target`."""
    part = _hidden(target)
    try:
        with open(part, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if looks_like is not None and looks_like.exists():
            keep_look(looks_like, part)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return part


def switch(part: Path, target: Path) -> None:
    """Put a staged file in place of `target`."""
    _patiently(os.replace, part, target)


def write_bytes(path: Path, data: bytes) -> None:
    target = real_file(path)
    check_may_change(target)
    part = _stage(target, data, target)
    try:
        switch(part, target)
    finally:
        part.unlink(missing_ok=True)


def write_json(path: Path, data) -> None:
    write_bytes(path, json_bytes(data))


def move_file(src: Path, dst: Path) -> None:
    """Give a file another name, which must be free."""
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, "The name is taken", str(dst))
    try:
        _patiently(os.rename, src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        shutil.move(str(src), str(dst))       # the two folders are on different disks


class _File:
    """`on_disk`: it exists (under whatever name the moves so far gave it).
    `data`: its new content, or None while unchanged."""

    def __init__(self, origin: Path | None, data: bytes | None = None) -> None:
        self.origin, self.data = origin, data


class Changes:
    """See the module text."""

    def __init__(self) -> None:
        self._files: dict[Path, _File | None] = {}
        self._steps: list[tuple] = []
        self.half_done = False      # an undo failed after an error in commit()

    def _get(self, path: Path) -> _File | None:
        path = Path(path)
        if path not in self._files:
            self._files[path] = _File(path) if path.exists() else None
        return self._files[path]

    def exists(self, path: Path) -> bool:
        return self._get(path) is not None

    def read(self, path: Path) -> bytes:
        f = self._get(path)
        if f is None:
            raise FileNotFoundError(errno.ENOENT, "No such file", str(path))
        return f.data if f.data is not None else f.origin.read_bytes()

    def glob(self, folder: Path, pattern: str) -> list[Path]:
        for p in Path(folder).glob(pattern):
            self._get(p)
        return sorted(p for p, f in self._files.items()
                      if f is not None and p.parent == Path(folder) and p.match(pattern))

    def write(self, path: Path, data: bytes) -> None:
        f = self._get(path)
        if f is None:
            f = self._files[Path(path)] = _File(None)
        f.data = data

    def move(self, src: Path, dst: Path) -> None:
        src, dst = Path(src), Path(dst)
        f = self._get(src)
        if f is None:
            raise FileNotFoundError(errno.ENOENT, "No such file", str(src))
        if self.exists(dst):
            raise FileExistsError(errno.EEXIST, "The name is taken", str(dst))
        if f.origin is not None:
            self._steps.append(("move", src, dst))
        self._files[src], self._files[dst] = None, f

    def remove(self, path: Path) -> None:
        f = self._get(path)
        if f is not None:
            if f.origin is not None:
                self._steps.append(("remove", Path(path)))
            self._files[Path(path)] = None

    def commit(self) -> None:
        """Make every change, or raise OSError with nothing changed
        (`half_done` says when even the undo failed)."""
        new = [(p, f) for p, f in self._files.items() if f is not None and f.data is not None]
        staged, aside, undo = [], [], []
        try:
            for path, f in new:
                if f.origin is not None:
                    check_may_change(real_file(f.origin))
                linked = f.origin is not None and f.origin.is_symlink()
                target = real_file(f.origin) if linked else path
                staged.append((_stage(target, f.data, f.origin), target))
            try:
                for step in self._steps:
                    if step[0] == "move":
                        src, dst = step[1:]
                    else:                       # set aside until all has worked
                        src, dst = step[1], _hidden(step[1])
                        aside.append(dst)
                    move_file(src, dst)
                    undo.append((move_file, dst, src))
                for part, target in staged:
                    old = target.read_bytes() if target.exists() else None
                    switch(part, target)
                    undo.append((write_bytes, target, old) if old is not None else (os.unlink, target))
            except BaseException:
                self._undo(undo)
                raise
        finally:
            for part, _to in staged:
                part.unlink(missing_ok=True)
        for p in aside:
            try:
                p.unlink()
            except OSError:
                logger.warning("set_aside_file_left file=%s", p.name)

    def _undo(self, undo: list[tuple]) -> None:
        for step, *args in reversed(undo):
            try:
                step(*args)
            except OSError:
                self.half_done = True
                logger.error("change_undo_failed step=%s", args[0], exc_info=True)
