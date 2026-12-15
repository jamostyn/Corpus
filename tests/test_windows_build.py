"""Windows build path: the dual-platform spec and the GitHub build.

PyInstaller cannot cross-compile, so GitHub builds the Windows .exe on a
Windows machine from the release tag's public source. A missing input
surfaces there as a PyInstaller error after the release is out; these
tests check the inputs and the workflow's shape here instead.

NOT COVERED, and it cannot be from macOS: whether the workflow runs and
`build_windows.bat` produces a working Corpus.exe. Only a GitHub run
shows that.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

_DEV = Path(__file__).resolve().parent.parent
_SPEC = _DEV / "pyinstaller_corpus.spec"


class _Stub(dict):
    """Stands in for PyInstaller's Analysis/EXE/etc. return values."""
    def __getattr__(self, name):
        return _Stub()

    def __iadd__(self, other):   # the spec appends the licence texts to `a.datas`
        return self


def _eval_spec(platform: str) -> dict:
    """Execute the spec file with a faked `sys.platform`.

    The spec is normally run by PyInstaller, which injects Analysis,
    PYZ, EXE, COLLECT and BUNDLE as globals. Stubbing them lets the
    platform branching be exercised without a two-minute build."""
    src = _SPEC.read_text(encoding="utf-8").replace("import sys\n", "")

    class FakeSys:
        pass
    FakeSys.platform = platform

    ns = {
        "Analysis": lambda *a, **k: _Stub(k),
        "PYZ":      lambda *a, **k: _Stub(),
        "EXE":      lambda *a, **k: _Stub(k),
        "COLLECT":  lambda *a, **k: _Stub(),
        "BUNDLE":   lambda *a, **k: _Stub(k),
        "sys":      FakeSys(),
    }
    import os
    cwd = os.getcwd()
    os.chdir(_DEV)          # _collect_frontend walks a relative 'src'
    try:
        exec(compile(src, "pyinstaller_corpus.spec", "exec"), ns)
    finally:
        os.chdir(cwd)
    return ns


# ---------- the dual-platform spec ----------

def test_spec_selects_the_right_icon_per_platform():
    """Catches: hardcoding one platform's icon.

    PyInstaller refuses an .icns on Windows and vice versa, so a wrong
    icon is a hard build failure — but only on the platform nobody is
    testing on."""
    assert _eval_spec("darwin")["exe"]["icon"].endswith(".icns")
    assert _eval_spec("win32")["exe"]["icon"].endswith(".ico")


def test_bundle_is_macos_only():
    """Catches: leaving BUNDLE unconditional.

    BUNDLE produces a .app and references the .icns. On Windows it
    would fail on a file that platform's build does not even ship."""
    assert _eval_spec("darwin")["app"] is not None
    assert _eval_spec("win32")["app"] is None


def test_each_platform_gets_its_own_webview_and_keyring_backends():
    """Catches: shipping only the macOS backends.

    pywebview and keyring both discover backends via entry_points,
    which PyInstaller's static walker cannot follow. Omitting them
    produces a bundle that BUILDS cleanly and then dies at launch with
    no window or no saved API keys — the worst failure shape, because
    the build looks successful."""
    mac = _eval_spec("darwin")["a"]["hiddenimports"]
    win = _eval_spec("win32")["a"]["hiddenimports"]

    assert "webview.platforms.cocoa" in mac
    assert "keyring.backends.macOS" in mac
    assert "webview.platforms.edgechromium" in win
    assert "keyring.backends.Windows" in win

    # And each must NOT carry the other's — a stale cocoa import on
    # Windows is a warning, but it signals the branch was not applied.
    assert "webview.platforms.edgechromium" not in mac
    assert "webview.platforms.cocoa" not in win


def test_dev_only_stays_excluded_on_both_platforms():
    """Catches: the Windows branch skipping the dev_only exclusions.

    The bug reporter, planning modal and tooltip editor must not reach
    a user on either platform."""
    for platform in ("darwin", "win32"):
        ns = _eval_spec(platform)
        assert "dev_only" in ns["a"]["excludes"], platform
        datas = ns["a"]["datas"]
        assert not any("dev_only" in str(d) for d in datas), platform


