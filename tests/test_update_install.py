"""Replacing the app (python/release_install.py), step by step and with every step failing, on made-up
apps: small folders in a temporary place. No window, no network, nothing installed."""
from __future__ import annotations

import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

_DEV = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_DEV / "python"))
import app_platform  # noqa: E402
import release_install as ri  # noqa: E402
from app_platform import UpdateError  # noqa: E402

needs_mac = pytest.mark.skipif(sys.platform != "darwin", reason="uses the Mac's own tools")


@pytest.fixture(params=[pytest.param("mac", marks=needs_mac), "windows"])
def system(request, monkeypatch):
    """Both layouts: one ``.app``, or ``Corpus.exe`` with ``_internal`` beside it."""
    monkeypatch.setattr(app_platform, "IS_MAC", request.param == "mac")
    monkeypatch.setattr(app_platform, "IS_WIN", request.param == "windows")
    return request.param


def make_app(system, folder, text):
    """-> an app as app_location() names it, every part marked with ``text``."""
    if system == "mac":
        app = folder / "Corpus.app"
        files = [app / "Contents/MacOS/Corpus", app / "Contents/Resources/data.txt"]
    else:
        app = folder / "Corpus.exe"
        files = [app, folder / "_internal/data.txt"]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return app


def content(app):
    """What each part of the installed app says: {"old"}, {"new"}; a mixture or a gap is a disaster."""
    parts = [p for installed, _ in app_platform.swap_pairs(app, app)
             for p in ([installed] if installed.is_file() else sorted(installed.rglob("*")) or [installed])]
    return {p.read_text(encoding="utf-8") if p.is_file() else "gone" for p in parts if not p.is_dir() or p in
            [i for i, _ in app_platform.swap_pairs(app, app)]}


@pytest.fixture
def ready(system, tmp_path):
    """The installed old app with the new one copied beside it."""
    app = make_app(system, tmp_path / "Apps", "old")
    ri.prepare(make_app(system, tmp_path / "staged", "new"), app)
    return app


# ---------- the swap ----------

def test_a_working_new_version_goes_in_and_the_old_one_is_kept(ready):
    """Catches the new version not arriving, the way back being lost, or copies left lying about."""
    assert ri.swap(ready, lambda app: None) == ("ok", "")
    assert content(ready) == {"new"}
    for installed, _ in app_platform.swap_pairs(ready, ready):
        assert ri.beside(installed, ".previous").exists()
        assert not ri.beside(installed, ".new").exists()


def test_other_files_in_the_apps_folder_stay(ready):
    """Catches replacing the whole Windows folder: someone may keep their library next to Corpus.exe,
    and it would go with the old version."""
    own = ready.parent / "my library" / "papers" / "a.pdf"
    own.parent.mkdir(parents=True)
    own.write_text("mine")
    assert ri.swap(ready, lambda app: None)[0] == "ok"
    assert own.read_text() == "mine"


def broken_check(app):
    raise RuntimeError("checker crashed")


@pytest.mark.parametrize("check", [lambda app: "it stopped with code 3", broken_check])
def test_a_new_version_that_fails_its_check_is_undone(ready, check):
    """Catches a broken update staying in place, also when the check itself breaks."""
    status, reason = ri.swap(ready, check)
    assert status == "rolled_back" and reason
    assert content(ready) == {"old"}


@pytest.mark.parametrize("check", [lambda app: None, lambda app: "broken"])
def test_whichever_move_fails_one_whole_version_is_in_place(ready, monkeypatch, check):
    """Catches half an app: every rename of the swap and of the way back fails once, in turn, and what is
    installed must be all old or all new, and what is reported must be true."""
    real = app_platform.rename
    pairs = app_platform.swap_pairs(ready, ready)

    def reset():
        for installed, _ in pairs:
            for suffix in ("", ".new", ".previous"):
                ri.remove(ri.beside(installed, suffix))
        make_app("mac" if app_platform.IS_MAC else "windows", ready.parent, "old")
        ri.prepare(make_app("mac" if app_platform.IS_MAC else "windows", ready.parent.parent / "staged", "new"), ready)

    failing, seen = 0, set()
    while True:
        failing += 1
        count = 0

        def rename(source, target, *rest):
            nonlocal count
            count += 1
            if count == failing:
                raise PermissionError("in use")
            real(source, target)
        reset()
        monkeypatch.setattr(app_platform, "rename", rename)
        status, _ = ri.swap(ready, check)
        monkeypatch.setattr(app_platform, "rename", real)
        assert content(ready) == ({"new"} if status in ("ok", "stuck") else {"old"}), (failing, status)
        seen.add(status)
        if count < failing:
            break
    assert "failed" in seen


