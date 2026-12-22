"""Corpus — /api/authors, /api/institutions, /api/journals blueprint.

Routes only. Who is the same author, institution or journal, and every
entity key, is decided in `python/identity/` (one library index, shared
with the paper page's links).

Routes:
    GET  /api/authors, GET /api/author/<key>
    GET  /api/institutions, GET /api/institution/<key>
    GET  /api/journals, GET /api/journal/<key>
    POST /api/entity-choice   the person's "same" / "different" answer, or its undo

A detail key that is not current but was made by an earlier version (a
link saved in a note) opens the entry it became; when it now names two or
more entries the reply is {"choose": [{key, name}]} so the page can offer
them instead of a dead link.

Detail endpoints enrich with OpenAlex's per-entity data (author-by-
ORCID, institution-by-ROR, journal-by-ISSN) via
`oa_enrichment.enrich_*_by_*`, cached at
`~/.corpus/oa_cache/<entity>/<key>.json`.
"""
from __future__ import annotations

import logging

from flask import Blueprint, abort, jsonify, request

from _api_common import entity_index, require_corpus_or_abort
from identity import choices as identity_choices
from identity.index import clear_index_cache, current_key, resolve

logger = logging.getLogger("corpus.entities_api")

entities_bp = Blueprint("entities", __name__)

KINDS = {"author": "authors", "institution": "institutions", "journal": "journals"}


def _aggregate_authors() -> dict:
    return entity_index()["authors"]


def _aggregate_institutions() -> dict:
    return entity_index()["institutions"]


def _aggregate_journals() -> dict:
    return entity_index()["journals"]


def latest_added(stamps) -> str:
    """When an author / institution / journal was last added to: the
    newest `added_at` among its papers ("" when none has one). ISO-8601
    stamps compare correctly as strings. Gives these lists the same
    "Date added" sort papers have (2026-10-29)."""
    return max((s for s in stamps if s and s != "unknown"), default="")


def _display(kind: str, rec: dict) -> str:
    if kind == "authors":
        return ", ".join(x for x in (rec.get("family"), rec.get("given")) if x) or rec["key"]
    return rec.get("name") or rec["key"]


def _with_names(idx: dict, kind: str, rec: dict) -> dict:
    """Detail copy with the "possibly the same" keys spelled out for the page."""
    out = dict(rec)
    out["possibly_same"] = []
    for k in rec.get("possibly_same") or []:
        other = idx[kind].get(k)
        if other is None:
            continue
        out["possibly_same"].append({
            "key": k, "name": _display(kind, other), "num_papers": other["num_papers"],
            "why": _why(kind, rec, other),
            "titles": [p["title"] for p in other["papers"][:3]],
        })
    out["answers_state"] = idx.get("answers_state", "ok")
    return out


def _why(kind: str, a: dict, b: dict) -> str:
    """What the matcher compared, in plain words."""
    if kind == "authors":
        shared = {i["key"] for i in a.get("institutions") or []} & {i["key"] for i in b.get("institutions") or []}
        base = "same surname, first names fit"
        return base + (", one shared institution" if shared else ", nothing else in common")
    if kind == "institutions":
        return "same name, one has a ROR id"
    return "same name, different or missing ISSN"


def _detail(kind: str, key: str, id_getter, enricher):
    require_corpus_or_abort()
    idx = entity_index()
    found = resolve(idx, kind, current_key(idx, kind, key))
    if not found:
        abort(404)
    if len(found) > 1:
        return jsonify({"choose": [{"key": k, "name": _display(kind, idx[kind][k])} for k in found]})
    rec = _with_names(idx, kind, idx[kind][found[0]])
    entity_id = (id_getter(rec) or "").strip()
    if entity_id:
        blob = enricher(entity_id, force=request.args.get("refresh") == "1")
        if blob:
            rec["oa_enrichment"] = blob.get("data") or {}
            rec["oa_enrichment_fetched"] = blob.get("fetched_at") or ""
    return jsonify(rec)


# ---------- Journals ------------------------------------------------

@entities_bp.route("/api/journals")
def list_journals():
    """Journal list rows: key, name, issn (ISSN-L first), host_organization,
    venue_type, num_papers, year_range, other_names, possibly_same count."""
    require_corpus_or_abort()
    rows = []
    for j in _aggregate_journals().values():
        rows.append({
            "key":               j["key"],
            "name":              j["name"],
            "issn":              (j["issns"][0] if j["issns"] else ""),
            "host_organization": j["host_organization"],
            "venue_type":        j["venue_type"] or j["ss_venue_type"],
            "num_papers":        j["num_papers"],
            "year_range":        j["year_range"],
            "added_at":          latest_added(p.get("added_at") for p in j["papers"]),
            "other_names":       j["other_names"],
            "num_possibly_same": len(j["possibly_same"]),
        })
    rows.sort(key=lambda r: (str(r["name"]).lower(),))
    return jsonify(rows)


