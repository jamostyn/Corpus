"""Two parts of the app saving the same paper's summary: no save is lost.

Every test forces one order with events (no sleeping and hoping), through
the real routes, on an invented library. Lookups are stubbed.
"""
from __future__ import annotations

import errno
import io
import json
import os
import subprocess
import sys
import threading
import time

import pytest

import checked_write as W
import library_lock
import record_lookup
from _fm import parse_frontmatter
from record_refresh import Run
from test_affiliation_repair import smiths, write

PAGE = {"X-Corpus-Page": "1"}
TYPED = {"title": "Typed by the person", "year": "2020", "authors": "Smith, John", "venue": "J"}
WAIT = 10            # a hang fails the test instead of stopping the run


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    import extract_api
    import extract_metadata as em
    import prefill_summary as ps
    import progress
    monkeypatch.setattr(progress, "_job", None)       # one left running by another test
    monkeypatch.setattr(extract_api, "_kick_enrichment", lambda slug: None)
    monkeypatch.setattr(extract_api, "_after_import", lambda slugs, job=None: job.finish())
    held = []

    def answer(what, value):
        if library_lock._LOCK._is_owned():
            held.append(what)
        return value
    monkeypatch.setattr(em, "extract_metadata", lambda pdf: answer("metadata", smiths(title="Looked up", year="2020")))
    monkeypatch.setattr(ps, "extract_references_from_crossref", lambda doi: answer("references", []))
    monkeypatch.setattr(record_lookup.http, "fetch_json", lambda url, t: answer("refresh", ("not_found", None)))
    monkeypatch.setattr(record_lookup, "GAP_S", 0)
    yield
    # A lookup inside the hold would keep every other save waiting for the network.
    assert held == []


def paper(lib, slug="smith-2020"):
    (lib / "papers" / f"{slug}.pdf").write_bytes(b"%PDF-1.4 " + slug.encode())
    return write(lib, slug, smiths())


def title(p):
    return parse_frontmatter(p.read_text(encoding="utf-8"))[0]["title"]


def files(lib):
    """Every library file ("inbox/new.pdf", on Windows too) and its bytes."""
    return {p.relative_to(lib).as_posix(): p.read_bytes() for d in ("papers", "summaries", "inbox", "trash", "projects", "notes", "highlights")
            for p in (lib / d).rglob("*") if p.is_file()}


def note_and_project(lib, *slugs):
    links = "".join(f'<p><a data-open-paper="{s}">{s}</a> about {s}</p>' for s in slugs)
    (lib / "notes").mkdir(exist_ok=True), (lib / "projects").mkdir(exist_ok=True)
    (lib / "notes" / "n1.json").write_text(json.dumps({"id": "n1", "title": "N", "body_html": links}))
    (lib / "projects" / "p1.json").write_text(json.dumps(
        {"id": "p1", "title": "P", "members": {"paper": list(slugs), "note": ["n1"]}}))


def refresh(lib, *slugs):
    """{paper: "filled", or why it was not}."""
    out = Run(lib, list(slugs)).go()
    return {r["slug"]: "filled" for r in out["filled"]} | {r["slug"]: r["why"] for r in out["not_found"] + out["failed"]}


def in_thread(call):
    """Run `call` in a thread; returns (thread, list that gets its result)."""
    out = []
    t = threading.Thread(target=lambda: out.append(call()), daemon=True)
    t.start()
    return t, out


def post(path, **kw):
    import server
    return server.app.test_client().post(path, **kw)


@pytest.fixture
def waiting(monkeypatch):
    """Set when a thread finds the lock held and starts to wait for it."""
    seen, real = threading.Event(), library_lock._LOCK

    class Spy:
        def acquire(self, timeout=-1):
            if real.acquire(blocking=False):
                return True
            seen.set()
            return real.acquire(timeout=timeout)

        def release(self):
            real.release()

        def _is_owned(self):
            return real._is_owned()
    monkeypatch.setattr(library_lock, "_LOCK", Spy())
    return seen


