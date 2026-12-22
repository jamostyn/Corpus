"""Who Corpus is talking to over https is always checked (python/certificates.py).

An earlier version tried again without the check when it failed, which would
have handed the OpenAlex key in the address to whoever answered. The real
request code runs here; only the connection itself is a stand-in: a socket
that records what is sent, and a handshake that fails as a wrong certificate
does.
"""
from __future__ import annotations

import io
import logging
import re
import socket
import ssl
from pathlib import Path

import pytest

import _api_http
import certificates
import crossref_client  # noqa: F401  (the clients share _api_http's settings)
import release_update
import semanticscholar_client
from app_platform import UpdateError

_PYTHON = Path(__file__).resolve().parent.parent / "python"


@pytest.fixture
def impostor(monkeypatch):
    """Every service answers with a certificate that does not check out."""
    seen = {"handshakes": [], "sent": []}

    class Sock:
        def sendall(self, data): seen["sent"].append(data)
        def setsockopt(self, *a): pass
        def settimeout(self, *a): pass
        def close(self): pass

    def handshake(self, sock, *a, server_hostname=None, **k):
        seen["handshakes"].append((server_hostname, self.verify_mode, self.check_hostname))
        raise ssl.SSLCertVerificationError(1, "certificate verify failed: self-signed certificate")

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: Sock())
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", handshake)
    monkeypatch.setattr(certificates, "_unconfirmed", set())
    monkeypatch.setenv("CORPUS_OPENALEX_KEY", "SECRETKEY123")
    monkeypatch.setenv("CORPUS_SEMANTIC_SCHOLAR_KEY", "SECRETKEY456")
    return seen


def _openalex():
    assert _api_http.fetch_json("https://api.openalex.org/works?filter=doi:10.1/x", 5) == ("failed", None)


def _crossref():
    assert _api_http.fetch_json("https://api.crossref.org/works/10.1/x", 5) == ("failed", None)


def _semantic_scholar():
    assert not semanticscholar_client.semanticscholar_author_batch(["123"])
    assert not semanticscholar_client.semanticscholar_lookup("10.1/x")


def _update_check():
    with pytest.raises(UpdateError, match="couldn't confirm.*sent nothing"):
        release_update.get_json(release_update.API_LATEST)


def _update_checksum():
    with pytest.raises(UpdateError, match="couldn't confirm"):
        release_update.get_text("https://github.com/jamostyn/corpus/releases/download/v9.9.9/x.sha256")


@pytest.mark.parametrize("ask, host", [
    (_openalex, "api.openalex.org"), (_crossref, "api.crossref.org"),
    (_semantic_scholar, "api.semanticscholar.org"), (_update_check, "api.github.com"),
    (_update_checksum, "github.com")], ids=lambda v: getattr(v, "__name__", ""))
def test_a_failed_check_ends_it_with_nothing_sent(impostor, ask, host):
    """Catches any request being tried again without the check, or anything (a key in the address) being
    sent to a service that did not prove who it is."""
    ask()
    asked = 2 if ask is _semantic_scholar else 1        # its two request paths, once each
    assert impostor["handshakes"] == [(host, ssl.CERT_REQUIRED, True)] * asked
    assert impostor["sent"] == []
    assert certificates.unconfirmed_hosts() == [host]


def test_the_page_is_told_until_the_service_proves_itself(impostor, client, monkeypatch):
    """Catches lookups failing in silence, and the message staying after the problem is gone."""
    _openalex()
    assert client.get("/api/version").headers["X-Corpus-Unconfirmed"] == "api.openalex.org"
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", lambda self, sock, *a, **k: sock)
    certificates.verified_context().wrap_socket(None, server_hostname="api.openalex.org")
    assert client.get("/api/version").headers["X-Corpus-Unconfirmed"] == ""


def test_the_bundled_certificates_are_enough(monkeypatch):
    """Catches a packaged app, whose Python has no certificates of its own, failing every check."""
    bare = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    monkeypatch.setattr(ssl, "create_default_context", lambda: bare)
    assert len(certificates.verified_context().get_ca_certs()) > 50


def test_no_code_can_switch_the_check_off():
    """Catches a new outside call bringing its own unchecked connection. dev-only code is held to it too."""
    off = re.compile(r"_create_unverified|CERT_NONE|CERT_OPTIONAL|check_hostname\s*=\s*False|verify\s*=\s*False"
                     r"|_create_default_https_context")
    guilty = [p.name for p in _PYTHON.rglob("*.py") if off.search(p.read_text(encoding="utf-8"))]
    assert guilty == []
    callers = {p.relative_to(_PYTHON).as_posix() for p in _PYTHON.rglob("*.py")
               if re.search(r"urlopen\(|HTTPSHandler\(|HTTPSConnection\(|import requests", p.read_text(encoding="utf-8"))}
    assert callers == {"github_web.py", "lookup_web.py", "workspace_shared/paper_http.py",
                       "workspace_shared/paper_semanticscholar.py"}


