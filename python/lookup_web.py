"""Opening a paper lookup's address, and the one place that decides which redirects it follows.

A redirect is followed only to another https address, whose certificate is checked like the first
one's. The person's keys go to the service they belong to and nowhere else: to another host the
request goes without them, and an address that itself repeats a key is not followed there at all.
A redirect that is not followed ends the request as a failure, never as "no such paper".

`urllib_checked` takes the place of the standard `urllib` inside the shared lookup parts (see
extract/_api_http.py): the same names, but its `request.urlopen` is the one below.
"""
from __future__ import annotations

import http.client
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

HTTPS_PORT = 443
KEY_PARAMETERS = ("api_key",)                    # keys that travel in an address
PLAIN_HEADERS = ("user-agent", "accept", "content-type")     # what another host may get; the rest could be a key


def _place(url: str) -> tuple:
    """Who an address talks to, or () when that isn't one checked https service."""
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname, parts.port or HTTPS_PORT
    except ValueError:
        return ()
    return (host, port) if parts.scheme == "https" and host else ()


def _keys_in(request: urllib.request.Request) -> list[str]:
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query)
    return [v for k, v in query if k in KEY_PARAMETERS] + \
           [v for k, v in request.header_items() if k.lower() not in PLAIN_HEADERS]


class _Redirects(urllib.request.HTTPRedirectHandler):
    """One request's redirects. Its keys belong to the first address's host only."""

    def __init__(self, first: urllib.request.Request) -> None:
        self._home, self._keys = _place(first.full_url), _keys_in(first)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        there = _place(newurl)
        if not there:
            return None
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and there != self._home:
            if any(k in text for k in self._keys if k for text in (newurl, urllib.parse.unquote_plus(newurl))):
                return None
            for name in [n for n in new.headers if n.lower() not in PLAIN_HEADERS]:
                new.remove_header(name)
        return new


def _open(request: urllib.request.Request, timeout: float | None = None, context=None):
    """As `urllib.request.urlopen`. An error's words never hold an address or a key: they are logged."""
    if not _place(request.full_url):
        raise urllib.error.URLError("not an https address")
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _Redirects(request))
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            exc.msg = "redirect not followed"
        raise
    except (ValueError, http.client.HTTPException) as exc:      # an address or key that can't be sent as it is
        raise urllib.error.URLError(type(exc).__name__) from None


# Looked up at every call, so a test can put its own `urlopen` here.
urllib_checked = SimpleNamespace(
    request=SimpleNamespace(Request=urllib.request.Request, urlopen=_open),
    parse=urllib.parse, error=urllib.error)
