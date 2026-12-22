"""Corpus — papers an update made old: how many, the refresh, its result.

  GET  /api/library/refresh           how many of how many, what a refresh fills in, the
                                      running one, the last result. Goes online for nothing.
  GET  /api/library/refresh/details   the affected papers, what would be removed; writes nothing
  POST /api/library/refresh/start     start it; never started by anything but this request
  POST /api/library/refresh/stop      stop after the current paper
  POST /api/library/refresh/dismiss   hide the bar until the count changes

The work is in `record_refresh`. Only the app's own page may ask
(`own_page_only`). A refresh is the one job (`progress`), so no import
writes meanwhile.
"""
from __future__ import annotations

import logging
import threading

from flask import Blueprint, jsonify

import affiliation_repair
import config_api
import progress
import record_refresh
import record_versions as versions
from _api_common import _walk_summaries, own_page_only, require_corpus_or_abort, summary_paths
from _paths import corpus_root, summaries_dir
from identity.index import clear_index_cache
from record_lookup import by_title

logger = logging.getLogger("corpus.library_refresh")
library_refresh_bp = Blueprint("library_refresh", __name__)

_lock = threading.Lock()
_run: record_refresh.Run | None = None     # the running or the last one, this session only
_seen = False                              # its result was dismissed from the bar


def refresh_running() -> bool:
    return _run is not None and _run.result is None


def _last_run() -> record_refresh.Run | None:
    """This library's last run, if it has ended."""
    return _run if _run is not None and _run.result is not None and _run.library == corpus_root() else None


def _dismissal(count: int) -> dict:
    return {"library": str(corpus_root()), "version": versions.CURRENT, "count": count}


def _state() -> dict:
    if refresh_running():
        return {"running": {"done": _run.done, "total": _run.total, "stopping": _run.stopping}}
    st = record_refresh.status((slug, fm) for slug, fm, _body in _walk_summaries())
    count, last = len(st.pop("behind")), _last_run()
    return {**st, "running": None, "behind": count,
            "dismissed": config_api._load_json_config().get("refresh_dismissed") == _dismissal(count),
            "result": last.result if last else None, "result_seen": _seen}


@library_refresh_bp.route("/api/library/refresh")
def refresh_state():
    require_corpus_or_abort()
    own_page_only()
    return jsonify(_state())


@library_refresh_bp.route("/api/library/refresh/details")
def refresh_details():
    require_corpus_or_abort()
    own_page_only()
    papers, typed, read = [], [], set()
    for slug, fm, _body in _walk_summaries():
        read.add(slug)
        row = {"slug": slug, "title": str(fm.get("title") or "").strip()}
        if record_refresh.is_behind(fm):
            fields = [f for fs in versions.missing(fm).values() for f in fs]
            papers.append({**row, "lacks": versions.words(fields), "by_title": by_title(fm)})
        elif versions.typed_in(fm):
            typed.append(row)
    rep = affiliation_repair.check(summaries_dir(), {p["slug"] for p in papers})
    logger.info("open_refresh_details papers=%d copies=%d", len(papers), len(rep["fix"]))
    return jsonify({"papers": papers, "typed": typed, "affiliations": rep,
                    "unreadable": [p.stem for p in summary_paths() if p.stem not in read]})


@library_refresh_bp.route("/api/library/refresh/start", methods=["POST"])
def refresh_start():
    global _run, _seen
    require_corpus_or_abort()
    own_page_only()
    with _lock:
        slugs = record_refresh.status((slug, fm) for slug, fm, _body in _walk_summaries())["behind"]
        if not slugs:
            return jsonify(_state())
        job = progress.start(progress.REFRESH_JOB, ["Looking up"])
        if job is None:
            return jsonify(progress.busy()), 409
        last = _last_run()
        again = {r["slug"] for r in last.result["failed"]} if last else set()
        slugs.sort(key=lambda s: s in again)       # what failed last time doesn't block the rest
        run = _run = record_refresh.Run(corpus_root(), slugs)
        _seen = False
    logger.info("start_refresh papers=%d", len(slugs))

    def work():
        error = None
        try:
            run.go(lambda done, total, title: job.step("Looking up", title, done, total))
        except Exception as e:
            logger.warning("refresh_failed", exc_info=True)
            error = f"stopped: {type(e).__name__}"
        finally:
            clear_index_cache()
            job.finish(error)
    threading.Thread(target=work, daemon=True).start()
    return jsonify(_state())


@library_refresh_bp.route("/api/library/refresh/stop", methods=["POST"])
def refresh_stop():
    own_page_only()
    if refresh_running():
        _run.stop()
        logger.info("stop_refresh done=%d total=%d", _run.done, _run.total)
    return jsonify(_state())


@library_refresh_bp.route("/api/library/refresh/dismiss", methods=["POST"])
def refresh_dismiss():
    global _seen
    require_corpus_or_abort()
    own_page_only()
    if not refresh_running():
        _seen = True
        cfg = config_api._load_json_config()
        cfg["refresh_dismissed"] = _dismissal(_state()["behind"])
        config_api._save_json_config(cfg)
        logger.info("dismiss_refresh count=%d", cfg["refresh_dismissed"]["count"])
    return jsonify(_state())
