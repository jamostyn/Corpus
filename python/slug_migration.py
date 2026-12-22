"""Carry everything keyed by a paper's slug across a rename.

WHY THIS EXISTS
---------------
2026-09-21, 16:18:46: Re-extract on `doe-2025-1`. The resolved
metadata said its canonical slug was `doe-2025`, so `re_extract` moved the
PDF and the summary — and nothing else. Five other stores key a paper by its slug, and all of them were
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
no projects is the common case. A half-finished migration mixes two
papers up, so all of an action's moves are one `PaperMoves`: read and
worked out first, then made together or not at all.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from _paths import (citers_dir, highlights_dir, notes_dir, papers_dir, pdf_refs_dir,
                    projects_dir, summaries_dir)
from highlights_store import parse_highlights
from library_lock import SaveRefused
from safe_write import Changes, json_bytes

logger = logging.getLogger("corpus.slug_migration")

# What a paper owns besides its PDF and summary, as `<dir>/<slug>.json`.
# KEPT stores are the user's work or expensive to rebuild (one much-cited
# paper's citers alone are ~530 OpenAlex requests): a rename moves them, a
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
    by `new`. Exact matches only, so `doe-2025` never touches `doe-2025-1`.
    For hooks whose stores are plain JSON keyed or filled by slug."""
    if isinstance(obj, dict):
        return {(new if k == old else k): rename_slug_values(v, old, new) for k, v in obj.items()}
    if isinstance(obj, list):
        return [rename_slug_values(v, old, new) for v in obj]
    return new if obj == old else obj


