"""HTTP + text-similarity helpers shared by the three metadata clients
(crossref_client, openalex_client, semanticscholar_client).

Kept lean. If it doesn't need to be shared by all three, it lives with
its client. Anything that grows beyond a handful of helpers should
graduate to its own module rather than being dumped here.
"""
from __future__ import annotations

import logging
import os as _os

from _version import __version__

logger = logging.getLogger("corpus.api_http")


# ---------- Web requests (shared part) -------------------------------
# The request code (endpoints, JSON GET, OpenAlex key and address, pacing,
# cache) is the shared part `workspace_shared.paper_http`. It sends nothing
# about the person by default; Corpus hands it its own User-Agent, the
# address and keys from Settings, and its certificate choice, as functions
# read at every request (a value saved in Settings later still applies).
from certificates import verified_context  # noqa: E402
from lookup_web import urllib_checked as urllib  # noqa: E402,F401  (tests patch _api_http.urllib.request.urlopen)
from workspace_shared import paper_http as _http, paper_semanticscholar as _semanticscholar  # noqa: E402
from workspace_shared.paper_http import (  # noqa: E402,F401
    CROSSREF_TIMEOUT,
    CROSSREF_URL,
    OPENALEX_TIMEOUT,
    OPENALEX_URL,
    SS_TIMEOUT,
    SS_URL,
    api_get_json,
    api_headers,
    fetch_json,
    with_openalex_auth,
)


def corpus_user_agent() -> str:
    """User-Agent Corpus sends to every API. All three (Crossref /
    OpenAlex / Semantic Scholar) accept a mailto in the User-Agent to
    place callers in the 'polite' pool. Corpus reads CORPUS_MAILTO env var
    per-user so we don't leak any single email into shipped binaries."""
    mail = _os.environ.get("CORPUS_MAILTO", "").strip()
    agent = f"Corpus/{__version__}"
    return f"{agent} (mailto:{mail})" if mail else agent


def ssl_contexts():
    """The one context every lookup uses. Never a second one without the
    checks: the address of an OpenAlex request carries the person's key."""
    yield verified_context()


_http.configure(
    user_agent=corpus_user_agent,
    openalex_mailto=lambda: _os.environ.get("CORPUS_MAILTO", "").strip(),
    openalex_key=lambda: _os.environ.get("CORPUS_OPENALEX_KEY", "").strip(),
    semanticscholar_key=lambda: _os.environ.get("CORPUS_SEMANTIC_SCHOLAR_KEY", "").strip(),
    ssl_contexts=ssl_contexts,
)
# The shared parts follow any redirect, keys included; Corpus opens addresses itself (lookup_web).
_http.urllib = _semanticscholar.urllib = urllib
# Request failures log under Corpus's own name, as before (server.log keeps them).
_http.logger = logger


# ---------- Offline text rules (shared part) ----------
# The DOI form, name splitting, publication kinds and title similarity live in
# the shared part `workspace_shared.paper_doi`; re-exported here so every
# Corpus module keeps importing them from _api_http.
from workspace_shared.paper_doi import (  # noqa: E402,F401
    DOI_RE,
    DOI_TRAIL_RE,
    MIN_TITLE_WORDS,
    SECTION_WORDS,
    TITLE_MATCH_FLOOR,
    _CROSSREF_TYPE_TO_KIND,
    _DOI_PREFIX_RE,
    _INITIAL_RUN,
    _INITIAL_TOKEN,
    _NAME_SUFFIX,
    _TITLE_NORM,
    _UNICODE_HYPHENS,
    crossref_type_to_kind,
    norm_title,
    normalize_doi,
    split_display_name,
    surname_initial,
    title_similarity,
    title_worth_searching,
)
