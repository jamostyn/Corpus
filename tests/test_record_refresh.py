"""Filling in what papers saved by an older version lack.

Goes through the real routes, lookups and files; only the connection
(`urlopen`) is replaced, by answers shaped as Crossref and OpenAlex give
them. The library is invented.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse

import pytest

import library_refresh_api
import progress
import record_lookup
import record_refresh
import record_versions
from _fm import parse_frontmatter
from prefill_summary import render_frontmatter

PAGE = {"X-Corpus-Page": "1"}
URL = "/api/library/refresh"
BODY = "## References\n- Someone (2001). \"A\\B\" — kept\n\nrecord_version: words the person wrote\n---\nmore\n"


def crossref(doi, org="Example Press Ltd"):
    return {"status": "ok", "message": {"DOI": doi.upper(), "publisher": org, "title": ["T"]}}


def work(doi="", title="A long enough title here", year=2020, wid="W1", authors=(("Ann Lee", "A1"),), issn_l="1111-2222",
         journal="Journal of Tests"):
    return {"id": f"https://openalex.org/{wid}", "doi": f"https://doi.org/{doi}" if doi else None, "title": title,
            "publication_year": year, "authorships": [
                {"author": {"id": f"https://openalex.org/{i}", "display_name": n, "orcid": None}, "institutions": []}
                for n, i in authors],
            "primary_location": {"source": {"id": "https://openalex.org/S7", "display_name": journal,
                                            "issn_l": issn_l, "issn": [issn_l]}}}


@pytest.fixture
def web(monkeypatch):
    """`web.answers[doi or "search"]` = a list of answers, one per service in
    asking order, or a dict per service; an exception is raised. `web.asked`: every address."""
    class Web:
        answers: dict = {}
        asked: list = []
        on_ask = staticmethod(lambda url: None)
    Web.answers, Web.asked = {}, []

    def urlopen(req, timeout=None, context=None):
        url = req.full_url
        Web.asked.append(url)
        Web.on_ask(url)
        host = urllib.parse.urlsplit(url).hostname
        service = {"api.crossref.org": "crossref", "api.openalex.org": "openalex"}[host]
        key = "search" if "title.search" in url else urllib.parse.unquote(re.sub(r"^.*?works/(https://doi\.org/)?", "", url))
        got = Web.answers.get(key, {}).get(service)
        if got is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if isinstance(got, Exception):
            raise got
        return io.BytesIO(json.dumps(got).encode("utf-8"))
    monkeypatch.setattr(record_lookup.http.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(record_lookup, "GAP_S", 0)
    monkeypatch.setattr(record_lookup, "WAITS_S", (0.001, 0.001))
    monkeypatch.setattr(progress, "_job", None)
    monkeypatch.setattr(library_refresh_api, "_run", None)
    for name in ("CORPUS_MAILTO", "CORPUS_OPENALEX_KEY"):
        monkeypatch.delenv(name, raising=False)
    return Web


def offline():
    return urllib.error.URLError(OSError("no route"))


def refused():
    return urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": "86400"}, None)


def save(lib, slug, eol="\n", extra="", **meta):
    """A summary as versions before record versions wrote it."""
    meta = {"title": "A long enough title here", "year": "2020", "publisher": "Journal of Tests", "issn": ["1111-2222"],
            "authors_detailed": [{"family": "Lee", "given": "Ann", "institutions": ["Dept 1"]}],
            "oa_authors": [{"family": "Lee", "given": "Ann", "orcid": "", "institutions": []}], **meta}
    text = re.sub(r"^record_version: .*\n", "", render_frontmatter(slug, meta), flags=re.M)
    p = lib / "summaries" / f"{slug}.md"
    p.write_bytes((text.replace("\n---\n", f"\n{extra}---\n") + BODY).replace("\n", eol).encode("utf-8"))
    return p


def details(p):
    return parse_frontmatter(p.read_bytes().decode("utf-8"))[0]


def state(client):
    return client.get(URL).get_json()


def refresh(client):
    """Start as the button does and wait for the end; the closing result."""
    assert client.post(f"{URL}/start", headers=PAGE).status_code == 200
    return ended(client)


def ended(client):
    for _ in range(1000):
        if not progress.snapshot()["active"] or progress.snapshot()["finished"]:
            return state(client)["result"]
        time.sleep(0.005)
    raise AssertionError("the refresh did not end")


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_count_then_refresh_fills_in_and_changes_nothing_else(client, corpus_dir, web, eol):
    """Mistakes caught: the count or the preview going online or writing; a
    byte changed besides the added lines; hand-written lines or a field the
    person blanked touched; a second run finding work; anything but the DOI sent."""
    p = save(corpus_dir, "lee-2020", eol, extra="my_note: keep me\nissn_l:\n", doi="10.1/A//b")
    typed = save(corpus_dir, "typed", user_entered=True)
    before, typed_before = p.read_bytes(), typed.read_bytes()
    web.answers["10.1/A//b"] = {"crossref": crossref("10.1/a//b"), "openalex": work("10.1/a//b")}
    st = state(client)
    assert (st["total"], st["behind"], st["copies"], st["services"]) == (2, 1, 0, ["crossref", "openalex"])
    assert st["fills"] == ["publisher", "journal ID", "author IDs"]
    d = client.get(f"{URL}/details").get_json()
    assert [x["slug"] for x in d["papers"]] == ["lee-2020"] and [x["slug"] for x in d["typed"]] == ["typed"]
    assert web.asked == [] and p.read_bytes() == before

    out = refresh(client)
    assert [r["slug"] for r in out["filled"]] == ["lee-2020"] and out["ended"] == "" and out["left"] == 0
    assert web.asked == ["https://api.crossref.org/works/10.1/A//b",
                         "https://api.openalex.org/works/https://doi.org/10.1/A//b"]
    fm = details(p)
    assert (fm["publisher_org"], fm["oa_source_id"], fm["issn_l"]) == ("Example Press Ltd", "S7", "")
    assert json.loads(fm["oa_authors"])[0]["openalex_id"] == "A1"
    after = p.read_bytes().decode("utf-8")
    old, new = before.decode("utf-8").split("\n"), after.split("\n")
    added = [x.strip() for x in new if x not in old]
    assert added == ['"institutions": [],', '"openalex_id": "A1"', "publisher_org: Example Press Ltd",
                     "oa_source_id: S7", "record_version: 2"]
    assert after.endswith(BODY.replace("\n", eol)) and after.count("\r") == (after.count("\n") if eol == "\r\n" else 0)
    assert (corpus_dir / out["backup"] / "summaries" / "lee-2020.md").read_bytes() == before
    assert typed.read_bytes() == typed_before
    assert state(client)["behind"] == 0


def test_an_import_by_this_version_is_not_behind(corpus_dir):
    """Mistake caught: the number the import writes and the number the count
    expects drifting apart, so every new paper is flagged."""
    fm, _ = parse_frontmatter(render_frontmatter("x", {"title": "T", "doi": "10.1/x"}))
    assert record_versions.version_of(fm) == record_versions.CURRENT and not record_refresh.is_behind(fm)


def test_a_later_version_needs_only_its_line_in_the_table(client, corpus_dir, web, monkeypatch):
    """Mistake caught: the count, the words, the lookup or the writer knowing
    today's fields by name, so the next update silently fills in nothing."""
    p = save(corpus_dir, "lee-2020", doi="10.1/a")
    web.answers["10.1/a"] = {"crossref": crossref("10.1/a"), "openalex": work("10.1/a")}
    refresh(client)
    line = record_versions.RecordVersion(3, {"crossref": {"license": "license"}})
    monkeypatch.setattr(record_versions, "VERSIONS", (*record_versions.VERSIONS, line))
    monkeypatch.setattr(record_versions, "CURRENT", 3)
    answer = crossref("10.1/a")
    answer["message"]["license"] = [{"URL": "https://example.org/by", "content-version": "vor", "delay-in-days": 0}]
    web.answers["10.1/a"]["crossref"], web.asked[:] = answer, []
    st = state(client)
    assert st["behind"] == 1 and st["fills"] == ["license"] and st["services"] == ["crossref"]
    refresh(client)
    assert details(p)["license"][0]["url"] == "https://example.org/by" and details(p)["record_version"] == "3"
    assert web.asked == ["https://api.crossref.org/works/10.1/a"]


