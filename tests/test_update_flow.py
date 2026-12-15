"""The updater as the page uses it: python/updates.py, /api/update, the launcher's flags and the
windowless self-test. GitHub, the installed app and the windows are made up."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

_DEV = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_DEV / "python"))
import progress  # noqa: E402
import release_install  # noqa: E402
import release_update  # noqa: E402
import updates  # noqa: E402
from _version import __version__  # noqa: E402
from app_platform import UpdateError  # noqa: E402

RELEASE = release_update.Release("99.0.0", ["Fix a thing"], "Corpus.zip", "https://github.com/x", 10)


@pytest.fixture
def up(tmp_path, monkeypatch):
    """An updater for a made-up installed app; every slow or outside step is a stand-in that works."""
    app = tmp_path / "Apps" / "Corpus.app"
    app.mkdir(parents=True)
    u = updates.Updater(app, tmp_path / "updates")
    u.calls = []
    u.close = lambda: u.calls.append("close")
    monkeypatch.setattr(release_update, "newer_release", lambda: RELEASE)
    monkeypatch.setattr(release_update, "download", lambda r, folder, p: (p(5, 10), folder / "x.zip")[1])
    monkeypatch.setattr(release_install, "stage", lambda archive, folder: folder / "Corpus.app")
    monkeypatch.setattr(release_install, "self_test", lambda app, version: None)
    monkeypatch.setattr(release_install, "prepare", lambda staged, app: u.calls.append("prepare"))
    monkeypatch.setattr(release_install, "start_helper", lambda *a: u.calls.append("helper"))
    monkeypatch.setattr(u, "_end", lambda: u.close())
    progress.reset()
    return u


def settle(u, phase):
    until = time.monotonic() + 5
    while u.phase != phase and time.monotonic() < until:
        time.sleep(0.005)
    assert u.phase == phase, u.state()


def make_ready(u):
    u.check(quiet=False)
    settle(u, "found")
    u.download()
    settle(u, "ready")


def test_each_step_waits_for_a_click(up):
    """Catches downloading or closing without being asked, or closing before the helper is there."""
    up.check(quiet=True)
    settle(up, "found")
    assert up.state()["found"] == {"version": "99.0.0", "news": ["Fix a thing"]}
    assert up.staged is None
    up.download()
    settle(up, "ready")
    assert up.calls == []
    up.restart()
    settle(up, "restarting")
    time.sleep(0.05)
    assert up.calls == ["prepare", "helper", "close"]


def test_a_quiet_check_asks_once_a_day_and_never_complains(up, monkeypatch):
    """Catches an error on screen at every start without a network, and asking GitHub again and again."""
    def offline():
        up.calls.append("asked")
        raise UpdateError("offline")
    monkeypatch.setattr(release_update, "newer_release", offline)
    up.check(quiet=True)
    settle(up, "idle")
    assert up.error is None and up.calls == ["asked"]
    up.check(quiet=False)
    settle(up, "idle")
    assert up.error == "offline"
    monkeypatch.setattr(release_update, "newer_release", lambda: up.calls.append("answered"))
    up.check(quiet=True)
    settle(up, "idle")
    up.check(quiet=True)
    assert up.calls.count("answered") == 1


def test_what_was_found_is_offered_again_at_the_next_start(up, monkeypatch):
    """Catches a version put off with Later staying silent until GitHub may be asked again."""
    monkeypatch.setattr(release_update, "asset_name", lambda version: "Corpus.zip")
    up.check(quiet=True)
    settle(up, "found")
    later = updates.Updater(up.app, up.folder)
    later.start()
    assert later.phase == "found" and later.release.version == "99.0.0"


@pytest.mark.parametrize("part, words", [("download", "checksum"), ("stage", "unpacked")])
def test_a_failed_download_or_unpacking_goes_back_to_the_offer(up, monkeypatch, part, words):
    """Catches the bar stuck at Downloading, or a ready version that isn't."""
    def fail(*args):
        raise UpdateError(words)
    monkeypatch.setattr(release_install if part == "stage" else release_update, part, fail)
    up.check(quiet=False)
    settle(up, "found")
    up.download()
    time.sleep(0.05)
    settle(up, "found")
    assert up.error == words


def test_a_new_version_that_fails_its_check_is_never_ready(up, monkeypatch):
    """Catches offering a restart into a version that doesn't work on this computer."""
    monkeypatch.setattr(release_install, "self_test", lambda app, version: "PDF reading: broken")
    up.check(quiet=False)
    settle(up, "found")
    up.download()
    time.sleep(0.05)
    settle(up, "found")
    assert "PDF reading: broken" in up.error


def test_cancel_stops_the_download_without_an_error(up, monkeypatch):
    """Catches a Cancel that does nothing, or that is shown as a failure."""
    going = threading.Event()

    def slow(release, folder, progressed):
        going.set()
        for _ in range(500):
            progressed(1, 10)
            time.sleep(0.01)
    monkeypatch.setattr(release_update, "download", slow)
    up.check(quiet=False)
    settle(up, "found")
    up.download()
    assert going.wait(5)
    up.cancel()
    settle(up, "found")
    assert up.error is None


