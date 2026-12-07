"""literature/sources.yaml: prior work as a conversation (Journey 2).

The agent writes it; the validator checks its fields exist and its full texts are on disk, and the referee
judges what each source claims, the closest prior work and the delta. Every review round keeps the exact
documents the referee saw (review/<H>/c<cycle>-round-<n>.prompt.md).
"""

from __future__ import annotations

from pathlib import Path

from ..util import read_yaml, sha256_file
from .common import Validation, nonempty

USED_FIELDS = ("claims", "method", "relation", "does_not_cover")
# used: full text read (may back claims); abstract-only: consulted and citable for context, never backs a
# claim; rejected: consulted and set aside as not relevant.
STATUSES = ("used", "abstract-only", "rejected")
RELATIONS = {"supports", "conflicts", "orthogonal", "mixed"}

def load_sources(path: Path) -> dict:
    data = read_yaml(path, {}) or {}
    data.setdefault("sources", [])
    data.setdefault("closest_prior_work", None)
    data.setdefault("delta", "")
    return data


def resolve_fulltext(ft: str, root: Path | None) -> Path:
    p = Path(ft)
    return p if p.is_absolute() or root is None else root / p


def validate_literature(path: Path, root: Path | None = None) -> Validation:
    v = Validation("literature/sources.yaml")
    if not path.exists():
        v.error("sources.yaml", "missing — write one entry per source consulted under `sources:` (key, title, status: used | abstract-only | rejected)")
        for f in unrecorded_files(path.parent, {"sources": []}):
            v.warn(f"literature/{f}", "a file in literature/ that no source records")
        return v
    data = load_sources(path)
    used = [s for s in data["sources"] if s.get("status") == "used"]
    for s in data["sources"]:
        key = s.get("key", "?")
        if s.get("status") == "used":
            ft = s.get("fulltext")
            if not ft or not (resolve_fulltext(ft, root).exists() or Path(ft).exists()):
                v.error(f"{key}.fulltext", "used source whose full text is not on disk; record it as abstract-only with a reason")
            for f in USED_FIELDS:
                if not nonempty(s.get(f)):
                    v.error(f"{key}.{f}", "missing (what it claims / how / supports-or-conflicts / what it does NOT cover)")
            if s.get("relation") and s["relation"] not in RELATIONS:
                v.error(f"{key}.relation", f"must be one of {sorted(RELATIONS)}")
        elif s.get("status") in ("abstract-only", "rejected"):
            if not nonempty(s.get("reason")):
                v.error(f"{key}.reason", f"{s['status']} source needs a one-line reason")
        else:
            v.error(f"{key}.status", f"must be one of {', '.join(STATUSES)}")
    for f in unrecorded_files(path.parent, data):
        v.warn(f"literature/{f}", "a file in literature/ that no source records: give it an entry in sources.yaml "
                                  "(`fulltext:` it if read in full, else abstract-only with a reason) or remove it")
    if used:
        cpw = data.get("closest_prior_work")
        if not cpw:
            v.error("closest_prior_work", "name the single closest prior work")
        elif cpw not in {s.get("key") for s in used}:
            v.error("closest_prior_work", f"'{cpw}' is not a used source")
        if not nonempty(data.get("delta")):
            v.error("delta", "one paragraph stating exactly what this investigation adds beyond the closest prior work")
    else:
        v.warn("sources", "no used sources yet")
    return v


_LIT_OWN = {"sources.yaml", "map.md"}


def unrecorded_files(lit_dir: Path, data: dict) -> list[str]:
    """Files under literature/ that no source's full text points at (by name or by contents)."""
    names = {Path(str(s.get("fulltext"))).name for s in data["sources"] if s.get("fulltext")}
    hashes = {s.get("fulltext_sha256") for s in data["sources"] if s.get("fulltext_sha256")}
    out = []
    for f in sorted(lit_dir.rglob("*")) if lit_dir.exists() else []:
        rel = f.relative_to(lit_dir).as_posix()
        if not f.is_file() or rel in _LIT_OWN or any(part.startswith(".") for part in f.relative_to(lit_dir).parts):
            continue
        if f.name not in names and sha256_file(f) not in hashes:
            out.append(rel)
    return out
