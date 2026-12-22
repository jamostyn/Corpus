"""Corpus — exporting a paper's PDF to a folder outside the library.

  POST /api/paper/<slug>/export-pdf   {where: "default"|"choose", make_default}
  GET  /api/paper/<slug>/export-pdf/file   the same PDF as a browser download
  POST /api/note/<nid>/export-pdfs    {make_default}: every paper the note links, into one chosen folder
  GET  /api/export/state              default folder + whether a folder dialog exists
  POST /api/export/default            {action: "choose"|"clear"}

Who may write where:
  * The page never sends a path. The folder is either the saved default
    (kept in the config file by this module) or one the person picks in the
    native folder dialog, which the server itself opens through the desktop
    shell. Without that shell (a normal browser) nothing is written to disk:
    the PDF is offered as a download instead.
  * Only the app's own pages may ask: the request must come from this
    server's own address (Origin / Host checked) and carry the page's header,
    so another website open in the same browser cannot trigger a save.

The library's PDF is only read; see `export_pdf` for the copy itself.
"""
from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

import config_api
from _api_common import _read_summary, own_page_only as _own_page_only, require_corpus_or_abort
from _paths import papers_dir, summaries_dir
from export_pdf import ExportError, copy_pdf, export_file_name
from notes_api import linked_paper_slugs, read_note

logger = logging.getLogger("corpus.export")
export_bp = Blueprint("export", __name__)

CONFIG_KEY = "export_dir"


def default_dir() -> str:
    """The saved default folder ("" when none). Only this module writes it."""
    return str(config_api._load_json_config().get(CONFIG_KEY) or "")


def has_dialog() -> bool:
    """True when the desktop shell can open a native folder dialog."""
    return config_api._bridge is not None


def _paper(slug: str) -> tuple[dict, Path]:
    """(front matter, PDF path) of a paper, 404 when it has no summary or PDF."""
    require_corpus_or_abort()
    got = _read_summary(summaries_dir() / f"{slug}.md")
    pdf = papers_dir() / f"{slug}.pdf"
    if got is None or not pdf.is_file():
        abort(404, description="pdf_missing")
    return got[0], pdf


def _copy_paper(fm: dict, pdf: Path, slug: str, folder: str) -> Path:
    """The one way a paper's PDF is copied out (single export and a note's batch)."""
    return copy_pdf(pdf, folder, export_file_name(fm, slug, folder))


def _pick_folder() -> str | None:
    """The folder the person chose in the native dialog, or None (cancelled)."""
    path = config_api._bridge.pick_folder()
    return str(path) if path else None


def _save_default(folder: str) -> None:
    cfg = config_api._load_json_config()
    if folder:
        cfg[CONFIG_KEY] = folder
    else:
        cfg.pop(CONFIG_KEY, None)
    config_api._save_json_config(cfg)


@export_bp.route("/api/export/state", methods=["GET"])
def export_state():
    _own_page_only()
    folder = default_dir()
    return jsonify({"has_dialog": has_dialog(), "default_dir": folder,
                    "default_ok": bool(folder) and Path(folder).is_dir()})


@export_bp.route("/api/export/default", methods=["POST"])
def export_default():
    """Choose or clear the default folder (Settings)."""
    _own_page_only()
    action = (request.get_json(silent=True) or {}).get("action")
    if action == "clear":
        _save_default("")
        logger.info("export_default_cleared")
    elif action == "choose":
        if not has_dialog():
            return jsonify({"status": "no_dialog"})
        folder = _pick_folder()
        if not folder:
            return jsonify({"status": "cancelled", "default_dir": default_dir()})
        _save_default(folder)
        logger.info("export_default_set")
    else:
        abort(400, description="bad_action")
    return jsonify({"status": "ok", "default_dir": default_dir()})


