"""Look one saved paper up again for the fields it lacks. Reads and asks; writes nothing.

`Lookup.paper(fm, need)` asks only the services whose fields are missing
(`record_versions.missing`) and returns what may be filled in. Rules:

  * Sent: the saved DOI or, without one, the title. Nothing else about the
    paper or the library (plus what every Corpus request carries).
  * The answer must be about the same paper: its DOI equals the saved one;
    without a DOI exactly one hit has the same title, year and first
    author (and the saved OpenAlex id, when there is one).
  * A journal's ids are taken only when the found journal is the saved one:
    OpenAlex may have moved a paper's main place from preprint to journal.
  * An author's id goes only to an entry with the same name.
  * "Failed" (offline, refused, timed out, an answer that says nothing) is
    never "not found". A spent
    OpenAlex search budget also reads as failed: without a key about 100
    title searches a day are free, per network; lookups by DOI are free.

One request at a time, with a pause between two to the same service, and
two more tries after a wait that Stop interrupts.
"""
from __future__ import annotations

import threading
import time

import _api_http as http
from _api_common import _strip_quotes
from identity.index import _json_list
from workspace_shared.paper_http import quote

GAP_S = 0.25            # least time between two requests to one service
WAITS_S = (2.0, 6.0)    # before the second and third try


class Stopped(Exception):
    """The person clicked Stop while this paper was waiting for an answer."""


# ---------- The services ----------------------------------------------

def _crossref_url(doi: str) -> str:
    return http.CROSSREF_URL.format(doi=quote(doi))


def _openalex_url(doi: str) -> str:
    return http.OPENALEX_URL.format(doi=quote(doi))


def _title_url(title: str) -> str:
    # These have a meaning inside an OpenAlex filter.
    words = " ".join("".join(" " if c in ",:|!*?" else c for c in title).split())
    return f"https://api.openalex.org/works?filter=title.search:{quote(words, safe='')}&per-page=25"


def _crossref(body: dict) -> dict:
    from extract_metadata import _crossref_record
    return _crossref_record(body.get("message") or {})


def _openalex(body: dict) -> dict:
    from extract_metadata import _openalex_record
    return _openalex_record(body)


def _says_something(service: str, body, doi: str) -> bool:
    """Whether an answer has the shape of this service's answers. One that
    has not (empty, a sign-in text) says nothing about the paper."""
    if not isinstance(body, dict):
        return False
    if service == "crossref":
        return isinstance(body.get("message"), dict) and bool(body["message"])
    return bool(body.get("id")) if doi else isinstance(body.get("results"), list)


# name -> (address for a DOI, seconds to wait for an answer, answer -> record)
SERVICES = {
    "crossref": (_crossref_url, http.CROSSREF_TIMEOUT, _crossref),
    "openalex": (_openalex_url, http.OPENALEX_TIMEOUT, _openalex),
}


# ---------- Is it the same paper, journal, person? ---------------------

def _known(v) -> str:
    s = _strip_quotes(v if v is not None else "").replace('\\"', '"')
    return "" if s.lower() == "unknown" else s


def saved_doi(fm: dict) -> str:
    """As saved, without the web address in front. Not normalized: some
    registered DOIs hold a double slash."""
    return http._DOI_PREFIX_RE.sub("", _known(fm.get("doi"))).strip()


def by_title(fm: dict) -> bool:
    """This paper can only be searched for, not looked up."""
    return not saved_doi(fm)


def _searchable(fm: dict) -> bool:
    """Without title, year and first author no hit could be called sure."""
    return bool(http.title_worth_searching(_known(fm.get("title"))) and _known(fm.get("year")) and _first_family(fm))


def _first_family(fm: dict) -> str:
    from extract_metadata import _fold
    authors = fm.get("authors_detailed")
    if isinstance(authors, list) and authors and isinstance(authors[0], dict):
        return _fold(_known(authors[0].get("family")))
    return _fold(_known(fm.get("author")).split(",")[0])


def _the_one(fm: dict, hits: list) -> dict | None:
    """The hit that is surely this paper, or None."""
    from extract_metadata import _fold
    title, year = http.norm_title(_known(fm.get("title"))), _known(fm.get("year"))
    family, own_id = _first_family(fm), _last_part(fm.get("oa_paper_id"))

    def same(w: dict) -> bool:
        people = w.get("authorships") or [{}]
        name = ((people[0].get("author") or {}).get("display_name") or "")
        return (http.norm_title(w.get("title") or w.get("display_name") or "") == title
                and str(w.get("publication_year")) == year
                and _fold(http.split_display_name(name)[0]) == family)
    found = [w for w in hits if isinstance(w, dict) and same(w)]
    if own_id:
        found = [w for w in found if _last_part(w.get("id")) == own_id]
    return found[0] if len(found) == 1 else None


