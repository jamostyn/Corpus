#!/usr/bin/env python3
"""
extract_metadata.py

Metadata orchestrator. Runs the resolution flow:
  1. PDF /Info stream — grab title / DOI if the typesetter set them.
  2. Text-scan for DOI-shaped tokens if /Info didn't hand one over.
  3. Title-search (Crossref, OpenAlex, Semantic Scholar) if step 2 also
     failed — including works that have no DOI at all.
  4. Slug fallback for everything still missing.

Each successful step feeds a triple lookup (Crossref + OpenAlex +
Semantic Scholar) whose results are merge_with_provenance()'d into a
single dict tagged with per-field origin.

Owns:
  * DOI extraction + ranking (regex, candidate scoring, cross-check).
  * PDF text fallbacks (font-cluster title, /Info stream, slug parse).
  * Merger + provenance tracker.
  * The extract_metadata() entry point + its CLI (`main`).

Delegates:
  * API client work (lookup + payload → dict) to crossref_client,
    openalex_client, semanticscholar_client.
  * Shared HTTP + text-similarity helpers to _api_http.

Usage:
  python3 extract_metadata.py papers/smith-2023.pdf
  python3 extract_metadata.py papers/smith-2023.pdf --json
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:
    sys.exit("PyMuPDF not found. Run: python3 -m pip install pymupdf")

from crossref_client import (
    crossref_lookup,
    crossref_search_by_title,
    _from_crossref,
)
from openalex_client import openalex_lookup, openalex_search_by_title, _from_openalex
from _api_http import (
    DOI_RE,
    DOI_TRAIL_RE,
    split_display_name,
    surname_initial,
    title_worth_searching,
)
from semanticscholar_client import (
    semanticscholar_lookup,
    semanticscholar_lookup_id,
    semanticscholar_match_title,
    semanticscholar_author_batch,   # noqa: F401 — re-export for back-compat
    _from_semanticscholar,
)


from workspace_shared.paper_pdf_meta import (  # offline PDF reading, shared with other projects
    _YEAR_RE,
    extract_pdf_text,
    _extract_doi_candidates,
    _FRONT_MATTER_RE,
    _SUPPLEMENT_RE,
    _is_front_matter,
    find_doi,
    _SCORE_HTTPS_PREFIX,
    _SCORE_UPPER_DOI_PREFIX,
    _SCORE_LOWER_DOI_PREFIX,
    _SCORE_CITATION_PENALTY,
    _SCORE_YEAR_PAREN_PEN,
    _SCORE_MASTHEAD_ZONE,
    _SCORE_REPEAT_BONUS,
    _SCORE_REFS_ZONE,
    _score_doi,
    _rank_dois,
    _looks_like_real_title,
    _CONTAINER_TITLE_PATTERNS,
    _METADATA_LABEL_WORDS,
    _looks_like_container_title,
    _looks_like_metadata_label_soup,
    _clean_candidate,
    _line_scan_candidates,
    _join_spans,
    _DANGLING_END,
    TITLE_NEXT_LINE_SIZES,
    _wraps,
    _join_lines,
    _complete_dangling_title,
    _title_candidates_from_pdf_text,
    _from_pdf_metadata,
    _from_text_heuristic,
    _PII_RE,
    dois_from_pii_text,
    _ARXIV_RE,
    dois_from_arxiv_text,
    _SSRN_RE,
    dois_from_ssrn_text,
    page_count,
)


# DOI capture — shared with rename_pdfs.py; canonical Crossref shape.
# Definitions moved to `_api_http.py` on 2026-08-16. Aliased at module
# scope so downstream code (`_DOI_RE.finditer(...)`) keeps compiling
# without a signature change.
_DOI_RE    = DOI_RE
_DOI_TRAIL = DOI_TRAIL_RE

# Year capture — anything in [1800, 2099] standing alone in the first page.
_YEAR_RE = re.compile(r'\b(1[89]\d{2}|20\d{2})\b')


# Crossref `type` values that indicate a resource which is NOT itself
# a paper — datasets, figures, tables, supplementary materials, grants,
# posted-content headers. When a DOI resolves to one of these, we
# reject it and try the next candidate.
_NON_PAPER_TYPES = frozenset({
    "component",       # PLoS uses this for figures/tables (.g001, .t001)
    "dataset",         # NIMH Data Archive etc.
    "grant",
    "reference-entry", # dictionary/encyclopedia entry — rarely what we want
    "peer-review",
    "standard",
})


def _select_best_doi(text: str, expected_surname: str = "",
                     expected_year: int | None = None,
                     max_candidates: int = 3) -> str | None:
    """Rank DOI candidates, then verify the top-N against the slug's
    expected (surname, year) via a Crossref lookup. Return the first
    DOI whose Crossref record matches. If none matches, return None so
    the caller can fall through to the title-search fallback.

    Cross-check rules:
      - Surname (family name of first author) matches, case-insensitive
        on the first token — so "Anderson, J." matches "Anderson" and
        also "Anderson-Roberts".
      - Year within ±1 of expected (handles online-first vs print-year
        discrepancies).
      - If expected_surname is empty, we can't cross-check → accept the
        top-scored DOI unchanged.

    This is what fixes the "first DOI in text is actually a citation to
    a different paper" bug: candidates that would return a paper with a
    different surname/year are rejected in favor of later candidates."""
    ranked = _rank_dois(text)
    if not ranked:
        return None
    # No expected surname → skip cross-check (behaves like old find_doi).
    if not expected_surname:
        return ranked[0][0]
    exp_surname = expected_surname.strip().lower().split()[0] if expected_surname else ""
    for doi, _score in ranked[:max_candidates]:
        msg = crossref_lookup(doi)
        if not msg:
            continue
        # Extract first-author family name + year from the Crossref msg.
        authors = msg.get("author") or []
        got_surname = ""
        if authors:
            got_surname = (authors[0].get("family") or "").strip().lower().split()[0]
        got_year = None
        for k in ("published-print", "published-online", "issued", "created"):
            dp = (msg.get(k) or {}).get("date-parts") or []
            if dp and dp[0]:
                try:
                    got_year = int(dp[0][0])
                    break
                except (TypeError, ValueError):
                    continue
        if got_surname != exp_surname:
            continue
        if expected_year is not None and got_year is not None:
            if abs(got_year - expected_year) > 1:
                continue
        return doi
    return None


# ---------- Author/institution merging ----------

def _from_slug(pdf: Path) -> dict:
    """The canonical PDF filename `<surname>-<year>[-N].pdf` is the
    agreed-upon source of truth for surname + year (rename_pdfs.py
    guarantees this by the time prefill runs). Use it as a low-priority
    seed so Crossref / PDF-metadata can override, but old scanned PDFs
    with no other signal still get the right year + surname-derived
    author placeholder.

    Hyphenated slugs ("kahneman-frederick-2002") use only the FIRST
    surname token — that's the first author. The full slug as one family
    name would render as "Kahneman-frederick" which is wrong.
    """
    out: dict = {"source": "slug"}
    m = re.match(r"^([a-z][a-z\-]*?)-(\d{4})(?:-\d+)?$", pdf.stem)
    if not m:
        return out
    surname_compound, year = m.group(1), int(m.group(2))
    # First hyphenated token = first author surname.
    surname_lower = surname_compound.split("-")[0]
    family = surname_lower[0].upper() + surname_lower[1:]
    out["year"] = year
    out["author"] = f"{family}, "
    out["authors_full"] = [family]
    out["authors_detailed"] = [{"family": family, "given": ""}]
    return out



# ---------- Merger with per-field provenance ----------

def merge(*dicts: dict) -> dict:
    """Left-to-right merge — later dicts only fill in keys earlier ones
    missed. Lets us call merge(crossref, pdf_meta, heuristic) and get
    Crossref's authoritative values where present."""
    out: dict = {}
    for d in dicts:
        if not d:
            continue
        for k, v in d.items():
            if k in out and out[k] not in (None, "", [], {}):
                continue
            out[k] = v
    return out


