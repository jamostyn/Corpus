"""Journals: every ISSN counts, ISSN-L names the journal.

Rules:
  * Papers sharing any ISSN (print, electronic or ISSN-L, in any order
    or hyphenation) are the same journal.
  * The key is `issn-<ISSN-L>` when any of its papers carries the ISSN-L,
    else `issn-<lowest ISSN>`.
  * A paper with no ISSN joins an ISSN journal only when exactly one has
    the same cleaned name; with two or more it stands alone and they are
    offered as "possibly the same". Abbreviations are never expanded by
    guess, and the words after a colon are kept, so sub-journals
    ("...: General", "...: Human Perception and Performance") stay apart.
"""
from __future__ import annotations

import re

from . import ids
from .names import fold, words


def name_key(name) -> str:
    """"The Brain & Cognition" -> "brain-and-cognition"."""
    s = re.sub(r"\s*&\s*", " and ", fold(name))
    w = words(s)
    if w and w[0] == "the":
        w = w[1:]
    return "-".join(w)


class _UF:
    def __init__(self):
        self.p: dict = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def cluster(papers: list[dict]) -> tuple[dict, dict]:
    """papers: [{slug, name, issns: [normalised], issn_l}] (venue known).

    Returns ({slug: key}, {key: {possibly-same keys}}).
    """
    uf = _UF()
    for p in papers:
        all_issns = list(p["issns"]) + ([p["issn_l"]] if p.get("issn_l") else [])
        for i in all_issns:
            uf.find(i)
        for a, b in zip(all_issns, all_issns[1:]):
            uf.union(a, b)
    groups: dict = {}
    for p in papers:
        all_issns = list(p["issns"]) + ([p["issn_l"]] if p.get("issn_l") else [])
        if all_issns:
            g = groups.setdefault(uf.find(all_issns[0]), {"issns": set(), "issn_l": set(), "names": set()})
            g["issns"].update(all_issns)
            if p.get("issn_l"):
                g["issn_l"].add(p["issn_l"])
            g["names"].add(name_key(p["name"]))
    group_key = {}
    for root, g in groups.items():
        pick = min(g["issn_l"]) if g["issn_l"] else min(g["issns"])
        group_key[root] = f"issn-{pick}"
    name_to_groups: dict = {}
    for root, g in groups.items():
        for n in g["names"]:
            name_to_groups.setdefault(n, set()).add(group_key[root])
    out: dict = {}
    maybe: dict = {}
    for p in papers:
        all_issns = list(p["issns"]) + ([p["issn_l"]] if p.get("issn_l") else [])
        if all_issns:
            out[p["slug"]] = group_key[uf.find(all_issns[0])]
            continue
        nk = name_key(p["name"]) or "unknown"
        cands = name_to_groups.get(nk) or set()
        if len(cands) == 1:
            out[p["slug"]] = next(iter(cands))
            continue
        out[p["slug"]] = nk
        for c in cands:
            maybe.setdefault(nk, set()).add(c)
            maybe.setdefault(c, set()).add(nk)
    return out, maybe


def enrichment_issn(issns: list[str], issn_l: str = "") -> str:
    """The ISSN a journal is looked up and cached by: the one its key
    uses (ISSN-L, else the lowest)."""
    return issn_l or (min(issns) if issns else "")


def paper_issns(fm: dict) -> tuple[list[str], str]:
    """(all normalised ISSNs, ISSN-L) stored on one paper."""
    from_list = ids.issns([_unquote(x) for x in _as_list(fm.get("issn"))])
    issn_l = ids.issn(_unquote(fm.get("issn_l") or ""))
    return from_list, issn_l


def _as_list(v):
    if isinstance(v, str):
        return [v]
    return list(v or [])


def _unquote(s) -> str:
    s = str(s).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1].strip()
    return s
