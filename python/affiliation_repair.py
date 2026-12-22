"""Remove affiliation names that old imports copied between co-authors.

Before 2026-12 the import appended every OpenAlex and Semantic Scholar
affiliation name to the Crossref author whose family name began with the
same word, first match wins. Two co-authors sharing a family name, or a
first word such as "van", got each other's institutions, and every
author's list held the copied names after Crossref's own strings.
The reader (`identity.authors.line_up`) already ignores such names; this
module removes them from the summary files, so the files say what the
page shows.

The removal is part of refreshing a paper an older version saved
(`record_refresh`, which backs the file up and switches it safely):
  * `check()` reads every summary and reports what would change. Nothing
    is written; the refresh dialog shows it before the start.
  * `plan()` gives one file's corrected text. It must differ from the old
    only by the planned names (and their department places), byte for byte
    elsewhere, and show the same affiliations in the app.

What counts as a copy is decided by `identity.authors.copied_names`, the
rule the page uses too: only a name that the import could have put there,
from the first record with the same first family-name word. It is removed
when the author was lined up with its own records (the name is then either
in those records, where it stays, or another author's). A copied name on an author that could not be lined up is left alone
and the paper is listed for Re-extract. Papers the person typed in or
gave a DOI for, papers without OpenAlex or Semantic Scholar records,
and papers whose author list is OpenAlex's are not touched. A file that
cannot be read safely is never written.

No Flask here; the route is in library_refresh_api.py.
"""
from __future__ import annotations

from pathlib import Path

from _fm import parse_frontmatter
from checked_write import Unsafe
from identity.authors import _clean_str_list, line_up
from identity.index import _json_list


# ---- Reading the raw author lines ------------------------------------

def _scan_list(s: str, start: int) -> int:
    """Index just past the `]` closing the list that opens at `start`,
    skipping quoted strings the way `_fm` does."""
    j, in_str = start + 1, False
    while j < len(s):
        c = s[j]
        if in_str:
            if c == "\\" and j + 1 < len(s):
                j += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "]":
            return j + 1
        j += 1
    raise Unsafe("list_not_closed")


def _list_items(raw: str) -> list[tuple[str, str]]:
    """[(raw text, value)] of a flow list body, split as `_fm` splits it."""
    out, m = [], 0
    while m < len(raw):
        while m < len(raw) and raw[m] in " ,":
            m += 1
        if m >= len(raw):
            break
        if raw[m] == '"':
            e = m + 1
            while e < len(raw) and raw[e] != '"':
                e += 2 if raw[e] == "\\" and e + 1 < len(raw) else 1
            out.append((raw[m:e + 1], raw[m + 1:e]))
            m = e + 1
        else:
            e = m
            while e < len(raw) and raw[e] != ",":
                e += 1
            out.append((raw[m:e].strip(), raw[m:e].strip()))
            m = e
    return out


def _value_spans(line: str) -> dict:
    """{key: (start, end)} of the list values in one `- {...}` line,
    walking keys at the top level of the mapping as `_fm` does."""
    body_start = line.index("{") + 1
    body_end = line.rindex("}")
    s = line[:body_end]
    spans, j = {}, body_start
    while j < body_end:
        while j < body_end and s[j] in " ,":
            j += 1
        k = j
        while k < body_end and s[k] != ":":
            k += 1
        if k >= body_end:
            break
        key = s[j:k].strip()
        j = k + 1
        while j < body_end and s[j] == " ":
            j += 1
        if j < body_end and s[j] == '"':
            jj = j + 1
            while jj < body_end and s[jj] != '"':
                jj += 2 if s[jj] == "\\" and jj + 1 < body_end else 1
            j = jj + 1
        elif j < body_end and s[j] == "[":
            end = _scan_list(s, j)
            if key in spans:
                raise Unsafe("key_twice")
            spans[key] = (j, end)
            j = end
        else:
            while j < body_end and s[j] != ",":
                j += 1
    return spans


def _author_lines(text: str) -> list[int]:
    """Line numbers (in `text.split("\\n")`) of the `authors_detailed`
    items, found the way `_fm` finds them."""
    lines = text.split("\n")
    if not lines or not lines[0].rstrip("\r").startswith("---"):
        raise Unsafe("no_front_matter")
    end = next((i for i in range(1, len(lines)) if lines[i].startswith("---")), None)
    if end is None:
        raise Unsafe("no_front_matter")
    heads = [i for i in range(1, end) if lines[i].rstrip("\r").rstrip() == "authors_detailed:"]
    if len(heads) != 1:
        raise Unsafe("author_list_not_found" if not heads else "author_list_twice")
    out, i = [], heads[0] + 1
    while i < end:
        if lines[i].strip() == "":
            i += 1
            continue
        if not lines[i].lstrip().startswith("- {"):
            break
        if "}" not in lines[i]:
            raise Unsafe("author_line_broken")
        out.append(i)
        i += 1
    return out


