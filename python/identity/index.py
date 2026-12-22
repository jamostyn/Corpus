"""The library index: every paper's authors, institutions and journal, decided once.

Built from all summaries in one pass and kept until a summary or the
person's answers file changes (count, names, newest time, total size; a
time under two seconds old is not trusted, see filestamp). The lists, the
detail pages and the paper page all read this one result, so a link on
one page always opens the same entry the list shows.

Free of Flask and of the routes: the caller passes the summaries.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import Counter

from . import authors as A
from . import choices as C
from . import ids
from . import institutions as I
from . import journals as J
from . import keys as K

_LOCK = threading.Lock()
_CACHED = None   # (fingerprint, index)


def count_papers(papers) -> int:
    """How many different papers: one per DOI, else one per summary."""
    seen = set()
    for p in papers:
        doi = str(p.get("doi") or "").strip().lower()
        seen.add(("doi", doi) if doi and doi != "unknown" else ("slug", p.get("slug")))
    return len(seen)


def clear_index_cache() -> None:
    global _CACHED
    _CACHED = None


def library_index(walk, fingerprint=None):
    """walk(): yields (slug, fm). fingerprint: a value that changes when
    any input changes, or None for "never reuse"."""
    global _CACHED
    if fingerprint is not None:
        cached = _CACHED
        if cached is not None and cached[0] == fingerprint:
            return cached[1]
    with _LOCK:
        cached = _CACHED
        if fingerprint is not None and cached is not None and cached[0] == fingerprint:
            return cached[1]
        built = build(list(walk()), C.load())
        _CACHED = (fingerprint, built) if fingerprint is not None else None
        return built


def _json_list(v):
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.strip().startswith("["):
        try:
            got = json.loads(v)
            return got if isinstance(got, list) else []
        except ValueError:
            return []
    return []


def _s(v) -> str:
    s = str(v or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    return s


def build(summaries, answers) -> dict:
    """The whole index from [(slug, fm)] and the person's answers."""
    papers: dict = {}
    occ: list[dict] = []           # author occurrences
    inst_occ: list[dict] = []      # institution occurrences
    journal_in: list[dict] = []
    legacy_author: list = []       # (old key, occurrence index)
    legacy_inst: list = []         # (old key, institution occurrence index)
    legacy_journal: list = []      # (old key, slug)

    for slug, fm in summaries:
        meta = {"slug": slug, "title": _s(fm.get("title")), "year": _s(fm.get("year")),
                "added_at": _s(fm.get("added_at")), "doi": _s(fm.get("doi")).lower()}
        oa_list = _json_list(fm.get("oa_authors"))
        ss_list = fm.get("_ss_authors_raw") if isinstance(fm.get("_ss_authors_raw"), list) else []
        lined = A.line_up(fm, oa_list, ss_list)
        fams = [set(e["name"].family) for e in lined]
        paper = dict(meta, authors=[], journal="", journal_name="")
        papers[slug] = paper
        for e in lined:
            oi = len(occ)
            e = dict(e, slug=slug, occ=oi,
                     coauthors=set().union(*(f for j, f in enumerate(fams) if j != e["index"])) - set(e["name"].family))
            occ.append(e)
            paper["authors"].append(oi)
            legacy_author.append((K.legacy_author_key(e["family"], e["given"]), oi))
            if e["oa_index"] is not None:
                o = oa_list[e["oa_index"]]
                legacy_author.append((K.legacy_author_key(str(o.get("family") or ""), str(o.get("given") or "")), oi))
            oa_rors = [x["ror"] for x in e["institutions"] if x["source"] == "openalex" and x["ror"]]
            single = oa_rors[0] if len(set(oa_rors)) == 1 else ""
            e["inst_occ"] = []
            for inst in e["institutions"]:
                ii = len(inst_occ)
                inst_occ.append(dict(inst, slug=slug, author=oi, oa_raw=set(e["oa_raw_affiliations"]),
                                     oa_single_ror=single))
                e["inst_occ"].append(ii)
                legacy_inst.append((K.legacy_institution_key(inst["name"], inst["ror"]), ii))
        # Old imports copied names into the Crossref list; old links used them.
        for a in fm.get("authors_detailed") or [] if isinstance(fm.get("authors_detailed"), list) else []:
            if isinstance(a, dict):
                for s in A._clean_str_list(a.get("institutions")):
                    legacy_inst.append((K.legacy_institution_key(s, ""), ("name", I.name_key(s))))
        pub = _s(fm.get("publisher"))
        if pub and pub.lower() != "unknown":
            issn_list, issn_l = J.paper_issns(fm)
            journal_in.append({"slug": slug, "name": pub, "issns": issn_list, "issn_l": issn_l, "fm": fm})
            raw_issns = [_s(x).upper() for x in (fm.get("issn") if isinstance(fm.get("issn"), list)
                                                 else [fm.get("issn")] if fm.get("issn") else []) if _s(x)]
            legacy_journal.append((K.legacy_journal_key(pub, raw_issns), slug))
            paper["journal_name"] = pub

    # ---- Institutions --------------------------------------------------
    inst_keys, inst_maybe = I.cluster(inst_occ)
    for e in occ:
        e["inst_keys"] = {inst_keys[ii] for ii in e["inst_occ"]}

    # ---- Authors -------------------------------------------------------
    roots, maybe_roots = A.cluster(occ)
    groups: dict = {}
    for i, r in enumerate(roots):
        groups.setdefault(r, []).append(i)
    people = []
    for r, members in groups.items():
        best = max((occ[m] for m in members), key=lambda o: (o["name"].completeness(), o["name"].full))
        ids_ = {k: next((occ[m][k] for m in members if occ[m][k]), "") for k in A.ID_KINDS}
        people.append({"root": r, "members": members, "name": best["name"], "ids": ids_,
                       "has_ids": any(ids_.values()),
                       "first_slug": min(occ[m]["slug"] for m in members),
                       "base": K.author_base(best["name"], ids_, f"{best['family']}|{best['given']}"),
                       "best": best})
    K.assign_author_keys(people)
    key_of_root = {p["root"]: p["key"] for p in people}

    # ---- Journals ------------------------------------------------------
    journal_of, journal_maybe = J.cluster(journal_in)
    for slug, k in journal_of.items():
        papers[slug]["journal"] = k

    idx = {
        "papers": papers,
        "authors": {},
        "institutions": {},
        "journals": {},
        "aliases": {"authors": {}, "institutions": {}, "journals": {}},
        "occ_key": [key_of_root[r] for r in roots],
        "inst_occ_key": inst_keys,
        "lined": {},
    }
    for slug, p in papers.items():
        idx["lined"][slug] = [occ[oi] for oi in p["authors"]]

    _build_authors(idx, people, occ, inst_occ, inst_keys, papers,
                   {key_of_root[a]: {key_of_root[b] for b in bs} for a, bs in maybe_roots.items()})
    _build_institutions(idx, inst_occ, inst_keys, occ, papers, inst_maybe)
    _build_journals(idx, journal_in, journal_of, papers, journal_maybe)

    for old, oi in legacy_author:
        idx["aliases"]["authors"].setdefault(old, set()).add(idx["occ_key"][oi])
    name_to_inst: dict = {}
    for ii, o in enumerate(inst_occ):
        name_to_inst.setdefault(I.name_key(o["name"]), set()).add(inst_keys[ii])
    for old, where in legacy_inst:
        targets = name_to_inst.get(where[1], set()) if isinstance(where, tuple) else {inst_keys[where]}
        for t in targets:
            idx["aliases"]["institutions"].setdefault(old, set()).add(t)
    for old, slug in legacy_journal:
        idx["aliases"]["journals"].setdefault(old, set()).add(journal_of[slug])
    for kind in ("authors", "institutions", "journals"):
        recs = idx[kind]
        al = idx["aliases"][kind]
        for old in list(al):
            al[old] = {k for k in al[old] if k in recs and k != old} if old not in recs else set()
            if not al[old]:
                del al[old]
        for old, ks in al.items():
            for k in ks:
                recs[k].setdefault("aliases", [])
                if old not in recs[k]["aliases"]:
                    recs[k]["aliases"].append(old)

    C.apply(idx, answers)
    _finish(idx)
    return idx


