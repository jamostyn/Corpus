"""Files are written whole or not at all, and many together or not at all."""
from __future__ import annotations

import errno
import os
import sys

import pytest

import safe_write
from safe_write import Changes, write_bytes


def full_disk_at(monkeypatch, n):
    """The n-th flush to disk fails as on a full disk."""
    real, seen = os.fsync, []

    def fsync(fd):
        seen.append(fd)
        if len(seen) == n:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(fd)
    monkeypatch.setattr(safe_write.os, "fsync", fsync)


def names(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


def test_a_full_disk_leaves_the_old_file_and_nothing_else(tmp_path, monkeypatch):
    """Mistake caught: writing into the file itself, which a full disk or a
    crash leaves empty or cut off."""
    (tmp_path / "a").write_bytes(b"old")
    full_disk_at(monkeypatch, 1)
    with pytest.raises(OSError):
        write_bytes(tmp_path / "a", b"new")
    assert names(tmp_path) == {"a": b"old"}


@pytest.mark.skipif(sys.platform == "win32", reason="links and permission bits are not like this on Windows")
def test_a_link_and_permissions_are_kept_and_read_only_is_refused(tmp_path):
    """Mistakes caught: a switch turning a link into a file of its own,
    opening up a private file, or replacing a read-only one."""
    (tmp_path / "real").write_bytes(b"old")
    os.chmod(tmp_path / "real", 0o600)
    (tmp_path / "link").symlink_to(tmp_path / "real")
    write_bytes(tmp_path / "link", b"new")
    assert (tmp_path / "link").is_symlink() and (tmp_path / "real").read_bytes() == b"new"
    assert (tmp_path / "real").stat().st_mode & 0o777 == 0o600
    os.chmod(tmp_path / "real", 0o400)
    with pytest.raises(PermissionError):
        write_bytes(tmp_path / "link", b"newer")
    assert (tmp_path / "real").read_bytes() == b"new"


@pytest.mark.skipif(sys.platform != "darwin", reason="Finder tags are a Mac thing")
def test_finder_tags_stay_on_a_rewritten_file(tmp_path):
    """Mistake caught: every rewrite dropping the tags the person set."""
    import subprocess
    p = tmp_path / "a"
    p.write_bytes(b"old")
    subprocess.run(["/usr/bin/xattr", "-w", "com.example.tag", "mine", str(p)], check=True)
    write_bytes(p, b"new")
    out = subprocess.run(["/usr/bin/xattr", "-p", "com.example.tag", str(p)], capture_output=True, text=True)
    assert p.read_bytes() == b"new" and out.stdout.strip() == "mine"


def shuffle(folder):
    """b takes a's name, a is set aside, c is dropped, d is rewritten, e is new."""
    ch = Changes()
    ch.move(folder / "a", folder / "trash")
    ch.move(folder / "b", folder / "a")
    ch.write(folder / "a", ch.read(folder / "a") + b"!")
    ch.remove(folder / "c")
    ch.write(folder / "d", b"D2")
    ch.write(folder / "e", b"E")
    return ch


def test_changes_show_nothing_until_commit_then_everything(tmp_path):
    """Mistakes caught: a read that does not see an earlier step (the second
    rename of a group then takes the wrong file), or a file touched early."""
    before = {"a": b"A", "b": b"B", "c": b"C", "d": b"D"}
    for n, data in before.items():
        (tmp_path / n).write_bytes(data)
    ch = shuffle(tmp_path)
    assert ch.read(tmp_path / "a") == b"B!" and not ch.exists(tmp_path / "b")
    assert names(tmp_path) == before
    ch.commit()
    assert names(tmp_path) == {"trash": b"A", "a": b"B!", "d": b"D2", "e": b"E"}


@pytest.mark.parametrize("call", ["os.rename", "os.replace", "os.fsync"])
@pytest.mark.parametrize("n", [1, 2, 3])
def test_a_failure_anywhere_in_a_commit_puts_everything_back(tmp_path, monkeypatch, call, n):
    """Mistake caught: a delete that stops halfway, one paper's file under
    another paper's name."""
    before = {"a": b"A", "b": b"B", "c": b"C", "d": b"D"}
    for name, data in before.items():
        (tmp_path / name).write_bytes(data)
    ch = shuffle(tmp_path)
    real, seen = getattr(os, call.split(".")[1]), []

    def fail(*args):
        seen.append(args)
        if len(seen) == n:
            raise OSError(errno.EIO, "disk trouble")
        return real(*args)
    monkeypatch.setattr(safe_write.os, call.split(".")[1], fail)
    with pytest.raises(OSError):
        ch.commit()
    assert names(tmp_path) == before and not ch.half_done