# Fields whose provenance we track for the UI's per-field badges.
# Scalars get full [winner, ...verifiers] tracking. Lists (authors_full,
# authors_detailed) get single-winner-only tracking — cross-source list
# equality is fuzzy, so we don't try to compute verifiers, but we still
# expose which source produced the value.
PROVENANCE_FIELDS = (
    # Core bibliographic identifiers
    "doi", "title", "year", "publisher", "kind", "pages", "source_url",
    "authors_full", "authors_detailed",
    # Extended bibliographic
    "volume", "issue", "article_number", "language",
    "issn", "isbn", "alternative_ids",
    # Counts
    "citation_count", "references_count",
    "citation_count_ss", "influential_citation_count_ss",
    "citation_count_oa", "fwci",
    # Content
    "abstract", "subjects", "tldr",
    # Rich Crossref
    "funder", "license", "update_to",
    "retracted", "event_name",
    # SS-derived
    "s2_fields_of_study", "publication_types", "paper_type",
    "open_access_pdf_url", "bibtex", "ss_paper_id",
    # OA-derived
    "oa_status", "topics", "keywords", "oa_paper_id",
    "counts_by_year", "oa_locations", "oa_authors", "versions",
    "retraction_notice",
    # 2026-08-08 extensions
    # Crossref extras
    "content_assertions", "edition_number", "chapter_number",
    "component_number", "journal_issue_date",
    "deposited_at", "indexed_at",
    # SS extras
    "ss_venue_type", "ss_venue_url", "ss_venue_alternate_names",
    # OA extras
    "venue_type", "host_organization", "host_organization_lineage",
    "has_fulltext", "fulltext_origin", "is_paratext",
    "oa_created_date", "oa_updated_date",
)


