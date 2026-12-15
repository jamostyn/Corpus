"""Routes that change which paper a library entry is: Edit details and Delete.

  * `GET /api/paper/<slug>/details` — the form's starting values.
  * `POST /api/paper/<slug>/details` — body `{doi}` looks the paper up by
    that DOI; body `{title, year, authors, venue}` (no DOI) uses exactly
    those. Either way the summary is rewritten, the paper is renamed to
    its canonical slug when that changes (with every slug-keyed store),
    and the choice is recorded so Re-extract keeps it.
  * `DELETE /api/paper/<slug>` — moves the PDF, summary, highlights and
    stored citers to `<corpus>/trash/<slug>-<time>/`. Nothing is erased,
    so a delete can be undone by moving the files back. When another
    paper's PDF is byte-identical (a duplicate import), notes, projects
    and highlights are re-pointed to that copy; otherwise the paper
    leaves its projects and note links to it become plain text.

Wired in server.py via `app.register_blueprint(paper_edit_bp)`.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import logging
import re
import shutil

from flask import Blueprint, abort, jsonify, request

from _api_common import require_corpus_or_abort
from _api_http import normalize_doi
from _paths import corpus_root, papers_dir, summaries_dir
from slug_migration import close_suffix_gap, remove_paper_stores

logger = logging.getLogger("corpus.paper_edit")

paper_edit_bp = Blueprint("paper_edit", __name__)

# A slug names files on disk; nothing else may reach the filesystem.
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
# Shape check only; whether it names a paper is the lookup's job.
_DOI_SHAPE = re.compile(r"^10\.\d{4,9}/\S+$")


def _checked_slug(slug: str) -> str:
    if not _SLUG_RE.match(slug or ""):
        abort(400, description="bad_slug")
    return slug


@paper_edit_bp.route("/api/paper/<slug>/details", methods=["GET"])
def get_details(slug):
    """The Edit details form's starting values, in the shapes the POST
    reads back (authors as `Family, Given; …`), so the form never has to
    re-derive them."""
    require_corpus_or_abort()
    _checked_slug(slug)
    md = summaries_dir() / f"{slug}.md"
    if not md.exists():
        abort(404, description="summary_missing")
    from _fm import parse_frontmatter
    from paper_details import authors_text
    fm, _ = parse_frontmatter(md.read_text(encoding="utf-8"))

    def known(v):
        s = "" if v is None else str(v).strip()
        return "" if s.lower() == "unknown" else s
    return jsonify({"doi": normalize_doi(fm.get("doi")), "title": known(fm.get("title")),
                    "year": known(fm.get("year")), "authors": authors_text(fm),
                    "venue": known(fm.get("publisher"))})


@paper_edit_bp.route("/api/paper/<slug>/details", methods=["POST"])
def set_details(slug):
    require_corpus_or_abort()
    _checked_slug(slug)
    pdf = papers_dir() / f"{slug}.pdf"
    if not pdf.exists():
        abort(404, description="pdf_missing")
    body = request.get_json(silent=True) or {}

    from extract_api import _kick_enrichment, rename_to_canonical
    from extract_metadata import metadata_for_doi
    from paper_details import manual_metadata
    from prefill_summary import canonical_slug_for, render_summary

    raw_doi = str(body.get("doi") or "").strip()
    if raw_doi:
        doi = normalize_doi(raw_doi)
        if not _DOI_SHAPE.match(doi):
            return jsonify({"error": "bad_doi", "message": "That is not a DOI."}), 400
        meta = metadata_for_doi(doi)
        if not meta:
            return jsonify({"error": "doi_not_found",
                            "message": "No record found for that DOI."}), 422
        meta["user_doi"] = doi
        via = "doi"
    else:
        try:
            meta = manual_metadata(body.get("title"), body.get("year"),
                                   body.get("authors"), body.get("venue"))
        except ValueError as e:
            return jsonify({"error": "bad_details", "message": str(e)}), 400
        via = "manual"

    final_slug, pdf, renamed = rename_to_canonical(slug, pdf, canonical_slug_for(meta),
                                                   meta.get("doi") or "")
    target = summaries_dir() / f"{final_slug}.md"
    # The old summary still holds `added_at` when the slug is unchanged;
    # after a rename it is gone, so the new one starts a fresh date.
    target.write_text(render_summary(final_slug, pdf, existing_target=target, meta=meta),
                      encoding="utf-8")
    _kick_enrichment(final_slug)
    logger.info("paper_details_set slug=%s new_slug=%s via=%s renamed=%s",
                slug, final_slug, via, renamed)
    return jsonify({"ok": True, "slug": final_slug, "renamed": renamed,
                    "previous_slug": slug if renamed else None})


def identical_copy(slug: str) -> str | None:
    """Another paper whose PDF is byte-for-byte this one's, else None.

    Byte identity, not a shared DOI: a wrong DOI is often why a paper is
    being deleted, and the paper it was confused with carries the same
    DOI. Sizes are compared first, so only same-size files are hashed."""
    pdf = papers_dir() / f"{slug}.pdf"
    if not pdf.exists():
        return None
    size = pdf.stat().st_size
    digest = None
    for other in sorted(papers_dir().glob("*.pdf")):
        if other.stem == slug or other.stat().st_size != size:
            continue
        if not (summaries_dir() / f"{other.stem}.md").exists():
            continue
        digest = digest or hashlib.sha256(pdf.read_bytes()).hexdigest()
        if hashlib.sha256(other.read_bytes()).hexdigest() == digest:
            return other.stem
    return None


@paper_edit_bp.route("/api/paper/<slug>", methods=["DELETE"])
def delete_paper(slug):
    require_corpus_or_abort()
    _checked_slug(slug)
    pdf = papers_dir() / f"{slug}.pdf"
    md = summaries_dir() / f"{slug}.md"
    if not pdf.exists() and not md.exists():
        abort(404, description="paper_missing")
    keeper = identical_copy(slug)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    trash = corpus_root() / "trash" / f"{slug}-{stamp}"
    trash.mkdir(parents=True, exist_ok=True)
    for f in (pdf, md):
        if f.exists():
            shutil.move(str(f), str(trash / f.name))
    counts = remove_paper_stores(slug, trash, keeper=keeper)
    renumbered = close_suffix_gap(slug)
    logger.info("paper_deleted slug=%s duplicate_of=%s trash=%s highlights=%d citers=%d "
                "projects=%d notes=%d", slug, keeper or "none", trash.name,
                counts["highlights"], counts["citers"], counts["projects"], counts["notes"])
    return jsonify({"ok": True, "trash": f"trash/{trash.name}", "duplicate_of": keeper,
                    "renumbered": renumbered, **counts})