def test_a_missing_copy_changes_nothing(ready):
    """Catches moving the old app away with nothing to put in its place."""
    ri.clean_beside(ready)
    assert ri.swap(ready, lambda app: None)[0] == "failed"
    assert content(ready) == {"old"}


# ---------- before the app closes ----------

def test_a_full_disk_while_copying_changes_nothing(system, tmp_path, monkeypatch):
    """Catches a half-made copy left beside the app, or the app closing for an update that can't work."""
    app = make_app(system, tmp_path / "Apps", "old")
    staged = make_app(system, tmp_path / "staged", "new")

    def half(source, target):
        target.mkdir()
        (target / "part").write_text("x")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(app_platform, "copy_app", half)
    with pytest.raises(UpdateError, match="No space left"):
        ri.prepare(staged, app)
    assert content(app) == {"old"}
    assert not [p for p in app.parent.iterdir() if p.name.endswith(".new")]


def test_where_the_app_cannot_be_replaced_the_person_is_told_what_to_do(system, tmp_path):
    """Catches a confusing failure for an app run straight from Downloads (a Mac runs a read-only copy),
    an app in a folder this account can't change, and a library inside the program, which an update
    would move away."""
    with pytest.raises(UpdateError, match="into Applications"):
        ri.check_can_replace(Path("/private/var/folders/x/AppTranslocation/A/d/Corpus.app"))
    with pytest.raises(UpdateError, match="can't change"):
        ri.check_can_replace(tmp_path / "nowhere" / "Corpus.exe")
    app = make_app(system, tmp_path / "Apps", "old")
    inside = app_platform.swap_pairs(app, app)[0][0] / "my library"
    with pytest.raises(UpdateError, match="inside the Corpus program"):
        ri.check_can_replace(app, [inside])
    ri.check_can_replace(app, [app.parent / "my library"])


def make_zip(path, names):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zipped:
        for name in names:
            zipped.writestr(name, "new")
    return path


def test_only_the_app_itself_is_accepted_from_a_zip(system, tmp_path):
    """Catches a damaged zip, a zip with something else or something extra in it, being installed."""
    inner = (["Corpus.app/Contents/MacOS/Corpus"] if system == "mac"
             else ["Corpus/Corpus.exe", "Corpus/_internal/data.txt"])
    staged = ri.stage(make_zip(tmp_path / "good.zip", inner), tmp_path / "new")
    assert app_platform.app_executable(staged).is_file()
    for names in (["Other.app/x"], [*inner, "extra.txt"], ["Corpus.app/x", "Corpus/y"]):
        with pytest.raises(UpdateError, match="refused"):
            ri.stage(make_zip(tmp_path / "bad.zip", names), tmp_path / "new")
    (tmp_path / "bad.zip").write_text("not a zip")
    with pytest.raises(UpdateError, match="unpacked"):
        ri.stage(tmp_path / "bad.zip", tmp_path / "new")


@needs_mac
def test_a_mac_app_keeps_its_links_and_run_permission(tmp_path):
    """Catches an updated app that no longer opens because unpacking or copying lost what a Mac needs."""
    app = make_app("mac", tmp_path / "made", "#!/bin/sh\nexit 0\n")
    (app / "Contents/MacOS/Corpus").chmod(0o755)
    (app / "Contents/link").symlink_to("MacOS/Corpus")
    archive = tmp_path / "x.zip"
    subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app), str(archive)], check=True)
    staged = ri.stage(archive, tmp_path / "new")
    installed = make_app("mac", tmp_path / "Apps", "old")
    ri.prepare(staged, installed)
    ri.swap(installed, lambda a: None)
    assert (installed / "Contents/link").is_symlink()
    assert os.access(installed / "Contents/MacOS/Corpus", os.X_OK)