# ---- Deciding --------------------------------------------------------

def _skip_reason(fm: dict) -> str:
    if str(fm.get("user_entered")).lower() == "true" or str(fm.get("user_doi") or "").strip():
        return "details_from_person"
    if not _json_list(fm.get("oa_authors")) and not isinstance(fm.get("_ss_authors_raw"), list):
        return "no_other_sources"
    return ""


def _oa_unreadable(fm: dict) -> bool:
    v = fm.get("oa_authors")
    if v is None or isinstance(v, list) or str(v).strip() in ("", "[]"):
        return False
    return not _json_list(v)


def _oa_names(o: dict) -> set:
    return {str(x.get("name") or "").strip() for x in (o.get("institutions") or []) if isinstance(x, dict)}


def _shown(fm: dict) -> list:
    """What the app shows per author, which a fix must not change."""
    ss = fm.get("_ss_authors_raw") if isinstance(fm.get("_ss_authors_raw"), list) else []
    return [e["institutions"] for e in line_up(fm, _json_list(fm.get("oa_authors")), ss)]


def has_copies(fm: dict) -> bool:
    """Cheap answer from the parsed details alone, for counting."""
    if not isinstance(fm.get("authors_detailed"), list) or _skip_reason(fm):
        return False
    ss = fm.get("_ss_authors_raw") if isinstance(fm.get("_ss_authors_raw"), list) else []
    try:
        return any(e["copied"] and not e["from_oa"] for e in line_up(fm, _json_list(fm.get("oa_authors")), ss))
    except Exception:        # odd details are the plan's to report
        return False


def plan(slug: str, data: bytes) -> dict:
    """What this file needs: {slug, title, state, authors, new_text?}.
    state: fix | unsure | skip | nothing | damaged. Never raises."""
    rec = {"slug": slug, "title": "", "authors": [], "state": "nothing"}
    try:
        return _plan(rec, data)
    except Unsafe as exc:
        return dict(rec, state="damaged", reason=str(exc))
    except Exception as exc:        # one odd file never stops the run
        return dict(rec, state="damaged", reason=f"unexpected_{exc.__class__.__name__}")


def _plan(rec: dict, data: bytes) -> dict:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unsafe("not_utf8")
    fm, _body = parse_frontmatter(text)
    if not fm:
        raise Unsafe("no_front_matter")
    rec["title"] = str(fm.get("title") or "").strip().strip('"')
    reason = _skip_reason(fm)
    if reason:
        if _oa_unreadable(fm):
            raise Unsafe("openalex_list_unreadable")
        return dict(rec, state="skip", reason=reason)
    if _oa_unreadable(fm):
        raise Unsafe("openalex_list_unreadable")
    base = fm.get("authors_detailed")
    if not isinstance(base, list) or not base:
        return rec
    oa_list = _json_list(fm.get("oa_authors"))
    ss_raw = fm.get("_ss_authors_raw") if isinstance(fm.get("_ss_authors_raw"), list) else []
    ss_list = [a for a in ss_raw if isinstance(a, dict) and a.get("name")]
    lined = line_up(fm, oa_list, ss_raw)
    if any(e["from_oa"] for e in lined):
        return dict(rec, state="skip", reason="openalex_list")

    edits, unsure = {}, False
    for e in lined:
        a = base[e["src_index"]]
        names = _clean_str_list(a.get("institutions")) if isinstance(a.get("institutions"), list) else []
        copies = [n for n in names if n in e["copied"]]
        if not copies:
            continue
        who = f'{e["given"]} {e["family"]}'.strip()
        if e["oa_index"] is None and e["ss_index"] is None:
            unsure = True
            rec["authors"].append({"name": who, "kept": names, "unsure": copies})
            continue
        own = set()
        if e["oa_index"] is not None:
            own |= _oa_names(oa_list[e["oa_index"]])
        if e["ss_index"] is not None:
            own |= set(_clean_str_list(ss_list[e["ss_index"]].get("affiliations")))
        removed = [{"name": n, "why": "own_record"} if n in own else
                   {"name": n, "why": "other_author", "from": e["copied"][n]} for n in copies]
        edits[e["src_index"]] = set(copies)
        rec["authors"].append({"name": who, "removed": removed,
                               "kept": [n for n in names if n not in copies]})
    if unsure:
        return dict(rec, state="unsure")
    if not edits:
        return rec
    new_text, spans = _edited(text, fm, edits)
    _check_intact(text, new_text, fm, edits, spans)
    return dict(rec, state="fix", new_text=new_text)