@pytest.mark.parametrize("year,kept", [("2020", "smith-2020"), ("2021", "smith-2021")])
def test_a_save_between_the_fixs_check_and_its_switch_is_kept(client, corpus_dir, monkeypatch, waiting, year, kept):
    """Mistakes caught: Edit details saving (or, with a new year, renaming)
    after the fix's last look at the file and before its switch, so the fix
    puts the old text back, or brings the old name back."""
    p = paper(corpus_dir)
    at_switch, go = threading.Event(), threading.Event()
    real = W.os.replace

    def replace(a, b):
        if str(b).endswith("smith-2020.md"):
            at_switch.set()
            assert go.wait(WAIT)
        real(a, b)
    monkeypatch.setattr(W.os, "replace", replace)
    fixing, fixed = in_thread(lambda: refresh(corpus_dir, "smith-2020"))
    assert at_switch.wait(WAIT)
    before = p.read_bytes()
    # The edit first reads the file when the fix has let go, so it builds on the fixed text.
    saving, saved = in_thread(lambda: post("/api/paper/smith-2020/details", json=dict(TYPED, year=year)))
    assert waiting.wait(WAIT), "the save did not wait for the fix"
    assert p.read_bytes() == before
    go.set()
    fixing.join(WAIT), saving.join(WAIT)
    assert fixed[0] == {"smith-2020": "filled"}
    assert saved[0].status_code == 200
    assert [f.stem for f in (corpus_dir / "summaries").glob("*.md")] == [kept]
    assert title(corpus_dir / "summaries" / f"{kept}.md") == TYPED["title"]


def test_the_fix_waits_for_a_save_that_has_started(client, corpus_dir, monkeypatch, waiting):
    """Mistake caught: the fix's last look and switch running in the middle
    of a save, which then either is replaced or writes over the fix."""
    import prefill_summary as ps
    p = paper(corpus_dir)
    rendering, go, real = threading.Event(), threading.Event(), ps.render_summary

    def render(*a, **kw):
        rendering.set()
        assert go.wait(WAIT)
        return real(*a, **kw)
    monkeypatch.setattr(ps, "render_summary", render)
    saving, saved = in_thread(lambda: post("/api/paper/smith-2020/re-extract"))
    assert rendering.wait(WAIT)
    fixing, fixed = in_thread(lambda: refresh(corpus_dir, "smith-2020"))
    assert waiting.wait(WAIT), "the fix did not wait for the save"
    go.set()
    fixing.join(WAIT), saving.join(WAIT)
    assert saved[0].status_code == 200
    assert fixed[0] == {"smith-2020": "changed"}
    assert title(p) == "Looked up"
    assert not list((corpus_dir / "summaries").glob(".*.part"))


@pytest.mark.parametrize("meanwhile", ["edited", "deleted"])
def test_a_slow_lookup_never_undoes_a_change_made_meanwhile(client, corpus_dir, monkeypatch, meanwhile):
    """Mistakes caught: Re-extract, whose lookup takes seconds, saving over
    details typed in during it, or bringing a deleted paper back."""
    import extract_metadata as em
    p = paper(corpus_dir)

    def lookup(pdf):
        r = (post("/api/paper/smith-2020/details", json=TYPED) if meanwhile == "edited"
             else client.delete("/api/paper/smith-2020"))
        assert r.status_code == 200
        return smiths(title="Looked up")
    monkeypatch.setattr(em, "extract_metadata", lookup)
    r = post("/api/paper/smith-2020/re-extract")
    assert r.status_code == 409 and "Nothing was overwritten" in r.get_json()["description"]
    if meanwhile == "edited":
        assert title(p) == TYPED["title"]
    else:
        assert not p.exists()


def test_a_paper_deleted_during_the_fix_does_not_come_back(client, corpus_dir, monkeypatch):
    """Mistakes caught: the switch putting a file back under a deleted or
    renumbered name; one file's trouble hiding what was already fixed."""
    for s in ("smith-2020", "smith-2020-1", "ward-2019"):
        paper(corpus_dir, s)
    real = W._write_new

    def and_delete(path, data):
        real(path, data)
        if path.name.startswith(".smith-2020-1.md"):
            assert client.delete("/api/paper/smith-2020").status_code == 200    # -1 takes its name
        if path.name.startswith(".ward-2019.md"):
            monkeypatch.setattr(W, "writing", refuse)

    def refuse():
        raise library_lock.SaveRefused("busy", "x")
    monkeypatch.setattr(W, "_write_new", and_delete)
    out = refresh(corpus_dir, "smith-2020", "smith-2020-1", "ward-2019")
    assert out == {"smith-2020": "filled", "smith-2020-1": "changed", "ward-2019": "busy"}
    assert sorted(f.name for f in (corpus_dir / "summaries").iterdir()) == ["smith-2020.md", "ward-2019.md"]