# ---------- the new version's own check ----------

@needs_mac
@pytest.mark.parametrize("script, reason", [
    ('echo "OK 0.6.0" > "$2"', None),
    ('echo "OK 0.5.0" > "$2"', "isn't version 0.6.0"),
    ('echo "pages: broken" > "$2"; exit 1', "pages: broken"),
    ("exit 4", "code 4"), ("exit 0", "isn't version"), (None, "didn't start")])
def test_the_new_versions_own_check_decides(tmp_path, script, reason):
    """Catches installing a build that can't start, reports a problem, says nothing, or is another version
    than the release promised (which would be offered again for ever)."""
    app = tmp_path / "Corpus.app"
    if script:
        make_app("mac", tmp_path, f"#!/bin/sh\n{script}\n")
        (app / "Contents/MacOS/Corpus").chmod(0o755)
    said = ri.self_test(app, "0.6.0")
    assert said is None if reason is None else reason in said


# ---------- the helper ----------

@pytest.fixture
def helper(ready, tmp_path):
    note = tmp_path / "updates" / "note.json"
    ri.write_note(note, status="pending", version="0.6.0", news=["Fix a thing"])
    opened = []

    def run(check=lambda app, version: None, closed=True):
        return ri.helper_main(["--target", str(ready), "--wait-pid", "123", "--note", str(note)],
                              relaunch=opened.append, wait=lambda pid, timeout: closed, check=check)
    run.app, run.note, run.opened = ready, note, opened
    return run


def test_after_the_app_closes_the_new_version_goes_in_and_opens(helper):
    """Catches the update not happening, the app not coming back, or no word about it."""
    assert helper() == 0
    assert content(helper.app) == {"new"} and helper.opened == [helper.app]
    note = ri.take_note(helper.note, "0.6.0")
    assert note == {"ok": True, "text": "Updated to version 0.6.0.", "news": ["Fix a thing"]}
    assert ri.take_note(helper.note, "0.6.0") is None, "shown once"


def test_after_a_failed_check_the_old_version_opens_and_says_why(helper):
    """Catches the person left with a broken app or without an explanation."""
    assert helper(check=lambda app, version: "pages: broken") == 1
    assert content(helper.app) == {"old"} and helper.opened == [helper.app]
    text = ri.take_note(helper.note, "0.5.0")["text"]
    assert "didn't work and was undone" in text and "still on version 0.5.0" in text and "pages: broken" in text


def test_nothing_moves_while_the_old_app_is_open(helper):
    """Catches replacing files under a running app, where unsaved work could be lost."""
    assert helper(closed=False) == 1
    assert content(helper.app) == {"old"} and helper.opened == []
    assert "nothing was changed" in ri.take_note(helper.note, "0.5.0")["text"]


def test_the_app_comes_back_whatever_breaks_in_the_helper(helper, monkeypatch):
    """Catches a programming error in the swap leaving the person with no window and no word."""
    monkeypatch.setattr(ri, "swap", lambda *a: 1 / 0)
    assert helper() == 1
    assert helper.opened == [helper.app]
    assert "ZeroDivisionError" in ri.take_note(helper.note, "0.5.0")["text"]


class FakeProcess:
    def __init__(self, ended=None):
        self.ended, self.killed = ended, False

    def poll(self):
        return self.ended

    def kill(self):
        self.killed = True


def test_the_app_only_closes_once_the_helper_is_there(system, tmp_path):
    """Catches closing for a helper that was blocked or died: the app would just vanish. Also catches the
    helper working in the app's own folder, which Windows then refuses to move."""
    app, staged = tmp_path / "Corpus.app", make_app(system, tmp_path / "staged", "new")
    note = tmp_path / "updates" / "note.json"

    def blocked(*args, **kwargs):
        raise PermissionError("blocked")
    silent = FakeProcess()
    for start in (blocked, lambda *a, **k: FakeProcess(ended=1), lambda *a, **k: silent):
        with pytest.raises(UpdateError, match="Nothing was changed"):
            ri.start_helper(staged, app, note, "0.6.0", [], start=start, patience_s=0.2)
        assert not note.exists()
    assert silent.killed, "a late helper must not swap behind the app's back"

    def good(command, cwd, **kwargs):
        assert Path(cwd) == note.parent
        assert command[0] == str(app_platform.app_executable(staged))
        ri.write_note(note, status="waiting", version="0.6.0", helper=1)
        return FakeProcess()
    ri.start_helper(staged, app, note, "0.6.0", [], start=good, patience_s=0.2)


