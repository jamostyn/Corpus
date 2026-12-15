"""The built app carries a licence text for every part it bundles, and the notices match what is built."""
import re
import shutil
import sys
import tempfile
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import licence_texts  # noqa: E402

PIN = re.compile(r"^([A-Za-z0-9_.\-]+)==([^\s;]+)", re.M)


def _pins():
    return PIN.findall((ROOT / "requirements.txt").read_text())


def test_every_runtime_part_has_a_licence_text():
    """A package added to the app whose own files carry no licence text (and has no stand-in in
    licenses/) would ship without one, which its licence forbids."""
    closure = licence_texts.runtime_closure([name for name, _ in _pins()])
    assert len(closure) > 20
    bare = [d.metadata["Name"] for d in closure if not licence_texts._texts_with_fallback(d)]
    assert bare == []


def test_stand_in_and_native_texts_exist_and_say_where_they_came_from():
    """A text file emptied or deleted would pass a path check but ship nothing."""
    files = [licence_texts.TEXTS / rel for rel in licence_texts.EXTRA_TEXTS.values()]
    files += [licence_texts.TEXTS / rel for _, _, rel in licence_texts.NATIVE_TEXTS]
    for path in files:
        assert path.read_text(encoding="utf-8").count("\n") > 3, path


def test_python_text_is_found():
    """Python's own licence must be copyable at build time (the interpreter's file or typing_extensions')."""
    assert licence_texts.python_text() is not None


def test_a_bundled_package_and_library_bring_their_texts():
    """The build collects texts from what is bundled: a module of Flask, PyMuPDF's library, OpenSSL."""
    datas, missing = licence_texts.licence_files(
        [("flask.app", "", "PYMODULE"), ("pymupdf/libmupdf.dylib", "", "BINARY"), ("libcrypto.3.dylib", "", "BINARY")])
    folders = {folder for _, folder in datas}
    assert any(f.lower().startswith("licenses/flask-") for f in folders)
    assert any(f.lower().startswith("licenses/pymupdf-") for f in folders)
    assert "licenses/OpenSSL" in folders
    assert missing == []


def test_a_bundled_package_without_a_text_stops_the_build(monkeypatch):
    """The build check: a package bundled with no licence text must fail loudly, not ship quietly."""
    monkeypatch.setattr(licence_texts, "_texts_with_fallback", lambda dist: [])
    with pytest.raises(SystemExit, match="Licence texts missing"):
        licence_texts.check([("flask.app", "", "PYMODULE")])


def test_pins_match_the_notices_and_the_installed_versions():
    """Unpinned `>=` requirements let the GitHub builds drift from the versions the notices list."""
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    rows = [line.lower().replace("_", "-") for line in notices.splitlines() if line.startswith("|") or line.startswith("**")]
    for name, version in _pins():
        key = name.lower().replace("_", "-")
        stem = key.split("-")[0] if key.startswith("pyobjc") else key
        stem = stem.split(".")[0] if key.startswith("jaraco") else stem
        assert any(stem in row and version in row for row in rows), f"{name} {version} not in the notices"
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
        assert installed == version, f"{name}: pinned {version}, installed {installed}"


def test_the_notices_name_the_python_the_github_builds_use():
    """The notices said 3.14 while the workflows built with 3.12."""
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    row = next(line for line in notices.splitlines() if line.startswith("| Python "))
    for workflow in (ROOT / "public_docs" / ".github" / "workflows").glob("*.yml"):
        for version in re.findall(r'python-version: "([\d.]+)"', workflow.read_text()):
            assert f"| {version} |" in row, f"{workflow.name} builds with Python {version}"


def test_the_notices_list_the_vendored_assets():
    """Adobe CMaps, Foxit fonts and Liberation fonts ship inside PDF.js and need their own rows."""
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    for needle in ("Adobe CMaps", "Foxit", "Liberation", "App icon"):
        assert needle in notices


@pytest.fixture
def tmp_path():
    """A made-up folder from the test setup's base folder (conftest.py decides where it is)."""
    path = Path(tempfile.mkdtemp(prefix="licence-tests-"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _fake_python(tmp_path, monkeypatch, *, where):
    """A Windows-like Python: the licence sits in the install folder, the library folder has none."""
    prefix, stdlib = tmp_path / "Python312", tmp_path / "Python312" / "Lib"
    stdlib.mkdir(parents=True)
    if where == "prefix":
        (prefix / "LICENSE.txt").write_text("Python licence\n")
    monkeypatch.setattr(licence_texts.sys, "base_prefix", str(prefix))
    monkeypatch.setattr(licence_texts.sysconfig, "get_paths", lambda: {"stdlib": str(stdlib)})
    return prefix


def test_python_text_is_found_in_the_install_folder_as_on_windows(tmp_path, monkeypatch):
    prefix = _fake_python(tmp_path, monkeypatch, where="prefix")
    assert licence_texts.python_text() == prefix / "LICENSE.txt"


def test_python_text_falls_back_to_typing_extensions_when_the_interpreter_has_none(tmp_path, monkeypatch):
    _fake_python(tmp_path, monkeypatch, where="nowhere")
    found = licence_texts.python_text()
    assert found is not None and found.is_file() and tmp_path not in found.parents


def test_no_bundle_folder_is_nested_by_a_slash_in_a_label():
    """`licenses/<label>` is one folder: a label with a slash made `licenses/xz /` + `liblzma`."""
    for _, label, _ in licence_texts.NATIVE_TEXTS:
        assert "/" not in label and "\\" not in label, label
    datas, _ = licence_texts.licence_files([("liblzma.5.dylib", "", "BINARY")])
    assert ("licenses/xz-liblzma" in {folder for _, folder in datas})