def test_two_deletes_in_one_second_keep_both_papers(client, corpus_dir, monkeypatch):
    """Mistake caught: the paper that took over a deleted one's name being
    deleted in the same second, its files replacing the first one's in the trash."""
    import datetime
    import paper_edit_api

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 22, 10, 0, 0)
    monkeypatch.setattr(paper_edit_api._dt, "datetime", Clock)
    paper(corpus_dir), paper(corpus_dir, "smith-2020-1")
    for _ in range(2):
        assert client.delete("/api/paper/smith-2020").status_code == 200
    kept = {p.read_bytes() for p in (corpus_dir / "trash").rglob("*.pdf")}
    assert kept == {b"%PDF-1.4 smith-2020", b"%PDF-1.4 smith-2020-1"}


def _refresh_one(lib):
    """Through the page's requests, until it has ended."""
    import library_refresh_api
    import progress
    assert post("/api/library/refresh/start", headers=PAGE).status_code == 200
    for _ in range(WAIT * 100):
        if progress.snapshot()["finished"]:
            break
        time.sleep(0.01)
    assert not library_refresh_api.refresh_running()
    return _app().get("/api/library/refresh")


def _app():
    return __import__("server").app.test_client()


def _highlight(lib, url="/api/paper/smith-2020/highlights"):
    paper_id = _app().get(url).get_json()["pdf_url"].split("paper=")[1]
    mark = {"id": "h-new", "page": 1, "text": "marked", "rects": [{"x": 1, "y": 1, "width": 1, "height": 1}]}
    return post(url, headers={"X-Corpus-Paper": paper_id}, json={"highlights": [mark]})


# Every way a summary, note, project or highlights file is written, renamed or removed (a
# rename or delete of a paper rewrites all four). A new one gets a line here.
WRITERS = {
    "re-extract": lambda lib: post("/api/paper/smith-2020/re-extract"),
    "edit": lambda lib: post("/api/paper/smith-2020/details", json=TYPED),
    "edit with rename": lambda lib: post("/api/paper/smith-2020/details", json=dict(TYPED, year="2021")),
    "delete": lambda lib: __import__("server").app.test_client().delete("/api/paper/smith-2020"),
    "refresh": _refresh_one,
    "scan": lambda lib: post("/api/scan"),
    "note save": lambda lib: _app().put("/api/note/n1", json={"body_html": "<p>new words</p>"}),
    "note delete": lambda lib: _app().delete("/api/note/n1"),
    "highlights": _highlight,
    "project save": lambda lib: _app().put("/api/project/p1", json={"title": "New"}),
    "project member": lambda lib: post("/api/project/p1/members", json={"kind": "paper", "id": "smith-2020", "op": "remove"}),
    "project delete": lambda lib: _app().delete("/api/project/p1"),
    "add": lambda lib: post("/api/extract", data={"files": (io.BytesIO(b"%PDF-1.4 new"), "new.pdf")}),
}