@entities_bp.route("/api/journal/<key>")
def journal_detail(key):
    """Full journal record, enriched from OpenAlex's /sources/issn:<issn>
    by its ISSN-L (else its lowest ISSN). Journals without any ISSN skip
    enrichment."""
    from oa_enrichment import enrich_journal_by_issn
    from identity.journals import enrichment_issn
    return _detail("journals", key,
                   lambda j: (j["key"][5:] if j["key"].startswith("issn-")
                              else enrichment_issn(j.get("issns") or [], j.get("issn_l") or "")),
                   enrich_journal_by_issn)


# ---------- Institutions --------------------------------------------

@entities_bp.route("/api/institutions")
def list_institutions():
    """Institution list rows: key, name, ror, country_code, type,
    num_authors, num_papers (papers where it was printed)."""
    require_corpus_or_abort()
    rows = []
    for i in _aggregate_institutions().values():
        rows.append({
            "key":          i["key"],
            "name":         i["name"],
            "ror":          i["ror"],
            "country_code": i["country_code"],
            "type":         i["type"],
            "num_authors":  len(i["authors"]),
            "num_papers":   i["num_papers"],
            "added_at":     latest_added(p.get("added_at") for p in i["papers"]),
            "other_names":  i["other_names"],
            "num_possibly_same": len(i["possibly_same"]),
        })
    rows.sort(key=lambda r: (str(r["name"]).lower(),))
    return jsonify(rows)


@entities_bp.route("/api/institution/<key>")
def institution_detail(key):
    """Full institution record: authors + papers + lineage. Enriched with
    OpenAlex's /institutions/<id> when a ROR is known."""
    from oa_enrichment import enrich_institution_by_ror
    return _detail("institutions", key, lambda i: i.get("ror") or "", enrich_institution_by_ror)


# ---------- Authors -------------------------------------------------

@entities_bp.route("/api/authors")
def list_authors():
    """Author list rows: key, family, given, orcid, num_papers,
    primary_institution, SS stats, other_names (earlier spellings)."""
    require_corpus_or_abort()
    rows = []
    for a in _aggregate_authors().values():
        rows.append({
            "key":                a["key"],
            "family":             a["family"],
            "given":              a["given"],
            "orcid":              a["orcid"],
            "num_papers":         a["num_papers"],
            "primary_institution": (a["institutions"][0]["name"] if a["institutions"] else ""),
            "h_index":            a["h_index"],
            "papers_count_ss":    a["papers_count_ss"],
            "citation_count_ss":  a["citation_count_ss"],
            "added_at":           latest_added(p.get("added_at") for p in a["papers"]),
            "other_names":        a["other_names"],
            "num_possibly_same":  len(a["possibly_same"]),
        })
    rows.sort(key=lambda r: (str(r["family"]).lower(), str(r["given"]).lower()))
    return jsonify(rows)


@entities_bp.route("/api/author/<key>")
def author_detail(key):
    """Full author record, enriched with OpenAlex's /authors/<id> by ORCID."""
    from oa_enrichment import enrich_author_by_orcid
    return _detail("authors", key, lambda a: a.get("orcid") or "", enrich_author_by_orcid)


# ---------- The person's answers ------------------------------------

@entities_bp.route("/api/entity-choice", methods=["POST"])
def entity_choice():
    """{kind: author|institution|journal, key, other, choice: same|different}
    saves an answer (`key` is the entry kept on "same"); {undo: <answer id>}
    removes one. 409 when the answers file can't be used."""
    require_corpus_or_abort()
    payload = request.get_json(silent=True) or {}
    try:
        if payload.get("undo"):
            ok = identity_choices.remove(str(payload["undo"]))
            clear_index_cache()
            logger.info("entity_choice_undone id=%s found=%s", payload["undo"], ok)
            return jsonify({"ok": ok})
        kind = KINDS.get(str(payload.get("kind") or ""))
        choice = str(payload.get("choice") or "")
        if not kind or choice not in ("same", "different"):
            abort(400, description="bad_answer")
        idx = entity_index()
        a = idx[kind].get(str(payload.get("key") or ""))
        b = idx[kind].get(str(payload.get("other") or ""))
        if a is None or b is None or a is b:
            abort(404)
        aid = identity_choices.add(kind, choice, a, b)
    except identity_choices.ChoicesUnavailable as e:
        return jsonify({"ok": False, "error": "answers_file_unusable", "state": str(e),
                        "file": identity_choices.FILE_NAME}), 409
    clear_index_cache()
    logger.info("entity_choice_saved kind=%s choice=%s key=%s other=%s", kind, choice, a["key"], b["key"])
    return jsonify({"ok": True, "id": aid, "key": a["key"]})
