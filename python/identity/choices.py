"""The person's answers to "possibly the same": `<library>/entity_aliases.json`.

    {"v": 1, "answers": [{"id", "kind", "choice": "same"|"different", "at",
                          "sides": [side, side]}]}
    side = {"key", "name", "ids": {...}, "papers": [{"doi" | "slug" + "title", "position"?}]}

Each side keeps the ids and papers behind it, not only its key: keys can
be remade later, and an answer must never land on someone else. A side is
found again by its key when the entry there still shares an id or a paper
with it, else by an id, else by a paper plus the same name; when that is
unclear the answer is kept in the file but not applied.

Only a missing file means "no answers". A file that can't be read, is
damaged, or was written by a newer version applies nothing and is never
saved over (the person is told). Saving re-reads the file under a lock,
keeps fields it doesn't know and writes through `safe_write`.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone

from safe_write import write_json

FILE_NAME = "entity_aliases.json"
VERSION = 1
KINDS = ("authors", "institutions", "journals")
_LOCK = threading.Lock()


class ChoicesUnavailable(RuntimeError):
    """The answers file exists but can't be used; nothing may be saved."""


def _path():
    from _paths import corpus_root
    return corpus_root() / FILE_NAME


def stamp():
    """(mtime_ns, size) of the answers file, or None when there is none."""
    try:
        st = _path().stat()
    except (OSError, RuntimeError):
        return None
    return (st.st_mtime_ns, st.st_size)


def _read() -> dict:
    """{"state": "ok"|"damaged"|"newer"|"unreadable", "data": dict}."""
    try:
        p = _path()
    except RuntimeError:
        return {"state": "ok", "data": {"v": VERSION, "answers": []}}
    if not p.exists():
        return {"state": "ok", "data": {"v": VERSION, "answers": []}}
    try:
        raw = p.read_bytes()
    except OSError:
        return {"state": "unreadable", "data": {}}
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:                  # also text that is not UTF-8
        return {"state": "damaged", "data": {}}
    if not isinstance(data, dict) or not isinstance(data.get("answers", []), list):
        return {"state": "damaged", "data": {}}
    if not isinstance(data.get("v"), int) or data["v"] > VERSION:
        return {"state": "newer", "data": {}}
    data.setdefault("answers", [])
    return {"state": "ok", "data": data}


def load() -> dict:
    return _read()


def _write(data: dict) -> None:
    write_json(_path(), data)


def side_of(rec: dict, kind: str) -> dict:
    """What an answer keeps about one entry."""
    if kind == "authors":
        ids_ = {k: rec.get(k) for k in ("orcid", "openalex_id", "ss_id") if rec.get(k)}
        name = ", ".join(x for x in (rec.get("family"), rec.get("given")) if x)
    elif kind == "institutions":
        ids_ = {"ror": rec["ror"]} if rec.get("ror") else {}
        name = rec.get("name", "")
    else:
        ids_ = {"issns": list(rec.get("issns") or [])} if rec.get("issns") else {}
        name = rec.get("name", "")
    papers = []
    for p in rec.get("papers") or []:
        # A name alone can pass to another paper; the title tells them apart.
        ref = {"doi": p["doi"]} if p.get("doi") and p["doi"] != "unknown" else \
            {"slug": p.get("slug"), "title": p.get("title") or ""}
        if p.get("position"):
            ref["position"] = p["position"]
        papers.append(ref)
    return {"key": rec["key"], "name": name, "ids": ids_, "papers": papers}


def add(kind: str, choice: str, rec_a: dict, rec_b: dict) -> str:
    """Save one answer; returns its id. Raises ChoicesUnavailable."""
    if kind not in KINDS or choice not in ("same", "different"):
        raise ValueError("bad answer")
    with _LOCK:
        got = _read()
        if got["state"] != "ok":
            raise ChoicesUnavailable(got["state"])
        data = got["data"]
        aid = uuid.uuid4().hex[:12]
        data["v"] = VERSION
        data["answers"].append({
            "id": aid, "kind": kind, "choice": choice,
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sides": [side_of(rec_a, kind), side_of(rec_b, kind)],
        })
        _write(data)
        return aid


def remove(answer_id: str) -> bool:
    """Undo one answer. Raises ChoicesUnavailable."""
    with _LOCK:
        got = _read()
        if got["state"] != "ok":
            raise ChoicesUnavailable(got["state"])
        data = got["data"]
        before = len(data["answers"])
        data["answers"] = [a for a in data["answers"] if not (isinstance(a, dict) and a.get("id") == answer_id)]
        if len(data["answers"]) == before:
            return False
        _write(data)
        return True


# ---------- Applying answers to a built index ------------------------

def _shares_paper(rec, side) -> bool:
    """Is one of the side's papers among the entry's? By DOI, else by title,
    else (answers saved without titles) by name."""
    have = {(k, p.get(k)) for p in rec.get("papers") or [] for k in ("doi", "title", "slug")
            if p.get(k) and p[k] != "unknown"}
    for p in side.get("papers") or []:
        kind = "doi" if p.get("doi") else "title" if p.get("title") not in (None, "", "unknown") else "slug"
        if (kind, p.get(kind)) in have:
            return True
    return False