@pytest.mark.parametrize("name", list(WRITERS))
def test_every_writer_waits_then_says_so_and_changes_nothing(client, corpus_dir, monkeypatch, name):
    """Mistakes caught: a writer that does not take the lock, one that has
    already changed something when it gives up, or a page left hanging."""
    paper(corpus_dir)
    paper(corpus_dir, "smith-2020-1")            # a delete would renumber it
    note_and_project(corpus_dir, "smith-2020", "smith-2020-1")
    if name == "scan":                           # one waiting PDF, one paper without a summary
        (corpus_dir / "inbox" / "waiting.pdf").write_bytes(b"%PDF-1.4 waiting")
        (corpus_dir / "papers" / "bare-2019.pdf").write_bytes(b"%PDF-1.4 bare")
    before = files(corpus_dir)
    monkeypatch.setattr(library_lock, "WAIT_S", 0.05)
    held, done = threading.Event(), threading.Event()

    def hold():
        with library_lock.writing():
            held.set()
            done.wait(WAIT)
    holder, _ = in_thread(hold)
    assert held.wait(WAIT)
    try:
        r = WRITERS[name](corpus_dir)
    finally:
        done.set()
        holder.join(WAIT)
    after, body = files(corpus_dir), r.get_json()
    if name == "add":                            # the upload waits in the inbox for the next Scan
        assert after.pop("inbox/new.pdf") == b"%PDF-1.4 new"
    assert after == before
    if name == "refresh":
        assert {r["why"] for r in body["result"]["failed"]} == {"busy"} and body["behind"] == 2
    elif name == "scan":
        assert body["extracted"] == [] and body["busy"] == 2
    elif name == "add":
        assert body["added"] == 0 and body["results"][0]["error"].startswith("Another change")
    else:
        assert r.status_code == 409 and "try again" in body["description"]
    # Free again: the same request now goes through.
    if name != "add":
        assert WRITERS[name](corpus_dir).status_code == 200
        assert files(corpus_dir) != before


@pytest.mark.parametrize("name", list(WRITERS))
def test_a_file_held_for_a_moment_is_waited_for(client, corpus_dir, monkeypatch, name):
    """Mistake caught: a save, an import or a refresh that fails on Windows
    because a virus scanner still had the file it just wrote."""
    import safe_write
    paper(corpus_dir)
    note_and_project(corpus_dir, "smith-2020")
    (corpus_dir / "inbox" / "waiting.pdf").write_bytes(b"%PDF-1.4 waiting")
    if name in ("add", "scan"):                  # a paper the library does not have
        import extract_metadata as em
        monkeypatch.setattr(em, "extract_metadata", lambda pdf: smiths(year="1999", doi="10.1/new"))
    monkeypatch.setattr(safe_write, "PATIENCE_S", 2.0)
    held = set()
    for call in ("rename", "replace"):
        def once(a, b, real=getattr(os, call)):
            if str(a) not in held:
                held.add(str(a))
                raise PermissionError(errno.EACCES, "used by another program")
            return real(a, b)
        monkeypatch.setattr(os, call, once)
    r = WRITERS[name](corpus_dir)
    body = r.get_json()
    assert r.status_code == 200 and (held or name in ("note delete", "project delete"))
    if name == "refresh":
        assert body["result"]["failed"] == [] and body["behind"] == 0
    elif name == "scan":
        assert [r["status"] for r in body["inbox_processed"]] == ["extracted"]
    elif name == "add":
        assert body["added"] == 1, body


OTHER_COPY = """
import sys, threading
sys.path[:0] = {path!r}
import _paths, library_lock
from pathlib import Path
library_lock.corpus_root = lambda: Path({lib!r})
with library_lock.writing():
    with library_lock.writing():      # an inner hold must not free the file
        pass
    print("held", flush=True)
    sys.stdin.readline()
"""


def test_a_second_running_copy_waits_too(client, corpus_dir, monkeypatch):
    """Mistakes caught: two running copies saving at once (the lock in memory
    covers one), and a copy that ended keeping the library locked."""
    paper(corpus_dir)
    before = files(corpus_dir)
    code = OTHER_COPY.format(path=[p for p in sys.path if p], lib=str(corpus_dir))
    other = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "held"
        monkeypatch.setattr(library_lock, "WAIT_S", 0.1)
        r = post("/api/paper/smith-2020/details", json=TYPED)
        assert r.status_code == 409 and "Another copy of Corpus" in r.get_json()["description"]
        assert files(corpus_dir) == before
    finally:
        other.kill()                  # as a crash would end it
        other.communicate()
    assert post("/api/paper/smith-2020/details", json=TYPED).status_code == 200


def test_a_folder_that_cannot_lock_files_still_saves(client, corpus_dir, monkeypatch):
    """Mistake caught: every save refused on a network drive without file locks."""
    def refuse(f):
        raise OSError(errno.ENOTSUP, "not supported")
    monkeypatch.setattr(library_lock, "_try_lock", refuse)
    paper(corpus_dir)
    assert post("/api/paper/smith-2020/details", json=TYPED).status_code == 200
