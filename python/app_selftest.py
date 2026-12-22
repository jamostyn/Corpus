"""``--self-test``: a headless check that a built app is whole.

Run by the release build on every new app, and by the updater on a new version before and after it
replaces the old one (release_install.self_test). Exit code 0 = passed. With a file name, the result is
written there: ``OK <version>``, or what is wrong.

It opens no window, uses no network, and never sees the person's data: the home folder, the settings
and the library are made-up ones in a temporary folder, and saved API keys are not asked for (a Mac
would put up a password window).
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path


def _close_the_outside(scratch: Path) -> None:
    """Before any app code is imported: it works out its folders from these."""
    import socket
    for name in [n for n in os.environ if n.startswith("CORPUS_")]:
        del os.environ[name]
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        os.environ[name] = str(scratch)
    os.environ["CORPUS_CONFIG_PATH"] = str(scratch / "settings" / "config.json")

    def refuse(*args, **kwargs):
        raise OSError("the self-test uses no network")
    socket.socket.connect = socket.socket.connect_ex = refuse
    socket.getaddrinfo = refuse


def checks(scratch: Path, every_window_part: bool) -> list[str]:
    """Run every check. -> what is wrong (empty when all pass)."""
    problems: list[str] = []

    def attempt(name, work):
        try:
            work()
        except Exception as exc:   # any failure is a finding, not a crash
            problems.append(f"{name}: {type(exc).__name__}: {exc}")

    def pages():
        import server   # first: it makes the extraction modules importable
        import config_api
        from _version import __version__
        config_api._get_secret = lambda name: None
        if getattr(sys, "frozen", False) and server.IS_DEV:
            raise RuntimeError("developer tools are inside")
        ask = server.app.test_client().get
        page = ask("/")
        files = re.findall(r'(?:src|href)="([\w./-]+\.(?:js|css))"', page.get_data(as_text=True))
        if page.status_code != 200 or len(files) < 10:
            raise RuntimeError("the page is missing")
        for name in [*files, "vendor/pdfjs/web/viewer.html", "vendor/pdfjs/build/pdf.mjs"]:
            if ask("/" + name).status_code != 200:
                raise RuntimeError(f"{name} is missing")
        if ask("/api/version").get_json() != {"version": __version__}:
            raise RuntimeError("the server gives another version")

    def library():
        import server
        import _paths
        _paths.set_corpus_root(scratch / "library")
        _paths.ensure_corpus_layout()
        for address in ("/api/config", "/api/papers", "/api/notes", "/api/projects", "/api/documents"):
            status = server.app.test_client().get(address).status_code
            if status != 200:
                raise RuntimeError(f"{address} answers {status}")

    def pdf():
        import extract_metadata  # noqa: F401
        import fitz
        with fitz.open() as made:
            made.new_page().insert_text((72, 72), "Corpus reads this")
            data = made.tobytes()
        with fitz.open(stream=data, filetype="pdf") as read:
            if "Corpus reads this" not in read[0].get_text():
                raise RuntimeError("a page's text can't be read")

    def window_parts():
        # Loaded, not used: nothing is drawn.
        import webview  # noqa: F401
        if sys.platform == "darwin":
            import AppKit  # noqa: F401
            import WebKit  # noqa: F401
        elif sys.platform == "win32" and every_window_part:
            # Only for the build: on a computer without .NET Corpus works in the browser
            # (window_fallback.py), and that must not stop it from being updated.
            import clr  # noqa: F401

    def key_store():
        if sys.platform == "darwin":
            import keyring.backends.macOS  # noqa: F401
        elif sys.platform == "win32":
            import keyring.backends.Windows  # noqa: F401

    def updating():
        import certificates
        import release_update  # noqa: F401
        if not certificates.verified_context().get_ca_certs():
            raise RuntimeError("no certificates to check services with")

    attempt("pages", pages)
    attempt("library", library)
    attempt("PDF reading", pdf)
    attempt("window parts", window_parts)
    attempt("key store", key_store)
    attempt("updating", updating)
    return problems


def run(argv: list[str], every_window_part: bool = False) -> int:
    from _version import __version__
    with tempfile.TemporaryDirectory(prefix="corpus-self-test-", ignore_cleanup_errors=True) as folder:
        _close_the_outside(Path(folder))
        problems = checks(Path(folder), every_window_part)
    text = "\n".join(problems) if problems else f"OK {__version__}"
    if argv:
        try:
            Path(argv[0]).write_text(text + "\n", encoding="utf-8")
        except OSError:
            return 1   # nobody could read the result
    if sys.stdout:   # None in a windowed Windows app
        print(text)
    return 1 if problems else 0
