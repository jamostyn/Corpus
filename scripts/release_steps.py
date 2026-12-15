"""The steps of a release build and of the pre-release trial, the same on a Mac and on Windows.

Run by `.github/workflows/release.yml` and `trial.yml` after PyInstaller has built `dist/`; never by the
app. Each step stops with a non-zero exit code and a plain message.

    python scripts/release_steps.py check-built   the BUILT app's own --self-test-build
    python scripts/release_steps.py pack          zip + .sha256 under the names the updater expects, then
                                                  unpack the zip with the updater's own code and check it
    python scripts/release_steps.py trial         a real replace-and-restart on a made-up "old" copy

The names and layout come from `release_update.asset_name` and `release_install.stage`: one definition,
used by the app that updates and by the build that makes what it updates to.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

import app_platform  # noqa: E402
import release_install  # noqa: E402
import release_update  # noqa: E402
from _version import __version__ as VERSION  # noqa: E402

DIST = ROOT / "dist"
RELEASE_FOLDER = DIST / "release"
MARKER = "OLD-COPY.txt"          # the trial's mark on its made-up old copy
RELAUNCH_WAIT_S = 120
SWAP_WAIT_S = 240


class Stop(Exception):
    """A step failed; the message is printed and the exit code is 1."""


def built_app() -> Path:
    """The app PyInstaller built, as ``app_location()`` names an app."""
    app = DIST / "Corpus.app" if app_platform.IS_MAC else DIST / "Corpus" / app_platform.WINDOWS_PROGRAM
    if not app_platform.app_executable(app).is_file():
        raise Stop(f"the build did not make {app}")
    return app


def check_built() -> None:
    """The built app checks itself, window parts included (--self-test-build)."""
    program = app_platform.app_executable(built_app())
    with tempfile.TemporaryDirectory(prefix="corpus-built-") as scratch:
        report = Path(scratch) / "report.txt"
        done = subprocess.run([str(program), "--self-test-build", str(report)], cwd=scratch,
                              stdin=subprocess.DEVNULL, timeout=600, env=app_platform.child_environment(),
                              **app_platform.NO_CONSOLE)
        said = report.read_text(encoding="utf-8", errors="replace").strip() if report.exists() else ""
    print(said or "(the app wrote nothing)")
    if done.returncode or said != f"OK {VERSION}":
        raise Stop("the built app failed its own check")


def zip_windows_folder(folder: Path, archive: Path) -> None:
    """``Corpus/Corpus.exe`` and ``Corpus/_internal/...`` only, with forward slashes (what Python's
    zipfile reads on any system; PowerShell's Compress-Archive once wrote backslashes)."""
    found = {p.name for p in folder.iterdir()}
    expected = {app_platform.WINDOWS_PROGRAM, app_platform.WINDOWS_PAYLOAD}
    if found != expected:
        raise Stop(f"the Windows folder holds {sorted(found)}, not {sorted(expected)}")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                zipped.write(path, "Corpus/" + path.relative_to(folder).as_posix())


def write_checksum(archive: Path) -> Path:
    """``<hash>  <name>`` as UTF-8 (written as bytes: no system changes the line ending or encoding)."""
    digest = release_update.sha256_of(archive)
    target = archive.with_name(archive.name + release_update.CHECKSUM_SUFFIX)
    target.write_bytes(f"{digest}  {archive.name}\n".encode("utf-8"))
    return target


def pack() -> Path:
    """Make the release file and its checksum, then prove them with the updater's own code."""
    if app_platform.IS_MAC and release_update.platform.machine() != "arm64":
        raise Stop("the Mac app must be built on an Apple chip")
    app = built_app()
    name = release_update.asset_name(VERSION)
    shutil.rmtree(RELEASE_FOLDER, ignore_errors=True)
    RELEASE_FOLDER.mkdir(parents=True)
    archive = RELEASE_FOLDER / name
    if app_platform.IS_MAC:
        app_platform._ditto("-c", "-k", "--keepParent", str(app), str(archive))
    else:
        zip_windows_folder(app.parent, archive)
    checksum = write_checksum(archive)
    wanted = release_update.parse_checksum(checksum.read_text(encoding="utf-8"), name)
    if wanted != release_update.sha256_of(archive):
        raise Stop("the checksum file does not match the zip")
    with tempfile.TemporaryDirectory(prefix="corpus-pack-") as scratch:
        staged = release_install.stage(archive, Path(scratch) / "stage")   # the layout the updater needs
        problem = release_install.self_test(staged, VERSION)               # and it must run from there
    if problem:
        raise Stop(f"the finished zip does not work once unpacked: {problem}")
    print(f"{name}: {archive.stat().st_size / 1e6:.0f} MB, unpacked and checked; {checksum.name} written")
    return archive


# ---------- the trial ----------

def _old_copy(built: Path, folder: Path) -> tuple[Path, Path]:
    """A made-up old install of the built app: (the app as ``app_location()`` names it, a marker file
    inside what the update replaces)."""
    if app_platform.IS_MAC:
        app = folder / "Corpus.app"
        app_platform.copy_app(built, app)
        return app, app / MARKER
    shutil.copytree(built.parent, folder / "Corpus", symlinks=True)
    return folder / "Corpus" / app_platform.WINDOWS_PROGRAM, folder / "Corpus" / app_platform.WINDOWS_PAYLOAD / MARKER


def _old_app_role(staged: str, app: str, note: str) -> None:
    """The made-up running old app: starts the new version's helper, then ends (the helper waits for that)."""
    release_install.start_helper(Path(staged), Path(app), Path(note), VERSION, ["trial"])


def _processes_under(folder: Path) -> list:
    import psutil
    found = []
    for process in psutil.process_iter(["exe"]):
        try:
            if process.info["exe"] and Path(process.info["exe"]).resolve().is_relative_to(folder.resolve()):
                found.append(process)
        except (OSError, psutil.Error):
            pass
    return found


def trial() -> None:
    """The updater's real swap and restart, on both systems: an old copy is replaced by the unpacked
    release zip through the same helper a person's update uses, the old one is kept as ``.previous``,
    and the new app is started again. Needs ``pack`` first. The old copy is the same build, marked by a
    file, since only the swap and the restart are being tried."""
    built, archive = built_app(), RELEASE_FOLDER / release_update.asset_name(VERSION)
    if not archive.is_file():
        raise Stop("run pack first")
    work = Path(tempfile.mkdtemp(prefix="corpus-trial-"))
    installed_folder = work / "installed"
    installed_folder.mkdir()
    try:
        app, marker = _old_copy(built, installed_folder)
        marker.write_text("old\n", encoding="utf-8")
        staged = release_install.stage(archive, work / "stage")
        problem = release_install.self_test(staged, VERSION)
        if problem:
            raise Stop(f"the unpacked release failed its check: {problem}")
        release_install.check_can_replace(app, [])
        release_install.prepare(staged, app)
        note = work / "note.json"
        old = subprocess.run([sys.executable, str(Path(__file__).resolve()), "old-app", str(staged),
                              str(app), str(note)], cwd=work, timeout=180)
        if old.returncode:
            raise Stop("the helper did not start")
        until = time.monotonic() + SWAP_WAIT_S
        while release_install.read_note(note).get("status") in (*release_install.WORKING, None):
            if time.monotonic() > until:
                raise Stop("the swap did not finish")
            time.sleep(1)
        said = release_install.read_note(note)
        print("swap:", said.get("status"), said.get("reason", ""))
        if said.get("status") != "ok":
            raise Stop(f"the swap ended as {said.get('status')}: {said.get('reason')}")
        if marker.exists():
            raise Stop("the old copy is still in place")
        previous = release_install.beside(marker.parent, release_install.BACKUP_SUFFIX) / MARKER
        if not previous.exists():
            raise Stop(f"the old copy was not kept as {previous.parent.name}")
        until = time.monotonic() + RELAUNCH_WAIT_S
        running = []
        while not running and time.monotonic() < until:
            running = _processes_under(installed_folder)
            time.sleep(2)
        if not running:
            raise Stop("the new app was not started again")
        print(f"restart: the new app is running ({len(running)} processes)")
        for process in running:
            try:
                process.kill()
            except Exception:
                pass
    finally:
        try:
            for process in _processes_under(installed_folder):
                process.kill()
        except Exception:
            pass
        shutil.rmtree(work, ignore_errors=True)


def main(argv: list[str]) -> int:
    try:
        if argv[1:2] == ["old-app"]:
            _old_app_role(*argv[2:5])
        elif argv[1:2] == ["check-built"]:
            check_built()
        elif argv[1:2] == ["pack"]:
            pack()
        elif argv[1:2] == ["trial"]:
            trial()
        else:
            print(__doc__)
            return 2
    except (Stop, release_install.UpdateError) as why:
        print(f"FAILED: {why}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