def test_restart_is_refused_while_anything_could_be_lost(up):
    """Catches closing in the middle of an import, or over text typed in another window."""
    make_ready(up)
    job = progress.start("Importing papers")
    with pytest.raises(UpdateError, match="Importing papers"):
        up.restart()
    job.finish()
    up.open_windows = lambda: 1
    with pytest.raises(UpdateError, match="own windows"):
        up.restart()
    assert up.phase == "ready" and up.calls == []


def test_closing_waits_for_a_save_in_progress(up, monkeypatch):
    """Catches the program ending while a note is being written, and gives up (app stays open) when a
    save never ends."""
    make_ready(up)
    writes = updates.OpenWrites()
    monkeypatch.setattr(updates, "WRITES", writes)
    started, finish = threading.Event(), threading.Event()

    def saving(environ, start_response):
        started.set()
        finish.wait(5)
        up.calls.append("saved")
        return []
    put = {"REQUEST_METHOD": "PUT", "PATH_INFO": "/api/note/1"}
    threading.Thread(target=writes.counted(saving), args=(put, None), daemon=True).start()
    assert started.wait(5)
    monkeypatch.setattr(updates, "SAVE_PATIENCE_S", 0.05)
    up.restart()
    time.sleep(0.2)
    settle(up, "ready")
    assert "still saving" in up.error and up.calls == []
    monkeypatch.setattr(updates, "SAVE_PATIENCE_S", 5)
    up.restart()
    time.sleep(0.05)
    assert up.calls == []
    finish.set()
    settle(up, "restarting")
    time.sleep(0.05)
    assert up.calls == ["saved", "prepare", "helper", "close"]


def test_a_helper_that_cannot_start_leaves_the_app_open(up, monkeypatch):
    """Catches the app closing with nobody there to open it again."""
    make_ready(up)

    def fail(*args):
        raise UpdateError("The update couldn't be started. Nothing was changed.")
    monkeypatch.setattr(release_install, "start_helper", fail)
    up.restart()
    time.sleep(0.05)
    settle(up, "ready")
    assert "couldn't be started" in up.error and "close" not in up.calls


def test_from_source_there_is_nothing_to_update(client):
    """Catches a source copy offering to replace itself, or asking GitHub."""
    state = client.get("/api/update").get_json()
    assert state["supported"] is False and "runs from source" in state["why_not"]
    assert client.post("/api/update/check", json={"quiet": True}).status_code == 200
    for action in ("check", "download", "restart"):
        r = client.post(f"/api/update/{action}", json={})
        assert r.status_code == 409 and r.get_json()["description"], action


def test_another_web_page_cannot_start_an_update(client):
    """Catches any site open in the person's browser being able to close Corpus."""
    r = client.post("/api/update/restart", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert client.post("/api/update/dismiss", headers={"Origin": "http://localhost"}).status_code == 200


# ---------- the program's own flags ----------

def test_the_self_test_passes_here_and_touches_nothing_of_the_persons(tmp_path):
    """Catches a self-test that fails on a sound copy (no update would ever go in), that opens the app
    instead, or that reads or writes the real home folder."""
    home = tmp_path / "home"
    home.mkdir()
    report = tmp_path / "report.txt"
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home),
           "CORPUS_CONFIG_PATH": str(home / "real" / "config.json"), "PYTHONDONTWRITEBYTECODE": "1",
           "TMPDIR": str(tmp_path)}
    done = subprocess.run([sys.executable, "-B", str(_DEV / "launcher.py"), "--self-test", str(report)],
                          env=env, capture_output=True, text=True, timeout=60)
    assert report.read_text(encoding="utf-8").strip() == f"OK {__version__}", done.stderr
    assert done.returncode == 0
    assert list(home.iterdir()) == []


def test_every_updater_module_is_in_the_build():
    """Catches a built app whose helper or self-test is missing: the launcher imports them only behind a
    flag, and the build must be told."""
    spec = (_DEV / "pyinstaller_corpus.spec").read_text(encoding="utf-8")
    for name in ("app_selftest", "release_install", "release_update", "github_web", "app_platform",
                 "open_writes", "updates", "updates_api"):
        assert f"'{name}'" in spec, name


def test_the_bar_takes_its_room_from_the_page_and_wraps():
    """Catches the bar covering the page, pushing the window's bottom out of sight, or cutting off its
    buttons in a narrow window."""
    css = (_DEV / "src" / "styles.css").read_text(encoding="utf-8")
    bar = re.search(r"^\.update-bar \{(.*?)\}", css, re.S | re.M).group(1)
    assert "flex-wrap: wrap" in bar and "position" not in bar
    body = re.search(r"^body \{(.*?)\}", css, re.S | re.M).group(1)
    assert "flex-direction: column" in body
    assert re.search(r"^body > \.layout \{ flex-shrink: 1", css, re.M)
