"""Exporting a paper's PDF: the file name, the safe copy, and who may ask."""
import os
from pathlib import Path

import pytest

import config_api
import export_pdf
from export_pdf import ExportError, copy_pdf, export_file_name

PDF = b"%PDF-1.4\n" + b"x" * 5000
HDR = {"X-Corpus-Page": "1"}


# ---- file name -------------------------------------------------------------

def test_name_is_author_year_title():
    """Catches: a name that drops the year or the author."""
    fm = {"authors_detailed": [{"family": "Smith"}], "year": 2020, "title": "Memory and sleep"}
    assert export_file_name(fm, "smith-2020") == "Smith - 2020 - Memory and sleep.pdf"


def test_name_author_counts():
    """Catches: three authors printed in full, or two printed as one."""
    two = {"authors_full": ["Smith J", "Jones K"], "year": 2020, "title": "T"}
    three = {"authors_full": ["Smith J", "Jones K", "Lee P"], "year": 2020, "title": "T"}
    assert export_file_name(two, "s").startswith("Smith & Jones - 2020")
    assert export_file_name(three, "s").startswith("Smith et al - 2020")


def test_name_refuses_characters_windows_and_mac_refuse():
    """Catches: / \\ : * ? \" < > | or control characters reaching the file system."""
    fm = {"authors_full": ["Smith J"], "year": 2020, "title": 'A/B: "why?" <x>|y*\x07'}
    name = export_file_name(fm, "s")
    assert not set('/\\:*?"<>|\x07') & set(name)
    assert name.endswith(".pdf")


def test_name_reserved_windows_word_and_trailing_dot():
    """Catches: a name Windows cannot create (CON, trailing dot)."""
    assert export_file_name({"title": "CON"}, "s") == "_CON.pdf"
    assert not export_file_name({"title": "Ends with dots..."}, "s")[:-4].endswith(".")


def test_name_length_fits_mac_name_and_windows_path():
    """Catches: a long title that breaks the 255-byte name or the 260-character path."""
    fm = {"authors_full": ["Smith J"], "year": 2020, "title": "é" * 400}
    folder = "C:/" + "d" * 120
    name = export_file_name(fm, "s", folder)
    assert len(name.encode()) <= 255
    assert len(folder) + 1 + len(name) + 5 <= 260
    export_file_name(fm, "s").encode().decode()   # still valid text, not cut mid-character


def test_name_with_nothing_falls_back_to_slug():
    """Catches: an empty or just '.pdf' name."""
    assert export_file_name({}, "smith-2020") == "smith-2020.pdf"


# ---- the copy --------------------------------------------------------------

def _src(tmp_path):
    p = tmp_path / "src.pdf"
    p.write_bytes(PDF)
    return p


def test_copy_is_identical_and_source_untouched(tmp_path):
    """Catches: a changed or moved library PDF."""
    out = tmp_path / "out"
    out.mkdir()
    src = _src(tmp_path)
    made = copy_pdf(src, out, "A.pdf")
    assert made.read_bytes() == PDF and src.read_bytes() == PDF
    assert [p.name for p in out.iterdir()] == ["A.pdf"]


def test_existing_file_is_never_overwritten(tmp_path):
    """Catches: overwriting an earlier export; the number goes into the new name."""
    out = tmp_path / "out"
    out.mkdir()
    (out / "A.pdf").write_bytes(b"mine")
    one = copy_pdf(_src(tmp_path), out, "A.pdf")
    two = copy_pdf(_src(tmp_path), out, "A.pdf")
    assert (out / "A.pdf").read_bytes() == b"mine"
    assert (one.name, two.name) == ("A (2).pdf", "A (3).pdf")