@export_bp.route("/api/paper/<slug>/export-pdf", methods=["POST"])
def export_pdf(slug):
    """Copy the paper's PDF into a folder. Always answers 200 with a `status`:
    saved, cancelled, need_folder (reason none|missing), no_dialog or failed."""
    _own_page_only()
    fm, pdf = _paper(slug)
    data = request.get_json(silent=True) or {}
    if not has_dialog():     # no desktop shell: the page offers a download instead
        return jsonify({"status": "no_dialog"})
    choose = data.get("where") == "choose"
    make_default = data.get("make_default") is True
    folder = ""
    if choose:
        folder = _pick_folder() or ""
        if not folder:
            return jsonify({"status": "cancelled"})
    else:
        folder = default_dir()
        if not folder:
            return jsonify({"status": "need_folder", "reason": "none",
                            "has_dialog": has_dialog()})
        if not Path(folder).is_dir():
            return jsonify({"status": "need_folder", "reason": "missing",
                            "folder": folder, "has_dialog": has_dialog()})
    try:
        made = _copy_paper(fm, pdf, slug, folder)
    except ExportError as e:
        logger.info("export_pdf_failed slug=%s code=%s", slug, e.code)
        return jsonify({"status": "failed", "code": e.code, "message": str(e),
                        "folder": folder})
    if choose and make_default:
        _save_default(folder)
    logger.info("export_pdf slug=%s default=%s", slug, not choose)
    return jsonify({"status": "saved", "folder": str(made.parent), "name": made.name,
                    "path": str(made), "default_dir": default_dir()})


# A folder that cannot be used fails every paper the same way: stop there.
_FOLDER_LEVEL = {"folder_missing", "not_writable"}


@export_bp.route("/api/note/<nid>/export-pdfs", methods=["POST"])
def export_note_pdfs(nid):
    """Copy the PDF of every paper the note links into one folder the person
    picks in the native dialog. Answers 200 with a `status`: done (lists
    `saved`, `skipped` for papers with no PDF or no longer in the library,
    `failed`, `not_tried`), no_papers, cancelled or no_dialog."""
    _own_page_only()
    require_corpus_or_abort()
    slugs = linked_paper_slugs(read_note(nid).get("body_html") or "")
    if not has_dialog():
        return jsonify({"status": "no_dialog"})
    if not slugs:
        return jsonify({"status": "no_papers"})
    folder = _pick_folder() or ""
    if not folder:
        return jsonify({"status": "cancelled"})
    saved, skipped, failed = [], [], []
    for i, slug in enumerate(slugs):
        got = _read_summary(summaries_dir() / f"{slug}.md")
        title = str((got[0].get("title") if got else "") or slug)
        pdf = papers_dir() / f"{slug}.pdf"
        if got is None:
            skipped.append({"slug": slug, "title": title, "reason": "not_in_library"})
        elif not pdf.is_file():
            skipped.append({"slug": slug, "title": title, "reason": "no_pdf"})
        else:
            try:
                saved.append({"slug": slug, "title": title,
                              "name": _copy_paper(got[0], pdf, slug, folder).name})
            except ExportError as e:
                failed.append({"slug": slug, "title": title, "code": e.code, "message": str(e)})
                if e.code in _FOLDER_LEVEL:
                    return _note_answer(nid, folder, saved, skipped, failed, len(slugs) - i - 1)
    default = (request.get_json(silent=True) or {}).get("make_default") is True
    if default and saved:
        _save_default(folder)
    return _note_answer(nid, folder, saved, skipped, failed, 0)


def _note_answer(nid, folder, saved, skipped, failed, not_tried):
    logger.info("export_note_pdfs note=%s saved=%d skipped=%d failed=%d not_tried=%d", nid,
                len(saved), len(skipped), len(failed), not_tried)
    return jsonify({"status": "done", "folder": folder, "saved": saved, "skipped": skipped,
                    "failed": failed, "not_tried": not_tried, "default_dir": default_dir()})


@export_bp.route("/api/paper/<slug>/export-pdf/file", methods=["GET"])
def export_pdf_file(slug):
    """The PDF as a download with the export name (used where no folder dialog exists)."""
    _own_page_only()
    fm, pdf = _paper(slug)
    logger.info("export_pdf_download slug=%s", slug)
    return send_file(pdf, mimetype="application/pdf", as_attachment=True,
                     download_name=export_file_name(fm, slug))
