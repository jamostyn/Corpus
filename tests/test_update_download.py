"""Finding, downloading and checking a newer release (python/release_update.py, github_web.py), with
made-up release data. Nothing here uses the network."""
from __future__ import annotations

import hashlib
import io
import sys
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
import github_web  # noqa: E402
import release_update as ru  # noqa: E402
from app_platform import UpdateError  # noqa: E402

DATA = b"pretend program" * 1000
NAME = "Corpus-v0.6.0.zip"


def mac_name(version):
    return ru.asset_name(version, is_mac=True, is_win=False, machine="arm64")


def answer(tag="v0.6.0", body="- Fix a thing\n- Add a thing", names=(NAME, NAME + ".sha256"), size=len(DATA)):
    return {"tag_name": tag, "body": body,
            "assets": [{"name": n, "size": size, "browser_download_url": "https://evil.example/x"} for n in names]}


def found(**kwargs):
    return ru.release_from_api(answer(**kwargs), "0.5.0", mac_name)


# ---------- which version, which file ----------

def test_versions_compare_as_numbers():
    """Catches 0.10.0 looking older than 0.9.0, the same version being offered again, and a beta tag
    being taken for a release."""
    assert ru.is_newer("0.10.0", "0.9.0")
    assert not ru.is_newer("0.5.0", "0.5.0")
    assert not ru.is_newer("0.4.9", "0.5.0")
    assert ru.is_newer("0.5.1", "0.5.0-dev")
    with pytest.raises(ValueError):
        ru.parse_version("v1.0.0-beta")


def test_each_system_gets_its_own_file_under_the_names_releases_have():
    """Catches a Mac downloading the Windows app, an Intel Mac being offered a build that can't run
    there, and the updater asking for names the releases don't use (README.md names them)."""
    assert mac_name("0.4.5") == "Corpus-v0.4.5.zip"
    assert ru.asset_name("0.4.2", is_mac=False, is_win=True) == "Corpus-v0.4.2-windows.zip"
    with pytest.raises(UpdateError, match="Apple chip"):
        ru.asset_name("0.4.5", is_mac=True, is_win=False, machine="x86_64")
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    for name in (mac_name("<version>"), ru.asset_name("<version>", is_mac=False, is_win=True)):
        assert name in readme


def test_the_download_address_is_never_taken_from_the_answer():
    """Catches trusting whatever address the release data carries."""
    assert found().asset_url == "https://github.com/jamostyn/corpus/releases/download/v0.6.0/" + NAME


def test_a_release_without_this_systems_files_is_refused_only_when_it_is_newer():
    """Catches a crash when a file or its checksum is missing, and an error about an old release (0.4.5
    has no checksums) shown to someone who already has something newer."""
    for names in [(NAME,), (NAME + ".sha256",), ()]:
        with pytest.raises(UpdateError, match="missing a file"):
            found(names=names)
    assert ru.release_from_api(answer(tag="v0.5.0", names=()), "0.5.0", mac_name) is None
    for broken in ({}, {"tag_name": "nightly"}, [], {"tag_name": "v9.0.0", "assets": None}):
        with pytest.raises(UpdateError):
            ru.release_from_api(broken, "0.5.0", mac_name)


def test_release_notes_become_plain_lines():
    """Catches raw markdown on screen, and a bullet wrapped in the changelog read as two."""
    body = "## Changes\n\n- **Edit details** corrects a\n  paper's details.\n- `Scan` is faster.\n"
    assert found(body=body).news == ["Changes", "Edit details corrects a paper's details.", "Scan is faster."]


# ---------- addresses ----------

@pytest.mark.parametrize("url", [
    "http://github.com/x", "https://evilgithub.com/x", "https://github.com.evil.example/x",
    "https://github.com" + "@evil.example/x", "https://github.com:8443/x", "https://github.com:bad/x",
    "https://objects.githubusercontent.com/x", "file:///etc/hosts", "https://github.com/a b"])
def test_only_githubs_own_addresses_are_contacted(url, monkeypatch):
    """Catches a look-alike host, another port, a user name in the address, or plain http."""
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: pytest.fail("something was sent"))
    with pytest.raises(github_web.UnsafeAddress):
        github_web.open_url(url, 1)
    with pytest.raises(UpdateError, match="isn't GitHub"):
        ru.get_json(url)


def test_a_redirect_may_only_lead_to_githubs_file_servers():
    """Catches a redirect being followed unchecked."""
    follow = github_web.CheckedRedirects()
    request = urllib.request.Request("https://github.com/a")
    good = follow.redirect_request(request, None, 302, "", {}, "https://release-assets.githubusercontent.com/b")
    assert good.full_url.endswith("/b")
    for bad in ("https://evil.example/b", "http://github.com/b", "https://fakegithubusercontent.com/b"):
        with pytest.raises(github_web.UnsafeAddress):
            follow.redirect_request(request, None, 302, "", {}, bad)