@pytest.mark.parametrize("name,meta,answers,why", [
    ("other paper's DOI", {"doi": "10.1/a"}, {"10.1/a": {"crossref": crossref("10.1/other"), "openalex": work("10.1/other")}}, "uncertain"),
    ("two such papers", {"doi": ""}, {"search": {"openalex": {"results": [work(wid="W1"), work(wid="W2")]}}}, "uncertain"),
    ("another year", {"doi": ""}, {"search": {"openalex": {"results": [work(year=2019)]}}}, "uncertain"),
    ("another author", {"doi": ""}, {"search": {"openalex": {"results": [work(authors=[("Bo Wu", "A9")])]}}}, "uncertain"),
    ("another saved id", {"doi": "", "oa_paper_id": "https://openalex.org/W9"}, {"search": {"openalex": {"results": [work()]}}}, "uncertain"),
    ("no such paper", {"doi": "10.1/a"}, {}, "not_there"),
    ("nothing to go by", {"doi": "", "title": "Editorial"}, {}, "no_doi_or_title"),
    # The same paper, now listed under another journal, with an author the saved list doesn't have.
    ("moved", {"doi": "10.1/a"}, {"10.1/a": {"openalex": work("10.1/a", issn_l="9999-8888", journal="Other", authors=[("A. Lee", "A1")])}}, "not_there"),
])
def test_an_uncertain_match_fills_in_nothing(client, corpus_dir, web, name, meta, answers, why):
    """Mistake caught: another paper's publisher, journal or author ids saved
    on this one. It is not asked about again: that would flag it for ever."""
    p = save(corpus_dir, "lee-2020", **meta)
    web.answers.update(answers)
    was = details(p)
    out = refresh(client)
    assert [(r["slug"], r["why"]) for r in out["not_found"]] == [("lee-2020", why)]
    assert details(p) == {**was, "record_version": "2"} and state(client)["behind"] == 0


