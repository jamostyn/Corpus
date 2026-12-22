"""Name cleaning shared by the author, institution and journal matchers.

One fold for every comparison, so two spellings of one name compare the
same everywhere ("Søren" and "Soren", "Straße" and "Strasse", "Müller" and
"Muller"). "Mueller" stays different: without an id there is no telling a
transliteration from another person.
"""
from __future__ import annotations

import re
import unicodedata

# Letters NFKD does not split into a base letter plus a mark.
_SPECIAL = str.maketrans({
    "ø": "o", "Ø": "O", "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE",
    "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "þ": "th", "Þ": "TH", "ı": "i",
})
# Invisible marks that split a word in extracted text.
_INVISIBLE = re.compile("[\u00ad\u200b-\u200d\u2060\ufeff]")


def fold(s) -> str:
    """Lower case ASCII without accents; other characters kept."""
    s = _INVISIBLE.sub("", str(s or "")).translate(_SPECIAL)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.encode("ascii", "ignore").decode("ascii").lower()


def words(s) -> list[str]:
    """Folded alphanumeric words."""
    return [w for w in re.split(r"[^a-z0-9]+", fold(s)) if w]


def slug(s) -> str:
    """Folded words joined by hyphens ("" when nothing is left)."""
    return "-".join(words(s))


def given_parts(given) -> list[str]:
    """Given names as a list of folded parts; initials stay one letter.

    "J. A." / "J.A." / "JA" / "John A." -> ["j", "a"] / ["j", "a"] /
    ["j", "a"] / ["john", "a"]. A run of two or three capitals written
    together is read as initials, as publishers print them ("JA Smith").
    """
    out: list[str] = []
    for tok in re.split(r"[\s.]+", str(given or "").strip()):
        tok = tok.strip("-,;")
        if not tok:
            continue
        raw = _INVISIBLE.sub("", tok)
        if 2 <= len(raw) <= 3 and raw.isalpha() and raw.isupper():
            out.extend(c for c in fold(raw))
            continue
        for part in tok.split("-"):          # "Jean-Paul" -> jean, paul
            w = "".join(words(part))
            if w:
                out.append(w)
    return out


def given_compatible(a: list[str], b: list[str]) -> bool:
    """Do two given-name part lists fit one person?

    Part by part: two full words must be equal, an initial must match the
    other's first letter. A missing part fits (one source prints only the
    first name). An empty given fits anything (weak; callers decide).
    """
    if a and b and "".join(a) == "".join(b):
        return True                          # "Min Seo" = "MinSeo"
    for x, y in zip(a, b):
        if len(x) > 1 and len(y) > 1:
            if x != y:
                return False
        elif x[0] != y[0]:
            return False
    return True


def is_initials_only(parts: list[str]) -> bool:
    return bool(parts) and all(len(p) == 1 for p in parts)
