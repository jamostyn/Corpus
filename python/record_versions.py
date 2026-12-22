"""Which version of Corpus filled a saved paper, and what each version added.

Every summary says in its front matter which record version wrote it
(`record_version: 2`; no such line means 1, everything saved before
2026-12). When an update makes Corpus keep more about a paper, papers
saved earlier lack it. `record_refresh` counts them and fills them in
when the person asks.

A future update that adds a field ADDS ONE LINE to `VERSIONS` and nothing
else: the count, the words on screen, the lookup and the writing all read
this table. A field named here must
  * come from `extract_metadata`'s record of that service, under that name;
  * be written by `prefill_summary.render_frontmatter` under that name.
`list.key` means a key inside each entry of a saved JSON list; only
`oa_authors.<key>` is supported (entries are matched by author name).
Services: Crossref and OpenAlex (`record_lookup.SERVICES`). Semantic
Scholar needs a reader there first.

No Flask, no network, no files here.
"""
from __future__ import annotations

from dataclasses import dataclass

from identity.index import _json_list

FIELD = "record_version"


@dataclass(frozen=True)
class RecordVersion:
    number: int
    # {service: {front matter field: the words the person sees}}
    adds: dict


VERSIONS = (
    RecordVersion(2, {
        "crossref": {"publisher_org": "publisher"},
        "openalex": {"issn_l": "journal ID", "oa_source_id": "journal ID",
                     "oa_authors.openalex_id": "author IDs"},
    }),
)
CURRENT = VERSIONS[-1].number


def version_of(fm: dict) -> int:
    try:
        return max(1, int(str(fm.get(FIELD)).strip()))
    except ValueError:
        return 1


def typed_in(fm: dict) -> bool:
    """The person typed this paper's details; they are never looked up."""
    return str(fm.get("user_entered")).strip().lower() == "true"


def _lacks(fm: dict, field: str) -> bool:
    """A field that is there but blank was blanked by someone: not missing."""
    name, _, key = field.partition(".")
    if not key:
        return name not in fm
    return any(isinstance(e, dict) and not e.get(key) for e in _json_list(fm.get(name)))


def missing(fm: dict) -> dict:
    """{service: [field]} this paper lacks because an older version saved it."""
    if typed_in(fm):
        return {}
    have, out = version_of(fm), {}
    for v in VERSIONS:
        if v.number > have:
            for service, fields in v.adds.items():
                lacking = [f for f in fields if _lacks(fm, f)]
                if lacking:
                    out.setdefault(service, []).extend(lacking)
    return out


def words(fields) -> list[str]:
    """What the person calls these fields, each once, in the table's order."""
    fields = set(fields)
    return list(dict.fromkeys(w for v in VERSIONS for named in v.adds.values()
                              for f, w in named.items() if f in fields))