def test_a_paper_without_doi_is_found_by_title(client, corpus_dir, web):
    """Mistake caught: the title search's sure hit not used, or punctuation
    cutting the search short."""
    p = save(corpus_dir, "lee-2020", doi="", title="Tests: a long, enough title")
    web.answers["search"] = {"openalex": {"results": [work(title="Tests: A long, enough title"), work(title="Other")]}}
    assert [r["added"] for r in refresh(client)["filled"]] == [["journal ID", "author IDs"]]
    assert details(p)["oa_source_id"] == "S7"
    assert web.asked == ["https://api.openalex.org/works?filter=title.search:Tests%20a%20long%20enough%20title&per-page=25"]


def test_author_ids_go_only_to_the_same_person():
    """Mistakes caught: ids given by place when the lists differ, to one of two
    namesakes, against another ORCID, or one id to two people."""
    def p(family, given, **kw):
        return {"family": family, "given": given, **kw}
    saved = [p("Lee", "Ann"), p("Wu", "Bo"), p("Wu", "Bo"), p("Diaz", "Eva", orcid="https://orcid.org/1")]
    found = [p("New", "Person", openalex_id="A0"), p("Wu", "Bo", openalex_id="A2"), p("Lee", "Ann", openalex_id="A1"),
             p("Diaz", "Eva", orcid="https://orcid.org/2", openalex_id="A3"), p("Wu", "Bo", openalex_id="A4")]
    assert record_lookup.match_entries(saved, found, "openalex_id") == {0: "A1"}
    saved[1]["openalex_id"] = "A1"
    assert record_lookup.match_entries(saved, found, "openalex_id") == {}


