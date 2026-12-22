"""Fill in what papers saved by an older version lack, when the person asks.

`status(papers)` counts, from details already in memory and without going
online, the papers that are behind (`record_versions`). `run()` goes over
them one by one:

  look up (`record_lookup`) -> work out the new text -> compare it with the
  old -> back up and switch (`checked_write`).

The new text is the old one with lines added before the closing `---`,
ids added inside the saved OpenAlex author list, affiliation names an old
import copied between co-authors taken out (`affiliation_repair`), and the
record version. Nothing that was there is replaced, and everything below
the front matter stays byte for byte.

A paper whose lookup failed, or whose file changed meanwhile, is not
written and so stays behind. One that was looked up without finding
anything gets the new number, or it would be reported for ever. That
number is also all that carrying on later needs: Stop, a crash or closing
the app leaves the papers done so far done and the rest behind.

No Flask here; the routes are in library_refresh_api.py.
"""
from __future__ import annotations

import errno
import logging
import threading
from pathlib import Path

import affiliation_repair
import record_versions as versions
from _fm import parse_frontmatter
from checked_write import CheckedWrites, Unsafe
from identity.index import _json_list
from library_lock import SaveRefused
from record_lookup import Lookup, Stopped, by_title
from safe_write import check_may_change, real_file

logger = logging.getLogger("corpus.record_refresh")

SECONDS_PER_PAPER = 1.5      # one or two lookups and a save; an estimate
GIVE_UP_AFTER = 3            # papers in a row whose lookup failed


# ---------- Counting --------------------------------------------------

def is_behind(fm: dict) -> bool:
    if versions.version_of(fm) >= versions.CURRENT or versions.typed_in(fm):
        return False
    return bool(versions.missing(fm)) or affiliation_repair.has_copies(fm)


def status(papers) -> dict:
    """`papers`: (slug, front matter) of the whole library."""
    total, behind, lacking, copies = 0, [], {}, 0
    for slug, fm in papers:
        total += 1
        if not is_behind(fm):
            continue
        behind.append(slug)
        copies += affiliation_repair.has_copies(fm)
        for service, fields in versions.missing(fm).items():
            lacking.setdefault(service, set()).update(fields)
    return {"total": total, "behind": behind, "copies": copies, "services": sorted(lacking),
            "fills": versions.words(f for fs in lacking.values() for f in fs),
            "seconds": round(len(behind) * SECONDS_PER_PAPER)}


# ---------- The new text ----------------------------------------------

def _rendered(field: str, value) -> list[str]:
    """The front matter lines of one field, as an import writes them."""
    from prefill_summary import render_frontmatter
    lines = render_frontmatter("x", {field: value}).split("\n")
    at = next((i for i, x in enumerate(lines) if x.startswith(f"{field}:")), None)
    if at is None:
        raise Unsafe("field_not_written")
    end = at + 1
    while end < len(lines) and lines[end].startswith(" "):
        end += 1
    return lines[at:end]


def _with_entries(fm: dict, name: str, add: dict) -> list:
    """The saved list `name` with `{key: {place: value}}` put into its entries."""
    out = [dict(e) if isinstance(e, dict) else e for e in _json_list(fm.get(name))]
    for key, by_place in add.items():
        for i, value in by_place.items():
            out[i][key] = value
    return out


