"""Is the paper a window shows still the paper under that name?

Papers of one author and year are numbered (`roe-2025`, `roe-2025-1`), and a
delete moves the later ones down, so a name can pass to another paper while
a window still shows the first one. The page gets each paper's id with the
paper and sends it back with every save that names the paper; a save meant
for another paper is refused.

The id is the PDF's size and time of last change: both stay the same when
the file is renamed, by Corpus or by anything else, and nothing has to be
stored. (Not the file system's own file number: some network drives give a
new one each time.) A paper without a PDF goes by its summary, whose id
changes when it is edited; the window then has to be reopened, no more.

No Flask here; `_api_common.same_paper_or_refuse` reads the request.
"""
from __future__ import annotations

from pathlib import Path

from _paths import papers_dir, summaries_dir


def _stamp(kind: str, path: Path) -> str:
    try:
        st = path.stat()
    except OSError:
        return ""
    return f"{kind}{st.st_size:x}-{st.st_mtime_ns:x}"


def id_of(slug: str) -> str:
    """"" when there is no such paper."""
    return _stamp("p", papers_dir() / f"{slug}.pdf") or _stamp("s", summaries_dir() / f"{slug}.md")


def slug_of(paper_id: str) -> str | None:
    """The name the paper goes by now, or None once it is gone. Reads a
    folder, so only for the words of a refusal."""
    for folder, kind in ((papers_dir(), "p"), (summaries_dir(), "s")):
        if paper_id.startswith(kind):
            for p in folder.iterdir():
                if p.suffix in (".pdf", ".md") and _stamp(kind, p) == paper_id:
                    return p.stem
    return None