def _paper_ref(papers, slug):
    p = papers[slug]
    return {"slug": slug, "title": p["title"] or slug, "year": p["year"],
            "added_at": p["added_at"], "doi": p["doi"]}


def _build_authors(idx, people, occ, inst_occ, inst_keys, papers, maybe):
    for person in people:
        key = person["key"]
        best = person["best"]
        members = sorted(person["members"], key=lambda m: occ[m]["slug"])
        rec = {
            "key": key, "family": best["family"], "given": best["given"],
            "orcid": person["ids"]["orcid"], "openalex_id": person["ids"]["openalex_id"],
            "ss_id": person["ids"]["ss_id"],
            "orcid_from": [], "position_counts": Counter(), "corresponding_on": [],
            "institutions": [], "institutions_from": [], "raw_affiliations": [],
            "h_index": None, "papers_count_ss": None, "citation_count_ss": None,
            "papers": [], "sources_seen": set(), "other_names": [],
            "aliases": [], "possibly_same": sorted(maybe.get(key, ())),
        }
        insts: dict = {}
        seen_slugs = set()
        for m in members:
            o = occ[m]
            for src in o["orcid_from"]:
                if src not in rec["orcid_from"]:
                    rec["orcid_from"].append(src)
            disp = ", ".join(x for x in (o["family"], o["given"]) if x)
            if disp and disp != ", ".join(x for x in (rec["family"], rec["given"]) if x) \
                    and disp not in rec["other_names"]:
                rec["other_names"].append(disp)
            for f, src in (("h_index", "h_index"), ("papers_count_ss", "papers_count"),
                           ("citation_count_ss", "citation_count")):
                v = o[src]
                if isinstance(v, int) and (rec[f] is None or v > rec[f]):
                    rec[f] = v
            rec["sources_seen"] |= o["sources"]
            for r in o["oa_raw_affiliations"]:
                if r not in rec["raw_affiliations"]:
                    rec["raw_affiliations"].append(r)
            for ii in o["inst_occ"]:
                io = inst_occ[ii]
                k = inst_keys[ii]
                if io["source"] not in rec["institutions_from"]:
                    rec["institutions_from"].append(io["source"])
                ent = insts.setdefault(k, {"key": k, "name": io["name"], "ror": "", "country_code": "",
                                           "type": "", "papers": []})
                if io["ror"] and not ent["ror"]:
                    ent["ror"] = f"https://ror.org/{io['ror']}"
                    ent["name"] = io["name"]
                ent["country_code"] = ent["country_code"] or io["country_code"]
                ent["type"] = ent["type"] or io["type"]
                if o["slug"] not in ent["papers"]:
                    ent["papers"].append(o["slug"])
            if o["slug"] in seen_slugs:
                continue
            seen_slugs.add(o["slug"])
            rec["position_counts"][o["position"]] += 1
            if o["is_corresponding"]:
                rec["corresponding_on"].append(o["slug"])
            rec["papers"].append(dict(_paper_ref(papers, o["slug"]), position=o["position"],
                                      is_corresponding=o["is_corresponding"]))
        rec["institutions"] = sorted(insts.values(), key=lambda x: (-len(x["papers"]), x["name"].lower()))
        idx["authors"][key] = rec