def test_no_network_is_a_plain_message():
    """Catches a traceback when offline. The test guard refuses the connection, as a missing network does."""
    with pytest.raises(UpdateError, match="internet connection"):
        ru.get_json(ru.API_LATEST)


# ---------- download ----------

class Reply(io.BytesIO):
    """Serves its bytes, then breaks off if told to."""
    def __init__(self, data, breaks=False):
        super().__init__(data)
        self.breaks = breaks

    def read(self, n=-1):
        block = super().read(n)
        if self.breaks and not block:
            raise ConnectionResetError("gone")
        return block


def fetch(folder, served=DATA, sums=None, breaks=False, **kwargs):
    folder = folder / "download"
    sums = f"{hashlib.sha256(DATA).hexdigest()}  {NAME}\n" if sums is None else sums
    return ru.download(found(), folder, get=lambda url: sums, opener=lambda url: Reply(served, breaks), **kwargs)


def test_a_good_download_is_kept_and_not_fetched_twice(tmp_path):
    """Catches a correct file being rejected, and the whole app being fetched again because the person
    hadn't restarted yet."""
    seen = []
    path = fetch(tmp_path, progress=lambda done, total: seen.append((done, total)))
    assert path.read_bytes() == DATA and seen[-1] == (len(DATA), len(DATA))
    again = ru.download(found(), tmp_path / "download", get=lambda url: f"{hashlib.sha256(DATA).hexdigest()}  {NAME}",
                        opener=lambda url: pytest.fail("fetched again"))
    assert again == path


@pytest.mark.parametrize("served", [b"X" * len(DATA), DATA[:-5], DATA + b"extra", b""],
                         ids=["changed", "shorter", "longer", "empty"])
def test_a_changed_or_cut_short_download_is_thrown_away(tmp_path, served):
    """Catches a damaged or swapped file (same size, shorter, longer, empty) being installed or left."""
    with pytest.raises(UpdateError, match="checksum"):
        fetch(tmp_path, served)
    assert list((tmp_path / "download").iterdir()) == []


def test_a_connection_lost_halfway_leaves_nothing(tmp_path):
    """Catches half a file staying behind, or the break being shown as a damaged update."""
    with pytest.raises(UpdateError, match="internet connection"):
        fetch(tmp_path, DATA[:500], breaks=True)
    assert list((tmp_path / "download").iterdir()) == []


def test_a_full_disk_is_named_as_such(tmp_path, monkeypatch):
    """Catches a full disk reported as a network problem, and the partial file left on it."""
    class FullDisk(io.BytesIO):
        def write(self, data):
            raise OSError(28, "No space left on device")

    def opening(path, mode):
        Path(path).touch()
        return FullDisk()
    monkeypatch.setattr(ru, "open", opening, raising=False)
    with pytest.raises(UpdateError, match="No space left"):
        fetch(tmp_path)
    assert list((tmp_path / "download").iterdir()) == []


@pytest.mark.parametrize("sums", ["", "not-a-hash  " + NAME, "a" * 64, "a" * 64 + "  Corpus-v0.5.9.zip"])
def test_an_unusable_checksum_refuses_the_update(tmp_path, sums):
    """Catches installing without a checksum, or with the one of another file."""
    with pytest.raises(UpdateError, match="unreadable"):
        fetch(tmp_path, sums=sums)


def test_an_absurd_size_is_refused_before_downloading(tmp_path):
    """Catches a runaway download filling the disk."""
    huge = found(size=ru.MAX_BYTES + 1)
    with pytest.raises(UpdateError, match="unexpected size"):
        ru.download(huge, tmp_path, get=lambda url: "a" * 64 + "  " + NAME,
                    opener=lambda url: pytest.fail("downloaded"))


# ---------- once a day ----------

def test_github_is_asked_at_most_once_a_day_and_the_answer_is_remembered(tmp_path):
    """Catches a question to GitHub at every start, never asking again (a clock set back, a damaged
    file), and a version put off with Later forgotten until the next day."""
    stamp = tmp_path / "updates" / "check.json"
    assert ru.check_is_due(stamp, 1000)
    ru.record_check(stamp, found(), 1000)
    assert not ru.check_is_due(stamp, 1000 + ru.CHECK_EVERY_S - 1)
    assert ru.check_is_due(stamp, 1000 + ru.CHECK_EVERY_S)
    assert ru.check_is_due(stamp, 1000 - 3600)
    assert ru.remembered(stamp, "0.5.0", mac_name) == found()
    assert ru.remembered(stamp, "0.6.0", mac_name) is None, "it has been installed since"
    stamp.write_text("garbage", encoding="utf-8")
    assert ru.check_is_due(stamp, 5000)
    assert ru.remembered(stamp, "0.5.0", mac_name) is None