def test_no_answer_is_never_not_found(client, corpus_dir, web):
    """Mistakes caught: papers marked done while offline, a run that keeps
    asking a service that does not answer, one service's answer saved without the other's."""
    files = [save(corpus_dir, f"p{i}", doi=f"10.1/{i}") for i in range(5)]
    before = [p.read_bytes() for p in files]
    for i in range(5):
        web.answers[f"10.1/{i}"] = {"crossref": crossref(f"10.1/{i}"), "openalex": offline()}
    out = refresh(client)
    assert out["ended"] == "no_answer" and out["left"] == 2 and out["backup"] == ""
    assert [(r["why"], r["services"]) for r in out["failed"]] == [("no_answer", ["openalex"])] * 3
    assert [p.read_bytes() for p in files] == before and state(client)["behind"] == 5
    # The three that failed go last, so they can't stop the others again.
    for i in range(3, 5):
        web.answers[f"10.1/{i}"]["openalex"] = work(f"10.1/{i}")
    assert [r["slug"] for r in refresh(client)["filled"]] == ["p3", "p4"]


def test_a_spent_search_limit_does_not_stop_the_other_papers(client, corpus_dir, web):
    """Mistake caught: OpenAlex refusing title searches for today ending the
    run before the papers with a DOI had their turn."""
    for i in range(5):
        save(corpus_dir, f"a{i}", doi="")
    save(corpus_dir, "z", doi="10.1/z")
    web.answers = {"search": {"openalex": refused()}, "10.1/z": {"crossref": crossref("10.1/z")}}
    out = refresh(client)
    assert [r["slug"] for r in out["filled"]] == ["z"] and len(out["failed"]) == 3
    assert (out["ended"], out["searches_left"], out["left"]) == ("", 2, 2)


def test_stop_then_carry_on_does_only_the_rest(client, corpus_dir, web, monkeypatch):
    """Mistakes caught: Stop losing the paper at hand or the ones done, carrying
    on (also after the app was closed) starting over, imports or a library
    change let in while it runs."""
    for i in range(4):
        save(corpus_dir, f"p{i}", doi=f"10.1/{i}")
        web.answers[f"10.1/{i}"] = {"crossref": crossref(f"10.1/{i}"), "openalex": work(f"10.1/{i}")}
    asked, go = threading.Event(), threading.Event()

    def hold(url):
        if url.endswith("10.1/1"):
            asked.set()
            assert go.wait(10)
    web.on_ask = staticmethod(hold)
    assert client.post(f"{URL}/start", headers=PAGE).get_json()["running"]["total"] == 4
    assert asked.wait(10)
    refused_ = client.post("/api/scan")
    assert refused_.status_code == 409 and "refreshing papers" in refused_.get_json()["description"]
    r = client.post("/api/config", json={"corpus_dir": str(corpus_dir / "other")})
    assert r.status_code == 409 and "Stop the refresh" in r.get_json()["description"]
    assert client.post(f"{URL}/stop", headers=PAGE).get_json()["running"] == {"done": 1, "total": 4, "stopping": True}
    go.set()
    out = ended(client)
    assert out["ended"] == "stopped" and [r["slug"] for r in out["filled"]] == ["p0", "p1"] and out["left"] == 2
    monkeypatch.setattr(library_refresh_api, "_run", None)         # closed and opened again
    assert state(client)["behind"] == 2 and state(client)["result"] is None
    assert [r["slug"] for r in refresh(client)["filled"]] == ["p2", "p3"]