def _build_institutions(idx, inst_occ, inst_keys, occ, papers, maybe):
    recs = idx["institutions"]
    name_votes: dict = {}
    for ii, io in enumerate(inst_occ):
        k = inst_keys[ii]
        rec = recs.setdefault(k, {
            "key": k, "name": "", "ror": "", "country_code": "", "type": "", "lineage": [],
            "authors": [], "papers": [], "sources_seen": set(), "other_names": [], "departments": [],
            "aliases": [], "possibly_same": sorted(maybe.get(k, ())),
        })
        cleaned, dept = I.clean_name(io["name"])
        votes = name_votes.setdefault(k, Counter())
        votes[(1 if io["ror"] else 0, io["name"] if io["ror"] else cleaned)] += 1
        if io["ror"]:
            rec["ror"] = rec["ror"] or f"https://ror.org/{io['ror']}"
        rec["country_code"] = rec["country_code"] or io["country_code"]
        rec["type"] = rec["type"] or io["type"]
        for line in io["lineage"]:
            if line not in rec["lineage"]:
                rec["lineage"].append(line)
        if dept and dept not in rec["departments"]:
            rec["departments"].append(dept)
        rec["sources_seen"].add(io["source"])
        akey = idx["occ_key"][io["author"]]
        if akey not in [a["key"] for a in rec["authors"]]:
            a = idx["authors"][akey]
            rec["authors"].append({"key": akey, "family": a["family"], "given": a["given"]})
        if io["slug"] not in [p["slug"] for p in rec["papers"]]:
            rec["papers"].append(_paper_ref(papers, io["slug"]))
        if io["name"] not in rec["other_names"]:
            rec["other_names"].append(io["name"])
    for k, rec in recs.items():
        ranked = sorted(name_votes[k].items(), key=lambda kv: (-kv[0][0], -kv[1], kv[0][1]))
        rec["name"] = ranked[0][0][1]
        rec["other_names"] = [n for n in rec["other_names"] if n != rec["name"]]
        rec["authors"].sort(key=lambda x: (x["family"].lower(), x["given"].lower()))


