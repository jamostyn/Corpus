"""Who is the same author, institution or journal (python/identity/).

Each test is one way the old matching went wrong on invented papers:
people split by how their initials were printed, two people merged
because they share a name, one co-author's affiliation given to another,
one journal split by the order of its ISSNs. All data is made up; the
index is built straight from front-matter dicts, no files or network,
except the answers-file tests (a scratch library).
"""
from __future__ import annotations

import json

import pytest

from identity import ids
from identity import choices as C
from identity.index import build, paper_links, resolve
from identity.institutions import clean_name
from identity.keys import (legacy_author_key, legacy_institution_key,
                           legacy_journal_key)
from notes_api import _NOTE_LINK_VALUE_RE

ORCID_1 = "https://orcid.org/0000-0001-2345-6789"
ORCID_2 = "0000-0002-0000-0001"
NO_ANSWERS = {"state": "ok", "data": {"answers": []}}


def fm(doi, authors, pub="Journal", issn=None, oa=None, ss=None, **extra):
    d = {"title": doi, "year": "2020", "doi": doi, "authors_detailed": authors, "publisher": pub}
    if issn is not None:
        d["issn"] = issn
    if oa is not None:
        d["oa_authors"] = json.dumps(oa)
    if ss is not None:
        d["_ss_authors_raw"] = ss
    d.update(extra)
    return d


def author(idx, slug, i=0):
    """The author entry the paper's i-th author belongs to."""
    return idx["authors"][idx["occ_key"][idx["lined"][slug][i]["occ"]]]


# ---------- Authors ----------------------------------------------------

def test_same_orcid_in_three_spellings_is_one_author():
    """Catches: "John A." / "J. A." / "J.A." Smith with one ORCID shown
    as separate authors (the old key used the first given token)."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Smith", "given": "John A.", "orcid": ORCID_1}])),
        ("p2", fm("10.1/b", [{"family": "Smith", "given": "J. A.", "orcid": ORCID_1}])),
        ("p3", fm("10.1/c", [{"family": "Smith", "given": "J.A.", "orcid": "0000-0001-2345-6789"}])),
    ], NO_ANSWERS)
    assert len(idx["authors"]) == 1
    a = next(iter(idx["authors"].values()))
    assert a["num_papers"] == 3 and a["given"] == "John A."


def test_two_orcids_with_one_name_stay_two_people():
    """Catches: two different people both written "John Smith" merged
    into one entry with one ORCID and both people's papers."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Smith", "given": "John", "orcid": ORCID_1}])),
        ("p2", fm("10.1/b", [{"family": "Smith", "given": "John", "orcid": ORCID_2}])),
    ], NO_ANSWERS)
    assert len(idx["authors"]) == 2
    assert {a["orcid"] for a in idx["authors"].values()} == {ids.orcid(ORCID_1), ORCID_2}


def test_a_shared_openalex_id_never_joins_two_orcids():
    """Catches: OpenAlex filing two people under one author id, and that
    id joining two different ORCIDs into one person."""
    oa = lambda orcid: [{"family": "Smith", "given": "John", "orcid": orcid, "openalex_id": "A5000000001"}]
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Smith", "given": "John", "orcid": ORCID_1}], oa=oa(ORCID_1))),
        ("p2", fm("10.1/b", [{"family": "Smith", "given": "John", "orcid": ORCID_2}], oa=oa(ORCID_2))),
    ], NO_ANSWERS)
    assert len(idx["authors"]) == 2


def test_name_only_author_with_two_fits_is_only_possibly_the_same():
    """Catches: a "J. Smith" with no id silently joined to one of two
    different John Smiths; it must stay apart and be offered as possibly
    the same as each."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Smith", "given": "John", "orcid": ORCID_1}])),
        ("p2", fm("10.1/b", [{"family": "Smith", "given": "John", "orcid": ORCID_2}])),
        ("p3", fm("10.1/c", [{"family": "Smith", "given": "J."}])),
    ], NO_ANSWERS)
    j = author(idx, "p3")
    assert j["num_papers"] == 1
    assert set(j["possibly_same"]) == {author(idx, "p1")["key"], author(idx, "p2")["key"]}


def test_name_only_author_joins_the_one_fitting_person_with_shared_institution():
    """Catches: the same person split because one paper printed only an
    initial, when the only fitting person shares an institution."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Ng", "given": "Wei", "orcid": ORCID_1,
                              "institutions": ["University of X"]}])),
        ("p2", fm("10.1/b", [{"family": "Ng", "given": "W.", "institutions": ["University of X"]}])),
    ], NO_ANSWERS)
    assert len(idx["authors"]) == 1