# ---------- the Windows build on GitHub ----------
#
# GitHub builds the Windows app from the release tag's PUBLIC source
# (public_docs/.github/workflows/windows-build.yml), so what the public
# export carries is the build's input. The workflow itself only runs on
# GitHub; these tests hold the pieces that can be checked here.

# public_docs/ in dev; the export writes it at the public repo's root.
# The directories the spec bundles from (launcher.py and the spec sit at
# the root).
_SHIPPED_DIRS = ["python", "src", "dist_assets"]


def _tracked() -> set[str]:
    import subprocess
    return set(subprocess.run(["git", "ls-files"], cwd=_DEV, capture_output=True,
                              text=True, check=True).stdout.splitlines())


def _published(rel: str) -> bool:
    """Tracked, and not dropped by public_exclude.txt. In the public repo
    (no export_public.py) every tracked file is already published."""
    if rel not in _tracked():
        return False
    if not (_DEV / "export_public.py").exists():
        return True
    import sys
    sys.path.insert(0, str(_DEV))
    import export_public
    return not export_public.is_excluded(rel, export_public.load_excludes())


def _workflow(name: str = "release.yml") -> dict:
    import yaml
    path = _DEV / "public_docs" / ".github" / "workflows" / name
    if not path.is_file():
        path = _DEV / ".github" / "workflows" / name   # the public repository's own layout
    assert path.is_file(), f"{name} is missing"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_every_windows_build_input_is_published():
    """Catches: a file the Windows build needs missing from the public
    source GitHub builds from — untracked, or dropped by
    public_exclude.txt. Each is load-bearing: the .bat is the entry
    point, the spec the recipe, launcher.py the program, the
    requirements files the dependency list, the .ico what the spec's
    Windows branch points at."""
    if not (_DEV / ".git").exists():
        pytest.skip("not a git checkout")
    for rel in ("build_windows.bat", "pyinstaller_corpus.spec", "launcher.py",
                "requirements.txt", "requirements-build.txt",
                "dist_assets/Corpus.ico", "python/_version.py",
                "python/server.py", "src/index.html"):
        assert _published(rel), f"not in the public source: {rel}"


def _pdfjs_runtime_files() -> list[str]:
    """Every pdf.js file the viewer loads by URL, read from the viewer's
    own source rather than listed by hand, so a new module script or a
    moved worker is picked up without editing this test."""
    import re
    web = _DEV / "src" / "vendor" / "pdfjs" / "web"
    html = (web / "viewer.html").read_text(encoding="utf-8")
    urls = re.findall(r'<script src="([^"]+)" type="module"', html)
    mjs = (web / "viewer.mjs").read_text(encoding="utf-8")
    worker = re.search(r'workerSrc: \{\s*value: "([^"]+)"', mjs)
    assert urls and worker, "viewer.html / viewer.mjs layout changed; update the parser"
    urls.append(worker.group(1))
    return [(web / u).resolve().relative_to(_DEV).as_posix() for u in urls]


def test_every_pdf_viewer_module_is_published():
    """Catches: pdf.js left out of the source a release is built from.

    An unanchored `build/` (in .gitignore and in the old Windows zip's
    prune set) dropped `src/vendor/pdfjs/build/`, so v0.2.0–v0.4.1 built
    an app whose viewer reported `pdf.mjs: HTTP 404` (seen on Windows,
    2026-10-15)."""
    if not (_DEV / ".git").exists():
        pytest.skip("not a git checkout")
    needed = _pdfjs_runtime_files()
    assert "src/vendor/pdfjs/build/pdf.mjs" in needed      # parser sanity
    for rel in needed:
        assert _published(rel), f"not in the public source: {rel}"


