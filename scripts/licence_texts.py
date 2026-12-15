"""Which licence texts travel inside the built app, worked out from what the build really bundles.

Used by `pyinstaller_corpus.spec` after PyInstaller has analysed the program, and by
`tests/test_licence_texts.py`. One source of truth: the packages PyInstaller packs (not a hand-kept list) are
mapped to their installed distributions, and each distribution's own licence files are copied in under
`licenses/<name>-<version>/`. A bundled package with no licence text stops the build (`check`).

What a package does not ship itself comes from `licenses/` in the project (`EXTRA_TEXTS`, `NATIVE_TEXTS`);
those files say where they came from.
"""
from __future__ import annotations

import re
import sys
import sysconfig
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXTS = ROOT / "licenses"
DEST = "licenses"

# A file in a distribution's metadata folder that is a licence text or a notice.
_TEXT_NAME = re.compile(r"^(licen[cs]e|copying|notice|authors)([.\-_].*)?$", re.I)

# Distributions that ship no licence file; the text is kept in the project (and says where it came from).
EXTRA_TEXTS = {"proxy-tools": "extra/proxy_tools.txt"}

# Native code inside the bundle: a file name pattern -> (label, text file under licenses/).
NATIVE_TEXTS = (
    (re.compile(r"libcrypto|libssl|_ssl\b|_hashlib", re.I), "OpenSSL", "native/openssl.txt"),
    (re.compile(r"libzstd|_zstd", re.I), "zstd", "native/zstd.txt"),
    (re.compile(r"liblzma|_lzma", re.I), "xz-liblzma", "native/xz.txt"),
    (re.compile(r"libmpdec|_decimal", re.I), "mpdecimal", "native/mpdecimal.txt"),
    (re.compile(r"WebView2", re.I), "Microsoft WebView2 SDK", "native/webview2.txt"),
)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def distribution_texts(dist: metadata.Distribution) -> list[Path]:
    """The licence files this distribution carries, from its own metadata folder."""
    found = []
    for entry in dist.files or []:
        parts = entry.parts
        if len(parts) < 2 or not parts[0].endswith(".dist-info"):
            continue
        inside = parts[1:]
        # `licenses/LICENSE`, `licenses/LICENSE.txt` or `LICENSE` beside METADATA; not a nested vendored tree.
        if (len(inside) == 1 or (len(inside) == 2 and inside[0] == "licenses")) and _TEXT_NAME.match(inside[-1]):
            found.append(Path(str(dist.locate_file(entry))))
    return [p for p in found if p.is_file()]


def _texts_with_fallback(dist: metadata.Distribution) -> list[Path]:
    found = distribution_texts(dist)
    name = _norm(dist.metadata["Name"])
    if not found and name in EXTRA_TEXTS:
        found = [TEXTS / EXTRA_TEXTS[name]]
    if not found and name.startswith("pyobjc-"):
        # One project, one MIT licence: the sibling packages carry it, some of the small ones do not.
        for other in metadata.distributions():
            other_name = _norm(other.metadata["Name"] or "")
            if other_name.startswith("pyobjc-") and other_name != name:
                found = distribution_texts(other)
                if found:
                    break
    return found


def python_text() -> Path | None:
    """Python's own licence: the interpreter's LICENSE.txt (in the library folder, or in the install folder on Windows), else the copy of the same text that
    typing_extensions ships (its LICENSE holds Python's full licence history)."""
    for own in (Path(sysconfig.get_paths()["stdlib"]) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt"):
        if own.is_file():
            return own
    try:
        found = distribution_texts(metadata.distribution("typing_extensions"))
    except metadata.PackageNotFoundError:
        return None
    return found[0] if found else None


def top_level_names(entries) -> set[str]:
    """First path part of each bundled file or module name (``pymupdf/libmupdf.dylib`` -> ``pymupdf``)."""
    names = set()
    for entry in entries:
        first = re.split(r"[/\\.]", str(entry[0]), maxsplit=1)[0]
        if first:
            names.add(first)
    return names


def bundled_distributions(entries) -> list[metadata.Distribution]:
    """The installed distributions that own anything PyInstaller bundled."""
    owners = metadata.packages_distributions()
    names: dict[str, metadata.Distribution] = {}
    for top in top_level_names(entries):
        for dist_name in owners.get(top, []):
            names[_norm(dist_name)] = metadata.distribution(dist_name)
    return [names[key] for key in sorted(names)]


def licence_files(entries) -> tuple[list[tuple[str, str]], list[str]]:
    """``(datas, missing)`` for everything the build bundles: PyInstaller ``(source, folder)`` pairs for the
    texts, and a plain-words list of bundled parts that have no text."""
    entries = list(entries)
    datas: list[tuple[str, str]] = []
    missing: list[str] = []
    for dist in bundled_distributions(entries):
        label = f"{dist.metadata['Name']}-{dist.version}"
        texts = _texts_with_fallback(dist)
        if not texts:
            missing.append(label)
        datas += [(str(p), f"{DEST}/{label}") for p in texts]
    python = python_text()
    if python:
        datas.append((str(python), f"{DEST}/Python"))
    else:
        missing.append(f"Python {sys.version_info.major}.{sys.version_info.minor}")
    seen = set()
    for entry in entries:
        for pattern, label, relative in NATIVE_TEXTS:
            if relative not in seen and pattern.search(str(entry[0])):
                seen.add(relative)
                datas.append((str(TEXTS / relative), f"{DEST}/{label}"))
    return datas, missing


def check(entries) -> list[tuple[str, str]]:
    """``licence_files`` that stops the build when a bundled part has no licence text."""
    datas, missing = licence_files(entries)
    absent = [src for src, _ in datas if not Path(src).is_file()]
    if missing or absent:
        raise SystemExit("Licence texts missing for the bundle: " + ", ".join(missing + absent))
    return datas


def runtime_closure(requirement_names) -> list[metadata.Distribution]:
    """The installed distributions behind the named requirements, with what they need on this system
    (extras and other systems' markers left out). For the test, which cannot run PyInstaller."""
    from packaging.requirements import Requirement
    found: dict[str, metadata.Distribution] = {}
    todo = [_norm(n) for n in requirement_names]
    while todo:
        name = todo.pop()
        if name in found:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        found[name] = dist
        for line in dist.requires or []:
            req = Requirement(line)
            if req.marker is None or req.marker.evaluate({"extra": ""}):
                todo.append(_norm(req.name))
    return [found[key] for key in sorted(found)]