def _note_link_re(slug: str) -> re.Pattern:
    """`data-open-paper` pointing at exactly this slug.

    Anchored on the closing quote so renaming `doe-2025` never touches a
    link to `doe-2025-1` — the exact pair that prompted this module.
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


def note_link_renamer(old: str, new: str):
    """`edit(body_html) -> body_html` pointing every link at `old` to `new`,
    relabelling the ones that still show the old slug. Also used for any
    other stored copy of a note body (hooks), so all copies change alike."""
    pat = _note_link_re(old)

    def edit(body):
        out, n = pat.subn(lambda m: f"{m.group(1)}{m.group(2)}{new}{m.group(2)}", body)
        return _relabel_links(out, old, new) if n else body
    return edit


def note_link_unlinker(slug: str):
    """`edit(body_html) -> body_html` turning every link to `slug` into its
    plain text, so a deleted paper leaves no link that opens nothing."""
    anchor = re.compile(r'<a\b[^>]*\bdata-open-paper=(["\'])' + re.escape(slug)
                        + r'\1[^>]*>(.*?)</a>', re.S)
    return lambda body: anchor.sub(lambda m: m.group(2), body)


# Link changes made to each note, as {file: [(revision they gave it, edit)]}.
# A window that still shows an older revision may insist on its own text
# (notes_api, "Keep mine"); the links in that text then get the same changes.
_link_edits: dict[Path, list[tuple]] = {}


def relink(note: Path, body: str, since: int) -> str:
    """`body`, written from revision `since`, with later link changes made."""
    for revision, edit in _link_edits.get(note, ()):
        if revision > since:
            body = edit(body)
    return body


class PaperMoves:
    """Renames and removals of papers, made together or not at all.

    Each method changes everything a slug owns; nothing on disk changes
    until `commit()`, which raises `library_lock.SaveRefused` with the
    library as it was when a file can't be changed. The caller holds
    `library_lock.writing()` from choosing the names to the commit.

    A note or project file that is not valid JSON is left alone."""

    def __init__(self) -> None:
        self.files = Changes()
        self._note_edits: dict[Path, list] = {}
        self._after: list[tuple] = []

    # ---- What notes and projects say ----

    def _json_files(self, folder: Path):
        for p in self.files.glob(folder, "*.json"):
            try:
                data = json.loads(self.files.read(p).decode("utf-8"))
            except ValueError:
                logger.warning("slug_rewrite_skipped_damaged file=%s", p.name)
                continue
            if isinstance(data, dict):
                yield p, data

    def _rewrite_project_members(self, old: str, new: str | None) -> int:
        """Replace `old` with `new` in every project's paper list, or drop it
        when `new` is None. Returns how many projects changed."""
        changed = 0
        for p, data in self._json_files(projects_dir()):
            members = data.get("members")
            papers = members.get("paper") if isinstance(members, dict) else None
            if not isinstance(papers, list) or old not in papers:
                continue
            if new is None:
                members["paper"] = [x for x in papers if x != old]
            else:
                members["paper"] = [new if x == old else x for x in papers if x != new]
            self.files.write(p, json_bytes(data))
            changed += 1
        return changed

    def _edit_notes(self, edit) -> int:
        """Apply `edit(body_html) -> body_html` to every note. A changed note
        gets a new revision, so a window still showing the old links can't
        save them back unnoticed. Returns how many changed."""
        changed = 0
        for p, data in self._json_files(notes_dir()):
            body = data.get("body_html")
            if not isinstance(body, str) or (new_body := edit(body)) == body:
                continue
            data["body_html"] = new_body
            if p not in self._note_edits:           # one new revision per commit
                data["revision"] = int(data.get("revision") or 0) + 1
                self._note_edits[p] = [data["revision"]]
            self._note_edits[p].append(edit)
            self.files.write(p, json_bytes(data))
            changed += 1
        return changed

    # ---- One paper's stores ----

    def _drop_derived(self, slug: str, counts: dict) -> None:
        for name, dir_fn in DERIVED_STORES:
            ref = dir_fn() / f"{slug}.json"
            if self.files.exists(ref):
                self.files.remove(ref)
                counts[name] = 1

    def rename_stores(self, old: str, new: str) -> dict:
        """Re-key every slug-owned store from `old` to `new`; the PDF and
        summary are the caller's. Returns counts, for the log and tests."""
        counts = _no_counts()
        if not old or not new or old == new:
            return counts
        # Move, never overwrite: if `new` already has a store, two papers'
        # annotations would be merged or one lost.
        for name, dir_fn in KEPT_STORES:
            src, dst = dir_fn() / f"{old}.json", dir_fn() / f"{new}.json"
            if not self.files.exists(src):
                continue
            if self.files.exists(dst):
                logger.warning("slug_migrate_%s_conflict old=%s new=%s", name, old, new)
                continue
            self.files.move(src, dst)
            counts[name] = 1
        self._drop_derived(old, counts)
        counts["projects"] = self._rewrite_project_members(old, new)
        counts["notes"] = self._edit_notes(note_link_renamer(old, new))
        self._after.append(("renamed", old, new))
        logger.info("paper_slug_migrated old=%s new=%s highlights=%d pdf_refs=%d projects=%d notes=%d",
                    old, new, counts["highlights"], counts["pdf_refs"], counts["projects"], counts["notes"])
        return counts

    def move_paper(self, old: str, new: str) -> None:
        """Rename a paper completely: PDF, summary (and the `pdf_link` it
        shows), then every store. `new` must be free."""
        pdf, md = papers_dir() / f"{old}.pdf", summaries_dir() / f"{old}.md"
        if self.files.exists(pdf):
            self.files.move(pdf, papers_dir() / f"{new}.pdf")
        if self.files.exists(md):
            target = summaries_dir() / f"{new}.md"
            self.files.move(md, target)
            # On bytes: a summary saved in another encoding must not stop a rename.
            text = self.files.read(target)
            linked = re.sub(rb"^pdf_link: papers/" + re.escape(old.encode()) + rb"\.pdf(?=\r?$)",
                            lambda _m: f"pdf_link: papers/{new}.pdf".encode(), text, count=1, flags=re.M)
            if linked != text:
                self.files.write(target, linked)
        self.rename_stores(old, new)

    def _merge_highlights(self, src: Path, dst: Path) -> None:
        """Add `src`'s highlights to `dst`, skipping ids `dst` already has.
        Highlight links in notes name a highlight by id, so the ids are kept."""
        both = {}
        for p in (src, dst):
            both[p] = parse_highlights(self.files.read(p)) if self.files.exists(p) else {"highlights": []}
            if both[p] is None:
                raise SaveRefused("highlights_unreadable",
                                  f"Nothing was changed: highlights/{p.name} can't be read, "
                                  "so the two copies' highlights can't be joined.")
        have = both[dst]
        ids = {h.get("id") for h in have["highlights"] if isinstance(h, dict)}
        have["highlights"] += [h for h in both[src]["highlights"]
                               if isinstance(h, dict) and h.get("id") not in ids]
        self.files.write(dst, json_bytes(have))

    def remove_paper(self, slug: str, trash: Path, keeper: str | None = None) -> dict:
        """Take a paper out of the library. Its PDF, summary and KEPT stores
        (as `<store>.json`) move into `trash`, an existing empty folder, so a
        delete can be undone by hand; DERIVED stores are dropped.

        `keeper` is another copy of the same paper that stays. Notes' links,
        projects and highlights are re-pointed to it (highlights are merged,
        and the deleted copy's file still goes to the trash). With no keeper,
        the paper leaves every project and note links to it become plain
        text. Returns counts."""
        counts = _no_counts()
        for f in (papers_dir() / f"{slug}.pdf", summaries_dir() / f"{slug}.md"):
            if self.files.exists(f):
                self.files.move(f, trash / f.name)
        for name, dir_fn in KEPT_STORES:
            src = dir_fn() / f"{slug}.json"
            if self.files.exists(src):
                if keeper and name == "highlights":
                    self._merge_highlights(src, dir_fn() / f"{keeper}.json")
                self.files.move(src, trash / f"{name}.json")
                counts[name] = 1
        self._drop_derived(slug, counts)
        counts["projects"] = self._rewrite_project_members(slug, keeper)
        counts["notes"] = self._edit_notes(note_link_renamer(slug, keeper) if keeper
                                           else note_link_unlinker(slug))
        self._after.append(("removed", slug, keeper, trash))
        return counts

    def close_suffix_gap(self, removed: str) -> list[tuple[str, str]]:
        """After `removed` leaves its author-year group (deleted, or renamed
        to another year or author), move every later member down one place,
        so `roe-2025`, `-1`, `-3` becomes `roe-2025`, `-1`, `-2`.

        Imports fill the first free number, so a gap left open would number
        the next import out of order. Members move in ascending order, so
        each target is already free. Returns the (old, new) pairs."""
        gi = _group_and_index(removed)
        if not gi:
            return []
        base, gone = gi
        later = []
        for md in self.files.glob(summaries_dir(), f"{base}*.md"):
            g = _group_and_index(md.stem)
            if g and g[0] == base and g[1] > gone:
                later.append(g[1])
        moves = []
        expected = gone
        for idx in sorted(later):
            old, new = _slug_at(base, idx), _slug_at(base, expected)
            if self.files.exists(papers_dir() / f"{new}.pdf") or self.files.exists(summaries_dir() / f"{new}.md"):
                logger.warning("slug_renumber_blocked old=%s new=%s", old, new)
                break
            self.move_paper(old, new)
            moves.append((old, new))
            expected += 1
        if moves:
            logger.info("paper_slugs_renumbered removed=%s moves=%s", removed,
                        ",".join(f"{a}>{b}" for a, b in moves))
        return moves

    # ---- Making it happen ----

    def commit(self) -> None:
        try:
            self.files.commit()
        except OSError as exc:
            logger.warning("paper_moves_refused half_done=%s", self.files.half_done, exc_info=True)
            name = Path(exc.filename or "").name
            what = f"{name} could not be changed" if name else "a file could not be changed"
            raise SaveRefused("cannot_change", (
                f"This was stopped partway because {what}, and not everything could be put back. No file is lost; "
                "check the papers of this author and year." if self.files.half_done else
                f"Nothing was changed: {what}. It may be read-only, in use, or the disk may be full.")) from exc
        for p, (revision, *edits) in self._note_edits.items():
            _link_edits.setdefault(p, []).extend((revision, e) for e in edits)
        for what, *args in self._after:
            if what == "renamed":
                _run_hooks(RENAME_HOOKS, *args)
            else:
                _run_hooks(DELETE_HOOKS, *args)