def _first(rec, field, value, src_field=None, fm=None, default_src=None):
    value = _s(value)
    if value and not rec[field]:
        rec[field] = value
        if src_field:
            rec[src_field] = list((fm or {}).get(src_field) or ([default_src] if default_src else []))


def _build_journals(idx, journal_in, journal_of, papers, maybe):
    recs = idx["journals"]
    names: dict = {}
    for p in journal_in:
        k = journal_of[p["slug"]]
        fm = p["fm"]
        rec = recs.setdefault(k, {
            "key": k, "name": "", "issns": [], "issn_l": "", "issns_from": [],
            "publisher": "", "host_organization": "", "host_organization_from": [],
            "host_organization_lineage": [], "venue_type": "", "venue_type_from": [],
            "ss_venue_type": "", "ss_venue_url": "", "ss_venue_alternate_names": [],
            "papers": [], "year_range": "", "sources_seen": set(), "other_names": [],
            "aliases": [], "possibly_same": sorted(maybe.get(k, ())),
        })
        for i in p["issns"] + ([p["issn_l"]] if p["issn_l"] else []):
            if i not in rec["issns"]:
                rec["issns"].append(i)
        if p["issn_l"]:
            rec["issn_l"] = rec["issn_l"] or p["issn_l"]
        for src in fm.get("issn_from") or []:
            if src not in rec["issns_from"]:
                rec["issns_from"].append(src)
        _first(rec, "publisher", fm.get("publisher_org"))
        _first(rec, "host_organization", fm.get("host_organization"), "host_organization_from", fm, "openalex")
        for line in fm.get("host_organization_lineage") or []:
            line = _s(line)
            if line and line not in rec["host_organization_lineage"]:
                rec["host_organization_lineage"].append(line)
        _first(rec, "venue_type", fm.get("venue_type"), "venue_type_from", fm, "openalex")
        _first(rec, "ss_venue_type", fm.get("ss_venue_type"))
        _first(rec, "ss_venue_url", fm.get("ss_venue_url"))
        for n in fm.get("ss_venue_alternate_names") or []:
            if n and n not in rec["ss_venue_alternate_names"]:
                rec["ss_venue_alternate_names"].append(n)
        for src in fm.get("publisher_from") or []:
            rec["sources_seen"].add(src)
        names.setdefault(k, Counter())[p["name"]] += 1
        rec["papers"].append(_paper_ref(papers, p["slug"]))
    for k, rec in recs.items():
        ranked = sorted(names[k].items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))
        rec["name"] = ranked[0][0]
        rec["other_names"] = [n for n, _ in ranked[1:]]
        rec["publisher"] = rec["publisher"] or rec["host_organization"]
        if rec["issn_l"] and rec["issns"][0] != rec["issn_l"]:
            rec["issns"].remove(rec["issn_l"])
            rec["issns"].insert(0, rec["issn_l"])
        years = [p["year"] for p in rec["papers"] if p["year"].isdigit()]
        rec["year_range"] = f"{min(years)}–{max(years)}" if years else ""


def current_key(idx, kind: str, key: str) -> str:
    """The entry a key now belongs to after the person's "same" answers."""
    seen = set()
    joined = idx.get("joined", {}).get(kind, {})
    while key in joined and key not in seen:
        seen.add(key)
        key = joined[key]
    return key


def _finish(idx):
    idx["occ_key"] = [current_key(idx, "authors", k) for k in idx["occ_key"]]
    idx["inst_occ_key"] = [current_key(idx, "institutions", k) for k in idx["inst_occ_key"]]
    for p in idx["papers"].values():
        if p["journal"]:
            p["journal"] = current_key(idx, "journals", p["journal"])
    for rec in idx["institutions"].values():
        seen = set()
        kept = []
        for a in rec["authors"]:
            a["key"] = current_key(idx, "authors", a["key"])
            if a["key"] not in seen:
                seen.add(a["key"])
                kept.append(a)
        rec["authors"] = kept
    for rec in idx["authors"].values():
        merged = {}
        for inst in rec["institutions"]:
            inst["key"] = current_key(idx, "institutions", inst["key"])
            if inst["key"] in merged:
                merged[inst["key"]]["papers"] += [s for s in inst["papers"] if s not in merged[inst["key"]]["papers"]]
            else:
                merged[inst["key"]] = inst
        rec["institutions"] = list(merged.values())
    for kind in ("authors", "institutions", "journals"):
        for rec in idx[kind].values():
            rec["papers"].sort(key=lambda p: str(p["year"]), reverse=True)
            rec["num_papers"] = count_papers(rec["papers"])
            if "sources_seen" in rec:
                rec["sources_seen"] = sorted(rec["sources_seen"])
            if "position_counts" in rec:
                rec["position_counts"] = dict(rec["position_counts"])
            rec["possibly_same"] = sorted({k for k in rec["possibly_same"] if k in idx[kind] and k != rec["key"]})
            rec.setdefault("joined_by_you", [])
            rec.setdefault("kept_apart", [])


