"""Web requests for the paper lookup parts (paper_crossref, paper_openalex,
paper_semanticscholar): JSON GET with a status, the User-Agent, keys,
certificates, pacing, retries, an optional answer cache and an offline switch.

Sends nothing about the caller by default: a generic User-Agent, no contact
address, no keys, verified certificates only, and it reads no environment
variables. An app that wants more says so through `configure()`, passing
FUNCTIONS (read at every request, so a value the person changes later in the
app's settings still applies).

Only metadata services are asked; nothing here downloads a paper.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

logger = logging.getLogger("papers.http")


# ---------- Endpoints -------------------------------------------------
# Timeouts are per-request wall-clock caps: Crossref/OpenAlex usually
# answer in under a second; Semantic Scholar is slower on long reference lists.
CROSSREF_URL     = "https://api.crossref.org/works/{doi}"
CROSSREF_TIMEOUT = 6

OPENALEX_URL     = "https://api.openalex.org/works/https://doi.org/{doi}"
OPENALEX_TIMEOUT = 6

SS_URL = ("https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}"
          "?fields="
          "title,year,venue,publicationVenue,journal,externalIds,"
          "authors.name,authors.affiliations,authors.externalIds,authors.authorId,"
          "referenceCount,citationCount,influentialCitationCount,"
          "isOpenAccess,openAccessPdf,"
          "fieldsOfStudy,s2FieldsOfStudy,publicationTypes,publicationDate,"
          "abstract,tldr,embedding,citationStyles,paperId,"
          "references.externalIds,references.title,references.year")
SS_TIMEOUT = 20

DEFAULT_USER_AGENT = "paper-metadata-lookup/1.0"
_OPENALEX_HOST = "api.openalex.org"
_MAC_CA_FILE = "/etc/ssl/cert.pem"   # packaged Pythons on a Mac may ship no certificate bundle


def _verified_contexts():
    """Verified only. Uses the Mac's own certificate file when the default
    context has no certificates of its own."""
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs() and os.path.isfile(_MAC_CA_FILE):
        ctx = ssl.create_default_context(cafile=_MAC_CA_FILE)
    yield ctx


def _nothing() -> str:
    return ""


_settings = {
    "user_agent": lambda: DEFAULT_USER_AGENT,   # the whole header value
    "openalex_mailto": _nothing,                # added to OpenAlex URLs when not empty
    "openalex_key": _nothing,
    "semanticscholar_key": _nothing,
    "ssl_contexts": _verified_contexts,         # yields contexts to try in order
    "cache_dir": None,                          # Path: keep every answer, ask nothing twice
    "offline": False,                           # True: answer from the cache only, open no connection
    "pace_seconds": 0.0,                        # least gap between two requests to one host
    "retries": 0,                               # extra tries after 429 / 5xx / timeout
}
DEFAULTS = dict(_settings)


def configure(**changes) -> None:
    """Set any of: user_agent, openalex_mailto, openalex_key,
    semanticscholar_key (functions returning a string), ssl_contexts (a
    function yielding SSL contexts), cache_dir (a folder or None), offline,
    pace_seconds, retries. Unknown names are an error."""
    unknown = set(changes) - set(_settings)
    if unknown:
        raise TypeError(f"unknown setting(s): {sorted(unknown)}")
    _settings.update(changes)


def reset() -> None:
    """Back to the defaults (sends nothing about the caller)."""
    _settings.clear()
    _settings.update(DEFAULTS)


def setting(name: str):
    """A setting's current value; key and address settings are called."""
    value = _settings[name]
    return value() if name in ("user_agent", "openalex_mailto", "openalex_key",
                               "semanticscholar_key") else value


def ssl_contexts():
    """The SSL contexts to try, in order (the app's choice, else verified only)."""
    yield from _settings["ssl_contexts"]()


def api_headers() -> dict:
    """Fresh headers per call, so a setting changed later still applies."""
    return {"User-Agent": setting("user_agent"), "Accept": "application/json"}


def with_openalex_auth(url: str) -> str:
    """Add the configured OpenAlex key and contact address — to OpenAlex URLs only.

    Done here, in the one function every OpenAlex call passes through, so a
    new call site gets it without anyone remembering. The host check is
    strict: the key never reaches Crossref or Semantic Scholar. Parameters
    the caller already set are left alone. Appended rather than re-encoding
    the query, because OpenAlex filters carry `|`, `:` and `/`."""
    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        return url
    if host != _OPENALEX_HOST:
        return url
    query = urllib.parse.urlsplit(url).query
    have = {k for k, _ in urllib.parse.parse_qsl(query, keep_blank_values=True)}
    add = []
    key = (setting("openalex_key") or "").strip()
    mail = (setting("openalex_mailto") or "").strip()
    if key and "api_key" not in have:
        add.append(("api_key", key))
    if mail and "mailto" not in have:
        add.append(("mailto", mail))
    if not add:
        return url
    return url + ("&" if query else "?") + urllib.parse.urlencode(add)