def _clean(v: str) -> str:
    return v.strip().strip("\"'").strip()


def _edited(text: str, fm: dict, edits: dict) -> tuple[str, dict]:
    """`text` with the named authors' copies removed, and {line: [(start,
    end) of each edited list in the NEW line]}."""
    at = _author_lines(text)
    if len(at) != len(fm["authors_detailed"]):
        raise Unsafe("author_count_differs")
    lines = text.split("\n")
    spans_out = {}
    for idx, drop in edits.items():
        line = lines[at[idx]]
        spans = _value_spans(line)
        if "institutions" not in spans:
            raise Unsafe("institutions_not_found")
        i0, i1 = spans["institutions"]
        items = _list_items(line[i0 + 1:i1 - 1])
        keep = [k for k, (_raw, val) in enumerate(items) if _clean(val) not in drop]
        repl = [(spans["institutions"], "[" + ", ".join(items[k][0] for k in keep) + "]")]
        if "departments" in spans:
            d0, d1 = spans["departments"]
            depts = _list_items(line[d0 + 1:d1 - 1])
            if len(depts) == len(items):
                repl.append((spans["departments"], "[" + ", ".join(depts[k][0] for k in keep) + "]"))
            elif depts:
                raise Unsafe("departments_differ")
        new_spans, shift = [], 0
        for (s0, s1), new in sorted(repl):
            new_spans.append((s0 + shift, s0 + shift + len(new)))
            shift += len(new) - (s1 - s0)
        for (s0, s1), new in sorted(repl, reverse=True):
            line = line[:s0] + new + line[s1:]
        lines[at[idx]] = line
        spans_out[at[idx]] = (sorted(s for s, _ in repl), new_spans)
    return "\n".join(lines), spans_out


def _check_intact(old: str, new: str, fm: dict, edits: dict, spans: dict) -> None:
    """Everything that was there is still there, except the planned names
    (and their department places). Raises Unsafe("check_failed")."""
    def fail(what):
        raise Unsafe(f"check_failed_{what}")
    ol, nl = old.split("\n"), new.split("\n")
    if len(ol) != len(nl):
        fail("lines")
    for i, (a, b) in enumerate(zip(ol, nl)):
        if i not in spans:
            if a != b:
                fail("other_line")
            continue
        old_sp, new_sp = spans[i]
        def outside(s, sp):
            parts, last = [], 0
            for s0, s1 in sp:
                parts.append(s[last:s0])
                last = s1
            return parts + [s[last:]]
        if outside(a, old_sp) != outside(b, new_sp):
            fail("same_line")
    fo, bo = parse_frontmatter(old)
    fn, bn = parse_frontmatter(new)
    if bo != bn or set(fo) != set(fn) or any(fo[k] != fn[k] for k in fo if k != "authors_detailed"):
        fail("fields")
    ao, an = fo["authors_detailed"], fn["authors_detailed"]
    if len(ao) != len(an):
        fail("authors")
    for i, (x, y) in enumerate(zip(ao, an)):
        if i not in edits:
            if x != y:
                fail("author")
            continue
        if set(x) != set(y) or any(x[k] != y[k] for k in x if k not in ("institutions", "departments")):
            fail("author")
        xi = list(x.get("institutions") or [])
        keep = [k for k, v in enumerate(xi) if _clean(v) not in edits[i]]
        if list(y.get("institutions") or []) != [xi[k] for k in keep]:
            fail("institutions")
        xd = list(x.get("departments") or [])
        if xd and list(y.get("departments") or []) != [xd[k] for k in keep]:
            fail("departments")
    if _shown(fo) != _shown(fn):
        fail("shown")


# ---- The report ------------------------------------------------------

def _summaries(summaries_dir: Path) -> list[Path]:
    return sorted(p for p in summaries_dir.glob("*.md") if not p.name.startswith("."))


def check(summaries_dir: Path, only: set | None = None) -> dict:
    """The dry run over all papers, or those named in `only`. Reads only."""
    papers = []
    paths = [p for p in _summaries(summaries_dir) if only is None or p.stem in only]
    for md in paths:
        try:
            data = md.read_bytes()
        except OSError:
            papers.append({"slug": md.stem, "title": "", "authors": [], "state": "damaged",
                           "reason": "unreadable"})
            continue
        rec = plan(md.stem, data)
        rec.pop("new_text", None)
        papers.append(rec)
    by = {s: [p for p in papers if p["state"] == s] for s in ("fix", "unsure", "damaged")}
    return {"papers_read": len(paths),
            "fix": by["fix"], "unsure": by["unsure"], "damaged": by["damaged"],
            "unchanged": len(paths) - sum(len(v) for v in by.values()),
            "names_removed": sum(len(a.get("removed", [])) for p in by["fix"] for a in p["authors"])}
