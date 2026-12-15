"""Carry everything keyed by a paper's slug across a rename.

WHY THIS EXISTS
---------------
2026-09-21, 16:18:46: Re-extract on `pan-2025-1` (a user's main
working paper). The resolved metadata said its canonical slug was
`pan-2025`, so `re_extract` moved the PDF and the summary — and nothing
else. Five other stores key a paper by its slug, and all of them were
left pointing at a name that no longer existed:

    highlights/<slug>.json      177 highlights, invisible
    citers/<slug>.json          stored citers (added 2026-09-22)
    pdf_refs/<slug>.json        cached reference list, orphaned
    projects/*.json             project membership, silently dropped
    notes/*.json                every `data-open-paper` link, now a 404
    bridges/index.json          cached bridge rows (self-heals on recompute)

The first sign was PDFs failing to load in the note workspace — the
note's paper links all resolved to a missing slug.

A rename that moves the file but not its dependents is not a rename. This
module is the ONE list of what a slug owns, so the next store added gets
added here rather than rediscovered through another lost afternoon.

Nothing here raises on a missing store: a paper with no highlights and
no projects is the common case, and a half-finished migration is worse
than a slow one. Every step logs what it moved.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path

from _paths import (citers_dir, highlights_dir, notes_dir, papers_dir, pdf_refs_dir,
                    projects_dir, summaries_dir)

logger = logging.getLogger("corpus.slug_migration")

# What a paper owns besides its PDF and summary, as `<dir>/<slug>.json`.
# KEPT stores are the user's work or expensive to rebuild (PRISMA's
# citers alone are ~530 OpenAlex requests): a rename moves them, a
# delete moves them to the trash with the paper. DERIVED stores are
# caches regenerated on next open, so both just drop them — moving one
# risks keeping a stale extraction.
# Project membership and note links are not per-slug files; they are
# handled below. Any new slug-keyed store goes in one of these lists.
KEPT_STORES = (("highlights", highlights_dir), ("citers", citers_dir))
DERIVED_STORES = (("pdf_refs", pdf_refs_dir),)

# Slug-keyed stores kept outside the library by code that is not always
# present (the dev build's research tools) register here at startup:
# RENAME_HOOKS as hook(old, new), DELETE_HOOKS as hook(slug, keeper,
# trash) with `keeper` the identical copy that stays, or None. Shipped
# code never imports those modules, so it cannot name their files itself.
RENAME_HOOKS: list = []
DELETE_HOOKS: list = []


def _run_hooks(hooks: list, *args) -> None:
    for hook in hooks:
        try:
            hook(*args)
        except Exception:
            logger.warning("slug_hook_failed hook=%s args=%s",
                           getattr(hook, "__qualname__", hook), args, exc_info=True)


def rename_slug_values(obj, old: str, new: str):
    """`obj` with every dict key and string value equal to `old` replaced
    by `new`. Exact matches only, so `pan-2025` never touches `pan-2025-1`.
    For hooks whose stores are plain JSON keyed or filled by slug."""
    if isinstance(obj, dict):
        return {(new if k == old else k): rename_slug_values(v, old, new) for k, v in obj.items()}
    if isinstance(obj, list):
        return [rename_slug_values(v, old, new) for v in obj]
    return new if obj == old else obj


def _note_link_re(slug: str) -> re.Pattern:
    """`data-open-paper` pointing at exactly this slug.

    Anchored on the closing quote so renaming `pan-2025` never touches a
    link to `pan-2025-1` — the exact pair that prompted this module.
    """
    return re.compile(r'(data-open-paper=)(["\'])' + re.escape(slug) + r"\2")


def _relabel_links(body: str, old: str, new: str) -> str:
    """Rename the visible text of links to `new` that still show `old`.

    Paper links are inserted with the slug as their text, highlight links
    with `slug, p. N` (notes.js `linkText`, `_highlightLinkLabel`). After a
    rename those would read as a paper that no longer exists. Only text
    that is exactly one of those two forms changes; anything the user
    typed over the label is left as written."""
    anchor = re.compile(r'(<a\b[^>]*\bdata-open-paper=(["\'])' + re.escape(new)
                        + r'\2[^>]*>)(.*?)(</a>)', re.S)
    label = re.compile(re.escape(old) + r"(, p\. \d+)?")

    def fix(m):
        text = m.group(3)
        lm = label.fullmatch(text)
        if lm:
            text = new + (lm.group(1) or "")
        return m.group(1) + text + m.group(4)
    return anchor.sub(fix, body)


def _rewrite_project_members(old: str, new: str | None) -> int:
    """Replace `old` with `new` in every project's paper list, or drop it
    when `new` is None. Membership lives on the project, so every
    project is read. Returns how many projects changed."""
    changed = 0
    for p in projects_dir().glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        papers = (data.get("members") or {}).get("paper")
        if not papers or old not in papers:
            continue
        if new is None:
            data["members"]["paper"] = [x for x in papers if x != old]
        else:
            data["members"]["paper"] = [new if x == old else x for x in papers
                                        if not (x == new and old in papers)]
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        changed += 1
    return changed


def migrate_paper_slug(old: str, new: str) -> dict:
    """Re-key every slug-owned store from `old` to `new`.

    The PDF and summary are the CALLER's job — they are renamed as part
    of extraction. This handles everything else. Returns counts, for the
    log and for tests.
    """
    counts = {"highlights": 0, "citers": 0, "pdf_refs": 0, "projects": 0, "notes": 0}
    if not old or not new or old == new:
        return counts

    # Move, never overwrite: if `new` already has a store, two papers'
    # annotations would be merged or one lost.
    for name, dir_fn in KEPT_STORES:
        src = dir_fn() / f"{old}.json"
        dst = dir_fn() / f"{new}.json"
        if src.exists():
            if dst.exists():
                logger.warning("slug_migrate_%s_conflict old=%s new=%s", name, old, new)
            else:
                src.rename(dst)
                counts[name] = 1

    for name, dir_fn in DERIVED_STORES:
        ref = dir_fn() / f"{old}.json"
        if ref.exists():
            ref.unlink()
            counts[name] = 1

    counts["projects"] = _rewrite_project_members(old, new)

    counts["notes"] = _rewrite_note_links(old, new)
    _run_hooks(RENAME_HOOKS, old, new)

    logger.info("paper_slug_migrated old=%s new=%s highlights=%d pdf_refs=%d projects=%d notes=%d",
                old, new, counts["highlights"], counts["pdf_refs"],
                counts["projects"], counts["notes"])
    return counts


def _edit_notes(edit) -> int:
    """Apply `edit(body_html) -> body_html` to every note; save the ones
    it changed. Returns how many changed."""
    changed = 0
    for p in notes_dir().glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        body = data.get("body_html") or ""
        new_body = edit(body)
        if new_body != body:
            data["body_html"] = new_body
            p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            changed += 1
    return changed


def _rewrite_note_links(old: str, new: str) -> int:
    """Point every note link at `old` to `new`, relabelling the ones that
    still show the old slug. Returns how many notes changed."""
    pat = _note_link_re(old)

    def edit(body):
        out, n = pat.subn(lambda m: f"{m.group(1)}{m.group(2)}{new}{m.group(2)}", body)
        return _relabel_links(out, old, new) if n else body
    return _edit_notes(edit)


def _unlink_note_links(slug: str) -> int:
    """Turn every note link to `slug` into its plain text, so a deleted
    paper leaves no link that opens nothing. The wording stays."""
    anchor = re.compile(r'<a\b[^>]*\bdata-open-paper=(["\'])' + re.escape(slug)
                        + r'\1[^>]*>(.*?)</a>', re.S)
    return _edit_notes(lambda body: anchor.sub(lambda m: m.group(2), body))


def _merge_highlights(src: Path, dst: Path) -> None:
    """Add `src`'s highlights to `dst`, skipping ids `dst` already has.
    Highlight links in notes name a highlight by id, so the ids are kept."""
    from highlights_store import load_highlights
    have = load_highlights(dst)
    rows = have.get("highlights") or []
    ids = {h.get("id") for h in rows if isinstance(h, dict)}
    for h in load_highlights(src).get("highlights") or []:
        if isinstance(h, dict) and h.get("id") not in ids:
            rows.append(h)
    have["highlights"] = rows
    dst.write_text(json.dumps(have, indent=2, ensure_ascii=False), encoding="utf-8")


def remove_paper_stores(slug: str, trash: Path, keeper: str | None = None) -> dict:
    """Take a deleted paper's stores out of the library.

    KEPT stores move into `trash` (as `<store>.json`), so a delete can be
    undone by hand; DERIVED stores are dropped. The PDF and summary are
    the caller's job.

    `keeper` is another copy of the same paper that stays. Its notes'
    links, projects and highlights are re-pointed to it (highlights are
    merged, and the deleted copy's file still goes to the trash). With no
    keeper, the paper leaves every project and note links to it become
    plain text. Returns counts."""
    counts = {"highlights": 0, "citers": 0, "pdf_refs": 0, "projects": 0, "notes": 0}
    for name, dir_fn in KEPT_STORES:
        src = dir_fn() / f"{slug}.json"
        if src.exists():
            if keeper and name == "highlights":
                _merge_highlights(src, dir_fn() / f"{keeper}.json")
            trash.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(trash / f"{name}.json"))
            counts[name] = 1
    for name, dir_fn in DERIVED_STORES:
        ref = dir_fn() / f"{slug}.json"
        if ref.exists():
            ref.unlink()
            counts[name] = 1
    counts["projects"] = _rewrite_project_members(slug, keeper)
    counts["notes"] = _rewrite_note_links(slug, keeper) if keeper else _unlink_note_links(slug)
    _run_hooks(DELETE_HOOKS, slug, keeper, trash)
    return counts


# A collision suffix is `-N` AFTER the four-digit year. A bare `-\d+$`
# also matches the year itself — `pan-2025` would strip to `pan` and
# compare unequal to `pan-2025-1`, which is exactly the rename this
# exists to prevent. (Same trap as the 2026-09-17 slug-collision probe.)
_SUFFIX = re.compile(r"(?<=-\d{4})-\d+$")


def differs_only_by_suffix(a: str, b: str) -> bool:
    """`pan-2025-1` vs `pan-2025`: the same paper under a collision suffix.

    Re-extract must not rename for this alone. The suffix records that a
    same-author-same-year paper existed at import time; dropping it later
    changes the paper's identity for a purely cosmetic reason, and it is
    how a paper was renamed out from under its user.
    """
    return _SUFFIX.sub("", a) == _SUFFIX.sub("", b)


# ---------- Keeping a same-author-same-year group numbered 1, 2, 3 ----------

_GROUPED = re.compile(r"^(.+-\d{4})(?:-(\d+))?$")


def _group_and_index(slug: str) -> tuple[str, int] | None:
    """`li-2025` → ("li-2025", 0); `li-2025-3` → ("li-2025", 3); a slug
    with no year (a raw file name) → None."""
    m = _GROUPED.match(slug or "")
    return (m.group(1), int(m.group(2) or 0)) if m else None


def _slug_at(base: str, index: int) -> str:
    return base if index == 0 else f"{base}-{index}"


def move_paper(old: str, new: str) -> None:
    """Rename a paper completely: PDF, summary (and the `pdf_link` it
    shows), then every store `migrate_paper_slug` owns. `new` must be
    free."""
    pdf, md = papers_dir() / f"{old}.pdf", summaries_dir() / f"{old}.md"
    if pdf.exists():
        pdf.rename(papers_dir() / f"{new}.pdf")
    if md.exists():
        text = md.read_text(encoding="utf-8")
        text = re.sub(r"^pdf_link: papers/" + re.escape(old) + r"\.pdf$",
                      f"pdf_link: papers/{new}.pdf", text, count=1, flags=re.M)
        (summaries_dir() / f"{new}.md").write_text(text, encoding="utf-8")
        md.unlink()
    migrate_paper_slug(old, new)


def close_suffix_gap(removed: str) -> list[tuple[str, str]]:
    """After `removed` leaves its author-year group (deleted, or renamed
    to another year or author), move every later member down one place,
    so `li-2025`, `-1`, `-3` becomes `li-2025`, `-1`, `-2`.

    Imports fill the first free number, so a gap left open would number
    the next import out of order. Members move in ascending order, so
    each target is already free. Returns the (old, new) pairs."""
    gi = _group_and_index(removed)
    if not gi:
        return []
    base, gone = gi
    later = []
    for md in summaries_dir().glob(f"{base}*.md"):
        g = _group_and_index(md.stem)
        if g and g[0] == base and g[1] > gone:
            later.append(g[1])
    moves = []
    expected = gone
    for idx in sorted(later):
        old, new = _slug_at(base, idx), _slug_at(base, expected)
        if (papers_dir() / f"{new}.pdf").exists() or (summaries_dir() / f"{new}.md").exists():
            logger.warning("slug_renumber_blocked old=%s new=%s", old, new)
            break
        move_paper(old, new)
        moves.append((old, new))
        expected += 1
    if moves:
        logger.info("paper_slugs_renumbered removed=%s moves=%s", removed,
                    ",".join(f"{a}>{b}" for a, b in moves))
    return moves
