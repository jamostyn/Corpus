"""API keys are never written as plain text unless the person agrees in the page's own words.

Requirement (R91, 2026-12-14): a key typed again after refusing the Mac's password question used to land
silently in ~/.corpus/config.json. Keys already stored that way keep working and Settings says so.
(Tests use the made-up home and in-memory Keychain of tests/conftest.py.)
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
KEY = "semantic_scholar_key"


@pytest.fixture
def refusing_keychain(monkeypatch):
    import keyring

    def refuse(*args, **kwargs):
        raise RuntimeError("the person said no")
    monkeypatch.setattr(keyring, "set_password", refuse)


def _saved_file():
    import config_api
    return config_api.CONFIG_PATH.read_text(encoding="utf-8") if config_api.CONFIG_PATH.exists() else ""


def test_a_refused_keychain_saves_nothing_and_asks(client, refusing_keychain):
    """Catches the old silent fallback: the key must not reach config.json without a yes."""
    reply = client.post("/api/config", json={"mailto": "someone@example.edu", "keys": {KEY: "SECRET-1"}})
    assert reply.status_code == 409
    assert reply.get_json()["error"] == "keychain_refused" and reply.get_json()["keys"] == [KEY]
    assert "SECRET-1" not in _saved_file()
    assert client.get("/api/config").get_json()["keys"][KEY] is False
    assert json.loads(_saved_file())["mailto"] == "someone@example.edu"   # the rest of the settings were saved


@pytest.mark.parametrize("agree", [None, False, "true", 1, "yes"])
def test_only_a_real_yes_allows_plain_text(client, refusing_keychain, agree):
    """Catches a truthy stand-in for the person's agreement (a string, a number)."""
    reply = client.post("/api/config", json={"keys": {KEY: "SECRET-2"}, "allow_plain_keys": agree})
    assert reply.status_code == 409
    assert "SECRET-2" not in _saved_file()


def test_with_the_persons_yes_the_key_is_stored_and_reported_as_plain(client, refusing_keychain):
    """Catches an agreed key that doesn't work, or one Settings can't tell the person about."""
    assert client.post("/api/config", json={"keys": {KEY: "SECRET-3"}, "allow_plain_keys": True}).status_code == 200
    got = client.get("/api/config").get_json()
    assert got["keys"][KEY] is True and got["plain_keys"] == [KEY]


def test_a_key_already_stored_as_plain_text_keeps_working_and_is_reported(client):
    """Catches existing keys going dead after the change, or the person never being told."""
    import config_api
    config_api.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    config_api.CONFIG_PATH.write_text(json.dumps({"_secrets": {KEY: "OLD"}}), encoding="utf-8")
    got = client.get("/api/config").get_json()
    assert got["keys"][KEY] is True and got["plain_keys"] == [KEY]
    assert config_api._get_secret(KEY) == "OLD"


def test_saving_into_a_working_keychain_removes_the_plain_copy(client):
    """Catches 'move it by pasting the key again' leaving the plain copy behind."""
    import config_api
    config_api.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    config_api.CONFIG_PATH.write_text(json.dumps({"_secrets": {KEY: "OLD"}}), encoding="utf-8")
    assert client.post("/api/config", json={"keys": {KEY: "NEW"}}).status_code == 200
    assert "OLD" not in _saved_file() and "NEW" not in _saved_file()
    assert client.get("/api/config").get_json()["plain_keys"] == []
    assert config_api._get_secret(KEY) == "NEW"


def test_removing_a_key_needs_no_agreement_even_when_the_keychain_refuses(client, refusing_keychain, monkeypatch):
    """Catches a plain-text key that can't be removed because the Keychain is refusing."""
    import config_api
    config_api.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    config_api.CONFIG_PATH.write_text(json.dumps({"_secrets": {KEY: "OLD"}}), encoding="utf-8")
    import keyring
    monkeypatch.setattr(keyring, "delete_password", lambda *a: (_ for _ in ()).throw(RuntimeError("no")))
    assert client.post("/api/config", json={"keys": {KEY: " "}}).status_code == 200
    assert "OLD" not in _saved_file()


def test_the_page_asks_with_the_safe_choice_first():
    """Catches the plain-text button being the default, Escape choosing it, or the dialog missing."""
    html = (_ROOT / "src" / "index.html").read_text(encoding="utf-8")
    js = (_ROOT / "src" / "key-dialog.js").read_text(encoding="utf-8")
    assert 'id="key-refused"' in html and 'role="alertdialog"' in html
    assert html.index('id="key-refused-keep"') < html.index('id="key-refused-plain"')
    assert "keep.focus()" in js and 'e.key === "Escape"' in js
    assert '<script src="key-dialog.js"></script>' in html
    assert "allow_plain_keys = true" in (_ROOT / "src" / "app.js").read_text(encoding="utf-8")
