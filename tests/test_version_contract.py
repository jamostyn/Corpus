"""`python/_version.py` is the single source of truth for the version.

Four consumers read it, and they must never disagree:
  * `config_api.get_version`  -> GET /api/version (nothing displays it yet)
  * `_api_http.corpus_user_agent` -> the User-Agent sent to every API
  * `scripts/release_steps.py` -> names the release zip Corpus-v<v>.zip (via release_update.asset_name)
  * `release.yml`             -> refuses a tag that is not v<version>
  * `pyinstaller_corpus.spec` -> stamps the .app bundle

A drift between them means a user's "About" string, their .app, and the
zip filename disagree about what they are running — which is the exact
question the dev/ship split exists to answer.
"""
from __future__ import annotations

import re
from pathlib import Path

_DEV_ROOT = Path(__file__).resolve().parent.parent
_VERSION_PY = _DEV_ROOT / "python" / "_version.py"


def test_version_endpoint_returns_the_module_version(client, corpus_dir):
    """Catches: /api/version returning a hard-coded string, or being
    wired to something other than _version.__version__.

    Also catches the route being dropped outright — the route list in
    test_server_boot.py did not include /api/version, so before this
    test it could have vanished unnoticed."""
    from _version import __version__
    r = client.get("/api/version")
    assert r.status_code == 200
    assert r.get_json() == {"version": __version__}


def test_version_module_is_trivially_parseable():
    """Catches: adding imports or logic to _version.py.

    scripts/release_steps.py, release.yml and pyinstaller_corpus.spec all read this file with
    `exec()` on its raw text, WITHOUT the package importable. Any
    import statement added here breaks the build with a confusing
    traceback far from the cause."""
    text = _VERSION_PY.read_text(encoding="utf-8")
    code = [ln for ln in text.splitlines()
            if ln.strip() and not ln.strip().startswith("#")]
    # Strip the module docstring (leading/trailing triple-quoted block).
    body = "\n".join(code)
    body = re.sub(r'^\s*""".*?"""\s*', "", body, flags=re.S)
    statements = [ln for ln in body.splitlines() if ln.strip()]
    assert len(statements) == 1, (
        f"_version.py should hold exactly one assignment; got: {statements}")
    assert statements[0].startswith("__version__"), statements[0]


def test_the_release_files_are_named_by_the_one_version():
    """Catches the build naming its files from anything but _version.py: the app that updates
    looks for exactly Corpus-v<version>.zip and Corpus-v<version>-windows.zip."""
    import release_update
    from _version import __version__
    assert release_update.asset_name(__version__, is_mac=True, is_win=False, machine="arm64") == f"Corpus-v{__version__}.zip"
    assert release_update.asset_name(__version__, is_mac=False, is_win=True) == f"Corpus-v{__version__}-windows.zip"
    steps = (_DEV_ROOT / "scripts" / "release_steps.py").read_text(encoding="utf-8")
    assert "from _version import __version__" in steps


def test_version_is_a_plain_dotted_release_string():
    """Catches: shipping a version still carrying a `-dev` suffix.

    A `-dev` string in _version.py itself means the
    release zip would be named Corpus-v0.1.2-dev.zip. That is legal
    during development, so this test only asserts the shape is one of
    the two intended forms rather than banning `-dev` outright."""
    from _version import __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+(-dev)?", __version__), (
        f"unexpected version shape: {__version__!r}")


def test_the_user_agent_carries_the_real_version(monkeypatch):
    """Catches the User-Agent going back to a hard-coded version: it said
    "Corpus/0.1" through 0.4.2, so an API operator could not tell
    releases apart when contacting the mailto about traffic."""
    from _version import __version__
    import _api_http
    monkeypatch.setenv("CORPUS_MAILTO", "")
    assert _api_http.corpus_user_agent() == f"Corpus/{__version__}"
    monkeypatch.setenv("CORPUS_MAILTO", "a@b.org")
    assert _api_http.corpus_user_agent() == f"Corpus/{__version__} (mailto:a@b.org)"
