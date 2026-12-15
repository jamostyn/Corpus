"""Copying a paper's PDF out of the library — the file name and the copy.

Pure functions, no Flask: `export_api` decides who may ask and where the
folder comes from; this module only knows how to name the copy safely and
to put it there without ever leaving a half file or replacing another.

The library's PDF is only read. Highlights and notes live beside it
(highlights/<slug>.json, notes/) and are never written into the PDF, so the
copy is byte for byte the stored file.
"""
from __future__ import annotations

import os
import re
import shutil
import unicodedata
import uuid
from pathlib import Path

# Windows refuses these as a file name, with or without an extension.
_RESERVED = {"CON", "PRN", "AUX", "NUL",
             *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
# Mac allows 255 bytes in a name, Windows 260 characters in a whole path.
_MAX_NAME_BYTES = 200
_MAX_PATH_CHARS = 250
_EXT = ".pdf"


class ExportError(Exception):
    """The copy could not be made. `code` is for the page, `str()` for people."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _clean(text: str) -> str:
    """One piece of a name: no characters either system refuses, one space
    between words, no leading or trailing dots or spaces (Windows drops
    them silently, which would change the name under the person)."""
    text = unicodedata.normalize("NFC", str(text or ""))
    text = _BAD_CHARS.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text


def _surname(fm: dict, i: int) -> str:
    detailed = fm.get("authors_detailed") or []
    if i < len(detailed) and isinstance(detailed[i], dict):
        fam = str(detailed[i].get("family") or "").strip()
        if fam:
            return fam
    full = fm.get("authors_full") or []
    if i < len(full) and str(full[i]).strip():
        return str(full[i]).split()[0].rstrip(",")
    return ""


def _author_part(fm: dict) -> str:
    n = max(len(fm.get("authors_detailed") or []), len(fm.get("authors_full") or []))
    first = _surname(fm, 0)
    if not first:
        raw = str(fm.get("author") or "").strip()
        return raw.split(",", 1)[0].strip() if raw else ""
    if n >= 3:
        return f"{first} et al"
    second = _surname(fm, 1) if n == 2 else ""
    return f"{first} & {second}" if second else first


def _trim_bytes(text: str, limit: int) -> str:
    """`text` cut to at most `limit` UTF-8 bytes, never mid-character."""
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", "ignore").rstrip(" .-")


def export_file_name(fm: dict, slug: str, folder: Path | str = "") -> str:
    """`Author - Year - Title.pdf`, safe on Mac and Windows.

    Missing pieces are left out; with nothing at all the paper's slug is
    used. The title is shortened first, so the whole path (folder included)
    stays under Windows' limit and the name under Mac's."""
    author = _clean(_author_part(fm))
    year = _clean(str(fm.get("year") or ""))
    if year.lower() == "unknown":
        year = ""
    title = _clean(fm.get("title") or "")
    head = " - ".join(p for p in (author, year) if p)

    # Room left for the file name inside the whole path, leaving space for
    # the " (99)" a clash adds and the separator.
    room = min(_MAX_NAME_BYTES, _MAX_PATH_CHARS - len(str(folder)) - 1) - len(_EXT) - 5
    room = max(room, 40)
    base = " - ".join(p for p in (head, title) if p)
    base = _trim_bytes(base, room)
    base = _clean(base).rstrip(" .-") or _clean(slug) or "paper"
    if base.split(".")[0].upper() in _RESERVED:
        base = "_" + base
    return base + _EXT


def _claim(tmp: Path, final: Path) -> bool:
    """Give `tmp` the name `final` unless that name is taken. True if it
    worked. A hard link refuses to replace anything, on every system that
    has them; where the folder cannot (USB sticks formatted exFAT), fall back
    to a plain rename, which Windows also refuses to do over a file."""
    try:
        os.link(tmp, final)
    except FileExistsError:
        return False
    except OSError:
        if final.exists():
            return False
        try:
            os.rename(tmp, final)
        except FileExistsError:
            return False
        return True
    tmp.unlink(missing_ok=True)
    return True


def copy_pdf(source: Path, folder: Path | str, name: str) -> Path:
    """Copy `source` into `folder` as `name`, or `name (2)`, `name (3)`…
    when the name is taken. Returns the file made. Raises `ExportError`.

    The bytes go to a hidden temporary file in the same folder first and
    reach their real name only once complete and the right size, so a
    failure (disk full, drive pulled, sync client holding the file) leaves
    nothing under the real name and the temporary file is removed."""
    folder = Path(folder)
    if not source.is_file():
        raise ExportError("pdf_missing", "This paper has no PDF to export.")
    if not folder.is_dir():
        raise ExportError("folder_missing", "That folder is not there.")
    tmp = folder / f".corpus-export-{uuid.uuid4().hex[:10]}.part"
    try:
        try:
            with open(source, "rb") as src, open(tmp, "xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 256)
                dst.flush()
                os.fsync(dst.fileno())
        except PermissionError as e:
            raise ExportError("not_writable", "Corpus is not allowed to save in that folder.") from e
        except OSError as e:
            raise ExportError("copy_failed", f"The copy did not finish ({e.strerror or e}).") from e
        if tmp.stat().st_size != source.stat().st_size:
            raise ExportError("copy_failed", "The copy did not finish (wrong size).")
        stem = name[: -len(_EXT)] if name.lower().endswith(_EXT) else name
        for n in range(1, 1000):
            final = folder / (name if n == 1 else f"{stem} ({n}){_EXT}")
            try:
                if _claim(tmp, final):
                    return final
            except OSError as e:
                raise ExportError("copy_failed", f"The copy did not finish ({e.strerror or e}).") from e
        raise ExportError("copy_failed", "Too many files with that name in the folder.")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