def _no_counts() -> dict:
    return {"highlights": 0, "citers": 0, "pdf_refs": 0, "projects": 0, "notes": 0}


def migrate_paper_slug(old: str, new: str) -> dict:
    """`PaperMoves.rename_stores` on its own, for a paper whose PDF and
    summary already have the new name."""
    moves = PaperMoves()
    counts = moves.rename_stores(old, new)
    moves.commit()
    return counts


# A collision suffix is `-N` AFTER the four-digit year. A bare `-\d+$`
# also matches the year itself — `doe-2025` would strip to `pan` and
# compare unequal to `doe-2025-1`, which is exactly the rename this
# exists to prevent. (Same trap as the 2026-09-17 slug-collision probe.)
_SUFFIX = re.compile(r"(?<=-\d{4})-\d+$")


def differs_only_by_suffix(a: str, b: str) -> bool:
    """`doe-2025-1` vs `doe-2025`: the same paper under a collision suffix.

    Re-extract must not rename for this alone. The suffix records that a
    same-author-same-year paper existed at import time; dropping it later
    changes the paper's identity for a purely cosmetic reason, and it is
    how a paper was renamed out from under its user.
    """
    return _SUFFIX.sub("", a) == _SUFFIX.sub("", b)


# ---------- Keeping a same-author-same-year group numbered 1, 2, 3 ----------

_GROUPED = re.compile(r"^(.+-\d{4})(?:-(\d+))?$")


def _group_and_index(slug: str) -> tuple[str, int] | None:
    """`roe-2025` → ("roe-2025", 0); `roe-2025-3` → ("roe-2025", 3); a slug
    with no year (a raw file name) → None."""
    m = _GROUPED.match(slug or "")
    return (m.group(1), int(m.group(2) or 0)) if m else None


def _slug_at(base: str, index: int) -> str:
    return base if index == 0 else f"{base}-{index}"
