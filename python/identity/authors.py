"""Authors: line up each paper's author lists, then decide who is who.

Per paper (`line_up`): the winning `authors_detailed` list is the base.
OpenAlex's `oa_authors` and Semantic Scholar's `_ss_authors_raw` are
paired to it by position when the lists are the same length and every
pair fits by name; otherwise only where exactly one entry fits one base
author both ways. Two different ORCIDs never pair. Each source keeps its
own affiliations. A Crossref-list name that an old import copied there
(`copied_names`) is dropped from that author.

Across papers (`cluster`):
  1. Ids first: same ORCID, then same OpenAlex author id, then same
     Semantic Scholar author id. A join that would put two different
     values of one id kind in one person is refused.
  2. Same written name among people known only by name: joined.
     When each names institutions and they share none (and no
     co-author), they are only offered as "possibly the same".
  3. A person known only by name joins another only when that is the
     only one their name fits AND either they share an institution or a
     co-author, or the first name is written out the same ("John" =
     "John") with no clash of institutions. Otherwise both are offered
     as "possibly the same".
"""
from __future__ import annotations

from . import ids
from .names import words
from .people import Name, fits_words, parse, same_person_name, strong_name_match

ID_KINDS = ("orcid", "openalex_id", "ss_id")


def _ss_fits(name: Name, ss: dict) -> bool:
    return fits_words(name, words(ss.get("name")))


def _oa_fits(name: Name, oa: dict) -> bool:
    other = parse(oa.get("family"), oa.get("given"))
    if same_person_name(name, other):
        return True
    raw = words(oa.get("raw_author_name"))
    return bool(raw) and fits_words(name, raw)


def _ids_conflict(a: str, b: str) -> bool:
    return bool(a and b and a != b)


def _pair(base_names, others, fits, other_orcid) -> dict:
    """{base index: other index}; see module docstring."""
    def ok(i, j):
        if _ids_conflict(base_names[i][1], other_orcid(others[j])):
            return False
        return fits(base_names[i][0], others[j])
    n = len(base_names)
    if n and n == len(others) and all(ok(i, i) for i in range(n)):
        return {i: i for i in range(n)}
    fit = {(i, j) for i in range(n) for j in range(len(others)) if ok(i, j)}
    out = {}
    for i in range(n):
        js = [j for (bi, j) in fit if bi == i]
        if len(js) == 1:
            j = js[0]
            if sum(1 for (bi, bj) in fit if bj == j) == 1:
                out[i] = j
    return out


def _clean_str_list(v) -> list[str]:
    if isinstance(v, str):
        v = [v]
    return [str(s).strip().strip("\"'").strip() for s in (v or []) if str(s).strip().strip("\"'").strip()]


def _family_word(family) -> str:
    """The word old imports matched authors by."""
    return (str(family or "").lower().split() or [""])[0]


def _first_with_names(records, word_of, names_of) -> dict:
    """{family word: (names, record)}: the record old imports took for every
    author with that word, the first one that has affiliations at all."""
    out: dict = {}
    for r in records:
        word, names = word_of(r), list(dict.fromkeys(names_of(r)))
        if word and names:
            out.setdefault(word, (names, r))
    return out


def _bare(name: str) -> str:
    """Compared without quotes and backslashes: the two lists are stored in
    different formats, which escape them differently."""
    return name.replace("\\", "").replace('"', "")


def copied_names(names: list[str], sources: list[tuple[list[str], str]]) -> dict:
    """{name: whose record it came from} for the names in one author's
    stored list that an old import copied there.

    That import went through `sources` in order, took for each author the
    first record with the same first family-name word, whoever's it was, and
    added its names not yet in the list to the END, in the record's order.
    So a name is a copy only if that record printed it, all of the record's
    names are in the list, and only other copies follow it. Anything else is
    the author's own from Crossref, even when a co-author's record has it
    too. (One case can't be told apart: Crossref itself gave the author the
    very names of that record, last in its list.)"""
    out: dict = {}
    end = len(names)
    bare = [_bare(n) for n in names]
    for theirs, whose in reversed(sources):
        order = [_bare(n) for n in theirs]
        if not set(order) <= set(bare):
            continue
        left = len(order)
        while end and bare[end - 1] in order[:left]:
            end -= 1
            left = order.index(bare[end])
            out[names[end]] = whose
    return out


