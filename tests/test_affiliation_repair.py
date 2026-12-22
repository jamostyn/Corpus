"""Removing affiliation names old imports copied between co-authors, as part
of refreshing the papers an older version saved (`record_refresh`).

Summaries are written by the real writer (`render_frontmatter`) into an
invented library under the test's temp folder, the way old imports wrote
them: OpenAlex and Semantic Scholar names appended to the Crossref
author whose family name begins with the same word. Older summaries
(no `departments`, a single `institution:` string) are written by hand.
"""
from __future__ import annotations

import errno
import re
import sys
from datetime import datetime, timezone

import pytest

import affiliation_repair as R
import checked_write as W
import record_lookup
from _fm import parse_frontmatter
from prefill_summary import render_frontmatter
from record_refresh import Run

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
STAMP = "refresh-20261222T100000Z"


@pytest.fixture(autouse=True)
def no_records(monkeypatch):
    """The services answer that they have no such paper."""
    monkeypatch.setattr(record_lookup.http, "fetch_json", lambda url, timeout, **kw: ("not_found", None))
    monkeypatch.setattr(record_lookup, "GAP_S", 0)


def _cr(family, given, insts):
    return {"family": family, "given": given, "institutions": insts}


def _oa(family, given, insts):
    return {"family": family, "given": given, "institutions": [{"name": n} for n in insts]}


def smiths(**extra):
    """John and Mary Smith: the old import gave both John's OpenAlex name
    (first family match wins), so Mary holds John's University of X."""
    meta = {
        "title": "Two Smiths", "year": "2020", "doi": "10.1/two", "publisher": "J",
        "authors_detailed": [
            _cr("Smith", "John", ["Dept of Psychology, University of X, Town", "University of X"]),
            _cr("Smith", "Mary", ["Dept of Biology, University of Z", "University of X"]),
        ],
        "oa_authors": [_oa("Smith", "John", ["University of X"]), _oa("Smith", "Mary", ["University of Z"])],
    }
    meta.update(extra)
    return meta


def write(lib, slug, meta, body="Notes the person wrote.\n"):
    d = lib / "summaries"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{slug}.md"
    p.write_bytes((old_text(slug, meta) + "\n" + body).encode("utf-8"))     # text mode would write CRLF on Windows
    return p


def old_text(slug, meta):
    """As versions before record versions wrote it."""
    return re.sub(r"^record_version: .*\n", "", render_frontmatter(slug, meta), flags=re.M)


def insts(p, i):
    return parse_frontmatter(p.read_bytes().decode("utf-8"))[0]["authors_detailed"][i]["institutions"]


def run_fix(lib, slugs=None):
    """A refresh of these papers, summed up: which files were rewritten without
    an affiliation name, and which were not written and why."""
    out = Run(lib, slugs or sorted(p.stem for p in (lib / "summaries").glob("*.md"))).go(now=NOW)
    return {"fixed": [r["slug"] for r in out["filled"]], "failed": {r["slug"]: r["why"] for r in out["failed"]},
            "names_removed": out["names_removed"], "backup": out["backup"]}