def paper_links(idx, slug: str, fm: dict, oa_list: list) -> dict:
    """Keys for every link on one paper's page, parallel to its stored
    lists, plus its reconciled author line-up. "" = no entry to open."""
    lined = idx["lined"].get(slug) or []
    ad = fm.get("authors_detailed") if isinstance(fm.get("authors_detailed"), list) else []
    ad_k = [""] * len(ad)
    ad_i = [[""] * len(_inst_strings(a)) for a in ad]
    oa_k = [""] * len(oa_list)
    oa_i = [[""] * len((o.get("institutions") or []) if isinstance(o, dict) else []) for o in oa_list]
    reconciled = []
    for e in lined:
        key = idx["occ_key"][e["occ"]]
        by_name = {}
        insts = []
        for inst, ii in zip(e["institutions"], e["inst_occ"]):
            io_key = idx["inst_occ_key"][ii]
            by_name.setdefault((inst["name"], inst["ror"]), io_key)
            by_name.setdefault((inst["name"], ""), io_key)
            insts.append({"key": io_key, "name": inst["name"], "ror": inst["ror"],
                          "country_code": inst["country_code"], "type": inst["type"], "source": inst["source"]})
        if e["from_oa"]:
            oa_k[e["src_index"]] = key
        else:
            ad_k[e["src_index"]] = key
            for n, s in enumerate(_inst_strings(ad[e["src_index"]])):
                ad_i[e["src_index"]][n] = by_name.get((s, ""), "")
        if e["oa_index"] is not None:
            oa_k[e["oa_index"]] = key
            for n, x in enumerate(oa_list[e["oa_index"]].get("institutions") or []):
                if isinstance(x, dict):
                    oa_i[e["oa_index"]][n] = by_name.get((str(x.get("name") or "").strip(), ids.ror(x.get("ror"))), "")
        reconciled.append({
            "key": key, "family": e["family"], "given": e["given"], "orcid": e["orcid"],
            "openalex_id": e["openalex_id"], "ss_id": e["ss_id"], "position": e["position"],
            "is_corresponding": e["is_corresponding"], "institutions": insts,
            "h_index": e["h_index"], "papers_count_ss": e["papers_count"],
            "citation_count_ss": e["citation_count"], "sources": sorted(e["sources"]),
        })
    paper = idx["papers"].get(slug) or {}
    return {"journal": paper.get("journal", ""), "authors_detailed": ad_k, "authors_detailed_insts": ad_i,
            "oa_authors": oa_k, "oa_authors_insts": oa_i, "authors_reconciled": reconciled}


def _inst_strings(a) -> list[str]:
    return A._clean_str_list((a or {}).get("institutions")) if isinstance(a, dict) else []


def resolve(idx, kind: str, key: str) -> list[str]:
    """Current keys a key names: itself, or what an old key became."""
    if key in idx[kind]:
        return [key]
    return sorted(idx["aliases"][kind].get(key, ()))


def fingerprint(summary_paths, extra=()) -> tuple | None:
    """(dir, count, names hash, newest, total size, extra) or None while
    any time is too fresh to trust."""
    from filestamp import is_racy
    newest = total = 0
    h = hashlib.sha1()
    root = ""
    for md in summary_paths:
        try:
            st = md.stat()
        except OSError:
            continue
        root = str(md.parent)
        h.update(md.name.encode("utf-8", "surrogatepass"))
        total += st.st_size
        newest = max(newest, st.st_mtime_ns)
    stamp = C.stamp()
    if (newest and is_racy(newest)) or (stamp and is_racy(stamp[0])):
        return None
    return (root, h.hexdigest(), newest, total, stamp, tuple(extra))