def line_up(fm: dict, oa_authors: list, ss_authors: list) -> list[dict]:
    """The paper's authors, one entry per person, every source merged.

    Entry: {index, family, given, name (Name), orcid, openalex_id, ss_id,
    position, is_corresponding, institutions [{name, ror, country_code,
    type, lineage, source}], oa_raw_affiliations, h_index, papers_count,
    citation_count, sources, copied ({name: whose record}, see
    `copied_names`), src_index (place in the stored list it came
    from), from_oa (base was OpenAlex's list), oa_index (place in the
    stored oa_authors list, or None), ss_index}.
    """
    raw_base = fm.get("authors_detailed") or []
    if not isinstance(raw_base, list):
        raw_base = []
    base_at = [i for i, a in enumerate(raw_base) if isinstance(a, dict) and str(a.get("family") or "").strip()]
    oa_at = [i for i, a in enumerate(oa_authors or []) if isinstance(a, dict) and a.get("family")]
    base = [raw_base[i] for i in base_at]
    oa_list = [oa_authors[i] for i in oa_at]
    ss_list = [a for a in (ss_authors or []) if isinstance(a, dict) and a.get("name")]
    from_oa_base = False
    if not base and oa_list:
        base, base_at, from_oa_base = oa_list, oa_at, True

    names = [(parse(a.get("family"), a.get("given")), ids.orcid(a.get("orcid"))) for a in base]
    oa_pair = {i: i for i in range(len(base))} if from_oa_base else \
        _pair(names, oa_list, _oa_fits, lambda o: ids.orcid(o.get("orcid")))
    ss_pair = _pair(names, ss_list, _ss_fits, lambda s: ids.orcid(s.get("orcid")))

    oa_names_by_author = {i: {str(x.get("name") or "").strip() for x in (oa_list[j].get("institutions") or [])
                              if isinstance(x, dict)} for i, j in oa_pair.items()}
    ss_names_by_author = {i: set(_clean_str_list(ss_list[j].get("affiliations"))) for i, j in ss_pair.items()}
    # Which record an old import would have copied from, per family word.
    oa_first = _first_with_names(
        oa_list, lambda o: _family_word(o.get("family")),
        lambda o: [n for x in (o.get("institutions") or []) if isinstance(x, dict) and (n := str(x.get("name") or "").strip())])
    ss_first = _first_with_names(
        ss_list, lambda s: (str(s["name"]).lower().split() or [""])[-1], lambda s: _clean_str_list(s.get("affiliations")))

    out = []
    n = len(base)
    for i, a in enumerate(base):
        oa = oa_list[oa_pair[i]] if i in oa_pair else {}
        ss = ss_list[ss_pair[i]] if i in ss_pair else {}
        own = oa_names_by_author.get(i, set()) | ss_names_by_author.get(i, set())
        copied: dict = {}
        if not from_oa_base and isinstance(a.get("institutions"), list):
            word, sources_ = _family_word(a.get("family")), []
            if word in oa_first:
                names_, o = oa_first[word]
                sources_.append((names_, f'{o.get("given") or ""} {o.get("family")}'.strip()))
            if word in ss_first:
                names_, s_ = ss_first[word]
                sources_.append((names_, str(s_["name"]).strip()))
            copied = copied_names(_clean_str_list(a["institutions"]), sources_)
        insts: list[dict] = []
        seen: set = set()

        def add(name, source, ror="", country="", typ="", lineage=()):
            name = str(name or "").strip()
            if not name or (name, ids.ror(ror)) in seen:
                return
            seen.add((name, ids.ror(ror)))
            insts.append({"name": name, "ror": ids.ror(ror), "country_code": str(country or "").strip().upper(),
                          "type": str(typ or "").strip(), "lineage": [str(x) for x in (lineage or []) if x],
                          "source": source})
        for x in oa.get("institutions") or []:
            if isinstance(x, dict):
                add(x.get("name"), "openalex", x.get("ror"), x.get("country_code"), x.get("type"), x.get("lineage"))
        if not from_oa_base:
            legacy = a.get("institution")
            for s in _clean_str_list(a.get("institutions")) + _clean_str_list(legacy):
                if s in copied or s in own:
                    continue        # an old import's copy, or shown from the source's own record
                add(s, "crossref")
        for s in _clean_str_list(ss.get("affiliations")):
            add(s, "semanticscholar")
        pos = str((oa.get("position") if oa else "") or a.get("position") or "").lower()
        sources = set()
        if not from_oa_base:
            sources.add("crossref")
        if oa:
            sources.add("openalex")
        if ss:
            sources.add("semanticscholar")
        orcid_from = []
        for src_name, rec in (("openalex", oa), ("crossref", {} if from_oa_base else a), ("semanticscholar", ss)):
            if ids.orcid(rec.get("orcid")):
                orcid_from.append(src_name)
        orcid = ids.orcid(oa.get("orcid")) or ids.orcid(a.get("orcid")) or ids.orcid(ss.get("orcid"))
        out.append({
            "index": i,
            "family": str(a.get("family") or "").strip(),
            "given": str(a.get("given") or "").strip(),
            "name": names[i][0],
            "orcid": orcid,
            "orcid_from": orcid_from,
            "openalex_id": ids.openalex(oa.get("openalex_id")),
            "ss_id": str(ss.get("ss_id") or "").strip(),
            "position": pos or _position_from_index(i, n),
            "is_corresponding": bool(oa.get("is_corresponding")),
            "institutions": insts,
            "oa_raw_affiliations": [str(r).strip() for r in (oa.get("raw_affiliations") or []) if str(r).strip()],
            "h_index": ss.get("h_index") if isinstance(ss.get("h_index"), int) else None,
            "papers_count": ss.get("papers_count") if isinstance(ss.get("papers_count"), int) else None,
            "citation_count": ss.get("citation_count") if isinstance(ss.get("citation_count"), int) else None,
            "sources": sources,
            "copied": copied,
            "src_index": base_at[i],
            "from_oa": from_oa_base,
            "oa_index": oa_at[oa_pair[i]] if i in oa_pair else None,
            "ss_index": ss_pair.get(i),
        })
    return out