def test_opening_the_app_during_the_swap_is_noticed_but_never_for_ever(tmp_path):
    """Catches someone opening Corpus in the seconds its files are being replaced, and the opposite: a
    helper that died keeping the app from ever opening."""
    note = tmp_path / "note.json"
    assert not ri.helper_is_working(note)
    ri.write_note(note, status="waiting", version="0.6.0", helper=os.getpid())
    assert ri.helper_is_working(note)
    ri.write_note(note, status="ok", version="0.6.0", helper=os.getpid())
    assert not ri.helper_is_working(note)
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    ri.write_note(note, status="waiting", version="0.6.0", helper=gone.pid)
    assert not ri.helper_is_working(note)
    note.write_text(f'{{"status": "waiting", "at": {time.time() - ri.HELPER_LIFETIME_S - 1}, "helper": {os.getpid()}}}')
    assert not ri.helper_is_working(note)
    note.write_text("{broken")
    assert not ri.helper_is_working(note)
    assert ri.take_note(note, "0.5.0") is None


@needs_mac
@pytest.mark.parametrize("works_in_place", [True, False])
def test_the_whole_exchange_with_real_programs(tmp_path, monkeypatch, works_in_place):
    """Catches the pieces working alone but not together: a real helper process, started from the unpacked
    new version, waits for a real old program to quit, swaps, runs the new version's check in its final
    place, and opens what is there. (Opening is a stand-in: it writes down what it was given.)"""
    installed = make_app("mac", tmp_path / "Apps", "old")
    opened = tmp_path / "opened.txt"
    fails = "" if works_in_place else f'case "$0" in "{installed}"*) echo broken > "$2"; exit 1;; esac'
    python = (f"import sys; from pathlib import Path; sys.path.insert(0, {str(_DEV / 'python')!r}); "
              f"import release_install as r; "
              f"sys.exit(r.helper_main(sys.argv[1:], relaunch=lambda a: Path({str(opened)!r}).write_text(str(a))))")
    script = (f'#!/bin/sh\nif [ "$1" = --self-test ]; then {fails or ":"}\necho "OK 0.6.0" > "$2"; exit 0; fi\n'
              f'shift; exec "{sys.executable}" -B -c "{python}" "$@"\n')
    staged = make_app("mac", tmp_path / "staged", script)
    (staged / "Contents/MacOS/Corpus").chmod(0o755)
    assert ri.self_test(staged, "0.6.0") is None
    ri.prepare(staged, installed)

    old_app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    note = tmp_path / "updates" / "note.json"
    with monkeypatch.context() as patch:
        patch.setattr(ri.os, "getpid", lambda: old_app.pid)
        ri.start_helper(staged, installed, note, "0.6.0", ["Fix a thing"], patience_s=20)
    time.sleep(0.5)
    assert content(installed) == {"old"}, "nothing moves while the old app runs"
    old_app.kill()
    old_app.wait()
    until = time.monotonic() + 20
    while not opened.exists() and time.monotonic() < until:
        time.sleep(0.05)
    assert opened.read_text() == str(installed)
    program = (installed / "Contents/MacOS/Corpus").read_text()
    assert (program != "old") == works_in_place
    assert ri.take_note(note, "0.5.0")["ok"] == works_in_place


def test_the_helper_needs_none_of_the_app():
    """Catches the helper loading the server, and with it the person's settings, while it swaps."""
    code = ("import sys; import release_install; "
            "print([m for m in ('server', 'flask', 'config_api', '_paths', 'keyring') if m in sys.modules])")
    done = subprocess.run([sys.executable, "-B", "-c", code], cwd=_DEV / "python", capture_output=True, text=True)
    assert done.stdout.strip() == "[]", done.stderr