@pytest.mark.parametrize("what", ["library", "backups"])
def test_a_folder_that_goes_away_ends_the_run_and_blocks_nothing(client, corpus_dir, web, what):
    """Mistakes caught: a run on an unplugged drive that never ends (Stop, imports and another library folder
    refused until a restart), papers counted as done that were not, the folder made anew in the drive's place."""
    papers = [save(corpus_dir, f"p{i}", doi=f"10.1/{i}") for i in range(4)]
    for i in range(4):
        web.answers[f"10.1/{i}"] = {"crossref": crossref(f"10.1/{i}"), "openalex": work(f"10.1/{i}")}
    away = corpus_dir.with_name("unplugged")

    def go_away(url):
        if url == "https://api.crossref.org/works/10.1/1":
            corpus_dir.rename(away) if what == "library" else shutil.rmtree(corpus_dir / "backups")
    web.on_ask = staticmethod(go_away)
    out = refresh(client)
    assert client.post(f"{URL}/stop", headers=PAGE).get_json()["running"] is None
    if what == "library":
        assert (out["ended"], out["left"], len(out["filled"]), out["failed"]) == ("library_gone", 3, 1, [])
        assert not corpus_dir.exists()
        away.rename(corpus_dir)
        assert state(client)["behind"] == 3
        web.on_ask = staticmethod(lambda url: None)
        assert len(refresh(client)["filled"]) == 3
    else:
        assert out["ended"] == "" and len(out["filled"]) == 4
        assert sorted(p.name for p in (corpus_dir / out["backup"] / "summaries").iterdir()) == ["p1.md", "p2.md", "p3.md"]
    assert all(details(p)["publisher_org"] for p in papers)


def test_only_changed_papers_are_in_the_backup(client, corpus_dir, web):
    """Mistake caught: a copy of a paper the person edited during its lookup; copied back, it would undo that edit."""
    p, other = save(corpus_dir, "p0", doi="10.1/0"), save(corpus_dir, "p1", doi="10.1/1")
    for i in range(2):
        web.answers[f"10.1/{i}"] = {"crossref": crossref(f"10.1/{i}"), "openalex": work(f"10.1/{i}")}
    web.on_ask = staticmethod(lambda url: p.write_bytes(p.read_bytes() + b"edited\n") if url.endswith("doi.org/10.1/0") else None)
    out = refresh(client)
    assert [r["why"] for r in out["failed"]] == ["changed"] and p.read_bytes().endswith(b"edited\n")
    assert [c.name for c in (corpus_dir / out["backup"] / "summaries").iterdir()] == [other.name]


@pytest.mark.parametrize("answer", [{}, None, [], "sign in", {"message": {}}])
def test_an_answer_that_says_nothing_is_not_not_found(client, corpus_dir, web, monkeypatch, answer):
    """Mistake caught: a paper marked as looked up, and never offered again, on an answer that is no record."""
    p = save(corpus_dir, "p0", doi="10.1/0")
    before = p.read_bytes()
    monkeypatch.setattr(record_lookup.http.urllib.request, "urlopen",
                        lambda req, timeout=None, context=None: io.BytesIO(json.dumps(answer).encode("utf-8")))
    assert [r["why"] for r in refresh(client)["failed"]] == ["no_answer"]
    assert p.read_bytes() == before and state(client)["behind"] == 1


def test_dismissed_until_the_count_changes(client, corpus_dir, web):
    """Mistakes caught: the bar back at every start, or gone for good."""
    save(corpus_dir, "a", doi="10.1/a")
    assert state(client)["dismissed"] is False
    assert client.post(f"{URL}/dismiss", headers=PAGE).get_json()["dismissed"] is True
    assert state(client)["dismissed"] is True and state(client)["behind"] == 1
    save(corpus_dir, "b", doi="10.1/b")
    assert state(client)["dismissed"] is False


@pytest.mark.parametrize("action", ["start", "stop", "dismiss"])
def test_only_the_apps_own_page_may_ask(client, corpus_dir, web, action):
    """Mistake caught: another website starting a run over the library."""
    save(corpus_dir, "a", doi="10.1/a")
    assert client.post(f"{URL}/{action}").status_code == 403
    assert client.post(f"{URL}/{action}", headers={**PAGE, "Origin": "http://evil.example"}).status_code == 403
    assert progress.snapshot() == {"active": False}


def test_an_import_running_refuses_the_refresh(client, corpus_dir, web):
    """Mistake caught: a refresh writing summaries while an import does."""
    save(corpus_dir, "a", doi="10.1/a")
    job = progress.start("Importing papers", ["Reading PDFs"])
    r = client.post(f"{URL}/start", headers=PAGE)
    job.finish()
    assert r.status_code == 409 and "Importing papers" in r.get_json()["description"]