def _position_from_index(i: int, n: int) -> str:
    if n <= 1 or i == 0:
        return "first"
    return "last" if i == n - 1 else "middle"


class _People:
    """Union-find over occurrences that refuses joins with clashing ids."""

    def __init__(self, occ):
        self.parent = list(range(len(occ)))
        self.ids = [{k: ({o[k]} if o.get(k) else set()) for k in ID_KINDS} for o in occ]

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def clash(self, a, b) -> bool:
        ra, rb = self.find(a), self.find(b)
        return any(self.ids[ra][k] and self.ids[rb][k] and self.ids[ra][k] != self.ids[rb][k]
                   for k in ID_KINDS)

    def union(self, a, b, force=False) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        if not force and self.clash(ra, rb):
            return False
        lo, hi = min(ra, rb), max(ra, rb)
        self.parent[hi] = lo
        for k in ID_KINDS:
            self.ids[lo][k] |= self.ids[hi][k]
        return True

    def has_ids(self, root) -> bool:
        return any(self.ids[root][k] for k in ID_KINDS)


def cluster(occ: list[dict]) -> tuple[list[int], dict]:
    """occ: occurrences, each a line_up entry plus `slug`, `inst_keys`
    (set of institution keys) and `coauthors` (set of folded family
    names of the paper's other authors).

    Returns (root index per occurrence, {root: {other roots}}) where the
    second maps each person to the people they are possibly the same as.
    """
    uf = _People(occ)
    for kind in ID_KINDS:
        first: dict = {}
        for i, o in enumerate(occ):
            v = o.get(kind)
            if not v:
                continue
            if v in first:
                uf.union(first[v], i)
            else:
                first[v] = i

    def evidence(ma, mb) -> bool:
        ia = set().union(*(occ[m]["inst_keys"] for m in ma))
        ib = set().union(*(occ[m]["inst_keys"] for m in mb))
        if ia & ib:
            return True
        ca = set().union(*(occ[m]["coauthors"] for m in ma))
        cb = set().union(*(occ[m]["coauthors"] for m in mb))
        return bool(ca & cb)

    def conflicting(ma, mb) -> bool:
        """Both sides name institutions, none shared, no shared co-author."""
        ia = set().union(*(occ[m]["inst_keys"] for m in ma))
        ib = set().union(*(occ[m]["inst_keys"] for m in mb))
        return bool(ia and ib) and not evidence(ma, mb)

    maybe: dict = {}

    # Same written name among people known only by name: joined unless
    # each names other institutions (then: possibly the same).
    written: dict = {}
    for i, o in enumerate(occ):
        nm = o["name"]
        if nm.family and not any(o.get(k) for k in ID_KINDS):
            written.setdefault((nm.family, "".join(nm.given)), []).append(i)
    for group in written.values():
        reps: list[list[int]] = []
        for i in group:
            for members in reps:
                if not conflicting(members, [i]):
                    uf.union(members[0], i)
                    members.append(i)
                    break
            else:
                reps.append([i])
        for x in range(len(reps)):
            for y in range(x + 1, len(reps)):
                maybe.setdefault(reps[x][0], set()).add(reps[y][0])
                maybe.setdefault(reps[y][0], set()).add(reps[x][0])

    def people():
        groups: dict = {}
        for i in range(len(occ)):
            groups.setdefault(uf.find(i), []).append(i)
        return groups

    def best(members):
        return max((occ[m]["name"] for m in members), key=lambda n: (n.completeness(), n.full))

    groups = people()
    by_family: dict = {}
    for r, members in groups.items():
        for fam in {occ[m]["name"].family[-1] for m in members if occ[m]["name"].family}:
            by_family.setdefault(fam, set()).add(r)
    order = sorted(groups, key=lambda r: (uf.has_ids(r), -best(groups[r]).completeness()[0],
                                          min(occ[m]["slug"] for m in groups[r])))
    for r in order:
        r = uf.find(r)
        if uf.has_ids(r):
            continue
        members = [i for i in range(len(occ)) if uf.find(i) == r]
        me = best(members)
        if not me.family:
            continue
        pool = {uf.find(x) for x in by_family.get(me.family[-1], ())} - {r}
        cands = []
        for c in sorted(pool):
            cm = [i for i in range(len(occ)) if uf.find(i) == c]
            if same_person_name(me, best(cm)) and not uf.clash(r, c):
                cands.append((c, cm))
        if len(cands) == 1:
            c, cm = cands[0]
            if (strong_name_match(me, best(cm)) and not conflicting(members, cm)) \
                    or evidence(members, cm):
                uf.union(r, c)
                continue
        for c, _ in cands[:5]:
            maybe.setdefault(r, set()).add(c)
            maybe.setdefault(c, set()).add(r)
    roots = [uf.find(i) for i in range(len(occ))]
    clean: dict = {}
    for a, bs in maybe.items():
        ra = uf.find(a)
        for b in bs:
            rb = uf.find(b)
            if ra != rb:
                clean.setdefault(ra, set()).add(rb)
                clean.setdefault(rb, set()).add(ra)
    return roots, clean