def _norm_for_compare(v):
    """Normalize a scalar for cross-source equality checks. Strings get
    lowercased + trimmed; ints stay as-is."""
    if isinstance(v, str):
        return v.strip().lower()
    return v


def merge_with_provenance(*dicts: dict) -> tuple[dict, dict]:
    """Like merge(), but also returns per-field provenance.

    Each input dict must carry a `source` key naming its origin
    (crossref / openalex / semanticscholar / pdf-metadata / slug).

    Returns (merged_dict, sources_dict) where sources_dict[field] is
    an ordered list [winner, ...verifiers]. A verifier is a source whose
    value equalled the winner's (after normalize) — meaningful cross-
    source confirmation of that field."""
    out: dict = {}
    sources: dict[str, list[str]] = {}
    for d in dicts:
        if not d:
            continue
        src = d.get("source", "?")
        for k, v in d.items():
            if k == "source" or v in (None, "", [], {}):
                continue
            if k not in out:
                out[k] = v
                sources[k] = [src]
                continue
            # Field already claimed by an earlier (higher-precedence)
            # source. If this source's value matches, it's a verifier.
            try:
                if _norm_for_compare(v) == _norm_for_compare(out[k]):
                    if src not in sources[k]:
                        sources[k].append(src)
            except Exception:
                # Un-normalizable (e.g. lists/dicts) → ignore.
                pass
    return out, sources



# ---------- Orchestrator + CLI ----------

def _crossref_record(msg: dict) -> dict:
    """Crossref's record plus the real publisher organisation
    (`publisher_org`); the shared mapper puts the journal name in
    `publisher` and drops the organisation."""
    out = _from_crossref(msg)
    org = str(msg.get("publisher") or "").strip()
    if org:
        out["publisher_org"] = org
    return out


def _openalex_record(work: dict) -> dict:
    """OpenAlex's record plus the ids the matcher needs: each author's
    OpenAlex id (`oa_authors[i].openalex_id`), the journal's ISSN-L
    (`issn_l`) and OpenAlex source id (`oa_source_id`)."""
    out = _from_openalex(work)
    src = (((work or {}).get("primary_location") or {}).get("source") or {})
    if src.get("issn_l"):
        out["issn_l"] = str(src["issn_l"]).strip()
    if src.get("id"):
        out["oa_source_id"] = str(src["id"]).rsplit("/", 1)[-1].strip()
    # The shared mapper skips authorships with no usable name, in order;
    # walk them the same way so ids land on the right entry.
    kept = []
    for a in (work or {}).get("authorships") or []:
        author = (a.get("author") or {}) or {}
        display = (author.get("display_name") or "").strip()
        if display and split_display_name(display)[0]:
            kept.append(str(author.get("id") or "").rsplit("/", 1)[-1].strip())
    oa_authors = out.get("oa_authors") or []
    if len(kept) == len(oa_authors):
        for entry, oa_id in zip(oa_authors, kept):
            if oa_id:
                entry["openalex_id"] = oa_id
    return out