def test_co_authors_with_one_surname_keep_their_own_openalex_records():
    """Catches: John and Mary Smith on one paper both given Mary's
    OpenAlex record (surname lookup), so John lost his institution, and
    old imports' copy of John's affiliation shown as Mary's."""
    copied = ["University of X"]
    idx = build([("p1", fm("10.1/a",
        [{"family": "Smith", "given": "John", "institutions": copied},
         {"family": "Smith", "given": "Mary", "institutions": copied}],
        oa=[{"family": "Smith", "given": "John", "institutions": [{"name": "University of X", "ror": "01abc2345"}]},
            {"family": "Smith", "given": "Mary", "institutions": [{"name": "University of Z", "ror": "02zzz9999"}]}]))],
        NO_ANSWERS)
    assert [i["key"] for i in author(idx, "p1", 0)["institutions"]] == ["ror-01abc2345"]
    assert [i["key"] for i in author(idx, "p1", 1)["institutions"]] == ["ror-02zzz9999"]


def test_semantic_scholar_one_string_name_lines_up_with_split_family_name():
    """Catches: "Anna van der Berg" (Semantic Scholar, one string) never
    meeting family "van der Berg", dropping her affiliation and h-index."""
    idx = build([("p1", fm("10.1/a", [{"family": "van der Berg", "given": "Anna"}],
                           ss=[{"name": "Anna van der Berg", "ss_id": "123",
                                "affiliations": ["University of W"], "h_index": 7}]))], NO_ANSWERS)
    a = author(idx, "p1")
    assert a["h_index"] == 7 and a["ss_id"] == "123"
    assert [i["name"] for i in a["institutions"]] == ["University of W"]


def test_openalex_family_split_differently_still_pairs_and_old_link_resolves():
    """Catches: Crossref "García López, María" vs OpenAlex "López, María
    García" never paired (ORCID lost) and the old OpenAlex-built link dead."""
    idx = build([("p1", fm("10.1/a", [{"family": "García López", "given": "María"}],
                           oa=[{"family": "López", "given": "María García", "orcid": "0000-0003-1111-2222"}]))],
                NO_ANSWERS)
    a = author(idx, "p1")
    assert a["orcid"] == "0000-0003-1111-2222"
    assert resolve(idx, "authors", "lopez-maria") == [a["key"]]


def test_letters_without_accents_fold_the_same_everywhere():
    """Catches: "Søren"/"Soren" and "Straße"/"Strasse" made into different
    keys (the page and the server folded them differently)."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Straße", "given": "Søren", "orcid": ORCID_1}])),
        ("p2", fm("10.1/b", [{"family": "Strasse", "given": "Soren", "orcid": ORCID_1}])),
    ], NO_ANSWERS)
    assert list(idx["authors"]) == ["strasse-soren"]


def test_every_key_is_safe_in_a_note_link():
    """Catches: a key a note link can't keep (the note sanitizer drops
    values outside its character set), e.g. from non-Latin names."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "王", "given": "小明", "institutions": ["北京大学"]},
                             {"family": "Иванов", "given": "Иван", "orcid": ORCID_1}], pub="心理学报")),
        ("p2", fm("10.1/b", [{"family": "O'Brien", "given": "Seán"}], pub="Zeitschrift für Psychologie")),
    ], NO_ANSWERS)
    keys = [k for kind in ("authors", "institutions", "journals") for k in idx[kind]]
    assert len(keys) == 6
    assert all(_NOTE_LINK_VALUE_RE.match(k) for k in keys), keys


# ---------- Institutions -----------------------------------------------

