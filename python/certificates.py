"""The one place that decides how Corpus checks who it is talking to over https.

Every request to an outside service (paper lookups, the update check and its
downloads) uses `verified_context()`: the service must prove its name with a
certificate from a known issuer. When it can't, the connection ends before
anything of the request is sent, and nothing is ever tried again without the
check: an address may carry the person's OpenAlex key.

The known issuers are the system's own list plus the list that comes with
Corpus (the `certifi` package), because the Python inside a packaged app has
none of its own.

A service that failed the check is remembered until it passes one, so the page
can say so (`unconfirmed_hosts`, sent along by server.py).
"""
from __future__ import annotations

import ssl
import threading
from pathlib import Path

MAC_CA_FILE = "/etc/ssl/cert.pem"

_lock = threading.Lock()
_unconfirmed: set[str] = set()


def verified_context() -> ssl.SSLContext:
    """A new context that checks certificate and name. There is no other kind."""
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        if Path(MAC_CA_FILE).is_file():
            context.load_verify_locations(MAC_CA_FILE)
    connect = context.wrap_socket

    def wrap_socket(sock, *args, server_hostname=None, **kwargs):
        try:
            wrapped = connect(sock, *args, server_hostname=server_hostname, **kwargs)
        except ssl.SSLCertVerificationError:
            _remember(server_hostname, confirmed=False)
            raise
        _remember(server_hostname, confirmed=True)
        return wrapped

    context.wrap_socket = wrap_socket
    return context


def _remember(host: str | None, confirmed: bool) -> None:
    with _lock:
        (_unconfirmed.discard if confirmed else _unconfirmed.add)(host or "")


def unconfirmed_hosts() -> list[str]:
    """The services whose last connection was stopped by the check."""
    with _lock:
        return sorted(h for h in _unconfirmed if h)


def is_refusal(exc: BaseException) -> bool:
    """Whether this error (or the one urllib wrapped in it) is a failed check."""
    return any(isinstance(e, ssl.SSLCertVerificationError) for e in (exc, getattr(exc, "reason", None)))
