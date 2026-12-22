"""Institutions: one cleaned name, then ROR first.

An institution is decided per author per paper: an institution's papers
are the papers on which it was printed for one of its authors, never all
the papers of everyone who was ever there.

Rules:
  * ROR id (bare, lower case) decides when present.
  * A name without a ROR joins a ROR institution when, on the same paper
    and author, OpenAlex read that very string and found exactly one
    institution, or when its cleaned name is a name of exactly one ROR
    institution. Otherwise it stands alone; two or more candidates are
    offered as "possibly the same".
  * "X University" and "University of X" are never joined by name
    (Northfield University is not the University of Northfield).
"""
from __future__ import annotations

import re

from . import ids
from .names import fold, slug, words

# A comma part with a word starting with one of these (or holding one of
# the phrases) is the institution itself.
_STEMS = ("universit", "college", "institut", "hospital", "academ", "polytechn",
          "politecn", "centre", "center", "laborator", "foundation", "klinik",
          "clinic", "council", "agency", "hochschule", "ecole", "escuela",
          "museum", "observator", "corporation", "society", "ministry", "cnrs",
          "inserm", "nih", "csic", "riken")
_PHRASES = ("max planck", "fraunhofer", "school of medicine", "medical school",
            "business school", "school of economics")
# A leading part that names a unit inside the institution.
_UNIT = re.compile(r"^(department|dept|school|faculty|division|unit|section|"
                   r"program|programme|graduate school|lab|laboratory|chair|"
                   r"group|centre for|center for|institute of|institute for)\b")
_ABBREV = ((re.compile(r"\buniv\b\.?", re.I), "University"),
           (re.compile(r"\binst\b\.?", re.I), "Institute"),
           (re.compile(r"\bdept\b\.?", re.I), "Department"),
           (re.compile(r"\s*&\s*"), " and "))


def _expand(s: str) -> str:
    for pat, rep in _ABBREV:
        s = pat.sub(rep, s)
    s = re.sub(r"^\s*the\s+", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" ,;")


def _is_institution(part: str) -> bool:
    f = fold(part)
    if _UNIT.match(f):
        return False
    return (any(w.startswith(st) for w in words(part) for st in _STEMS)
            or any(ph in f for ph in _PHRASES))


def clean_name(raw) -> tuple[str, str]:
    """(institution name, department) from one printed affiliation.

    "Department of Psychology, Univ. of X, Springfield, USA" ->
    ("University of X", "Department of Psychology"). With no part that
    looks like an institution, the whole string is the name.
    """
    s = _expand(str(raw or ""))
    parts = [p.strip() for p in re.split(r"[,;]", s) if p.strip()]
    if not parts:
        return "", ""
    for i, p in enumerate(parts):
        if _is_institution(p):
            return p, ", ".join(parts[:i])
    if len(parts) > 1 and _UNIT.match(fold(parts[0])):
        return parts[1], parts[0]
    return parts[0] if len(parts) == 1 else s, ""


def name_key(raw) -> str:
    """Comparison form of a cleaned institution name ("" when empty)."""
    return slug(clean_name(raw)[0])


def key_for(ror_id: str, name: str) -> str:
    if ror_id:
        return f"ror-{ror_id}"
    return name_key(name) or "unknown"


def cluster(occurrences: list[dict]) -> tuple[dict, dict]:
    """Group institution occurrences.

    Each occurrence: {name, ror, country_code, type, lineage, source,
    slug, author (occurrence id), oa_raw (the author's OA raw strings),
    oa_single_ror (the author's only OA ROR on that paper, or "")}.
    Returns (key per occurrence index, possibly-same pairs {key: {keys}}).
    """
    by_name_to_rors: dict[str, set] = {}
    for o in occurrences:
        r = ids.ror(o.get("ror"))
        o["_ror"] = r
        if r:
            by_name_to_rors.setdefault(name_key(o["name"]), set()).add(r)
    keys: list[str] = []
    maybe: dict[str, set] = {}
    for o in occurrences:
        if o["_ror"]:
            keys.append(key_for(o["_ror"], ""))
            continue
        single = o.get("oa_single_ror") or ""
        raw = o.get("oa_raw") or ()
        if single and o["name"].strip() in raw:
            keys.append(key_for(single, ""))
            continue
        nk = name_key(o["name"])
        cands = by_name_to_rors.get(nk) or set()
        if len(cands) == 1:
            keys.append(key_for(next(iter(cands)), ""))
            continue
        k = key_for("", o["name"])
        keys.append(k)
        for r in cands:
            maybe.setdefault(k, set()).add(key_for(r, ""))
            maybe.setdefault(key_for(r, ""), set()).add(k)
    return keys, maybe
