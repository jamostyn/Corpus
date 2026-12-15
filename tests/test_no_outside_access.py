"""The guard in tests/conftest.py: no test may reach the real home folder,
the Keychain, the network or a window.

Each test names the mistake it catches: the guard being dropped or
loosened, after which a test (or the code under it) could read a real
library, store a key in the real Keychain or call a real service without
anything failing.
"""
from __future__ import annotations

import os
import socket
from pathlib import Path

import pytest


def test_home_is_a_throwaway_folder():
    """Catches the home-folder redirect being dropped: ~/.corpus would then
    be the real config, caches and bug reports."""
    home = Path.home()
    assert home.name.startswith("corpus-home-")
    assert not (home / ".corpus").exists()
    assert Path(os.path.expanduser("~")) == home


def test_the_keychain_is_a_memory_stand_in():
    """Catches a test reading or writing the real Keychain (the user's saved
    API keys): the stand-in holds secrets for one run only."""
    keyring = pytest.importorskip("keyring")
    keyring.set_password("corpus-test", "k", "v")
    assert keyring.get_password("corpus-test", "k") == "v"
    assert "Memory" in type(keyring.get_keyring()).__name__


def test_other_computers_cannot_be_reached():
    """Catches a test calling Crossref, OpenAlex or Semantic Scholar for
    real: slow, flaky, and it sends paper titles out."""
    with pytest.raises(OSError, match="may not use the network"):
        socket.getaddrinfo("api.crossref.org", 443)
    with pytest.raises(OSError, match="may not use the network"):
        socket.socket().connect(("93.184.216.34", 80))


def test_no_proxy_leads_around_the_guard():
    """Catches requests leaving through a proxy on this computer (the agent sandbox and some offices have
    one): the guard lets connections to this computer through."""
    import urllib.request
    assert urllib.request.proxy_bypass("api.github.com")
    assert not [n for n in os.environ if n.lower().endswith("_proxy") and n.lower() != "no_proxy"]


def test_this_computer_can_still_be_reached():
    """Catches the guard blocking loopback, which the Flask server and its
    test client use."""
    server = socket.socket()
    try:
        server.bind(("127.0.0.1", 0))
    except PermissionError:
        pytest.skip("the agent sandbox does not allow opening a local port")
    server.listen(1)
    client = socket.socket()
    client.connect(server.getsockname())
    client.close()
    server.close()


def test_no_window_can_be_opened():
    """Catches a test creating a real window (it would steal focus on the
    owner's Mac and hang on a machine with no screen)."""
    webview = pytest.importorskip("webview")
    with pytest.raises(AssertionError, match="may not open a window"):
        webview.create_window("x")