def _collect_api_metadata(doi: str) -> tuple[dict, dict, dict]:
    """Fetch metadata for `doi`. Returns (crossref, openalex, semanticscholar)
    dicts, each empty {} when the API isn't called or returns nothing.

    v0.3 (2026-08-08): Crossref + Semantic Scholar + OpenAlex all wired.
    OA adds the structured institution hierarchy, cited-by count, topics
    hierarchy, FWCI, all-locations, corresponding-author flag, and
    versions — none of which the other two provide."""
    crossref: dict = {}
    openalex: dict = {}
    ss: dict = {}
    msg = crossref_lookup(doi)
    if msg:
        crossref = _crossref_record(msg)
    ss_work = semanticscholar_lookup(doi)
    if ss_work:
        ss = _from_semanticscholar(ss_work)
    oa_work = openalex_lookup(doi)
    if oa_work:
        openalex = _openalex_record(oa_work)
    return crossref, openalex, ss


def _merge_api_meta(crossref: dict, openalex: dict, ss: dict) -> dict:
    """Combine the three API-derived dicts into one canonical metadata
    dict. Precedence for shared fields:
      - title/year/publisher/kind/pages: Crossref > OA > SS
      - authors_detailed / authors_full / author: Crossref > OA > SS
      - affiliations: never copied between sources; each source's own
        list is kept and identity.authors lines them up when read
      - abstract: SS > OA (Crossref doesn't reliably provide one)
      - source_url: Crossref > OA (Crossref canonical DOI URL preferred)
    """
    api_meta = merge(crossref, openalex, ss)
    # Each source keeps its own affiliations (`authors_detailed`,
    # `oa_authors`, `_ss_authors_raw`); identity.authors lines them up
    # per author when they are read.
    # Abstract precedence: SS > OA. merge() above already put SS-if-
    # present-else-OA into api_meta['abstract'] because SS is later in
    # the merge chain and merge() is "first non-empty wins per key".
    # No further work needed for abstract.
    sources = [d.get("source") for d in (crossref, openalex, ss) if d.get("source")]
    if sources:
        api_meta["source"] = "+".join(sources)
    return api_meta