def quote(text: str, safe: str = "/") -> str:
    """Percent-encode a DOI, id or title for a URL (callers need no URL library)."""
    return urllib.parse.quote(text, safe=safe)


# ---------- Cache ------------------------------------------------------
# One file per question, named by a hash of the URL as the caller built it
# (before any key or address is added, so neither is ever written). Only real
# answers are kept: "ok" and "not_found". A failure (offline, 429, timeout)
# is never kept, so the next run asks again.
CACHE_VERSION = 1


def _cache_file(url: str, data: bytes | None) -> Path | None:
    folder = _settings["cache_dir"]
    if folder is None:
        return None
    host = urllib.parse.urlsplit(url).hostname or "other"
    digest = hashlib.sha256(url.encode("utf-8") + (b"\0" + data if data else b"")).hexdigest()[:32]
    return Path(folder) / host / f"{digest}.json"


def _cache_read(path: Path | None):
    if path is None or not path.is_file():
        return None
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if rec.get("v") != CACHE_VERSION or rec.get("status") not in ("ok", "not_found"):
        return None
    return rec["status"], rec.get("body")


def _cache_write(path: Path | None, url: str, status: str, body) -> None:
    if path is None or status not in ("ok", "not_found"):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps({"v": CACHE_VERSION, "url": url,
                               "fetched": time.strftime("%Y-%m-%d"),
                               "status": status, "body": body}), encoding="utf-8")
    os.replace(tmp, path)


# ---------- Pacing -----------------------------------------------------
_pace_lock = threading.Lock()
_last_call: dict[str, float] = {}


def _pace(host: str) -> None:
    gap = float(_settings["pace_seconds"] or 0)
    if gap <= 0:
        return
    with _pace_lock:
        wait = _last_call.get(host, 0.0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()


# ---------- Requests ---------------------------------------------------

def _once(url: str, timeout: float, headers: dict, data: bytes | None):
    """One request through each SSL context in turn: (status, body, retry_after)."""
    req = urllib.request.Request(with_openalex_auth(url), headers=headers, data=data,
                                 method="POST" if data is not None else "GET")
    for ctx in ssl_contexts():
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return "ok", json.loads(r.read().decode("utf-8")), None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return "not_found", None, None
            retry = e.code == 429 or e.code >= 500
            after = e.headers.get("Retry-After") if retry and e.headers else None
            logger.info("api_get_json failed url=%s reason=%s", url, e.reason)
            return ("retry" if retry else "failed"), None, after
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), ssl.SSLError):
                continue
            logger.info("api_get_json failed url=%s reason=%s", url, e.reason)
            return "retry", None, None
        except ssl.SSLError:
            continue
        except TimeoutError:
            logger.info("api_get_json failed url=%s reason=timeout", url)
            return "retry", None, None
        except Exception:
            logger.warning("api_get_json unexpected failure url=%s", url, exc_info=True)
            return "failed", None, None
    return "failed", None, None


def fetch_json(url: str, timeout: float, extra_headers: dict | None = None,
               data: bytes | None = None) -> tuple[str, object]:
    """(status, body): "ok" with the parsed JSON, "not_found" (the service
    has no such record), or "failed" (offline, refused, timed out, broken
    answer). A failure is never read as "no record".

    `extra_headers` adds a caller's own headers (Semantic Scholar's key)
    without touching the shared ones. Logs always name the caller's `url`,
    never the one with a key or address added."""
    path = _cache_file(url, data)
    cached = _cache_read(path)
    if cached is not None:
        return cached
    if _settings["offline"]:
        return "failed", None
    hdrs = dict(api_headers())
    if extra_headers:
        hdrs.update(extra_headers)
    host = urllib.parse.urlsplit(url).hostname or ""
    tries = 1 + int(_settings["retries"] or 0)
    status, body = "failed", None
    for attempt in range(tries):
        _pace(host)
        status, body, after = _once(url, timeout, hdrs, data)
        if status != "retry":
            break
        status = "failed"
        if attempt + 1 < tries:
            try:
                pause = min(60.0, float(after)) if after else 2.0 * (3 ** attempt)
            except ValueError:
                pause = 2.0 * (3 ** attempt)
            time.sleep(pause + random.uniform(0, 0.5))
    _cache_write(path, url, status, body)
    return status, body


def api_get_json(url: str, timeout: int, extra_headers: dict | None = None) -> dict | None:
    """The parsed JSON, or None on anything else (no record or failure)."""
    status, body = fetch_json(url, timeout, extra_headers)
    return body if status == "ok" else None
