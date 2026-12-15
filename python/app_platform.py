"""What differs between a Mac and Windows for the packaged app and its updater.

For the updater only; older questions of this kind are still in launcher.py and papers_api.py. Nothing here imports the app, so the helper that swaps in an update starts from this file
without loading the server or reading any user data.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_FROZEN = bool(getattr(sys, "frozen", False))  # running as a PyInstaller-built app

# For subprocess: no black console window on Windows.
NO_CONSOLE = {"creationflags": 0x08000000} if IS_WIN else {}  # CREATE_NO_WINDOW
# For subprocess: a program that keeps running after the app that started it has quit.
DETACHED = ({"creationflags": 0x00000008 | 0x00000200}  # DETACHED_PROCESS | NEW_PROCESS_GROUP
            if IS_WIN else {"start_new_session": True})

WINDOWS_PROGRAM = "Corpus.exe"
WINDOWS_PAYLOAD = "_internal"   # PyInstaller's folder beside the .exe


class UpdateError(Exception):
    """Updating isn't possible; the message says why and what to do."""


def app_location() -> Path | None:
    """What an update replaces: the ``.app`` folder on a Mac, ``Corpus.exe`` (with the ``_internal``
    folder beside it) on Windows. None when running from source."""
    if not IS_FROZEN:
        return None
    program = Path(sys.executable).resolve()
    return program.parents[2] if IS_MAC else program


def app_executable(app: Path) -> Path:
    """The program inside an app as ``app_location()`` returns it. The name inside a Mac app is
    fixed by pyinstaller_corpus.spec; the person may have renamed the ``.app`` itself."""
    return app / "Contents" / "MacOS" / "Corpus" if IS_MAC else app


def swap_pairs(app: Path, new: Path) -> list[tuple[Path, Path]]:
    """(installed, replacement) for each thing an update replaces, hardest to move first: Windows
    refuses to move ``_internal`` while any program file in it is in use, so it goes first, while
    nothing has changed yet. Only these are ever touched; anything else the person keeps in the
    same folder stays."""
    if IS_WIN:
        return [(app.parent / WINDOWS_PAYLOAD, new.parent / WINDOWS_PAYLOAD), (app, new)]
    return [(app, new)]


def updates_folder() -> Path:
    """The updater's own files (time of the last check, its note, the unpacked new version). Never in
    ``~/.corpus`` or the library: an update has no business near the person's data."""
    if IS_WIN:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path.home() / ".local" / "share"
    return base / "Corpus" / "updates"


def child_environment() -> dict:
    """The environment for starting another Corpus program: a fresh start, not a worker of this one
    (PyInstaller passes its own settings to programs it starts)."""
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def launch_app(app: Path) -> None:
    """Start an app (as ``app_location()`` returns it) so that it outlives this program. Its working
    folder is the home folder, never the app's own: Windows won't move a folder a program works in."""
    command = ["open", "-n", str(app)] if IS_MAC else [str(app)]
    subprocess.Popen(command, stdin=subprocess.DEVNULL, cwd=Path.home(),
                     env=child_environment(), **({} if IS_MAC else DETACHED))


def _ditto(*args: str) -> None:
    """The Mac's own copying tool; what it complains about becomes an OSError (a full disk, say)."""
    done = subprocess.run(["ditto", *args], capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL)
    if done.returncode:
        raise OSError(done.stderr.strip()[-200:] or f"ditto stopped with code {done.returncode}")


def unzip_app(archive: Path, folder: Path) -> None:
    """Unpack a downloaded app. A Mac's ``ditto`` keeps what a .app needs (run permission, links,
    signature) and Python's zipfile drops."""
    if IS_MAC:
        _ditto("-x", "-k", str(archive), str(folder))
    else:
        import zipfile
        with zipfile.ZipFile(archive) as zipped:
            zipped.extractall(folder)


def copy_app(source: Path, target: Path) -> None:
    """Copy an app, a folder or a file with everything that belongs to it (Mac: links, signature)."""
    if IS_MAC:
        _ditto(str(source), str(target))
    elif source.is_dir():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target)


def wait_for_exit(pid: int, timeout_s: float) -> bool:
    """Wait until the program with this id has quit (0: just look). -> False if it was still running."""
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return True   # not running
        try:
            return kernel.WaitForSingleObject(handle, int(timeout_s * 1000)) == 0
        finally:
            kernel.CloseHandle(handle)
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def rename(source: Path, target: Path, patience_s: float = 20 if IS_WIN else 0) -> None:
    """Rename, tried again for a while on Windows, where a virus scanner or a window part that is still
    closing may hold a file for some seconds."""
    until = time.monotonic() + patience_s
    while True:
        try:
            source.rename(target)
            return
        except PermissionError:
            if time.monotonic() >= until:
                raise
            time.sleep(0.5)