def new_text(text: str, fm: dict, values: dict, entries: dict) -> str:
    """`text` with the fields, list entries and record version added."""
    lines = text.split("\n")
    cr = "\r" if lines[0].endswith("\r") else ""
    end = next((i for i in range(1, len(lines)) if lines[i].startswith("---")), None)
    if end is None:
        raise Unsafe("no_front_matter")
    head, rest = lines[1:end], lines[end:]
    for name, add in entries.items():
        at = [i for i, x in enumerate(head) if x.startswith(f"{name}:")]
        if len(at) != 1 or not head[at[0]].rstrip().endswith("|"):
            raise Unsafe("list_not_found")
        stop = at[0] + 1
        while stop < len(head) and (head[stop].strip() == "" or head[stop][0] in " \t"):
            stop += 1
        head[at[0]:stop] = [x + cr for x in _rendered(name, _with_entries(fm, name, add))]
    head = [x for x in head if not x.startswith(f"{versions.FIELD}:")]
    for field, value in values.items():
        if isinstance(value, str):
            value = " ".join(value.split())
        head += [x + cr for x in _rendered(field, value)]
    head.append(f"{versions.FIELD}: {versions.CURRENT}{cr}")
    return "\n".join([lines[0], *head, *rest])


def _check(old: str, new: str, values: dict, entries: dict) -> None:
    """Everything `old` said is still there, and only the planned things are new."""
    fo, bo = parse_frontmatter(old)
    fn, bn = parse_frontmatter(new)
    if bo != bn or old[old.index("\n---", 3):] != new[new.index("\n---", 3):]:
        raise Unsafe("check_failed_body")
    if set(fn) - set(fo) - {versions.FIELD} != set(values) or set(fo) - set(fn):
        raise Unsafe("check_failed_fields")
    for k, was in fo.items():
        if k == versions.FIELD:
            continue
        if k in entries:
            if _with_entries(fo, k, entries[k]) != _json_list(fn[k]) or any(
                    a.get(key) for key, at in entries[k].items() for i, a in enumerate(_json_list(was)) if i in at):
                raise Unsafe("check_failed_list")
        elif fn[k] != was:
            raise Unsafe("check_failed_fields")
    if str(fn[versions.FIELD]) != str(versions.CURRENT) or not all(fn[f] for f in values):
        raise Unsafe("check_failed_fields")


# ---------- The run ---------------------------------------------------