def test_no_runtime_source_is_git_ignored():
    """Catches: a .gitignore pattern that swallows shipped source.

    The same unanchored `build/` in .gitignore kept pdf.mjs out of git,
    so no release tag could rebuild the app it named. Caches and OS
    junk are the only files under the shipped directories git may
    ignore."""
    import subprocess
    if shutil.which("git") is None or not (_DEV / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard",
         *_SHIPPED_DIRS],
        cwd=_DEV, capture_output=True, text=True, check=True).stdout.split("\n")
    junk = ("__pycache__/", ".DS_Store", ".pyc")
    ignored = [f for f in out if f and not any(j in f for j in junk)]
    assert not ignored, f"git ignores shipped source: {ignored[:10]}"


def _builds():
    wf = _workflow()
    return wf, wf["jobs"]["build"], [s.get("run", "") for s in wf["jobs"]["build"]["steps"]]


def test_the_release_starts_on_a_version_tag_and_builds_both_systems():
    """Catches a release that starts on every push, or builds only one system."""
    wf, build, _ = _builds()
    on = wf.get("on", wf.get(True))          # YAML 1.1 reads a bare `on` as True
    assert on == {"push": {"tags": ["v*"]}}
    assert sorted(build["strategy"]["matrix"]["os"]) == ["macos-latest", "windows-latest"]


def test_the_release_publishes_only_after_both_builds_and_never_by_a_called_workflow():
    """Catches a publish step that runs when a build failed, and a called workflow with its own
    permissions (it could not attach files to the release once)."""
    wf, _, _ = _builds()
    assert wf["jobs"]["publish"]["needs"] == ["draft", "build"]
    assert "if" not in wf["jobs"]["publish"]
    assert wf["permissions"] == {"contents": "write"}
    assert not any("uses" in job and "steps" not in job for job in wf["jobs"].values())


def test_the_release_tests_builds_checks_and_packs_in_that_order():
    """Catches skipping the suite or the built app's own check before a file is attached."""
    _, _, runs = _builds()
    text = "\n".join(runs)
    order = [text.index(k) for k in ("pytest", "PyInstaller", "release_steps.py check-built",
                                     "release_steps.py pack", "gh release upload")]
    assert order == sorted(order)
    assert "--clobber" in text and "dist/release/Corpus-v*" in text


def test_the_trial_is_never_started_by_an_ordinary_push():
    """Catches the slow trial running on every test push."""
    on = _workflow("trial.yml").get("on") or _workflow("trial.yml").get(True)
    assert set(on) == {"workflow_dispatch", "push"} and on["push"]["branches"] == ["dev-trial"]


def test_the_release_files_have_the_names_and_layout_the_updater_unpacks(tmp_path):
    """Catches a pack step whose zip the app's own updater would refuse (layout), or a checksum line it
    cannot read (encoding, two spaces)."""
    import sys
    sys.path.insert(0, str(_DEV / "scripts"))
    import release_steps
    import release_install, release_update, app_platform
    folder = tmp_path / "Corpus"
    (folder / "_internal" / "lib").mkdir(parents=True)
    (folder / "Corpus.exe").write_bytes(b"x")
    (folder / "_internal" / "lib" / "a.dll").write_bytes(b"y")
    archive = tmp_path / "Corpus-v1.0.0-windows.zip"
    release_steps.zip_windows_folder(folder, archive)
    import zipfile
    assert sorted(zipfile.ZipFile(archive).namelist()) == ["Corpus/Corpus.exe", "Corpus/_internal/lib/a.dll"]
    line = release_steps.write_checksum(archive).read_bytes()
    assert line == f"{release_update.sha256_of(archive)}  {archive.name}\n".encode("utf-8")
    assert release_update.parse_checksum(line.decode("utf-8"), archive.name)
    (folder / "extra.txt").write_text("no")
    with pytest.raises(release_steps.Stop):
        release_steps.zip_windows_folder(folder, tmp_path / "again.zip")


def test_batch_file_uses_the_shipped_requirements_not_a_hardcoded_list():
    """Catches: the .bat pinning its own dependency list.

    A second copy of the dependency set drifts from requirements.txt
    silently, and the Windows build would install the wrong versions."""
    bat = (_DEV / "build_windows.bat").read_text(encoding="utf-8")
    assert "-r requirements.txt" in bat
    assert "-r requirements-build.txt" in bat
