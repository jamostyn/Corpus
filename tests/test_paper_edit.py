"""Edit details and Delete: the two ways a user fixes a wrong library entry.

The case that prompted them: a CogSci 2023 conference paper imported as
`roe-2025-1` with the metadata of the 2025 journal article that grew out
of it (near-identical title, same authors), and imported twice. Corpus
had no way to fix the details or remove the copy short of editing the
library by hand.

Metadata lookups are stubbed; nothing here touches the network.
"""
from __future__ import annotations

import json
import logging

import pytest

WRONG_DOI = "10.1234/wrong.2025"


@pytest.fixture(autouse=True)
def no_enrichment(monkeypatch):
    import extract_api
    monkeypatch.setattr(extract_api, "_kick_enrichment", lambda slug: None)


def _seed(corpus_dir, slug, doi=WRONG_DOI):
    for sub in ("papers", "summaries", "highlights", "citers", "pdf_refs", "projects", "notes"):
        (corpus_dir / sub).mkdir(exist_ok=True)
    (corpus_dir / "papers" / f"{slug}.pdf").write_bytes(b"%PDF-1.4 stub")
    (corpus_dir / "summaries" / f"{slug}.md").write_text(
        f"---\nauthor: Roe, J.\nyear: 2025\ntitle: A record that belongs to another paper\n"
        f"doi: {doi}\nadded_at: 2026-11-19T15:08:45\n---\n## References\n- wrong ref\n")
    (corpus_dir / "highlights" / f"{slug}.json").write_text(json.dumps({"highlights": [{"id": "h1"}]}))
    (corpus_dir / "citers" / f"{slug}.json").write_text("{}")
    (corpus_dir / "pdf_refs" / f"{slug}.json").write_text("{}")
    (corpus_dir / "projects" / "p1.json").write_text(json.dumps({
        "id": "p1", "title": "Reading List", "members": {"paper": [slug, "other-2020"], "note": []}}))
    (corpus_dir / "notes" / "n1.json").write_text(json.dumps({
        "id": "n1", "title": "N", "body_html": f'<a data-open-paper="{slug}">x</a>'}))


def _fm(corpus_dir, slug):
    from _fm import parse_frontmatter
    fm, _ = parse_frontmatter((corpus_dir / "summaries" / f"{slug}.md").read_text())
    return fm


MANUAL = {"title": "The conference version, with its details typed in by hand",
          "year": "2023", "authors": "Roe, Jane; Poe, Sam; Moe, Alex W.",
          "venue": "Proceedings of the Annual Meeting of the Example Society"}


def test_typed_details_replace_the_wrong_record_and_rename(client, corpus_dir):
    """Catches typed details not reaching the summary, or the slug not
    following the corrected year with the paper's highlights, citers,
    projects and note links.

    The 2025 journal article's DOI and references must go: they belong
    to a different paper."""
    _seed(corpus_dir, "roe-2025-1")
    r = client.post("/api/paper/roe-2025-1/details", json=MANUAL)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["slug"] == "roe-2023" and r.get_json()["renamed"] is True

    fm = _fm(corpus_dir, "roe-2023")
    assert fm["title"] == MANUAL["title"]
    assert str(fm["year"]) == "2023"
    assert fm["doi"] == "unknown"
    assert str(fm["user_entered"]).lower() == "true"
    assert fm["authors_full"] == ["Roe J.", "Poe S.", "Moe A.W."]
    assert "wrong ref" not in (corpus_dir / "summaries" / "roe-2023.md").read_text()

    assert not (corpus_dir / "papers" / "roe-2025-1.pdf").exists()
    assert (corpus_dir / "highlights" / "roe-2023.json").exists()
    assert (corpus_dir / "citers" / "roe-2023.json").exists()
    assert json.loads((corpus_dir / "projects" / "p1.json").read_text())["members"]["paper"][0] == "roe-2023"
    note = json.loads((corpus_dir / "notes" / "n1.json").read_text())
    assert 'data-open-paper="roe-2023"' in note["body_html"]