def test_dry_run_lists_the_copies_and_writes_nothing(tmp_path):
    """Mistakes caught: the check writing files, missing the copy put on
    the wrong co-author, or not naming whose entry it came from."""
    p = write(tmp_path, "smith-2020", smiths())
    before = p.read_bytes()
    rep = R.check(tmp_path / "summaries")
    assert p.read_bytes() == before and not (tmp_path / "backups").exists()
    [paper] = rep["fix"]
    mary = next(a for a in paper["authors"] if a["name"] == "Mary Smith")
    assert mary["removed"] == [{"name": "University of X", "why": "other_author", "from": "John Smith"}]
    assert mary["kept"] == ["Dept of Biology, University of Z"]
    assert rep["names_removed"] == 2 and rep["papers_read"] == 1 and rep["unchanged"] == 0


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_fix_removes_only_the_copies_and_keeps_a_backup(tmp_path, eol):
    """Mistakes caught: other bytes changed (line endings too), Crossref's
    own strings removed, no exact backup, a second run finding work."""
    p = write(tmp_path, "smith-2020", smiths())
    p.write_bytes(p.read_bytes().replace(b"\n", eol.encode()))
    before = p.read_bytes().decode("utf-8")
    out = run_fix(tmp_path)
    assert out["fixed"] == ["smith-2020"] and not out["failed"] and out["names_removed"] == 2
    assert insts(p, 0) == ["Dept of Psychology, University of X, Town"]
    assert insts(p, 1) == ["Dept of Biology, University of Z"]
    after = p.read_bytes().decode("utf-8")
    now = [x for x in after.split("\n") if not x.startswith("record_version: ")]
    changed = [a for a, b in zip(before.split("\n"), now, strict=True) if a != b]
    assert len(changed) == 2 and all("- {family: Smith" in a for a in changed)
    assert after.endswith("Notes the person wrote." + eol) and after.count("\r\n") == (after.count("\n") if eol == "\r\n" else 0)
    backup = tmp_path / "backups" / STAMP / "summaries" / "smith-2020.md"
    assert out["backup"] == f"backups/{STAMP}"
    assert backup.read_bytes().decode("utf-8") == before
    assert R.check(tmp_path / "summaries")["fix"] == []


@pytest.mark.parametrize("crossref,openalex", [
    # MIT is Ann's own; OpenAlex lists it only for a co-author of another name.
    ([_cr("Adams", "Ann", ["Harvard", "MIT"]), _cr("Baker", "Bob", ["Lab B, MIT"])],
     [_oa("Adams", "Ann", ["Harvard"]), _oa("Baker", "Bob", ["MIT"])]),
    # Mary's own list; the import copied from John's record, never from hers to John.
    ([_cr("Smith", "John", ["University of Z", "University of X"]), _cr("Smith", "Mary", ["University of Z"])],
     [_oa("Smith", "John", ["University of X", "University of Y"]), _oa("Smith", "Mary", ["University of Z"])]),
    # Copies were added at the end, so a name before one of Crossref's own strings is Crossref's.
    ([_cr("Smith", "John", ["Dept 1"]), _cr("Smith", "Mary", ["University of X", "Dept 2"])],
     [_oa("Smith", "John", ["University of X"]), _oa("Smith", "Mary", ["University of Z"])]),
])
def test_a_name_the_old_import_could_not_have_copied_is_kept(tmp_path, crossref, openalex):
    """Mistake caught: a real affiliation removed from the file, and hidden on
    the page, because some co-author's record has the same name."""
    from identity.authors import line_up
    meta = smiths(authors_detailed=crossref, oa_authors=openalex)
    p = write(tmp_path, "real", meta)
    before = p.read_bytes()
    assert R.check(tmp_path / "summaries")["fix"] == []
    run_fix(tmp_path)
    assert [insts(p, i) for i in range(len(crossref))] == [a["institutions"] for a in crossref]
    for person, shown in zip(crossref, line_up(parse_frontmatter(before.decode())[0], openalex, [])):
        assert set(person["institutions"]) <= {x["name"] for x in shown["institutions"]}


