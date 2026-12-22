"""Talking to GitHub safely: the one place that decides which addresses the updater may contact.

An address must be https on one of GitHub's own hosts, with no user name and no other port in it, and
every redirect is checked the same way before it is followed. What to ask and what to do with the
answer is release_update.py's business.
"""
from __future__ import annotations

import urllib.request
from urllib.parse import urlsplit

from _version import __version__
from certificates import verified_context

HOSTS = frozenset({"github.com", "api.github.com"})   # exact names, nothing that only ends alike
# GitHub answers a download with a redirect to a file server of its own. Their names change
# (objects., release-assets.), so any name UNDER this domain, which only GitHub can make, is fine there.
DOWNLOAD_DOMAIN = ".githubusercontent.com"
HTTPS_PORT = 443


class UnsafeAddress(Exception):
    """An address that isn't GitHub over https."""


def check_address(url: str, redirected: bool = False) -> None:
    """UnsafeAddress unless ``url`` may be contacted. ``redirected``: GitHub itself sent the app there."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:   # an impossible port or a broken address
        raise UnsafeAddress(url) from None
    odd = any(ord(c) <= 32 or ord(c) > 126 for c in url) or "\\" in url or "@" in parts.netloc
    known = host in HOSTS or (redirected and host.endswith(DOWNLOAD_DOMAIN))
    if parts.scheme != "https" or odd or not known or port not in (None, HTTPS_PORT):
        raise UnsafeAddress(url)


class CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_address(newurl, redirected=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url: str, timeout: float):
    """The open reply. UnsafeAddress before anything is sent to a wrong place; network errors as
    urllib raises them. The request says nothing about the person: program name and version only."""
    check_address(url)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=verified_context()), CheckedRedirects)
    request = urllib.request.Request(url, headers={"User-Agent": f"Corpus/{__version__}",
                                                   "Accept": "application/vnd.github+json"})
    return opener.open(request, timeout=timeout)
