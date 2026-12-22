"""Reading, cleaning and writing a PDF's highlights — for papers AND
documents.

Split out of papers_api.py on 2026-09-25 when the Documents tab arrived.
A document's highlights and anchored notes are the same data as a
paper's, drawn by the same viewer, so they must be validated by the same
rules; two copies of the sanitizer would drift, and the viewer would then
save fields one endpoint keeps and the other drops.

The caller decides WHERE a list lives; this module only knows the shape.
"""
from __future__ import annotations

import json
from pathlib import Path

from library_lock import SaveRefused, writing
from safe_write import write_json


def parse_highlights(raw: bytes) -> dict | None:
    """The stored `{"highlights": [...]}`, or None when it can't be read.
    A file with nothing in it holds no highlights."""
    if not raw.strip():
        return {"highlights": []}
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("highlights", []), list):
        return None
    data.setdefault("highlights", [])
    return data


def _stored(path: Path) -> dict | None:
    try:
        return parse_highlights(path.read_bytes())
    except FileNotFoundError:
        return {"highlights": []}
    except OSError:
        return None


def load_highlights(path: Path) -> dict:
    """`{"highlights": [...]}` from `path`. A file that can't be read must
    not stop the PDF from opening: it gives an empty list and
    `"unreadable": true`, and nothing is saved over it."""
    data = _stored(path)
    if data is None:
        return {"highlights": [], "unreadable": True}
    return data


def clean_highlights(hls: list) -> list[dict]:
    """Drop empty entries and coerce every field's type.

    This is the only check between a page and the disk."""
    clean: list[dict] = []
    for h in hls:
        if not isinstance(h, dict):
            continue
        rects = h.get("rects") or []
        if not isinstance(rects, list) or not rects:
            continue
        entry = {
            "id":         str(h.get("id") or "").strip() or f"h_{len(clean)}",
            "page":       int(h.get("page") or 1),
            "color":      str(h.get("color") or "#FFEB3B").strip(),
            "text":       str(h.get("text") or "").strip(),
            "rects":      [{"x": float(r.get("x", 0)),
                            "y": float(r.get("y", 0)),
                            "width":  float(r.get("width", 0)),
                            "height": float(r.get("height", 0))}
                           for r in rects if isinstance(r, dict)],
            "created_at": str(h.get("created_at") or "").strip(),
        }
        # Optional anchored note. `note: null / missing` = no note yet
        # (right-click "Create note" hasn't been used on this highlight).
        # Empty string = note exists but is currently blank. No length
        # cap, but coerced to string to keep JSON well-typed.
        if "note" in h and h.get("note") is not None:
            entry["note"] = str(h.get("note") or "")
        clean.append(entry)
    return clean


def save_posted(path: Path, data: dict, before=lambda: None) -> int:
    """Save what a page sent; how many highlights there are then. Either
    `changes` (new or changed ones) and `removed` (ids), which leave every
    other stored highlight alone: what Corpus's own pages send. Or
    `highlights`, the whole list; refused when it leaves out a stored one,
    because its sender (a page from before `changes`) may never have had it:
    only `removed` takes one away. ValueError when a list is missing or
    something else.
    `before` runs inside the lock, ahead of the write."""
    whole = "changes" not in data
    if not isinstance(data.get("highlights") if whole else data["changes"], list) or \
            not isinstance(data.get("removed", []), list):
        raise ValueError("highlights must be a list")
    clean, removed = clean_highlights(data["highlights" if whole else "changes"]), {str(i) for i in data.get("removed", [])}
    with writing():
        before()
        stored = _stored(path)
        if stored is None:
            raise SaveRefused("highlights_unreadable",
                              f"The saved highlights file ({path.parent.name}/{path.name}) can't be read, so it was "
                              "left as it is and this change was not saved. Move or repair that file, then open the PDF again.")
        kept = [(h, h.get("id") if isinstance(h, dict) else None) for h in stored["highlights"]]
        if whole and not {str(i) for _, i in kept} <= {h["id"] for h in clean}:
            raise SaveRefused("highlights_left_out",
                              "This window does not have all of this PDF's saved highlights, so nothing was changed. "
                              "Open the PDF again to see them.")
        if not whole:
            new = {h["id"]: h for h in clean}
            clean = [new.pop(i, h) for h, i in kept if i not in removed] + list(new.values())
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {"highlights": clean})
    return len(clean)