# ---------- redirects ----------

@pytest.fixture
def web(monkeypatch):
    """Every handshake succeeds. `web.moved[host]`: the address that host redirects to ("{path}": what
    was asked). `web.sent`: (host, whether checked, everything sent) per connection."""
    class Web:
        moved: dict = {}
        sent: list = []
    Web.moved, Web.sent = {}, []

    class Sock:
        def __init__(self, host): self.host, self.checked, self.out = host, False, b""
        def sendall(self, data): self.out += bytes(data)
        def makefile(self, *a, **k):
            Web.sent.append((self.host, self.checked, self.out.decode()))
            path = self.out.split(b" ")[1].decode()
            to = Web.moved.get(self.host)
            head = f"302 Found\r\nLocation: {to.replace('{path}', path)}" if to else "200 OK"
            body = b"" if to else b'{"title": "an answer"}'
            return io.BytesIO(f"HTTP/1.1 {head}\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
        def setsockopt(self, *a): pass
        def settimeout(self, *a): pass
        def close(self): pass

    def handshake(self, sock, *a, **k):
        assert self.verify_mode == ssl.CERT_REQUIRED and self.check_hostname
        sock.checked = True
        return sock

    monkeypatch.setattr(socket, "create_connection", lambda address, *a, **k: Sock(address[0]))
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", handshake)
    monkeypatch.setenv("CORPUS_OPENALEX_KEY", "SECRETKEY123")
    monkeypatch.setenv("CORPUS_SEMANTIC_SCHOLAR_KEY", "SECRETKEY456")
    return Web


ASK = {
    "api.openalex.org": lambda: _api_http.fetch_json("https://api.openalex.org/works/W1", 5)[1],
    "api.crossref.org": lambda: _api_http.fetch_json("https://api.crossref.org/works/10.1/x", 5)[1],
    "api.semanticscholar.org": lambda: _api_http.api_get_json("https://api.semanticscholar.org/graph/v1/paper/x", 5,
                                                              {"x-api-key": "SECRETKEY456"}),
    "the author batch": lambda: semanticscholar_client.semanticscholar_author_batch(["123"]),
}


@pytest.mark.parametrize("asked", ASK)
@pytest.mark.parametrize("to", ["http://other.example/x", "http://{host}{path}", "https://other.example/x",
                                "https://other.example{path}"])
def test_a_redirect_gets_no_key_and_no_unchecked_connection(web, asked, to):
    """Catches a redirect taking a lookup onto plain http, or a key to a host it does not belong to; and
    ordinary redirects to another https address no longer working."""
    host = "api.semanticscholar.org" if asked == "the author batch" else asked
    web.moved[host] = to.replace("{host}", host)
    answer = ASK[asked]()
    first, others = web.sent[0], web.sent[1:]
    assert first[0] == host and first[1] and ("SECRETKEY" in first[2]) == (host != "api.crossref.org")
    assert all(checked and "SECRETKEY" not in out for _host, checked, out in others)
    follows = to.startswith("https") and not (host == "api.openalex.org" and "{path}" in to)
    assert [h for h, _checked, _out in others] == (["other.example"] if follows else [])
    assert bool(answer) == follows


def test_a_redirect_within_the_service_keeps_its_key(web, monkeypatch):
    """Catches a service that moves an address inside its own host answering as if no key were set."""
    moved = iter(["https://api.semanticscholar.org/new", None])
    monkeypatch.setattr(web, "moved", type("Once", (), {"get": staticmethod(lambda host: next(moved))}))
    assert ASK["api.semanticscholar.org"]() == {"title": "an answer"}
    assert ["SECRETKEY456" in out for _host, _checked, out in web.sent] == [True, True]


def test_a_key_that_cannot_be_sent_is_not_logged(web, monkeypatch, caplog):
    """Catches the error text of a key with a line break, or of an address with a space, putting the key in the log."""
    monkeypatch.setenv("CORPUS_SEMANTIC_SCHOLAR_KEY", "SECRET\nKEY456")
    with caplog.at_level(logging.DEBUG):
        assert semanticscholar_client.semanticscholar_lookup("10.1/x") is None
        assert _api_http.fetch_json("https://api.openalex.org/works/W 1", 5) == ("failed", None)
    assert web.sent == [] and "failed" in caplog.text and "SECRET" not in caplog.text