def _last_part(address) -> str:
    """'https://openalex.org/W12' -> 'W12'."""
    return _known(address).rsplit("/", 1)[-1]


def _issns(values) -> set:
    values = values if isinstance(values, list) else [values]
    return {s.replace("-", "").upper() for v in values if (s := _known(v))}


def _same_journal(fm: dict, rec: dict) -> bool:
    mine, theirs = _issns(fm.get("issn") or []), _issns(rec.get("issn") or [])
    if mine and theirs:
        return bool(mine & theirs)
    name = http.norm_title(_known(fm.get("publisher")))
    return bool(name) and name == http.norm_title(rec.get("publisher") or "")


JOURNAL_FIELDS = {"issn_l", "oa_source_id"}


def match_entries(saved: list, found: list, key: str) -> dict:
    """{place in `saved`: value of `key`} for entries of the same person:
    the same name at the same place, or a name that is there once in both
    lists. Never against an ORCID that differs, never one value twice."""
    from extract_metadata import _fold

    def name(e):
        return (_fold(e.get("family")), _fold(e.get("given"))) if isinstance(e, dict) else None

    def orcid(e):
        return str(e.get("orcid") or "").rsplit("/", 1)[-1].strip().upper()
    mine, theirs = [name(e) for e in saved], [name(e) for e in found]
    taken = {str(e.get(key)) for e in saved if isinstance(e, dict) and e.get(key)}
    out: dict = {}
    for i, n in enumerate(mine):
        if n is None or not n[0] or saved[i].get(key):
            continue
        if len(mine) == len(theirs) and theirs[i] == n:
            j = i
        elif mine.count(n) == 1 and theirs.count(n) == 1:
            j = theirs.index(n)
        else:
            continue
        value = found[j].get(key)
        if not value or str(value) in taken:
            continue
        if orcid(saved[i]) and orcid(found[j]) and orcid(saved[i]) != orcid(found[j]):
            continue
        out[i] = value
        taken.add(str(value))
    return out


# ---------- Asking ----------------------------------------------------

class Lookup:
    """One run's requests. `stop` is set by the Stop button."""

    def __init__(self, stop: threading.Event) -> None:
        self._stop = stop
        self._last: dict[str, float] = {}
        self._patient = True      # after a failed paper: one try, until something answers

    def _ask(self, urls: dict, doi: str) -> tuple[dict, list]:
        """({service: body, None when it has no such paper}, [services that failed])."""
        answers: dict = {}
        for wait in (0.0, *WAITS_S):
            if wait and self._stop.wait(wait):
                raise Stopped
            for service in [s for s in urls if s not in answers]:
                pause = self._last.get(service, -GAP_S) + GAP_S - time.monotonic()
                if pause > 0:
                    time.sleep(pause)
                status, body = http.fetch_json(urls[service], SERVICES[service][1])
                self._last[service] = time.monotonic()
                if status == "not_found":
                    answers[service] = None
                elif status == "ok" and _says_something(service, body, doi):
                    answers[service] = body
            if len(answers) == len(urls) or not self._patient:
                break
        self._patient = bool(answers) or not urls
        return answers, [s for s in urls if s not in answers]

    def paper(self, fm: dict, need: dict) -> dict:
        """{values: {field: value}, entries: {list: {key: {place: value}}},
        failed: [service], why: "" | no_doi_or_title | not_there | uncertain}."""
        out = {"values": {}, "entries": {}, "failed": [], "why": ""}
        doi = saved_doi(fm)
        if doi:
            urls = {s: SERVICES[s][0](doi) for s in need}
        elif "openalex" in need and _searchable(fm):
            urls = {"openalex": _title_url(_known(fm.get("title")))}
        else:
            urls = {}
        if not urls:
            out["why"] = "no_doi_or_title" if need else ""
            return out
        answers, out["failed"] = self._ask(urls, doi)
        if out["failed"]:
            return out
        for service, body in answers.items():
            if body is not None and not doi:
                hits = body.get("results") or []
                body = _the_one(fm, hits)
                if body is None and hits:
                    out["why"] = "uncertain"
            if body is None:
                out["why"] = out["why"] or "not_there"
                continue
            rec = SERVICES[service][2](body)
            if doi and http.normalize_doi(rec.get("doi")) != http.normalize_doi(doi):
                out["why"] = "uncertain"
                continue
            self._take(out, fm, rec, need[service])
        return out

    @staticmethod
    def _take(out: dict, fm: dict, rec: dict, fields: list) -> None:
        for field in fields:
            name, _, key = field.partition(".")
            if key:
                got = match_entries(_json_list(fm.get(name)), rec.get(name) or [], key)
                if got:
                    out["entries"].setdefault(name, {})[key] = got
            elif field in JOURNAL_FIELDS and not _same_journal(fm, rec):
                continue
            elif rec.get(field) not in (None, "", [], {}):
                out["values"][field] = rec[field]
