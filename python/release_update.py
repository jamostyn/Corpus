"""Finding and fetching a newer release of the packaged app.

Releases are published on the public GitHub repository; the app asks GitHub's public API for the
newest one (no sign-in). This file only finds, downloads and checks: putting the download in place of
the running app is release_install.py. Network access is passed in as functions, so tests use made-up
release data.
"""
from __future__ import annotations

import hashlib
import json
import platform
import re
import time
import urllib.error
from dataclasses import dataclass
from pathlib import Path

import certificates
import github_web
from _version import __version__
from app_platform import IS_MAC, IS_WIN, UpdateError

REPO = "jamostyn/corpus"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECKSUM_SUFFIX = ".sha256"
TIMEOUT_S = 20                 # a slow connection gets this long per request
MAX_BYTES = 500 * 1024 * 1024  # several times a real build; refuses a runaway download
MAX_TEXT_BYTES = 2 * 1024 * 1024   # GitHub's answer about a release, or a checksum file
MAX_NEWS_LINES = 60
CHECK_EVERY_S = 24 * 3600      # the quiet check runs at most once a day
CLOCK_SLACK_S = 60             # a stamp further in the future means the clock was set back
NO_NETWORK = "Couldn't reach the update server. Check your internet connection and try again."
NOT_CONFIRMED = ("Corpus couldn't confirm it was talking to GitHub, so it sent nothing. Check this computer's date "
                 "and time. A public Wi-Fi sign-in page or security software can also cause this.")


@dataclass(frozen=True)
class Release:
    version: str
    news: list[str]
    asset_name: str
    asset_url: str
    asset_size: int


# ---------- versions ----------

def parse_version(text: str) -> tuple[int, int, int]:
    """'v0.5.0' or '0.5.0' -> (0, 5, 0). ValueError for anything else (a beta tag, say)."""
    found = re.fullmatch(r"v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})", str(text).strip())
    if not found:
        raise ValueError(f"not a version number: {text!r}")
    return tuple(int(part) for part in found.groups())  # type: ignore[return-value]


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current.removesuffix("-dev"))


# ---------- which file ----------

def asset_name(version: str, is_mac: bool = IS_MAC, is_win: bool = IS_WIN,
               machine: str | None = None) -> str:
    """The release file for this computer, or UpdateError when there is none. The names are those of
    the releases people already have; the release builds use these too."""
    if is_win:
        return f"Corpus-v{version}-windows.zip"
    if is_mac:
        if (machine or platform.machine()) == "arm64":
            return f"Corpus-v{version}.zip"
        raise UpdateError("Corpus is only built for Macs with an Apple chip, so this Mac can't "
                          "update itself.")
    raise UpdateError("Corpus can only update itself on Windows and on Macs with an Apple chip.")


def asset_address(version: str, name: str) -> str:
    """The one address a release file can have. Never taken from GitHub's answer."""
    return f"https://github.com/{REPO}/releases/download/v{version}/{name}"


def release_from_api(data: dict, current: str = __version__, name_for=asset_name) -> Release | None:
    """Read GitHub's answer for its newest release. None when this copy is already as new;
    UpdateError when the release lacks what this computer needs."""
    try:
        version = ".".join(map(str, parse_version(data["tag_name"])))
        if not is_newer(version, current):
            return None
        wanted = name_for(version)
        assets = {a["name"]: a for a in data["assets"]}
        size = int(assets[wanted]["size"])
        checksum_there = wanted + CHECKSUM_SUFFIX in assets
        news = _news(data.get("body") or "")
    except (KeyError, TypeError, ValueError, AttributeError):
        checksum_there = False
    if not checksum_there:
        raise UpdateError("The newest release on GitHub is missing a file this computer needs, so it "
                          "can't be installed from here.")
    return Release(version, news, wanted, asset_address(version, wanted), size)


def _news(body: str) -> list[str]:
    """Release notes as plain lines: headings and bullets lose their marks, and a bullet that was
    wrapped over several lines becomes one line again."""
    lines: list[str] = []
    may_join = False
    for raw in body.splitlines():
        text = raw.strip()
        starts = re.match(r"(?:[-*+]\s+|#+\s*)", text)
        plain = re.sub(r"\*\*|`", "", text[starts.end():] if starts else text)
        if plain and may_join and not starts:
            lines[-1] += " " + plain
        elif plain:
            lines.append(plain)
        may_join = bool(plain) and not text.startswith("#")
    return lines[:MAX_NEWS_LINES] or ["Small changes"]


# ---------- talking to GitHub ----------

def _open(url: str):
    try:
        return github_web.open_url(url, TIMEOUT_S)
    except github_web.UnsafeAddress:
        raise UpdateError("The update points somewhere that isn't GitHub, so it was refused.") from None


def _unreachable(exc: Exception) -> UpdateError:
    return UpdateError(NOT_CONFIRMED if certificates.is_refusal(exc) else NO_NETWORK)