class Run:
    """One refresh. `done` / `total` may be read, and `stop()` called, from
    another thread; `result` is there once it has ended."""

    def __init__(self, library: Path, slugs: list[str]) -> None:
        self.library, self.slugs = library, slugs
        self.done, self.total = 0, len(slugs)
        self.result: dict | None = None
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def go(self, on_step=lambda done, total, title: None, now=None) -> dict:
        out = {"filled": [], "not_found": [], "failed": [], "ended": "unexpected", "names_removed": 0,
               "left": 0, "searches_left": 0, "backup": ""}
        lookup, writes = Lookup(self._stop), CheckedWrites(self.library, "refresh", now)
        # Papers with a DOI first: title searches have a daily limit, and
        # reaching it must not keep the others from being looked up.
        waiting = {False: [], True: []}
        try:
            for slug in self.slugs:
                waiting[self._by_title(slug)].append(slug)
            out["ended"] = self._all(waiting, out, lookup, writes, on_step)
        finally:
            out["left"] = self.total - self.done
            try:
                # Inside the library, so a copied report holds no home folder.
                folder = writes.close()
                out["backup"] = Path(folder).relative_to(self.library).as_posix() if folder else ""
            except OSError:
                logger.warning("refresh_backup_folder_failed", exc_info=True)
            finally:
                self.result = out        # whatever happened: without it the run would never have ended
        logger.info("refresh_papers_done filled=%d not_found=%d failed=%d left=%d ended=%s backup=%s",
                    len(out["filled"]), len(out["not_found"]), len(out["failed"]), out["left"],
                    out["ended"] or "all", out["backup"])
        return out

    def _all(self, waiting: dict, out: dict, lookup: Lookup, writes: CheckedWrites, on_step) -> str:
        """Fills `out`; returns why it ended early, "" when every paper had its turn."""
        for searching, slugs in waiting.items():
            failed_in_a_row = 0
            for n, slug in enumerate(slugs):
                if self.stopping:
                    return "stopped"
                if failed_in_a_row >= GIVE_UP_AFTER:
                    if not searching:
                        return "no_answer"
                    out["searches_left"] = len(slugs) - n
                    break
                try:
                    kind, row = self._one(slug, lookup, writes)
                except Stopped:
                    return "stopped"
                if kind != "filled" and not (self.library / "summaries").is_dir():
                    return "library_gone"    # an unplugged drive; this paper was not done
                self.done += 1
                if kind == "gone":           # deleted or renamed; its new name is still behind
                    continue
                out[kind].append(row)
                out["names_removed"] += sum(len(a.get("removed", [])) for a in row.get("names", []))
                on_step(self.done, self.total, row["title"] or slug)
                if row.get("why") == "disk_full":
                    return "disk_full"
                failed_in_a_row = failed_in_a_row + 1 if row.get("why") == "no_answer" else 0
        return ""

    def _path(self, slug: str) -> Path:
        return self.library / "summaries" / f"{slug}.md"

    def _by_title(self, slug: str) -> bool:
        try:
            return by_title(parse_frontmatter(self._path(slug).read_bytes().decode("utf-8"))[0])
        except (OSError, ValueError):
            return False

    def _one(self, slug: str, lookup: Lookup, writes: CheckedWrites) -> tuple[str, dict]:
        """(filled | not_found | failed | gone, its row for the closing list)."""
        row = {"slug": slug, "title": ""}
        md = self._path(slug)
        try:
            try:
                seen = md.read_bytes()
            except FileNotFoundError:
                return "gone", row
            check_may_change(real_file(md))
            return self._refresh(row, md, seen, lookup, writes)
        except Stopped:
            raise
        except SaveRefused as exc:
            row["why"] = exc.error
        except PermissionError:
            row["why"] = "read_only"
        except OSError as exc:
            row["why"] = "disk_full" if exc.errno in (errno.ENOSPC, errno.EDQUOT) else "not_saved"
        except Unsafe as exc:
            row["why"] = str(exc)
        except Exception:            # one odd paper never ends the run
            logger.warning("refresh_paper_failed slug=%s", slug, exc_info=True)
            row["why"] = "unexpected"
        return "failed", row

    def _refresh(self, row: dict, md: Path, seen: bytes, lookup: Lookup, writes: CheckedWrites):
        try:
            text = seen.decode("utf-8")
        except UnicodeDecodeError:
            raise Unsafe("not_utf8") from None
        fm, _body = parse_frontmatter(text)
        if not fm:
            raise Unsafe("no_front_matter")
        row["title"] = str(fm.get("title") or "").strip().strip('"')
        if not is_behind(fm):            # another window's Re-extract got here first
            return "gone", row
        repair = affiliation_repair.plan(md.stem, seen)
        if repair["state"] == "damaged":
            raise Unsafe(repair["reason"])
        need = versions.missing(fm)
        found = lookup.paper(fm, need)
        if found["failed"]:
            row.update(why="no_answer", services=found["failed"])
            return "failed", row
        if repair["state"] == "fix":
            text = repair["new_text"]
        elif repair["state"] == "unsure":
            row["unsure"] = [{"name": a["name"], "names": a["unsure"]} for a in repair["authors"] if a.get("unsure")]
        values, entries = found["values"], found["entries"]
        new = new_text(text, fm, values, entries)
        _check(text, new, values, entries)
        if not writes.replace(md, seen, new.encode("utf-8")):
            row["why"] = "changed"
            return "failed", row
        added = [*values, *(f"{name}.{key}" for name, keys in entries.items() for key in keys)]
        row["added"] = versions.words(added)
        row["lacking"] = [w for w in versions.words(f for fs in need.values() for f in fs) if w not in row["added"]]
        if repair["state"] == "fix":
            row["names"] = [a for a in repair["authors"] if a.get("removed")]
        if row["added"] or row.get("names"):
            return "filled", row
        row["why"] = found["why"] or "nothing_new"
        return "not_found", row
