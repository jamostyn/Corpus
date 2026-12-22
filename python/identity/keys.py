"""Entity keys: the one place that makes them, and the old forms kept as aliases.

Every key is safe in a note link (letters, digits, ".", "_", "-"; at most
200 characters) — notes keep links as `data-open-<kind>="<key>"` and drop
any value outside that set.

Authors keep the familiar `<family>-<first given name or initial>` shape.
When two people want the same key, the one known only by name keeps it and
the others get their middle initials, then the last four characters of an
id, then `-2`, `-3` in order of their earliest paper. Names with no Latin
letters use their id, else a short fixed code made from the name.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

from .names import slug

SAFE_KEY = re.compile(r"^[A-Za-z0-9._-]{1,200}$")


def _short_code(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def safe(key: str, fallback_text: str, prefix: str) -> str:
    key = key[:200].strip("-")
    if key and SAFE_KEY.match(key):
        return key
    return f"{prefix}-{_short_code(fallback_text)}"


def author_base(name, ids_: dict, raw_text: str) -> str:
    fam = "-".join(name.family)
    if not fam:
        for kind, prefix in (("orcid", "orcid"), ("openalex_id", "oa"), ("ss_id", "s2")):
            if ids_.get(kind):
                return safe(f"{prefix}-{ids_[kind]}", raw_text, "author")
        return safe("", raw_text, "author")
    return safe(f"{fam}-{name.first}" if name.first else fam, raw_text, "author")


def assign_author_keys(people: list[dict]) -> None:
    """people: [{base, name, ids {kind: value}, has_ids, first_slug}] -> sets `key`."""
    by_base: dict = {}
    for p in people:
        by_base.setdefault(p["base"], []).append(p)
    taken = set(by_base)
    for base, group in by_base.items():
        if len(group) == 1:
            group[0]["key"] = base
            continue
        group.sort(key=lambda p: (p["has_ids"], p["first_slug"]))
        plain = group[0] if not group[0]["has_ids"] else None
        if plain:
            plain["key"] = base
        rest = [p for p in group if p is not plain]
        for p in rest:
            for cand in _suffixes(base, p):
                if cand not in taken:
                    p["key"] = cand
                    taken.add(cand)
                    break


def _suffixes(base: str, p: dict):
    middle = "-".join(p["name"].given[1:])
    if middle:
        yield safe(f"{base}-{middle}", base, "author")
    for kind in ("orcid", "openalex_id", "ss_id"):
        v = p["ids"].get(kind)
        if v:
            yield safe(f"{base}-{re.sub(r'[^A-Za-z0-9]', '', v)[-4:].lower()}", base, "author")
    n = 2
    while True:
        yield f"{base}-{n}"
        n += 1


# ---------- The keys earlier versions made (aliases only) ------------

def _old_norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()


def legacy_author_key(family: str, given: str) -> str:
    fam = _old_norm(family)
    giv = _old_norm(given.split()[0] if given else "")
    return f"{fam}-{giv}" if giv else fam


def legacy_institution_key(name: str, ror: str) -> str:
    if ror:
        m = re.search(r"([a-z0-9]+)$", ror.strip())
        if m:
            return f"ror-{m.group(1)}"
    return _old_norm(name) or "unknown"


def legacy_journal_key(name: str, issns: list) -> str:
    if issns:
        v = str(issns[0]).strip().upper().replace(" ", "")
        return f"issn-{v}" if v else ""
    return _old_norm(name) or "unknown"


def name_slug(s: str) -> str:
    return slug(s)
