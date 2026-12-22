"""Who cites whom inside one set of papers, matched on DOI only.

A link is a fact about the set, not about either paper: add one paper and
links appear in references nobody touched. So links are always worked out
from the papers' DOIs and reference lists, never stored next to a reference.

DOI only, on purpose: reference author blocks are often a bare surname and
titles are often missing, so fuzzy matching would make false links, which
are worse than missing ones for connection analysis. A caller that wants
title matching does it itself and passes the DOI it found.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .paper_doi import normalize_doi


@dataclass
class Links:
    """doi_to_ids: every paper keyed by its DOI (a list: two copies of one
    paper may share a DOI, and picking one would drop real links);
    outgoing / incoming: id -> sorted ids it cites / that cite it;
    ref_counts: id -> {total, with_doi, linked}."""
    doi_to_ids: dict[str, list[str]] = field(default_factory=dict)
    outgoing:   dict[str, list[str]] = field(default_factory=dict)
    incoming:   dict[str, list[str]] = field(default_factory=dict)
    ref_counts: dict[str, dict]      = field(default_factory=dict)

    @property
    def duplicate_dois(self) -> dict[str, list[str]]:
        """DOIs claimed by more than one paper."""
        return {d: s for d, s in self.doi_to_ids.items() if len(s) > 1}

    @property
    def edges(self) -> list[tuple[str, str]]:
        """Every (citing, cited) pair, sorted."""
        return sorted((src, dst) for src, dsts in self.outgoing.items() for dst in dsts)


def link_papers(paper_dois: dict, ref_dois: dict) -> Links:
    """paper_dois: id -> the paper's own DOI (or None / "unknown");
    ref_dois: id -> its references' DOIs, one entry per reference (None or ""
    for a reference without one). Every id in `ref_dois` gets outgoing and
    ref_counts entries. A paper "citing itself" is a duplicate-DOI artifact
    and is dropped."""
    out = Links()
    for pid, doi in paper_dois.items():
        doi = normalize_doi(doi)
        if doi:
            out.doi_to_ids.setdefault(doi, []).append(pid)
    for ids in out.doi_to_ids.values():
        ids.sort()

    for pid, refs in ref_dois.items():
        with_doi = 0
        cited: set[str] = set()
        for raw in refs:
            rdoi = normalize_doi(raw)
            if not rdoi:
                continue
            with_doi += 1
            for target in out.doi_to_ids.get(rdoi, ()):
                if target != pid:
                    cited.add(target)
        out.outgoing[pid] = sorted(cited)
        out.ref_counts[pid] = {"total": len(refs), "with_doi": with_doi, "linked": len(cited)}
        for target in cited:
            out.incoming.setdefault(target, []).append(pid)
    for pid in out.incoming:
        out.incoming[pid] = sorted(set(out.incoming[pid]))
    return out
