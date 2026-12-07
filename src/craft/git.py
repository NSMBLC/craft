"""Git, as CRAFT uses it: commits of its own paths, annotated `craft/` tags carrying a JSON message, ancestry,
file contents at a revision, and the protected remote.

Every call runs in the programme root, so pathspecs and `rev:./path` are relative to it.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .util import CraftError

TAG_PREFIX = "craft/"


def run(root: Path, *args: str, check: bool = True, input: str | None = None) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, input=input, timeout=120)
    except FileNotFoundError:
        raise CraftError("git is not installed; CRAFT needs git") from None
    except subprocess.TimeoutExpired:
        raise CraftError(f"git {' '.join(args[:2])} timed out") from None
    if check and proc.returncode != 0:
        raise CraftError(f"git {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()[:400]}")
    return proc


def out(root: Path, *args: str) -> str:
    return run(root, *args).stdout.strip()


def is_repo(path: Path) -> bool:
    try:
        return run(path, "rev-parse", "--is-inside-work-tree", check=False).stdout.strip() == "true"
    except CraftError:
        return False


def has_commits(root: Path) -> bool:
    return run(root, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode == 0


def head(root: Path) -> str:
    return out(root, "rev-parse", "HEAD")


def resolve(root: Path, rev: str) -> str | None:
    p = run(root, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}", check=False)
    return p.stdout.strip() or None if p.returncode == 0 else None


def is_ancestor(root: Path, older: str, newer: str) -> bool:
    """True when `older` is `newer` or one of its ancestors."""
    return run(root, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def show(root: Path, rev: str, rel: str) -> str | None:
    """A file's text at `rev`, or None when it did not exist there. `rel` is relative to the programme root."""
    p = run(root, "show", f"{rev}:./{rel}", check=False)
    return p.stdout if p.returncode == 0 else None


def dirty(root: Path, *paths: str) -> list[str]:
    """Uncommitted changes (modified, staged, untracked; ignored files excluded) under `paths`, or anywhere."""
    args = ["status", "--porcelain=v1", "-z", "--untracked-files=all"]
    if paths:
        args += ["--", *paths]
    raw = run(root, *args).stdout
    entries = [e for e in raw.split("\0") if e]
    files, skip = [], False
    for e in entries:
        if skip:  # the second path of a rename
            skip = False
            continue
        if e[:1] in ("R", "C"):
            skip = True
        files.append(e[3:])
    return files


def first_commit_of(root: Path, rel: str) -> str | None:
    """The oldest commit that added `rel` (its first appearance in history), or None when it is not committed."""
    p = run(root, "log", "--format=%H", "--diff-filter=A", "--", rel, check=False)
    shas = [s for s in p.stdout.split() if s]
    return shas[-1] if shas else None


def last_commit_of(root: Path, rel: str) -> str | None:
    p = run(root, "log", "-1", "--format=%H", "--", rel, check=False)
    return p.stdout.strip() or None


def changed_between(root: Path, a: str, b: str, *pathspec: str) -> list[str]:
    args = ["diff", "--name-only", a, b]
    if pathspec:
        args += ["--", *pathspec]
    return [x for x in run(root, *args).stdout.splitlines() if x]


def commit(root: Path, paths: list[str], message: str) -> str:
    """Commit exactly `paths` (added, changed or removed), never anything else the researcher has staged."""
    run(root, "add", "-A", "--", *paths)
    staged = run(root, "diff", "--cached", "--name-only", "--", *paths).stdout.strip()
    if staged:
        run(root, "commit", "-q", "--no-verify", "-m", message, "--", *paths)
    elif not has_commits(root):
        run(root, "commit", "-q", "--no-verify", "--allow-empty", "-m", message)
    return head(root)


# ------------------------------------------------------------------ tags

@dataclass
class Tag:
    name: str
    commit: str
    data: dict

    @property
    def n(self) -> int:
        """The trailing number in `.../reg-3`, `.../review-2`; 0 when there is none."""
        tail = self.name.rsplit("-", 1)[-1]
        return int(tail) if tail.isdigit() else 0


def make_tag(root: Path, name: str, data: dict, rev: str = "HEAD") -> Tag:
    if not name.startswith(TAG_PREFIX):
        raise CraftError(f"internal: tag {name} is outside {TAG_PREFIX}")
    msg = json.dumps(data, sort_keys=True, ensure_ascii=False)
    run(root, "tag", "-a", name, "-m", msg, rev)
    return Tag(name, resolve(root, name) or "", data)


def tags(root: Path, prefix: str = TAG_PREFIX) -> list[Tag]:
    """Annotated tags under `prefix`, in creation order. A tag whose message is not CRAFT's JSON keeps data {}."""
    fmt = "%(refname:strip=2)%00%(*objectname)%00%(objectname)%00%(contents)%00%(creatordate:unix)%01"
    raw = run(root, "for-each-ref", f"--format={fmt}", f"refs/tags/{prefix}").stdout
    found = []
    for rec in raw.split("\x01"):
        rec = rec.strip("\n")
        if not rec:
            continue
        name, peeled, obj, contents, when = (rec.split("\0") + [""] * 5)[:5]
        try:
            data = json.loads(contents.strip()) if contents.strip() else {}
        except ValueError:
            data = {}
        found.append((int(when or 0), _natural(name), Tag(name, peeled or obj, data if isinstance(data, dict) else {})))
    return [t for _, _, t in sorted(found, key=lambda x: (x[0], x[1]))]


def _natural(s: str) -> list:
    import re

    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def next_number(existing: list[Tag]) -> int:
    return max((t.n for t in existing), default=0) + 1


# ------------------------------------------------------------------ the protected remote

def default_remote(root: Path) -> str:
    """The remote the record goes to when craft.yaml names none: the current branch's upstream, else `origin`,
    else the only remote; "" when the repository has no remote (or several and none of these applies)."""
    branch = run(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).stdout.strip()
    if branch:
        up = run(root, "config", f"branch.{branch}.remote", check=False).stdout.strip()
        if up and up != ".":
            return up
    names = run(root, "remote", check=False).stdout.split()
    if "origin" in names:
        return "origin"
    return names[0] if len(names) == 1 else ""


def remote_url(root: Path, name: str) -> str | None:
    p = run(root, "remote", "get-url", name, check=False)
    return p.stdout.strip() or None if p.returncode == 0 else None


def remote_tags(root: Path, remote: str) -> dict[str, str] | None:
    """`craft/` tags on the remote, name -> peeled commit; None when the remote cannot be reached."""
    p = run(root, "ls-remote", "--tags", remote, f"refs/tags/{TAG_PREFIX}*", check=False)
    if p.returncode != 0:
        return None
    plain, peeled = {}, {}
    for line in p.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        name = ref.removeprefix("refs/tags/")
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        else:
            plain[name] = sha
    return {n: peeled.get(n, s) for n, s in plain.items()}


def push_tags(root: Path, remote: str, names: list[str]) -> str | None:
    """Push tags to the remote; returns the error text when it fails (offline, refused), else None."""
    names = list(dict.fromkeys(names))
    if not names:
        return None
    p = run(root, "push", "-q", remote, *[f"refs/tags/{n}:refs/tags/{n}" for n in names], check=False)
    return None if p.returncode == 0 else (p.stderr or p.stdout).strip()[:300]