def test_reextract_keeps_typed_details(client, corpus_dir, monkeypatch):
    """Catches Re-extract redoing the lookup that the user corrected.

    Without the `user_entered` marker being read back, one click of
    Re-extract resolves the conference paper to the journal article
    again and renames it back."""
    _seed(corpus_dir, "roe-2025-1")
    client.post("/api/paper/roe-2025-1/details", json=MANUAL)

    import extract_metadata as em

    def boom(pdf):
        raise AssertionError("re-extract looked the paper up again")
    monkeypatch.setattr(em, "extract_metadata", boom)
    r = client.post("/api/paper/roe-2023/re-extract")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["slug"] == "roe-2023"
    assert _fm(corpus_dir, "roe-2023")["title"] == MANUAL["title"]


@pytest.fixture
def doi_lookup(monkeypatch):
    """`metadata_for_doi` answering for one DOI only; records each call."""
    import extract_metadata as em
    calls = []

    def fake(doi):
        calls.append(doi)
        if doi != "10.1234/right":
            return {}
        return {"doi": "10.1234/right", "title": "The Right Paper", "year": "2023",
                "author": "Roe, J.", "authors_full": ["Roe J."],
                "authors_detailed": [{"family": "Roe", "given": "Jane"}],
                "sources": ["crossref"]}
    monkeypatch.setattr(em, "metadata_for_doi", fake)
    return calls