def _usable(ans) -> bool:
    """An entry damaged by hand is skipped, never a reason to fail."""
    sides = ans.get("sides") if isinstance(ans, dict) else None
    return (isinstance(sides, list) and len(sides) == 2 and ans.get("kind") in KINDS
            and all(isinstance(s, dict) and isinstance(s.get("ids") or {}, dict)
                    and isinstance(s.get("papers") or [], list)
                    and all(isinstance(p, dict) for p in s.get("papers") or []) for s in sides))


def _ids_match(rec, side, kind) -> bool:
    ids_ = side.get("ids") or {}
    if kind == "authors":
        return any(ids_.get(k) and rec.get(k) == ids_[k] for k in ("orcid", "openalex_id", "ss_id"))
    if kind == "institutions":
        return bool(ids_.get("ror") and rec.get("ror") == ids_["ror"])
    return bool(set(ids_.get("issns") or []) & set(rec.get("issns") or []))


def _name_of(rec, kind):
    if kind == "authors":
        return ", ".join(x for x in (rec.get("family"), rec.get("given")) if x)
    return rec.get("name", "")


def find(recs: dict, side: dict, kind: str):
    """The current entry for one side of an answer, or None when unclear."""
    rec = recs.get(side.get("key"))
    if rec is not None and (_ids_match(rec, side, kind) or _shares_paper(rec, side)):
        return rec["key"]
    by_id = [k for k, r in recs.items() if _ids_match(r, side, kind)]
    if len(by_id) == 1:
        return by_id[0]
    if by_id:
        return None
    by_paper = [k for k, r in recs.items() if _shares_paper(r, side) and _name_of(r, kind) == side.get("name")]
    return by_paper[0] if len(by_paper) == 1 else None


def _merge_into(a: dict, b: dict) -> None:
    for k, v in b.items():
        if k in ("key", "possibly_same", "joined_by_you", "kept_apart"):
            continue
        cur = a.get(k)
        if k == "papers":
            have = {p["slug"] for p in cur}
            cur.extend(p for p in v if p["slug"] not in have)
        elif k in ("institutions", "authors"):
            have = {x.get("key") for x in cur}
            for x in v:
                if x.get("key") not in have:
                    cur.append(x)
        elif isinstance(cur, dict) and isinstance(v, dict):
            for kk, n in v.items():
                cur[kk] = cur.get(kk, 0) + n if isinstance(n, int) else cur.get(kk, n)
        elif isinstance(cur, set):
            cur |= set(v)
        elif isinstance(cur, list):
            cur.extend(x for x in v if x not in cur)
        elif isinstance(v, int) and isinstance(cur, int):
            a[k] = max(cur, v)
        elif not cur and v:
            a[k] = v
    for n in (b.get("aliases") or []) + [b["key"]]:
        if n not in a["aliases"]:
            a["aliases"].append(n)


def apply(idx: dict, answers: dict) -> None:
    """Join "same" answers and drop "different" suggestions, in order."""
    idx.setdefault("joined", {k: {} for k in KINDS})
    if answers.get("state") != "ok":
        idx["answers_state"] = answers.get("state")
        return
    idx["answers_state"] = "ok"
    for ans in answers["data"].get("answers") or []:
        if not _usable(ans):
            continue
        kind, sides = ans["kind"], ans["sides"]
        recs = idx[kind]
        try:
            ka, kb = find(recs, sides[0], kind), find(recs, sides[1], kind)
        except TypeError:               # a value of the wrong type inside a side
            continue
        if not ka or not kb or ka == kb:
            continue
        a, b = recs[ka], recs[kb]
        if ans.get("choice") == "different":
            a["possibly_same"] = [k for k in a["possibly_same"] if k != kb]
            b["possibly_same"] = [k for k in b["possibly_same"] if k != ka]
            a.setdefault("kept_apart", []).append({"id": ans.get("id"), "key": kb, "name": _name_of(b, kind)})
            b.setdefault("kept_apart", []).append({"id": ans.get("id"), "key": ka, "name": _name_of(a, kind)})
            continue
        if ans.get("choice") != "same":
            continue
        _merge_into(a, b)
        a["possibly_same"] = [k for k in set(a["possibly_same"]) | set(b["possibly_same"]) if k not in (ka, kb)]
        a.setdefault("joined_by_you", []).append({"id": ans.get("id"), "key": kb, "name": _name_of(b, kind)})
        del recs[kb]
        idx["joined"][kind][kb] = ka
        for other in recs.values():
            if kb in other.get("possibly_same", []):
                other["possibly_same"] = [ka if k == kb else k for k in other["possibly_same"]]
        for old, ks in idx["aliases"][kind].items():
            if kb in ks:
                ks.discard(kb)
                ks.add(ka)
        idx["aliases"][kind].setdefault(kb, set()).add(ka)