def test_institution_name_variants_join_the_one_ror_entry():
    """Catches: "University of X" with a ROR, "Univ. of X" and "Department
    of Psychology, University of X" shown as three institutions."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Lee", "given": "Ann"}],
                  oa=[{"family": "Lee", "given": "Ann", "institutions": [{"name": "University of X", "ror": "https://ror.org/01ABC2345 "}]}])),
        ("p2", fm("10.1/b", [{"family": "Kim", "given": "Bo", "institutions": ["Univ. of X"]}])),
        ("p3", fm("10.1/c", [{"family": "Park", "given": "Cy", "institutions": ["Department of Psychology, University of X, Springfield, USA"]}])),
    ], NO_ANSWERS)
    assert list(idx["institutions"]) == ["ror-01abc2345"]
    assert idx["institutions"]["ror-01abc2345"]["departments"] == ["Department of Psychology"]


def test_x_university_is_not_university_of_x():
    """Catches: "Northfield University" joined to "University of
    Northfield" by name."""
    assert clean_name("Northfield University")[0] != clean_name("University of Northfield")[0]
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Lee", "given": "Ann", "institutions": ["Northfield University"]}])),
        ("p2", fm("10.1/b", [{"family": "Kim", "given": "Bo", "institutions": ["University of Northfield"]}])),
    ], NO_ANSWERS)
    assert len(idx["institutions"]) == 2


def test_institution_papers_are_only_where_it_was_printed():
    """Catches: an institution listing every paper of everyone who was
    ever there, not the papers that printed it."""
    idx = build([
        ("p1", fm("10.1/a", [{"family": "Lee", "given": "Ann", "orcid": ORCID_1, "institutions": ["University of Y"]}])),
        ("p2", fm("10.1/b", [{"family": "Lee", "given": "Ann", "orcid": ORCID_1, "institutions": ["University of Q"]}])),
    ], NO_ANSWERS)
    assert [p["slug"] for p in idx["institutions"]["university-of-y"]["papers"]] == ["p1"]
    assert idx["institutions"]["university-of-y"]["num_papers"] == 1


# ---------- Journals -----------------------------------------------------

def test_one_journal_whatever_the_issn_order_or_hyphen():
    """Catches: one journal split into three by ISSN order ([print, e],
    [e, print]) and a missing hyphen."""
    idx = build([
        ("p1", fm("10.1/a", [], pub="JEP: General", issn=["0096-3445", "1939-2222"])),
        ("p2", fm("10.1/b", [], pub="J Exp Psychol Gen", issn=["1939-2222", "0096-3445"])),
        ("p3", fm("10.1/c", [], pub="JEP: General", issn=["00963445"], issn_l="0096-3445")),
    ], NO_ANSWERS)
    assert list(idx["journals"]) == ["issn-0096-3445"]
    j = idx["journals"]["issn-0096-3445"]
    assert j["num_papers"] == 3 and j["issns"][0] == "0096-3445"
    assert resolve(idx, "journals", "issn-1939-2222") == ["issn-0096-3445"]


def test_sub_journals_and_unknown_names_stay_apart():
    """Catches: sub-journals (different ISSNs, shared main title) or two
    venues with the same words but a colon joined."""
    idx = build([
        ("p1", fm("10.1/a", [], pub="Journal of Experimental Psychology: General", issn=["0096-3445"])),
        ("p2", fm("10.1/b", [], pub="Journal of Experimental Psychology: Human Perception and Performance",
                  issn=["0096-1523"])),
        ("p3", fm("10.1/c", [], pub="Psychological Science")),
        ("p4", fm("10.1/d", [], pub="Psychological Science in the Public Interest")),
    ], NO_ANSWERS)
    assert len(idx["journals"]) == 4


def test_name_only_paper_joins_the_one_issn_journal_with_its_name():
    """Catches: a paper whose source gave no ISSN shown as a second copy
    of a journal the library already knows by ISSN ("&" vs "and")."""
    idx = build([
        ("p1", fm("10.1/a", [], pub="Brain and Cognition", issn=["0278-2626"])),
        ("p2", fm("10.1/b", [], pub="The Brain & Cognition")),
    ], NO_ANSWERS)
    assert list(idx["journals"]) == ["issn-0278-2626"]


# ---------- Paper page links ---------------------------------------------

def test_paper_page_links_open_the_entries_the_lists_show():
    """Catches: a link on the paper page whose key the lists don't have
    (dead link), for authors, their institutions and the journal."""
    paper = fm("10.1/a", [{"family": "Smith", "given": "J.", "institutions": ["Univ. of X"]}],
               pub="Cognition", issn=["0010-0277"],
               oa=[{"family": "Smith", "given": "John", "orcid": ORCID_1,
                    "institutions": [{"name": "University of X", "ror": "01abc2345"}]}])
    idx = build([("p1", paper)], NO_ANSWERS)
    links = paper_links(idx, "p1", paper, json.loads(paper["oa_authors"]))
    assert links["journal"] in idx["journals"]
    assert links["authors_detailed"][0] in idx["authors"]
    assert links["oa_authors"][0] == links["authors_detailed"][0]
    person = links["authors_reconciled"][0]
    assert person["orcid"] == ids.orcid(ORCID_1)
    assert all(i["key"] in idx["institutions"] for i in person["institutions"])