def test_failed_copy_leaves_no_half_file(tmp_path, monkeypatch):
    """Catches: a partial file under the real name or a stray temporary file after a failure."""
    out = tmp_path / "out"
    out.mkdir()

    def boom(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(export_pdf.shutil, "copyfileobj", boom)
    with pytest.raises(ExportError) as e:
        copy_pdf(_src(tmp_path), out, "A.pdf")
    assert e.value.code == "copy_failed"
    assert list(out.iterdir()) == []


def test_short_copy_is_refused(tmp_path, monkeypatch):
    """Catches: a truncated copy accepted as done."""
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(export_pdf.shutil, "copyfileobj",
                        lambda s, d, n=0: d.write(b"short"))
    with pytest.raises(ExportError):
        copy_pdf(_src(tmp_path), out, "A.pdf")
    assert list(out.iterdir()) == []


def test_missing_folder_and_missing_pdf(tmp_path):
    """Catches: creating a folder the person did not choose; copying a missing PDF."""
    with pytest.raises(ExportError) as e:
        copy_pdf(_src(tmp_path), tmp_path / "gone", "A.pdf")
    assert e.value.code == "folder_missing" and not (tmp_path / "gone").exists()
    with pytest.raises(ExportError) as e:
        copy_pdf(tmp_path / "none.pdf", tmp_path, "A.pdf")
    assert e.value.code == "pdf_missing"


def test_link_unsupported_falls_back_to_rename(tmp_path, monkeypatch):
    """Catches: no export onto drives that cannot hard-link (exFAT sticks)."""
    out = tmp_path / "out"
    out.mkdir()

    def nolink(*a, **k):
        raise OSError(1, "not permitted")
    monkeypatch.setattr(os, "link", nolink)
    made = copy_pdf(_src(tmp_path), out, "A.pdf")
    assert made.read_bytes() == PDF and [p.name for p in out.iterdir()] == ["A.pdf"]


# ---- the endpoints ---------------------------------------------------------

class _Bridge:
    def __init__(self, folder):
        self.folder, self.calls = folder, 0

    def pick_folder(self):
        self.calls += 1
        return str(self.folder) if self.folder else None


@pytest.fixture
def paper(client, corpus_dir):
    (corpus_dir / "summaries" / "smith-2020.md").write_text(
        "---\ntitle: Memory and sleep\nyear: 2020\nauthors_full: [Smith J]\n---\nbody\n")
    (corpus_dir / "papers" / "smith-2020.pdf").write_bytes(PDF)
    return "smith-2020"


@pytest.fixture
def shell(monkeypatch, tmp_path):
    """A desktop shell whose folder dialog answers with `out/`."""
    out = tmp_path / "exports"
    out.mkdir()
    b = _Bridge(out)
    monkeypatch.setattr(config_api, "_bridge", b)
    b.out = out
    return b


def _post(client, slug, **body):
    return client.post(f"/api/paper/{slug}/export-pdf", json=body, headers=HDR).get_json()


def test_first_export_asks_for_a_folder_then_default_saves_in_one_click(client, paper, shell):
    """Catches: saving without a folder, a lost default, or a path taken from the page."""
    assert _post(client, paper)["status"] == "need_folder"
    r = _post(client, paper, where="choose", make_default=True)
    assert r["status"] == "saved" and Path(r["path"]).read_bytes() == PDF
    assert r["name"] == "Smith - 2020 - Memory and sleep.pdf"
    shell.calls = 0
    r2 = _post(client, paper)
    assert r2["status"] == "saved" and r2["name"].endswith("(2).pdf") and shell.calls == 0


def test_choose_without_tick_does_not_set_default(client, paper, shell):
    """Catches: the default set when the box was not ticked."""
    assert _post(client, paper, where="choose")["status"] == "saved"
    assert _post(client, paper)["status"] == "need_folder"


def test_page_cannot_name_a_folder(client, paper, shell, tmp_path):
    """Catches: a path in the request body being written to."""
    evil = tmp_path / "evil"
    evil.mkdir()
    r = _post(client, paper, where="default", folder=str(evil), path=str(evil), dir=str(evil))
    assert r["status"] == "need_folder" and list(evil.iterdir()) == []


def test_missing_default_asks_again(client, paper, shell):
    """Catches: silently creating or failing on an unplugged default folder."""
    _post(client, paper, where="choose", make_default=True)
    shell.out.rename(shell.out.with_name("unplugged"))
    r = _post(client, paper)
    assert r["status"] == "need_folder" and r["reason"] == "missing"
    assert not shell.out.exists()


def test_cancelled_dialog_writes_nothing(client, paper, shell):
    """Catches: a copy made after Cancel."""
    shell.folder = None
    assert _post(client, paper, where="choose")["status"] == "cancelled"
    assert list(shell.out.iterdir()) == []


def test_no_pdf_is_404(client, corpus_dir, shell):
    """Catches: an export of a paper without a PDF."""
    (corpus_dir / "summaries" / "no-2020.md").write_text("---\ntitle: T\nyear: 2020\n---\nb\n")
    r = client.post("/api/paper/no-2020/export-pdf", json={}, headers=HDR)
    assert r.status_code == 404


def test_browser_without_shell_gets_download(client, paper, monkeypatch):
    """Catches: a disk write, or no way out, when there is no folder dialog."""
    monkeypatch.setattr(config_api, "_bridge", None)
    assert _post(client, paper, where="choose")["status"] == "no_dialog"
    r = client.get(f"/api/paper/{paper}/export-pdf/file")
    assert r.status_code == 200 and r.data == PDF
    assert "Smith - 2020 - Memory and sleep.pdf" in r.headers["Content-Disposition"]


def test_other_sites_are_refused(client, paper, shell):
    """Catches: another website or a rebinding host triggering an export."""
    url = f"/api/paper/{paper}/export-pdf"
    assert client.post(url, json={"where": "choose"}).status_code == 403          # no page header
    assert client.post(url, json={"where": "choose"}, headers={**HDR, "Origin": "https://evil.example"}).status_code == 403
    assert client.post(url, json={"where": "choose"}, headers={**HDR, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(url, json={"where": "choose"}, headers={**HDR, "Host": "evil.example"}).status_code == 403
    assert client.get(f"{url}/file", headers={"Host": "evil.example"}).status_code == 403
    assert list(shell.out.iterdir()) == []


def test_settings_choose_and_clear(client, paper, shell):
    """Catches: Settings not saving or clearing the default folder."""
    r = client.post("/api/export/default", json={"action": "choose"}, headers=HDR).get_json()
    assert r["default_dir"] == str(shell.out)
    assert client.get("/api/export/state").get_json()["default_ok"] is True
    client.post("/api/export/default", json={"action": "clear"}, headers=HDR)
    assert client.get("/api/export/state").get_json()["default_dir"] == ""


# ---- a note's linked papers ------------------------------------------------

def _note(corpus_dir, nid, slugs):
    import json
    body = "".join(f'<p><a data-open-paper="{s}">{s}</a></p>' for s in slugs)
    (corpus_dir / "notes").mkdir(exist_ok=True)
    (corpus_dir / "notes" / f"{nid}.json").write_text(json.dumps({"id": nid, "title": "N", "body_html": body}))


def _make(corpus_dir, slug, title, pdf=True):
    (corpus_dir / "summaries" / f"{slug}.md").write_text(
        f"---\ntitle: {title}\nyear: 2020\nauthors_full: [Smith J]\n---\nb\n")
    if pdf:
        (corpus_dir / "papers" / f"{slug}.pdf").write_bytes(PDF)


def _post_note(client, nid, **body):
    return client.post(f"/api/note/{nid}/export-pdfs", json=body, headers=HDR).get_json()


def test_note_export_saves_linked_papers_names_skips_and_failures(client, corpus_dir, shell, monkeypatch):
    """Catches: a batch that skips a paper silently, names files differently from the single
    export, or stops at the first failure."""
    _make(corpus_dir, "a-2020", "Alpha")
    _make(corpus_dir, "b-2020", "Beta", pdf=False)
    _make(corpus_dir, "c-2020", "Gamma")
    _note(corpus_dir, "n1", ["a-2020", "b-2020", "c-2020", "gone-2020"])
    real = export_pdf.copy_pdf

    def flaky(src, folder, name):
        if "Gamma" in name:
            raise ExportError("copy_failed", "The copy did not finish (disk full).")
        return real(src, folder, name)
    monkeypatch.setattr("export_api.copy_pdf", flaky)
    r = _post_note(client, "n1")
    assert r["status"] == "done" and shell.calls == 1
    assert [p["name"] for p in r["saved"]] == ["Smith - 2020 - Alpha.pdf"]
    assert (shell.out / "Smith - 2020 - Alpha.pdf").read_bytes() == PDF
    assert [(p["title"], p["reason"]) for p in r["skipped"]] == [("Beta", "no_pdf"), ("gone-2020", "not_in_library")]
    assert [p["title"] for p in r["failed"]] == ["Gamma"] and "disk full" in r["failed"][0]["message"]
    assert r["not_tried"] == 0


def test_note_export_same_name_gets_a_number_like_the_single_export(client, corpus_dir, shell):
    """Catches: a second batch overwriting the first, or two papers with one name clashing."""
    _make(corpus_dir, "a-2020", "Alpha")
    _note(corpus_dir, "n1", ["a-2020"])
    _post_note(client, "n1")
    r = _post_note(client, "n1")
    assert r["saved"][0]["name"] == "Smith - 2020 - Alpha (2).pdf"


def test_note_export_unusable_folder_stops_and_counts_the_rest(client, corpus_dir, shell, monkeypatch):
    """Catches: one identical failure printed for every paper."""
    for s in ("a-2020", "b-2020", "c-2020"):
        _make(corpus_dir, s, s)
    _note(corpus_dir, "n1", ["a-2020", "b-2020", "c-2020"])

    def denied(*a):
        raise ExportError("not_writable", "Corpus is not allowed to save in that folder.")
    monkeypatch.setattr("export_api.copy_pdf", denied)
    r = _post_note(client, "n1")
    assert len(r["failed"]) == 1 and r["not_tried"] == 2


def test_note_export_no_links_cancel_and_default(client, corpus_dir, shell):
    """Catches: a folder dialog for a note with no papers, files after Cancel, or the
    always-save tick being ignored."""
    _make(corpus_dir, "a-2020", "Alpha")
    _note(corpus_dir, "empty", [])
    assert _post_note(client, "empty")["status"] == "no_papers" and shell.calls == 0
    _note(corpus_dir, "n1", ["a-2020"])
    shell.folder = None
    assert _post_note(client, "n1")["status"] == "cancelled" and list(shell.out.iterdir()) == []
    shell.folder = shell.out
    _post_note(client, "n1", make_default=True)
    assert client.get("/api/export/state").get_json()["default_dir"] == str(shell.out)


def test_note_export_refuses_other_sites_and_browser(client, corpus_dir, shell, monkeypatch):
    """Catches: a batch triggered from another website; a disk write without the desktop shell."""
    _make(corpus_dir, "a-2020", "Alpha")
    _note(corpus_dir, "n1", ["a-2020"])
    assert client.post("/api/note/n1/export-pdfs", json={}).status_code == 403
    monkeypatch.setattr(config_api, "_bridge", None)
    assert _post_note(client, "n1")["status"] == "no_dialog"
    assert list(shell.out.iterdir()) == []


# ---- the page --------------------------------------------------------------

_ROOT = Path(__file__).resolve().parent.parent


def test_page_wiring_and_window_rules():
    """Catches: a missing dialog or script, buttons that can overlap in a narrow window,
    and Settings closing on Escape while the export dialog is open."""
    html = (_ROOT / "src" / "index.html").read_text(encoding="utf-8")
    css = (_ROOT / "src" / "styles.css").read_text(encoding="utf-8")
    app = (_ROOT / "src" / "app.js").read_text(encoding="utf-8")
    detail = (_ROOT / "src" / "paper-detail.js").read_text(encoding="utf-8")
    assert '<script src="export-pdf.js"></script>' in html
    assert html.index("export-pdf.js") < html.index("paper-detail.js")
    for el in ('id="export-dialog"', 'role="alertdialog"', 'id="export-tick"', 'id="cfg-export-choose"'):
        assert el in html
    assert ".pd-export-row { display: flex; flex-wrap: wrap" in css
    assert "overflow-wrap: anywhere" in css
    assert ".modal-overlay:not([hidden]):not(#settings-modal)" in app
    assert "canExport ? ExportPdf.buttonsHtml" in detail and "hasPdf ? ExportPdf" not in detail


def test_folder_dialog_is_not_given_a_path_by_the_page():
    """Catches: the page sending a folder path to the export endpoints."""
    js = (_ROOT / "src" / "export-pdf.js").read_text(encoding="utf-8")
    assert "folder:" not in js.split("function run")[1].split("function wire")[0].replace("r.folder", "")