def _fold(s: str) -> str:
    """Lower case without accents, for comparing names across sources."""
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s or ""))
    # Soft hyphens and zero-width marks are invisible in the PDF but split
    # the name in its text: "Holt-\u00adLunstad" must still read "holt-lunstad".
    s = re.sub("[\u00ad\u200b-\u200d\u2060\ufeff]", "", s)
    s = re.sub("[\u2010-\u2013]", "-", s)   # typographic hyphens
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def authors_on_page(records: tuple, page_text: str) -> bool | None:
    """Do the found record's first authors appear on the PDF's own pages?

    True when any of the first three surnames (from whichever of the
    Crossref / OpenAlex / S2 records has authors) is printed on the
    given pages; False when none is; None when no record names anyone
    (nothing to check). Measured 2026-10-29: a title search for "Large
    Language Models Pass the Turing Test" (Jones & Bergen) returned a
    published REVIEW of that paper by Carlson — same title words,
    different authors."""
    for rec in records:
        det = (rec or {}).get("authors_detailed") or []
        names = [_fold(a.get("family")) for a in det[:3] if isinstance(a, dict) and a.get("family")]
        names = [n for n in names if len(n) >= 2 and n != "unknown"]
        if names:
            page = _fold(page_text)
            # Letters on either side end a name, digits and marks do not:
            # "Flesch1," and "Palmerib,*" carry affiliation markers.
            return any(re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", page) for n in names)
    return None


def title_on_page(records: tuple, page_text: str) -> bool | None:
    """Is the found record's title printed on the PDF's first page?

    True / False when a record has a title long enough to test, None
    when none does. Compares letters and digits only, so line breaks,
    hyphenation and ligatures ("ﬁ") in the PDF text don't matter. The
    first 40 characters are enough: subtitles vary between sources.
    Measured 2026-11-11: a PDF printed the DOI of a
    dataset it reuses ABOVE its own DOI on page 1,
    both scored alike, and the import filed it as the dataset's paper."""
    squash = lambda s: re.sub(r"[^a-z0-9]", "", _fold(s))
    for rec in records:
        key = squash((rec or {}).get("title"))[:40]
        if len(key) >= 15:
            return key in squash(page_text)
    return None


def _resolve_by_title(title: str, page_text: str = "") -> tuple[dict, dict, dict]:
    """(crossref, openalex, semanticscholar) dicts for the paper `title`
    names, or three empties.

    Order: Crossref search, then OpenAlex `title.search`, then S2
    `/search/match`. Whichever first yields a DOI hands off to the full
    three-source DOI lookup — a paper found by title then carries exactly
    what a paper found by DOI would.

    When OpenAlex / S2 recognise the work but it has NO DOI, their
    records are the result: title, authors, year, venue, counts, and the
    services' own ids (`oa_paper_id`, `ss_paper_id`). Crossref cannot
    represent such a work — its identifier IS the DOI.

    Measured 2026-09-24 on the 11 corpus papers whose DOI never resolved:
    with correct titles, OpenAlex found 10, S2 9, Crossref 8; 8 of them
    had a DOI the whole time, 2 exist only under the services' own ids.
    """
    if not title_worth_searching(title):
        return {}, {}, {}

    def usable(cr, oa, ss) -> bool:
        # Every path out of here is checked, not just one: on 2026-09-24
        # a masthead line ("Psychology, Public Policy, and Law") went in
        # as the title and Crossref's search returned that journal's
        # "…: Editors." page — the guard on the DOI-scan step never saw it.
        if not (cr or oa or ss):
            return False
        found_title = cr.get("title") or oa.get("title") or ss.get("title") or ""
        if _is_front_matter(str(found_title)):
            return False
        # The authors of what was found must be printed on the PDF's
        # first pages (see authors_on_page); unknown authors pass.
        return not page_text or authors_on_page((cr, oa, ss), page_text) is not False

    found = crossref_search_by_title(title, "", None)
    if found:
        cr, oa, ss = _collect_api_metadata(found)
        if usable(cr, oa, ss):
            return ({**cr, "source": "crossref-search"} if cr else {}), oa, ss

    oa_work = openalex_search_by_title(title)
    oa_doi = ((oa_work or {}).get("doi") or "").replace("https://doi.org/", "").strip().lower()
    if oa_doi:
        cr, oa, ss = _collect_api_metadata(oa_doi)
        if usable(cr, oa, ss):
            return cr, oa, ss

    ss_hit = semanticscholar_match_title(title)
    if ss_hit and ss_hit.get("doi"):
        cr, oa, ss = _collect_api_metadata(ss_hit["doi"])
        if usable(cr, oa, ss):
            return cr, oa, ss

    # No DOI anywhere: build from the services' own records.
    oa = _openalex_record(oa_work) if oa_work and not oa_doi else {}
    ss_work = (semanticscholar_lookup_id(ss_hit["paper_id"])
               if (ss_hit or {}).get("paper_id") and not ss_hit.get("doi") else None)
    ss = _from_semanticscholar(ss_work) if ss_work else {}
    return ({}, oa, ss) if usable({}, oa, ss) else ({}, {}, {})


def _is_registered_paper(doi: str) -> bool:
    """Crossref knows this DOI and it is a paper, not a figure, dataset
    or journal front matter.

    GATE on Crossref: it is the authoritative DOI registry and returns a
    strict 404 for unregistered DOIs, where OpenAlex matches LAXLY (a
    truncated `10.1371/journal` gets some random PLoS paper). Rejects
    non-paper resources (PLoS figure `.g001`, NIMH dataset, grant) and
    journal front matter, which carries its own DOI and is typed like an
    article: one import took "Psychology, Public Policy, and Law: Editors."
    (10.1037//1076-8971.8.4.c2) on 2026-09-24 and was renamed
    noauthorshipindicated-2002."""
    validate = crossref_lookup(doi)
    if not validate:
        return False
    if str(validate.get("type") or "").lower() in _NON_PAPER_TYPES:
        return False
    return not _is_front_matter((validate.get("title") or [""])[0])


def _info_and_page_one(pdf: Path) -> str:
    import fitz
    with fitz.open(str(pdf)) as d:
        info = " ".join(str(v) for v in (d.metadata or {}).values() if v)
    return info + " " + extract_pdf_text(pdf, max_pages=1)


def _dois_from_pii(pdf: Path) -> list[str]:
    return dois_from_pii_text(_info_and_page_one(pdf))


def _dois_from_ssrn(pdf: Path) -> list[str]:
    return dois_from_ssrn_text(_info_and_page_one(pdf))


def extract_metadata(pdf: Path) -> dict:
    """API-only extraction (Corpus v0.1 shipped scope).

    Resolution order (each layer only fills what earlier layers missed):
      1. PDF /Info stream (structured metadata the typesetting software
         embedded — NOT text parsing / OCR).
      2. If /Info has a DOI → Crossref (and OpenAlex + Semantic Scholar
         when the user has keys set) look-up on that DOI.
      3. If no DOI but /Info has a title → title search (Crossref, then
         OpenAlex, then Semantic Scholar — `_resolve_by_title`). If /Info
         has no title either → scan page 1 for the largest-font lines as
         title candidates and search with those. A DOI-less work found
         this way is recorded from the OpenAlex / S2 records themselves.
      4. Slug fallback (filename → surname + year) for anything still
         missing.
      5. Flag `needs_doi: True` if no DOI ever resolved — the UI can
         then prompt the user to paste one in and re-run.

    Returns a dict that also includes `_provenance: {field: [sources]}`
    — per-field origin tracking so the viewer can flag which source
    contributed each metadata value (and which other sources verified
    it by returning the same value).

    Deliberately does NOT do any PDF text scanning (was fragile / OCR-
    prone). If /Info is blank AND the slug/filename doesn't match a
    Crossref search, we fail loudly rather than guessing from body text.
    """
    # PDF /Info stream: read the structured metadata block the typesetting
    # software embedded (title, author, doi). Used ONLY as a lookup seed
    # — we take its DOI (if any) to query Crossref, or its title to run a
    # Crossref search fallback. /Info is deliberately NOT added to the
    # source_dicts below, so its values never enter the final metadata's
    # provenance chain. Crossref (and eventually OA/SS) is the sole
    # source of record; /Info's role is "here's what to look up."
    pdf_info = _from_pdf_metadata(pdf)

    # Filename is NEVER a metadata source either (see comment on the
    # earlier _from_slug removal). Corpus data only comes from APIs.
    api_hit = False
    cr = oa = ss = {}

    doi = (pdf_info.get("doi") or "").strip()
    if doi:
        cr, oa, ss = _collect_api_metadata(doi)
        if cr or oa or ss:
            api_hit = True

    # PDF text fallback: /Info was empty (or its DOI was bogus). Many
    # journals — Nature, Nature Neuroscience, older PLoS, most
    # preprints — deposit empty /Info streams even though the DOI is
    # plainly printed on page 1. Scan the first 3 pages for DOI-shaped
    # tokens and score them against masthead context; try candidates
    # in rank order until one resolves to a paper (not a dataset,
    # figure, or other non-paper resource). This is text-layer
    # extraction, not OCR — clean on born-digital PDFs, no-op on
    # scanned images.
    #
    # Try up to 5 candidates before giving up. Two things can force
    # us past the top-ranked one:
    #  * The top hit might be a truncation of the real DOI (PDF line-
    #    break split it) that Crossref returns nothing for.
    #  * The top hit might resolve to a non-paper resource — a PLoS
    #    figure DOI (.g001), a NIMH dataset DOI, a supplement — in
    #    which case we skip via _NON_PAPER_TYPES and try the next.
    #  * The top hit might be a real paper the PDF only cites (a
    #    dataset source in the author note). A paper whose title is
    #    printed on page 1 wins; failing that, the first registered
    #    paper is kept, as before, for PDFs whose title text is garbled.
    if not api_hit:
        try:
            head_text = extract_pdf_text(pdf, max_pages=3)
            page_one = extract_pdf_text(pdf, max_pages=1)
            ranked = _rank_dois(head_text)
            first_hit = None
            for text_doi, _score in ranked[:5]:
                # GATE on Crossref: Crossref is the authoritative DOI
                # registry and returns strict 404 for unregistered
                # DOIs. OpenAlex does LAX matching (returns "close
                # enough" records for truncated DOIs — e.g.
                # `10.1371/journal` gets you some random PLoS paper).
                # Only pass the DOI to _collect_api_metadata (which
                # queries all three sources) after Crossref validates it.
                if not _is_registered_paper(text_doi):
                    continue
                # Passed both gates — do the full 3-source lookup.
                found = _collect_api_metadata(text_doi)
                if not any(found):
                    continue
                if title_on_page(found, page_one) is not False:
                    cr, oa, ss = found
                    api_hit = True
                    break
                first_hit = first_hit or found
            if not api_hit and first_hit:
                cr, oa, ss = first_hit
                api_hit = True
        except Exception:
            pass  # PDF unreadable / no text layer — fall through to title search

    # Elsevier PII fallback (2026-10-29). Older Elsevier PDFs print no DOI
    # but carry their PII — in /Info's title ("PII: S0010-0285(02)00505-4")
    # or on page 1 — and for the bracketed PII form the DOI is "10.1016/"
    # + the PII. one such PDF imported with no
    # metadata at all because of this. The DOI still has to pass the same
    # registry and paper-type gates as any other.
    #
    # SSRN copies (2026-11-11) print the same kind of id: an SSRN abstract
    # link and no DOI, and the title search missed one
    # working paper although Crossref holds it under its SSRN DOI.
    if not api_hit:
        try:
            for pii_doi in _dois_from_pii(pdf) + _dois_from_ssrn(pdf):
                if _is_registered_paper(pii_doi):
                    cr, oa, ss = _collect_api_metadata(pii_doi)
                    if cr or oa or ss:
                        api_hit = True
                        break
        except Exception:
            pass

    # arXiv stamp fallback (2026-10-29). An arXiv PDF prints its id down
    # the margin ("arXiv:2503.23674v1 [cs.CL] 31 Mar 2025") and no DOI;
    # page-1 title guessing then took the stamp itself as the title.
    # arXiv DOIs (10.48550/arXiv.<id>) are DataCite's, so Crossref does
    # not know them — OpenAlex and Semantic Scholar do. The found record
    # must still name an author printed on the page.
    if not api_hit:
        try:
            text = extract_pdf_text(pdf, max_pages=2)
            for ax_doi in dois_from_arxiv_text(text):
                cr, oa, ss = _collect_api_metadata(ax_doi)
                if (oa or ss) and authors_on_page((cr, oa, ss), text) is not False:
                    api_hit = True
                    break
                cr = oa = ss = {}
        except Exception:
            cr = oa = ss = {}

    # Title-search fallback: still no DOI. Seed with /Info's title; when
    # that is empty (common on older / preprint / repository-copy PDFs),
    # with the largest-font block(s) on page 1. Each seed goes to all
    # three services in turn — see _resolve_by_title.
    if not api_hit:
        # /Info first, then page 1 — ALWAYS both. Page 1 used to be tried
        # only when /Info had no title at all, so a plausible-looking but
        # wrong /Info title ("download", a repository label) was the only
        # seed ever searched. On 2026-09-24 that left Guadagnoli & Lee's
        # Challenge Point unresolved although page 1 printed its exact
        # title and all three services had it.
        seed_titles: list[str] = []
        info_title = (pdf_info.get("title") or "").strip()
        if info_title:
            seed_titles.append(info_title)
        try:
            seed_titles += [t for t in _title_candidates_from_pdf_text(pdf) if t not in seed_titles]
        except Exception:
            pass
        try:
            page_text = extract_pdf_text(pdf, max_pages=2)
        except Exception:
            page_text = ""
        for seed_title in seed_titles:
            cr, oa, ss = _resolve_by_title(seed_title, page_text)
            if cr or oa or ss:
                api_hit = True
                break

    return _finish(cr, oa, ss)


def metadata_for_doi(doi: str) -> dict:
    """Metadata for a DOI the user typed in, with no detection at all.

    Used when automatic resolution picked the wrong record (a later
    version of the paper, a cited paper's DOI) and the user names the
    right one. Returns {} when no service knows the DOI, so the caller
    can refuse instead of storing an empty record."""
    cr, oa, ss = _collect_api_metadata(doi)
    if not (cr or oa or ss):
        return {}
    return _finish(cr, oa, ss)


def _finish(cr: dict, oa: dict, ss: dict) -> dict:
    """Merge the three services' records into the summary's metadata.
    The one place both automatic and user-chosen DOIs end up."""
    source_dicts: list[dict] = []
    for d in (cr, oa, ss):  # NO pdf_info here — it was seed-only
        if d:
            source_dicts.append(d)

    out, provenance = merge_with_provenance(*source_dicts)

    # Affiliations are not copied between sources: each keeps its own
    # field and identity.authors lines them up per author on reading.

    # Overall sources list — the union of every source that contributed
    # anything. Kept for display + interop; the per-field `_provenance`
    # below is the real tracker.
    out["sources"] = [d["source"] for d in source_dicts if d.get("source")]
    out["_provenance"] = provenance
    out.pop("source", None)

    # Flag if we still don't have a real DOI — UI uses this to surface
    # a "paste a DOI" prompt for the paper.
    resolved_doi = (out.get("doi") or "").strip()
    if not resolved_doi or resolved_doi in ("unknown",):
        out["needs_doi"] = True

    return out



