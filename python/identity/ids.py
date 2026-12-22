"""Identifier clean-up: one bare form per id kind, whatever the source wrote."""
from __future__ import annotations

import re

_ORCID = re.compile(r"(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])")
_ROR = re.compile(r"(?:ror\.org/)?([0-9a-z]{6,12})\s*$", re.I)
_OA = re.compile(r"(?:openalex\.org/)?([AISW]\d+)\s*$", re.I)
_ISSN = re.compile(r"^(\d{4})-?(\d{3}[\dX])$")


def orcid(v) -> str:
    """"https://orcid.org/0000-0001-2345-678x" -> "0000-0001-2345-678X"."""
    m = _ORCID.search(str(v or ""))
    return "-".join(m.groups()).upper() if m else ""


def ror(v) -> str:
    """"https://ror.org/01ABC23xy " -> "01abc23xy" ."""
    m = _ROR.search(str(v or "").strip())
    return m.group(1).lower() if m else ""


def openalex(v) -> str:
    """"https://openalex.org/A5023888391" -> "A5023888391"."""
    m = _OA.search(str(v or "").strip())
    return m.group(1).upper() if m else ""


def issn(v) -> str:
    """"00963445", " 0096-344x " -> "0096-3445" / "0096-344X"; anything else -> ""."""
    s = re.sub(r"[\s\u2010-\u2015]", "", str(v or "")).strip("\"'").upper()
    m = _ISSN.match(s)
    return f"{m.group(1)}-{m.group(2)}" if m else ""


def issns(values) -> list[str]:
    if isinstance(values, str):
        values = [values]
    out: list[str] = []
    for v in values or []:
        i = issn(v)
        if i and i not in out:
            out.append(i)
    return out