def test_awkward_names_and_older_author_lines(tmp_path):
    """Mistakes caught: a name with commas, quotes, brackets or a
    backslash split or rewritten wrongly; an older line without
    `departments` or with a single `institution:` string broken."""
    odd = 'Lab "A", [B] \\ C'
    meta = smiths()
    meta["authors_detailed"][0]["institutions"] = [odd, "University of X"]
    meta["oa_authors"][0]["institutions"] = [{"name": "University of X"}]
    p = write(tmp_path, "odd", meta)
    text = p.read_text(encoding="utf-8").replace(", departments: [unknown, unknown]", "", 1)
    p.write_text(text, encoding="utf-8")
    old = tmp_path / "summaries" / "old.md"
    old.write_text('---\ntitle: Old\nauthors_detailed:\n  - {family: Smith, given: "Mary", institution: "University of X"}\n'
                   'oa_authors: |\n  [{"family": "Smith", "given": "Mary", "institutions": [{"name": "University of X"}]}]\n---\n',
                   encoding="utf-8")
    kept = insts(p, 0)[0]                     # as the reader gives it, escapes and all
    out = run_fix(tmp_path)
    assert out["fixed"] == ["odd"]
    assert insts(p, 0) == [kept] and "[B]" in kept and "," in kept
    assert "departments" not in parse_frontmatter(p.read_text(encoding="utf-8"))[0]["authors_detailed"][0]
    assert 'institution: "University of X"}' in old.read_text(encoding="utf-8")


def test_person_entered_unmatched_and_damaged_papers_are_never_written(tmp_path):
    """Mistakes caught: rewriting details the person typed, guessing for
    an author the lists can't line up (that paper is refreshed, its names
    stay and it is listed for Re-extract), overwriting a file that can't be
    read safely (broken author line, unreadable OpenAlex list)."""
    typed = write(tmp_path, "typed", smiths(user_entered=True))
    odd = smiths(authors_detailed=[_cr("Smith", "J.", ["Dept A", "University of X"]),
                                   _cr("Smith", "J.", ["Dept B", "University of X"])],
                 oa_authors=[_oa("Smith", "J.", ["University of X"])])      # whose is the one record?
    unsure = write(tmp_path, "unsure", odd)
    broken = tmp_path / "summaries" / "broken.md"     # Mary's line lost its closing brace
    text = old_text("broken", smiths())
    mary = next(x for x in text.split("\n") if '"Mary"' in x)
    broken.write_text(text.replace(mary, mary.rstrip("}")) + "\n", encoding="utf-8")
    bad_oa = tmp_path / "summaries" / "bad-oa.md"
    bad_oa.write_text(old_text("bad-oa", smiths()).replace('"family": "Smith"', '"family" "Smith"', 1),
                      encoding="utf-8")
    before = {p: p.read_bytes() for p in (typed, broken, bad_oa)}
    rep = R.check(tmp_path / "summaries")
    assert [x["slug"] for x in rep["unsure"]] == ["unsure"]
    assert sorted(x["slug"] for x in rep["damaged"]) == ["bad-oa", "broken"]
    assert rep["fix"] == [] and rep["unchanged"] == 1
    out = Run(tmp_path, ["bad-oa", "broken", "typed", "unsure"]).go(now=NOW)
    assert out["filled"] == [] and sorted(r["slug"] for r in out["failed"]) == ["bad-oa", "broken"]
    assert all(p.read_bytes() == b for p, b in before.items())
    [row] = out["not_found"]
    assert row["slug"] == "unsure" and [a["names"] for a in row["unsure"]] == [["University of X"]] * 2
    assert insts(unsure, 0) == ["Dept A", "University of X"]


def test_a_save_during_the_fix_wins(tmp_path, monkeypatch):
    """Mistake caught: replacing a file another part of the app saved
    between the check of its hash and the switch."""
    p = write(tmp_path, "smith-2020", smiths())
    real = W._write_new

    def and_save(path, data):
        real(path, data)
        if path.name.endswith(".part"):
            p.write_text("---\ntitle: Saved meanwhile\n---\n", encoding="utf-8")
    monkeypatch.setattr(W, "_write_new", and_save)
    out = run_fix(tmp_path)
    assert out["failed"] == {"smith-2020": "changed"}
    assert p.read_text(encoding="utf-8") == "---\ntitle: Saved meanwhile\n---\n"
    assert not list((tmp_path / "summaries").glob(".*.part"))


