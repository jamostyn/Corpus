"""A paper's details as the user states them (Edit details).

Automatic resolution sometimes lands on the wrong record: a conference
paper matched to the later journal article with a near-identical title
(same authors, so every check passes), or a DOI printed on page 1 that
belongs to a cited paper. The user then either names the right DOI, or —
for work with no DOI, like most conference proceedings — types the
details in.

Either choice is recorded in the summary (`user_doi` / `user_entered`)
and Re-extract reads it back through `user_metadata_from_fm`, so the
correction is not undone by the lookup it corrected.

No Flask here; the routes are in paper_edit_api.py.
"""
from __future__ import annotations

import re

from _api_http import split_display_name, surname_initial

_YEAR_RE = re.compile(r"^\d{4}$")


def parse_authors(text: str) -> list[dict]:
    """`Li, Jianhua; Sun, Yinghao; Deng, Sophia W.` → author entries.

    Semicolons separate authors because a comma already separates family
    from given name. Each name goes through `split_display_name`, the
    same splitter the API mappers use, so "Jianhua Li" works too."""
    out = []
    for raw in (text or "").split(";"):
        family, given = split_display_name(raw.strip())
        if family:
            out.append({"family": family, "given": given, "institutions": []})
    return out


def manual_metadata(title: str, year: str, authors: str, venue: str = "") -> dict:
    """Metadata built only from what the user typed. No lookups.

    Raises ValueError with a message for the form when a field the slug
    or the citation needs is missing."""
    title = " ".join((title or "").split())
    year = (str(year or "")).strip()
    detailed = parse_authors(authors)
    if not title:
        raise ValueError("Title is required.")
    if not _YEAR_RE.match(year):
        raise ValueError("Year must be four digits.")
    if not detailed:
        raise ValueError("At least one author is required.")
    first = detailed[0]
    initial = f"{first['given'].strip()[0]}." if first["given"].strip() else ""
    return {
        "title": title,
        "year": year,
        "authors_detailed": detailed,
        "authors_full": [surname_initial(a["family"], a["given"]) for a in detailed],
        "author": f"{first['family']}, {initial}".strip(", ").strip(),
        "publisher": " ".join((venue or "").split()) or "unknown",
        "doi": "",
        "sources": ["user"],
        "user_entered": True,
    }


def authors_text(fm: dict) -> str:
    """The summary's authors in the form's `Family, Given; …` shape —
    the inverse of `parse_authors`, so the form opens filled in."""
    detailed = fm.get("authors_detailed") or []
    if detailed:
        return "; ".join(
            f"{a.get('family', '')}, {a.get('given', '')}".strip(", ")
            for a in detailed if isinstance(a, dict) and a.get("family"))
    return "; ".join(str(a) for a in fm.get("authors_full") or [])


def user_metadata_from_fm(fm: dict) -> dict | None:
    """Re-extract's input for a paper the user corrected, else None.

    `user_doi` → that DOI's record ({} when no service answers, which the
    caller must refuse rather than write). `user_entered` → the summary's
    own fields, with no lookup at all."""
    from extract_metadata import metadata_for_doi
    doi = str(fm.get("user_doi") or "").strip()
    if doi:
        meta = metadata_for_doi(doi)
        if meta:
            meta["user_doi"] = doi
        return meta
    if str(fm.get("user_entered")).lower() == "true":
        return manual_metadata(str(fm.get("title") or ""), str(fm.get("year") or ""),
                               authors_text(fm), str(fm.get("publisher") or ""))
    return None
