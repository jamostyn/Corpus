"""Saves that would land on another paper, or on a file nobody could read, are refused.

Papers of one author and year are numbered, and a delete moves the later
ones down, so an old window's name can mean another paper.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from test_library_lock import TYPED, files, note_and_project, offline, paper, post, title  # noqa: F401


def mark(tag):
    return {"id": f"h-{tag}", "page": 1, "color": "#fff", "text": f"mark on {tag}", "created_at": "",
            "rects": [{"x": 1.0, "y": 1.0, "width": 1.0, "height": 1.0}], "note": f"note on {tag}"}


@pytest.fixture
def three(client, corpus_dir):
    """Three papers of one author and year, each with a highlight, all in a note and a project."""
    slugs = ["smith-2020", "smith-2020-1", "smith-2020-2"]
    (corpus_dir / "highlights").mkdir(exist_ok=True)
    for i, s in enumerate(slugs):
        paper(corpus_dir, s)
        # Times of their own, as papers added one after the other have.
        os.utime(corpus_dir / "papers" / f"{s}.pdf", ns=(10**18 + i * 10**9,) * 2)
        (corpus_dir / "highlights" / f"{s}.json").write_text(json.dumps({"highlights": [mark(s)]}))
    note_and_project(corpus_dir, *slugs)
    return corpus_dir


def id_of(client, slug):
    return {"X-Corpus-Paper": client.get(f"/api/paper/{slug}").get_json()["paper_id"]}


def marks(lib, slug):
    return [h["text"] for h in json.loads((lib / "highlights" / f"{slug}.json").read_text())["highlights"]]


OLD_WINDOW = {
    "highlights": lambda c, h: c.post("/api/paper/smith-2020-1/highlights", headers=h,
                                      json={"changes": [mark("new")], "removed": []}),
    "highlights, id only in the viewer's address": lambda c, h: c.post(
        "/api/paper/smith-2020-1/highlights", json={"highlights": [mark("new")]},
        headers={"Referer": "http://127.0.0.1/vendor/pdfjs/web/viewer.html?file=%2Fpdf%2Fsmith-2020-1%3Fpaper%3D"
                            + h["X-Corpus-Paper"]}),
    "edit": lambda c, h: c.post("/api/paper/smith-2020-1/details", headers=h, json=TYPED),
    "re-extract": lambda c, h: c.post("/api/paper/smith-2020-1/re-extract", headers=h),
    "delete": lambda c, h: c.delete("/api/paper/smith-2020-1", headers=h),
    "project": lambda c, h: c.post("/api/project/p1/members", headers=h,
                                   json={"kind": "paper", "id": "smith-2020-1", "op": "remove"}),
}


@pytest.mark.parametrize("name", list(OLD_WINDOW))
def test_a_window_whose_paper_was_renumbered_changes_nothing(client, three, name):
    """Mistake caught: the window of smith-2020-1 writing over, renaming or
    deleting the paper that took that name."""
    held = id_of(client, "smith-2020-1")
    assert client.delete("/api/paper/smith-2020", headers=id_of(client, "smith-2020")).status_code == 200
    before = files(three)
    r = OLD_WINDOW[name](client, held)
    assert r.status_code == 409 and r.get_json()["error"] == "paper_changed"
    assert "now called smith-2020." in r.get_json()["description"]
    assert files(three) == before
    # The window that opens the paper again can go on.
    assert OLD_WINDOW["highlights"](client, id_of(client, "smith-2020-1")).status_code == 200


def test_highlights_that_name_no_paper_are_refused(client, three):
    """Mistake caught: a viewer opened by an address without the id saving unchecked."""
    r = client.post("/api/paper/smith-2020/highlights", json={"highlights": []})
    assert r.status_code == 409 and marks(three, "smith-2020") == ["mark on smith-2020"]


def test_a_note_open_during_a_delete_cannot_put_old_links_back(client, three):
    """Mistakes caught: the next autosave restoring links that now open other
    papers; "Keep mine" doing the same."""
    n = client.get("/api/note/n1").get_json()
    client.delete("/api/paper/smith-2020")
    mine = {"body_html": n["body_html"] + "<p>more</p>", "base_revision": n.get("revision") or 0}
    r = client.put("/api/note/n1", json=mine)
    assert r.status_code == 409
    body = client.put("/api/note/n1", json={**mine, "force": True}).get_json()["body_html"]
    assert body.endswith("<p>more</p>")
    assert body.count('data-open-paper="smith-2020"') == 1 and 'data-open-paper="smith-2020-1"' in body
    # What the person wrote around the links still sits with the paper it was about.
    assert '<a data-open-paper="smith-2020">smith-2020</a> about smith-2020-1' in body
    assert "smith-2020-2\"" not in body


def test_a_form_opened_before_another_edit_does_not_undo_it(client, three):
    """Mistake caught: Edit details open in two windows, the later save winning silently."""
    old = client.get("/api/paper/smith-2020/details").get_json()
    client.post("/api/paper/smith-2020/details", json=dict(TYPED, title="Newer edit"))
    r = client.post("/api/paper/smith-2020/details", json=dict(TYPED, title="Old form", base=old["version"]))
    assert r.status_code == 409 and "still here" in r.get_json()["description"]
    assert title(three / "summaries" / "smith-2020.md") == "Newer edit"


@pytest.mark.parametrize("raw", [b'{"highlights": [{"id": "h1"', b'{"highlights": {}}', b"[]", b"\xff\xfe"])
def test_a_damaged_highlights_file_is_never_saved_over(client, three, raw):
    """Mistake caught: a damaged file read as "no highlights" and then replaced
    by the first new one, also by the merge when a duplicate is deleted."""
    p = three / "highlights" / "smith-2020.json"
    p.write_bytes(raw)
    got = client.get("/api/paper/smith-2020/highlights").get_json()
    assert got["highlights"] == [] and got["unreadable"] is True
    url, held = "/api/paper/smith-2020/highlights", id_of(client, "smith-2020")
    assert client.post(url, headers=held, json={"highlights": [mark("new")]}).status_code == 409
    (three / "papers" / "smith-2020-1.pdf").write_bytes((three / "papers" / "smith-2020.pdf").read_bytes())
    before = files(three)
    assert client.delete("/api/paper/smith-2020-1").status_code == 409      # its highlights can't be joined
    assert p.read_bytes() == raw and files(three) == before
    # Repaired by hand: a list made without the old ones never replaces them, also after another reading.
    p.write_text(json.dumps({"highlights": [mark("repaired")]}))
    for sent in ([], [mark("new")]):
        client.get(url)
        assert client.post(url, headers=held, json={"highlights": sent}).status_code == 409
    assert marks(three, "smith-2020") == [mark("repaired")["text"]]
    assert client.post(url, headers=held, json={"highlights": [mark("repaired"), mark("new")]}).status_code == 200


def test_a_mark_is_added_to_highlights_that_could_not_be_read_at_first(client, three):
    """Mistakes caught: a second reading that works making it safe to replace what the first one missed; a mark
    refused although the file can be read again; one odd entry in the file refusing every save."""
    p = three / "highlights" / "smith-2020.json"
    url, held = "/api/paper/smith-2020/highlights", id_of(client, "smith-2020")
    p.write_bytes(b"\xff")
    assert client.get(url).get_json()["unreadable"] is True
    change = {"changes": [mark("new")], "removed": []}
    assert client.post(url, headers=held, json=change).status_code == 409 and p.read_bytes() == b"\xff"
    p.write_text(json.dumps({"highlights": ["odd", mark("old")]}))
    for _ in range(2):                          # before and after the page's own second reading
        assert client.post(url, headers=held, json=change).status_code == 200
        assert [h if h == "odd" else h["text"] for h in json.loads(p.read_text())["highlights"]] == \
            ["odd", mark("old")["text"], mark("new")["text"]]
        client.get(url)


@pytest.mark.parametrize("body", [None, {}, {"highlights": None}, {"changes": "x"}])
def test_a_save_that_holds_no_list_changes_nothing(client, three, body):
    """Mistake caught: an empty or cut-off request read as "no highlights" and emptying the file."""
    p = three / "highlights" / "smith-2020.json"
    before = p.read_bytes()
    r = client.post("/api/paper/smith-2020/highlights", headers=id_of(client, "smith-2020"), json=body)
    assert r.status_code == 400 and p.read_bytes() == before


@pytest.mark.parametrize("stuck", ["notes/n1.json", "projects/p1.json"])
def test_a_delete_that_cannot_finish_changes_nothing_and_says_why(client, three, stuck):
    """Mistake caught: the paper gone but its group not renumbered, so the
    next import takes a name that notes and projects still use."""
    (three / stuck).chmod(0o400)
    before = files(three)
    r = client.delete("/api/paper/smith-2020")
    (three / stuck).chmod(0o600)
    assert r.status_code == 409 and stuck.split("/")[1] in r.get_json()["description"]
    assert files(three) == before and not list((three / "trash").iterdir())


def test_a_summary_in_another_encoding_is_renumbered_like_the_others(client, three):
    """Mistake caught: decoding a file only to rename it, and stopping halfway."""
    md = three / "summaries" / "smith-2020-1.md"
    md.write_bytes(md.read_bytes() + b"caf\xe9\n")
    assert client.delete("/api/paper/smith-2020").status_code == 200
    assert (three / "summaries" / "smith-2020.md").read_bytes().endswith(b"caf\xe9\n")
    assert marks(three, "smith-2020") == ["mark on smith-2020-1"]


@pytest.mark.parametrize("how", ["re-extract", "edit", "add"])
def test_text_the_person_wrote_in_a_summary_is_kept_as_a_copy(client, corpus_dir, how):
    """Mistakes caught: a new summary dropping what the person wrote below or
    in the old one with no copy; a copy made on every Re-extract."""
    md = paper(corpus_dir)
    old = md.read_bytes().replace(b"title:", b"my_tag: read twice\ntitle:", 1)
    md.write_bytes(old)
    if how == "add":                  # its PDF was removed by hand
        (corpus_dir / "papers" / "smith-2020.pdf").unlink()
        call = lambda: client.post("/api/extract", data={"files": (io.BytesIO(b"%PDF-1.4 again"), "a.pdf")})
    elif how == "edit":
        call = lambda: client.post("/api/paper/smith-2020/details", json=TYPED)
    else:
        call = lambda: client.post("/api/paper/smith-2020/re-extract")
    body = call().get_json()
    kept = (body["results"][0] if how == "add" else body)["kept_copy"]
    assert (corpus_dir / kept).read_bytes() == old and kept.startswith("backups/summaries/smith-2020-")
    assert b"my_tag" not in md.read_bytes()
    if how == "re-extract":
        assert call().get_json()["kept_copy"] == ""          # nothing of the person's left to keep
        assert len(list((corpus_dir / "backups" / "summaries").iterdir())) == 1


def test_a_summary_is_not_replaced_when_its_copy_cannot_be_made(client, corpus_dir):
    """Mistake caught: going on without the copy, so the text is lost after all."""
    md = paper(corpus_dir)
    before = md.read_bytes()
    (corpus_dir / "backups").write_text("a file where the folder should be")
    r = client.post("/api/paper/smith-2020/re-extract")
    assert r.status_code == 409 and md.read_bytes() == before


def test_a_failed_upload_blocks_nothing_and_leaves_no_part_of_a_pdf(client, corpus_dir, monkeypatch):
    """Mistakes caught: Add and Scan refused until a restart, and half a PDF
    in the inbox that the next Scan reads in."""
    from werkzeug.datastructures import FileStorage
    real = FileStorage.save

    def save(self, dst, *a):
        if self.filename == "half.pdf":
            Path(dst).write_bytes(b"%PDF-1.4 ha")
            raise OSError(28, "No space left on device")
        real(self, dst, *a)
    monkeypatch.setattr(FileStorage, "save", save)
    r = client.post("/api/extract", data={"files": [(io.BytesIO(b"%PDF-1.4 half"), "half.pdf"),
                                                    (io.BytesIO(b"%PDF-1.4 good"), "good.pdf")]})
    assert [x["status"] for x in r.get_json()["results"]] == ["failed", "extracted"]
    assert not list((corpus_dir / "inbox").iterdir())
    import extract_api

    def broken(*a, **kw):
        raise RuntimeError("anything else")
    monkeypatch.setattr(extract_api, "_process_inbox_pdf", broken)
    client.application.config["PROPAGATE_EXCEPTIONS"] = False
    assert client.post("/api/extract", data={"files": (io.BytesIO(b"%PDF-1.4 x"), "x.pdf")}).status_code == 500
    monkeypatch.undo()
    assert client.post("/api/scan").status_code != 409


@pytest.mark.parametrize("raw", [b'{"answers": [{"kind": "authors", "sides": ["x", 3]}, 7, {"kind": ["a"]}]}', b"\xff\xfe{}",
                                 b'{"answers": [{"kind": "authors", "sides": [{"papers": 3}, {}]}]}',
                                 b'{"answers": [{"kind": "journals", "sides": [{"ids": {"issns": 5}}, {"papers": [{"doi": []}]}]}]}'])
def test_a_damaged_answers_file_never_stops_the_lists(client, corpus_dir, raw):
    """Mistake caught: one bad entry or byte in entity_aliases.json making
    every author, institution and journal page fail."""
    paper(corpus_dir)
    (corpus_dir / "entity_aliases.json").write_bytes(raw)
    assert all(client.get(f"/api/{x}").status_code == 200 for x in ("authors", "institutions", "journals"))


def test_an_answer_about_a_paper_without_doi_follows_its_title():
    """Mistakes caught: after a renumber the answer joining the author of
    another paper; answers saved before titles were kept no longer read."""
    from identity.choices import find, side_of
    old = {"key": "p-a", "family": "Ng", "given": "W.", "papers": [{"slug": "ng-2020-1", "title": "Mine", "doi": "unknown"}]}
    side = side_of(old, "authors")
    renumbered = {"p-a": {"key": "p-a", "family": "Ng", "given": "W.", "papers": [{"slug": "ng-2020-1", "title": "Another"}]},
                  "p-b": {"key": "p-b", "family": "Ng", "given": "W.", "papers": [{"slug": "ng-2020", "title": "Mine"}]}}
    assert find(renumbered, side, "authors") == "p-b"
    before_titles = {**side, "papers": [{"slug": "ng-2020-1"}]}
    assert find({"p-a": old}, before_titles, "authors") == "p-a"


def test_settings_that_cannot_be_read_are_set_aside_not_lost(client, tmp_path):
    """Mistake caught: a damaged settings file read as empty, then saved over."""
    import config_api
    config_api.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    config_api.CONFIG_PATH.write_text('{"corpus_dir": "/a/b", "the')
    config_api._save_json_config({"theme": "dark"})
    assert json.loads(config_api.CONFIG_PATH.read_text()) == {"theme": "dark"}
    [aside] = config_api.CONFIG_PATH.parent.glob("*.damaged-*")
    assert aside.read_text().startswith('{"corpus_dir": "/a/b"')