@pytest.mark.parametrize("step", ["backup_write", "backup_readback", "part_write", "part_readback", "switch"])
def test_a_failure_at_any_step_leaves_the_file_as_it_was(tmp_path, monkeypatch, step):
    """Mistakes caught: a full disk, a bad copy, a bad new file or a
    failed switch leaving a half-written or changed summary, or a stray
    hidden file in the summaries folder."""
    p = write(tmp_path, "smith-2020", smiths())
    before = p.read_bytes()
    real_write, real_read, real_replace = W._write_new, type(p).read_bytes, W.os.replace

    def write_new(path, data):
        if (step == "backup_write" and "backups" in str(path)) or (step == "part_write" and path.name.endswith(".part")):
            raise OSError(errno.ENOSPC, "No space left on device")
        real_write(path, data)

    def read_bytes(self):
        data = real_read(self)
        if (step == "backup_readback" and "backups" in str(self)) or (step == "part_readback" and self.name.endswith(".part")):
            return data + b"x"
        return data

    def replace(a, b):
        if step == "switch":
            raise OSError(errno.EIO, "I/O error")
        real_replace(a, b)
    monkeypatch.setattr(W, "_write_new", write_new)
    monkeypatch.setattr(type(p), "read_bytes", read_bytes)
    monkeypatch.setattr(W.os, "replace", replace)
    out = run_fix(tmp_path)
    monkeypatch.undo()
    assert out["fixed"] == [] and list(out["failed"]) == ["smith-2020"]
    assert p.read_bytes() == before
    assert not list((tmp_path / "summaries").glob(".*.part"))
    # No copy of an unchanged paper is left for an undo to use.
    assert out["backup"] == "" and not list((tmp_path / "backups").rglob("*.md"))


@pytest.mark.skipif(sys.platform == "win32", reason="links and permission bits are not like this on Windows")
def test_a_linked_summary_stays_a_link_and_a_read_only_one_is_left_alone(tmp_path):
    """Mistake caught: the switch replacing a link by a file of its own, or
    a file the person made read-only."""
    elsewhere = write(tmp_path / "elsewhere", "smith-2020", smiths())
    link = tmp_path / "summaries" / "smith-2020.md"
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(elsewhere)
    locked = write(tmp_path, "locked", smiths())
    locked.chmod(0o400)
    out = run_fix(tmp_path)
    assert out["fixed"] == ["smith-2020"] and out["failed"] == {"locked": "read_only"}
    assert link.is_symlink() and insts(elsewhere, 1) == ["Dept of Biology, University of Z"]


def test_a_planted_mismatch_is_refused(tmp_path, monkeypatch):
    """Mistake caught: the compare before switching passing a new text
    that changed something besides the planned names."""
    p = write(tmp_path, "smith-2020", smiths())
    real = R._edited

    def plant(text, fm, edits):
        new, spans = real(text, fm, edits)
        return new.replace("title: Two Smiths", "title: Two Smith", 1), spans
    monkeypatch.setattr(R, "_edited", plant)
    rep = R.check(tmp_path / "summaries")
    assert rep["fix"] == [] and rep["damaged"][0]["reason"].startswith("check_failed")
    before = p.read_bytes()
    assert run_fix(tmp_path)["fixed"] == [] and p.read_bytes() == before


def test_two_runs_in_one_second_keep_both_backups(tmp_path):
    """Mistake caught: a second run reusing (and overwriting) the first
    run's backup folder."""
    write(tmp_path, "a", smiths())
    assert run_fix(tmp_path, ["a"])["backup"].endswith(STAMP)
    write(tmp_path, "b", smiths())
    assert run_fix(tmp_path, ["b"])["backup"].endswith(STAMP + "-2")
    assert (tmp_path / "backups" / STAMP / "summaries" / "a.md").exists()
    assert (tmp_path / "backups" / (STAMP + "-2") / "summaries" / "b.md").exists()