def test_old_key_forms_are_kept_for_saved_note_links():
    """Catches: a change to the keys earlier versions made, which notes
    keep in their links (step 2 redirects them through these)."""
    assert legacy_author_key("Kahneman", "Daniel") == "kahneman-daniel"
    assert legacy_author_key("Anderson", "John R.") == "anderson-john"
    assert legacy_author_key("O'Brien", "Sean") == "o-brien-sean"
    assert legacy_author_key("Cher", "") == "cher"
    assert legacy_journal_key("Nature", ["0028-0836", "1476-4687"]) == "issn-0028-0836"
    assert legacy_journal_key("Any", [" 1234-567x "]) == "issn-1234-567X"
    assert legacy_journal_key("Zeitschrift für Psychologie", []) == "zeitschrift-fur-psychologie"
    assert legacy_journal_key("", []) == "unknown"
    assert legacy_institution_key("MIT", "https://ror.org/042nb2s44") == "ror-042nb2s44"
    assert legacy_institution_key("Université de Montréal", "") == "universite-de-montreal"


# ---------- The person's answers -----------------------------------------

def _two_maybe_same(corpus_dir):
    for slug, given, inst in (("p1", "Wei", "University of X"), ("p2", "W.", "University of Y")):
        (corpus_dir / "summaries" / f"{slug}.md").write_text(
            f'---\ntitle: "{slug}"\nyear: 2020\ndoi: 10.1/{slug}\npublisher: "J"\n'
            f'authors_detailed:\n  - {{family: Ng, given: "{given}", institutions: ["{inst}"]}}\n---\n')


def test_same_answer_joins_and_undo_splits_again(client, corpus_dir):
    """Catches: a "Same author" answer not applied, not surviving a
    rebuild, or not undoable."""
    _two_maybe_same(corpus_dir)
    rows = client.get("/api/authors").get_json()
    assert len(rows) == 2 and all(r["num_possibly_same"] == 1 for r in rows)
    a, b = rows[0]["key"], rows[1]["key"]
    got = client.post("/api/entity-choice", json={"kind": "author", "key": a, "other": b, "choice": "same"}).get_json()
    assert got["ok"]
    rows = client.get("/api/authors").get_json()
    assert len(rows) == 1 and rows[0]["num_papers"] == 2
    detail = client.get(f"/api/author/{b}").get_json()
    assert detail["key"] == a and detail["joined_by_you"][0]["id"] == got["id"]
    assert client.post("/api/entity-choice", json={"undo": got["id"]}).get_json()["ok"]
    assert len(client.get("/api/authors").get_json()) == 2


def test_different_answer_drops_the_suggestion(client, corpus_dir):
    """Catches: "Different authors" saved but the pair still offered."""
    _two_maybe_same(corpus_dir)
    a, b = [r["key"] for r in client.get("/api/authors").get_json()]
    client.post("/api/entity-choice", json={"kind": "author", "key": a, "other": b, "choice": "different"})
    rows = client.get("/api/authors").get_json()
    assert len(rows) == 2 and all(r["num_possibly_same"] == 0 for r in rows)
    assert client.get(f"/api/author/{a}").get_json()["kept_apart"][0]["key"] == b


@pytest.mark.parametrize("content", ["{not json", '{"v": 99, "answers": []}'])
def test_unusable_answers_file_is_never_saved_over(client, corpus_dir, content):
    """Catches: a damaged (or newer-version) answers file replaced by a
    new one, losing every earlier answer."""
    _two_maybe_same(corpus_dir)
    (corpus_dir / C.FILE_NAME).write_text(content)
    a, b = [r["key"] for r in client.get("/api/authors").get_json()]
    r = client.post("/api/entity-choice", json={"kind": "author", "key": a, "other": b, "choice": "same"})
    assert r.status_code == 409
    assert (corpus_dir / C.FILE_NAME).read_text() == content