def get_json(url: str) -> dict | None:
    """GitHub's answer as data; None when it says there is nothing there (no release yet)."""
    try:
        with _open(url) as reply:
            return json.loads(reply.read(MAX_TEXT_BYTES))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise UpdateError(NO_NETWORK) from None
    except (OSError, ValueError) as exc:   # no network, a timeout, a bad certificate, a broken answer
        raise _unreachable(exc) from None


def get_text(url: str) -> str:
    try:
        with _open(url) as reply:
            return reply.read(MAX_TEXT_BYTES).decode("utf-8", "replace")
    except (OSError, ValueError) as exc:
        raise _unreachable(exc) from None


def newer_release(fetch=None, current: str = __version__, name_for=asset_name) -> Release | None:
    """The newest published release when it is newer than this copy, else None."""
    data = (fetch or get_json)(API_LATEST)
    return None if data is None else release_from_api(data, current, name_for)


# ---------- download and check ----------

def parse_checksum(text: str, name: str) -> str:
    """The SHA-256 in a '<hash>  <file name>' line for exactly this file."""
    words = text.split()
    if len(words) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", words[0]) or words[1].lstrip("*") != name:
        raise UpdateError("The checksum published with the update is unreadable, so the update was "
                          "refused.")
    return words[0].lower()


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_exactly(path: Path, size: int, sha256: str) -> bool:
    return path.is_file() and path.stat().st_size == size and sha256_of(path) == sha256


def download(release: Release, folder: Path, progress=lambda done, total: None,
             get=None, opener=None) -> Path:
    """Fetch the release file into ``folder`` and check it against the published size and SHA-256.
    -> the file's path. A file that isn't exactly right is deleted."""
    get, opener = get or get_text, opener or _open
    expected = parse_checksum(get(release.asset_url + CHECKSUM_SUFFIX), release.asset_name)
    if not 0 < release.asset_size <= MAX_BYTES:
        raise UpdateError("The update has an unexpected size, so it was refused.")
    target = folder / release.asset_name
    if _is_exactly(target, release.asset_size, expected):
        return target   # fetched earlier; the person hadn't restarted yet
    try:
        folder.mkdir(parents=True, exist_ok=True)
        out = open(target, "wb")
    except OSError as exc:
        raise UpdateError(f"The update couldn't be saved on this computer ({exc}).") from None
    received = 0
    try:
        with out, opener(release.asset_url) as reply:
            while received <= release.asset_size:   # more than published: refused below
                try:
                    block = reply.read(1 << 18)
                except (OSError, ValueError):
                    raise UpdateError(NO_NETWORK) from None
                if not block:
                    break
                received += len(block)
                out.write(block)
                progress(min(received, release.asset_size), release.asset_size)
        good = received == release.asset_size and _is_exactly(target, release.asset_size, expected)
    except UpdateError:
        target.unlink(missing_ok=True)
        raise
    except urllib.error.URLError as exc:
        target.unlink(missing_ok=True)
        raise _unreachable(exc) from None
    except OSError as exc:   # a full disk
        target.unlink(missing_ok=True)
        raise UpdateError(f"The update couldn't be saved on this computer ({exc}).") from None
    if not good:
        target.unlink(missing_ok=True)
        raise UpdateError("The downloaded update doesn't match its published checksum, so it was "
                          "thrown away. Try again later.")
    return target


# ---------- once a day ----------
#
# One small file remembers when GitHub last answered and which newer version it named, so that a
# version put off with "Later" is offered again at the next start without asking GitHub again.

def check_is_due(stamp: Path, now: float | None = None) -> bool:
    """False when GitHub already answered within the last day."""
    now = time.time() if now is None else now
    try:
        last = float(json.loads(stamp.read_text(encoding="utf-8"))["last"])
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return now - last >= CHECK_EVERY_S or last > now + CLOCK_SLACK_S


def record_check(stamp: Path, found: Release | None, now: float | None = None) -> None:
    content = {"last": time.time() if now is None else now}
    if found:
        content["found"] = {"version": found.version, "news": found.news, "size": found.asset_size}
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps(content), encoding="utf-8")
    except OSError:
        pass  # worst case the next start asks again


def remembered(stamp: Path, current: str = __version__, name_for=None) -> Release | None:
    """The newer version found by an earlier check, if it is still newer than this copy. The address
    is worked out again, never read from the file."""
    try:
        found = json.loads(stamp.read_text(encoding="utf-8"))["found"]
        version = ".".join(map(str, parse_version(found["version"])))
        if not is_newer(version, current):
            return None
        name = (name_for or asset_name)(version)
        return Release(version, [str(line) for line in found["news"]], name,
                       asset_address(version, name), int(found["size"]))
    except (OSError, ValueError, KeyError, TypeError, UpdateError):
        return None