def test_a_typed_doi_is_looked_up_and_kept_by_reextract(client, corpus_dir, doi_lookup, monkeypatch):
    """Catches a typed DOI being used once and then forgotten.

    Re-extract must look up the user's DOI, not run detection again —
    detection is what picked the wrong one."""
    _seed(corpus_dir, "roe-2025-1")
    r = client.post("/api/paper/roe-2025-1/details", json={"doi": "https://doi.org/10.1234/RIGHT"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["slug"] == "roe-2023"
    fm = _fm(corpus_dir, "roe-2023")
    assert fm["doi"] == "10.1234/right" and fm["user_doi"] == "10.1234/right"

    import extract_metadata as em
    monkeypatch.setattr(em, "extract_metadata",
                        lambda pdf: (_ for _ in ()).throw(AssertionError("detection ran")))
    doi_lookup.clear()
    assert client.post("/api/paper/roe-2023/re-extract").status_code == 200
    assert doi_lookup == ["10.1234/right"]


@pytest.mark.parametrize("body,status", [
    ({"doi": "10.1234/nothing-here"}, 422),            # no service knows it
    ({"doi": "not a doi"}, 400),
    ({**MANUAL, "year": "23"}, 400),
    ({**MANUAL, "title": "  "}, 400),
    ({**MANUAL, "authors": ""}, 400),
])
def test_a_refused_edit_changes_nothing(client, corpus_dir, doi_lookup, body, status):
    """Catches a failed lookup or an incomplete form still rewriting the
    summary — leaving the paper with less than it had."""
    _seed(corpus_dir, "roe-2025-1")
    before = (corpus_dir / "summaries" / "roe-2025-1.md").read_text()
    r = client.post("/api/paper/roe-2025-1/details", json=body)
    assert r.status_code == status
    assert r.get_json()["message"]
    assert (corpus_dir / "summaries" / "roe-2025-1.md").read_text() == before
    assert (corpus_dir / "papers" / "roe-2025-1.pdf").exists()


def test_reextract_refuses_when_the_users_doi_does_not_answer(client, corpus_dir, doi_lookup):
    """Catches Re-extract writing an empty record when the user's DOI
    lookup fails (offline): every field would become `unknown`."""
    _seed(corpus_dir, "roe-2023")
    md = corpus_dir / "summaries" / "roe-2023.md"
    md.write_text(md.read_text().replace("---\n## References", "user_doi: 10.1234/offline\n---\n## References"))
    before = md.read_text()
    assert client.post("/api/paper/roe-2023/re-extract").status_code == 502
    assert md.read_text() == before


def test_delete_moves_the_paper_to_the_trash(client, corpus_dir, caplog):
    """Catches a delete that erases (nothing to restore), leaves the paper
    in a project, or leaves its files behind to be re-imported by Scan.

    With no other copy of the paper, note links to it become their plain
    text: still readable, nothing left that opens a missing paper."""
    _seed(corpus_dir, "roe-2025-2")
    (corpus_dir / "notes" / "n1.json").write_text(json.dumps({"id": "n1", "title": "N", "body_html":
        'See <a href="#" class="note-entity-link" data-open-paper="roe-2025-2" '
        'data-open-highlight="h1">roe-2025-2, p. 3</a> and '
        '<a href="#" data-open-paper="roe-2025-22">roe-2025-22</a>.'}))
    with caplog.at_level(logging.INFO, logger="corpus.paper_edit"):
        r = client.delete("/api/paper/roe-2025-2")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["duplicate_of"] is None
    trash = corpus_dir / r.get_json()["trash"]
    assert sorted(p.name for p in trash.iterdir()) == [
        "citers.json", "highlights.json", "roe-2025-2.md", "roe-2025-2.pdf"]
    for sub in ("papers", "summaries", "highlights", "citers", "pdf_refs"):
        assert not list((corpus_dir / sub).glob("roe-2025-2.*")), sub
    assert json.loads((corpus_dir / "projects" / "p1.json").read_text())["members"]["paper"] == ["other-2020"]
    assert json.loads((corpus_dir / "notes" / "n1.json").read_text())["body_html"] == (
        'See roe-2025-2, p. 3 and <a href="#" data-open-paper="roe-2025-22">roe-2025-22</a>.')
    assert any("paper_deleted slug=roe-2025-2 duplicate_of=none" in m for m in caplog.messages)

    assert client.delete("/api/paper/roe-2025-2").status_code == 404


def test_deleting_a_duplicate_ties_everything_to_the_copy_that_stays(client, corpus_dir, caplog):
    """Catches a duplicate's delete breaking links that the remaining copy
    could serve, or losing the duplicate's highlights.

    roe-2025-2 was the same PDF imported twice. Its note links (with their
    highlight ids), project membership and highlights move to roe-2025-1;
    the log names the copy. A paper that only shares a DOI is NOT a
    duplicate — the wrong DOI is often why it is being deleted."""
    _seed(corpus_dir, "roe-2025-1")
    (corpus_dir / "highlights" / "roe-2025-1.json").write_text(json.dumps({"highlights": [{"id": "h0"}]}))
    (corpus_dir / "projects" / "p1.json").write_text(json.dumps({
        "id": "p1", "title": "Reading List", "members": {"paper": ["roe-2025-1", "roe-2025-2"], "note": []}}))
    (corpus_dir / "papers" / "roe-2025-2.pdf").write_bytes(b"%PDF-1.4 stub")      # same bytes
    (corpus_dir / "summaries" / "roe-2025-2.md").write_text("---\ntitle: T\n---\n")
    (corpus_dir / "highlights" / "roe-2025-2.json").write_text(
        json.dumps({"highlights": [{"id": "h0"}, {"id": "h7"}]}))
    (corpus_dir / "papers" / "roe-2024-9.pdf").write_bytes(b"%PDF-1.4 stuB")      # same size, other paper; sorts first
    (corpus_dir / "summaries" / "roe-2024-9.md").write_text("---\ntitle: T\n---\n")
    (corpus_dir / "notes" / "n1.json").write_text(json.dumps({"id": "n1", "title": "N", "body_html":
        '<a href="#" data-open-paper="roe-2025-2" data-open-highlight="h7">roe-2025-2, p. 3</a>'}))

    with caplog.at_level(logging.INFO, logger="corpus.paper_edit"):
        r = client.delete("/api/paper/roe-2025-2")
    assert r.get_json()["duplicate_of"] == "roe-2025-1"
    assert json.loads((corpus_dir / "notes" / "n1.json").read_text())["body_html"] == (
        '<a href="#" data-open-paper="roe-2025-1" data-open-highlight="h7">roe-2025-1, p. 3</a>')
    assert [h["id"] for h in json.loads((corpus_dir / "highlights" / "roe-2025-1.json").read_text())["highlights"]] == ["h0", "h7"]
    assert json.loads((corpus_dir / "projects" / "p1.json").read_text())["members"]["paper"] == ["roe-2025-1"]
    assert (corpus_dir / r.get_json()["trash"] / "highlights.json").exists()
    assert any("duplicate_of=roe-2025-1" in m for m in caplog.messages)


def test_a_deleted_paper_leaves_the_list(client, corpus_dir):
    """Catches the papers list serving a deleted paper from its cache."""
    _seed(corpus_dir, "roe-2025-2")
    assert any(p["slug"] == "roe-2025-2" for p in client.get("/api/papers").get_json())
    client.delete("/api/paper/roe-2025-2")
    assert not any(p["slug"] == "roe-2025-2" for p in client.get("/api/papers").get_json())


def test_slugs_that_are_not_names_are_refused(client, corpus_dir):
    """Catches a slug reaching the filesystem as a hidden or relative name."""
    for bad in (".hidden", "..", "-x"):
        assert client.delete(f"/api/paper/{bad}").status_code in (400, 404, 405)
        assert client.post(f"/api/paper/{bad}/details", json=MANUAL).status_code in (400, 404, 405)


def test_the_form_shows_authors_in_the_shape_it_reads():
    """Catches the prefilled authors field not parsing back to the same
    people — saving an unchanged form would then rename authors."""
    from paper_details import authors_text, parse_authors
    detailed = parse_authors(MANUAL["authors"])
    assert [(a["family"], a["given"]) for a in detailed] == [
        ("Roe", "Jane"), ("Poe", "Sam"), ("Moe", "Alex W.")]
    assert authors_text({"authors_detailed": detailed}) == MANUAL["authors"]


def test_the_form_opens_with_the_current_details(client, corpus_dir):
    """Catches the form opening empty or with `unknown` in a field —
    saving it unchanged would then wipe or corrupt the details."""
    _seed(corpus_dir, "roe-2023")
    client.post("/api/paper/roe-2023/details", json=MANUAL)
    got = client.get("/api/paper/roe-2023/details").get_json()
    assert got.pop("version") and got.pop("paper_id")
    assert got == {"doi": "", "title": MANUAL["title"], "year": "2023",
                   "authors": MANUAL["authors"], "venue": MANUAL["venue"]}


def test_the_form_never_shows_unknown(client, corpus_dir):
    """Catches the placeholder `unknown` reaching a form field: saved
    unchanged, it would become the paper's real venue."""
    _seed(corpus_dir, "roe-2025-1")
    md = corpus_dir / "summaries" / "roe-2025-1.md"
    md.write_text(md.read_text().replace("year: 2025", "year: 2025\npublisher: unknown"))
    assert client.get("/api/paper/roe-2025-1/details").get_json()["venue"] == ""


def test_a_rename_relabels_links_that_show_the_old_slug(client, corpus_dir):
    """Catches note links pointing at the new slug while still READING
    as the old one ("roe-2025-1, p. 3" for a paper now called roe-2023).

    Only the inserted labels change: text the user typed over a link,
    and links to a different paper whose slug starts the same way, stay
    exactly as written."""
    _seed(corpus_dir, "roe-2025-1")
    body = ('<a href="#" class="note-entity-link" data-open-paper="roe-2025-1">roe-2025-1</a> '
            '<a href="#" class="note-entity-link" data-open-paper="roe-2025-1" data-open-highlight="h1">roe-2025-1, p. 3</a> '
            '<a href="#" data-open-paper="roe-2025-1">the CogSci paper (roe-2025-1)</a> '
            '<a href="#" data-open-paper="roe-2025-12">roe-2025-12</a> roe-2025-1 in plain text')
    (corpus_dir / "notes" / "n1.json").write_text(json.dumps({"id": "n1", "title": "N", "body_html": body}))
    client.post("/api/paper/roe-2025-1/details", json=MANUAL)
    got = json.loads((corpus_dir / "notes" / "n1.json").read_text())["body_html"]
    assert got == ('<a href="#" class="note-entity-link" data-open-paper="roe-2023">roe-2023</a> '
                   '<a href="#" class="note-entity-link" data-open-paper="roe-2023" data-open-highlight="h1">roe-2023, p. 3</a> '
                   '<a href="#" data-open-paper="roe-2023">the CogSci paper (roe-2025-1)</a> '
                   '<a href="#" data-open-paper="roe-2025-12">roe-2025-12</a> roe-2025-1 in plain text')


def test_a_gap_in_an_author_year_group_is_closed(client, corpus_dir):
    """Catches a delete leaving roe-2025, -1, -3: the next import would
    take -2 and number the group out of order. Later papers move down
    one, with their highlights, note links and shown file path — and
    ONLY later ones: roe-2025 and roe-2025-1 keep their names."""
    _seed(corpus_dir, "roe-2025-3")
    md3 = corpus_dir / "summaries" / "roe-2025-3.md"
    md3.write_text(md3.read_text().replace("---\n## R", "pdf_link: papers/roe-2025-3.pdf\n---\n## R"))
    for s, body in (("roe-2025", b"%PDF a"), ("roe-2025-1", b"%PDF b"), ("roe-2025-2", b"%PDF c")):
        (corpus_dir / "papers" / f"{s}.pdf").write_bytes(body)
        (corpus_dir / "summaries" / f"{s}.md").write_text("---\ntitle: T\n---\n")
    r = client.delete("/api/paper/roe-2025-2")
    assert r.get_json()["renumbered"] == [["roe-2025-3", "roe-2025-2"]]
    assert (corpus_dir / "papers" / "roe-2025-2.pdf").read_bytes() == b"%PDF-1.4 stub"
    assert "pdf_link: papers/roe-2025-2.pdf" in (corpus_dir / "summaries" / "roe-2025-2.md").read_text()
    assert (corpus_dir / "highlights" / "roe-2025-2.json").exists()
    assert 'data-open-paper=\\"roe-2025-2\\"' in (corpus_dir / "notes" / "n1.json").read_text()
    assert not (corpus_dir / "papers" / "roe-2025-3.pdf").exists()
    assert (corpus_dir / "papers" / "roe-2025.pdf").read_bytes() == b"%PDF a"
    assert (corpus_dir / "papers" / "roe-2025-1.pdf").read_bytes() == b"%PDF b"


def test_a_renamed_paper_closes_the_gap_it_left(client, corpus_dir):
    """Catches only Delete renumbering: Edit details moving roe-2025-1 to
    roe-2023 must also bring roe-2025-2 down to roe-2025-1, and leave the
    first paper of the year alone."""
    _seed(corpus_dir, "roe-2025-1")
    for s, body in (("roe-2025", b"%PDF a"), ("roe-2025-2", b"%PDF c")):
        (corpus_dir / "papers" / f"{s}.pdf").write_bytes(body)
        (corpus_dir / "summaries" / f"{s}.md").write_text("---\ntitle: T\n---\n")
    assert client.post("/api/paper/roe-2025-1/details", json=MANUAL).get_json()["slug"] == "roe-2023"
    assert (corpus_dir / "papers" / "roe-2025.pdf").read_bytes() == b"%PDF a"
    assert (corpus_dir / "papers" / "roe-2025-1.pdf").read_bytes() == b"%PDF c"
    assert not (corpus_dir / "papers" / "roe-2025-2.pdf").exists()
