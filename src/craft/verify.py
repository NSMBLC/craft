"""Holds and disclosures, computed from git each time they are asked for.

A *hold* is a record CRAFT made that no longer stands: a `craft/` tag whose commit left this branch's history, a
tag deleted or moved against the protected remote, a filed verdict or a review round edited afterwards. Work stops
until the researcher looks and types `/craft-resolve`, which names what they accepted.

A *disclosure* is a deviation that is allowed and shown wherever the result is shown: criteria edited after
registration, several runs for one criterion, code or data changed between runs, the lock file changed since
registration, evidence never judged.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import git, registry
from .record import InvRecord, tag_base

EXCLUDE_RECORD = (":(exclude)investigations", ":(exclude)archive", ":(exclude)memory", ":(exclude)craft.yaml",
                  ":(exclude).claude", ":(exclude)CLAUDE.md")


@dataclass
class Check:
    holds: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)     # not holds: an unreachable remote, unpushed tags
    unpushed: list[str] = field(default_factory=list)


def remote_name(r_or_prog) -> str:
    """The protected remote: `remote:` in craft.yaml when set (only needed with several remotes), else the
    branch's upstream, `origin`, or the only remote."""
    prog = getattr(r_or_prog, "prog", r_or_prog)
    return str(prog.config.get("remote") or "").strip() or git.default_remote(prog.root)


def accepted(r: InvRecord) -> set[str]:
    out: set[str] = set()
    for t in r.tags_under("resolve-"):
        out |= set(t.data.get("accepted") or [])
    return out


def check(r: InvRecord, remote: bool = True) -> Check:
    """Every hold on one investigation, and what is not yet on the protected remote."""
    c = Check()
    root = r.root
    mine = r.tags_under("")
    if not git.has_commits(root):
        return c
    head = git.head(root)
    for t in mine:
        if not git.is_ancestor(root, t.commit, head):
            c.holds.append(f"{t.name} records commit {t.commit[:10]}, which is not in the history of HEAD "
                           "(history rewritten, or another branch checked out)")
    for v in r.verdicts:
        then = git.show(root, v.tag.name, r.filed(v.file))
        now_path = r.inv.root / v.file
        now = now_path.read_text(encoding="utf-8") if now_path.exists() else None
        if now is None:
            c.holds.append(f"verdict file {v.file} ({v.tag.name}) is missing")
        elif then is not None and now != then:
            c.holds.append(f"verdict file {v.file} was edited after it was filed ({v.tag.name})")
        ev = str(v.tag.data.get("evidence") or "")
        if ev:
            cited = git.show(root, v.tag.name, r.filed(ev))
            ev_path = r.inv.root / ev
            if cited is not None and (not ev_path.exists() or ev_path.read_text(encoding="utf-8") != cited):
                c.holds.append(f"evidence {ev} changed after {v.tag.name} cited it")
        for inp in v.tag.data.get("inputs") or []:
            cited = git.show(root, v.tag.name, r.filed(inp))
            ip = r.inv.root / inp
            if cited is not None and (not ip.exists() or ip.read_text(encoding="utf-8") != cited):
                c.holds.append(f"{v.file} was judged from {inp}, which changed after {v.tag.name}")
    for hid, rec in r.hyps.items():
        for rnd in rec.rounds_all:
            rel = f"review/{hid}/c{rnd.cycle}-round-{rnd.n}.json"
            then = git.show(root, rnd.tag.name, r.filed(rel))
            p = r.inv.root / rel
            if then is not None and (not p.exists() or p.read_text(encoding="utf-8") != then):
                c.holds.append(f"review round {rel} was changed after the referee wrote it ({rnd.tag.name})")
    name = remote_name(r)
    if not name:
        c.notes.append("the repository has no remote (or several, and craft.yaml names none as `remote:`), so rewritten "
                       "history cannot be detected")
    elif remote:
        theirs = git.remote_tags(root, name)
        if theirs is None:
            c.notes.append(f"the protected remote '{name}' could not be reached; history was checked locally only")
        else:
            base = tag_base(r.inv_id)
            local = {t.name: t.commit for t in mine}
            for n, sha in theirs.items():
                if not n.startswith(base):
                    continue
                if n not in local:
                    c.holds.append(f"{n} is on the protected remote but was deleted here")
                elif local[n] != sha:
                    c.holds.append(f"{n} points at {local[n][:10]} here but {sha[:10]} on the protected remote (moved)")
            c.unpushed = [n for n in local if n not in theirs]
            if c.unpushed:
                c.notes.append(f"{len(c.unpushed)} craft tag(s) not yet on the protected remote '{name}'")
    ok = accepted(r)
    c.holds = [h for h in c.holds if h not in ok]
    return c


def push(r: InvRecord, names: list[str] | None = None) -> str | None:
    """Push this investigation's tags (or `names`) to the protected remote. Returns a sentence when it failed."""
    name = remote_name(r)
    if not name:
        return None
    names = names if names is not None else [t.name for t in r.tags_under("")]
    err = git.push_tags(r.root, name, names)
    if err:
        return (f"could not push to the protected remote '{name}' ({err.splitlines()[0] if err else 'error'}); the "
                "tags are recorded locally and are pushed with the next CRAFT record")
    return None


# ------------------------------------------------------------------ disclosures

def code_changes(r: InvRecord, a: str, b: str) -> list[str]:
    """Files outside CRAFT's record (code, data) that differ between two commits."""
    if not a or not b or a == b:
        return []
    return git.changed_between(r.root, a, b, ".", *EXCLUDE_RECORD)


def lock_changes(r: InvRecord, a: str, b: str) -> list[str]:
    names = [str(x) for x in r.prog.config.get("lock_files") or []]
    if not a or not b or a == b or not names:
        return []
    return git.changed_between(r.root, a, b, *[f":(glob)**/{n}" for n in names])


def verdict_disclosures(r: InvRecord, criterion: str, run: str, base_tag: str, siblings: list[tuple[str, str]],
                        post_hoc_note: str | None = None, filed_before: list[str] | None = None) -> list[str]:
    """The deviations one verdict carries. `siblings` are (criterion, run commit) of the hypothesis's other verdicts."""
    out = []
    if post_hoc_note:
        out.append(post_hoc_note)
    if filed_before:
        out.append(f"{criterion} was filed {len(filed_before) + 1} times; earlier labels: {', '.join(filed_before)}")
    base = git.resolve(r.root, base_tag) if base_tag else None
    if base and run:
        locks = lock_changes(r, base, run)
        if locks:
            out.append(f"lock file(s) {', '.join(locks)} changed between {base_tag.rsplit('/', 1)[-1]} "
                       f"({base[:10]}) and the run behind {criterion} ({run[:10]})")
    for other, orun in siblings:
        files = code_changes(r, orun, run)
        if files:
            shown = ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
            out.append(f"code or data changed between the run behind {other} ({orun[:10]}) and the run behind "
                       f"{criterion} ({run[:10]}): {shown}")
    return out


def disclosures(r: InvRecord) -> dict[str, list[str]]:
    """Every deviation on the board: hypothesis id -> sentences; "" for the investigation."""
    out: dict[str, list[str]] = {}
    hyps = {h.id: h for h in registry.all_hypotheses(r)}
    for hid, h in hyps.items():
        if h.post_hoc and h.rec.reg:
            out.setdefault(hid, []).append(f"criteria changed after registration (`git diff {h.rec.reg.name} -- "
                                           f"{r.rel(f'hypotheses/{hid}.md')}`)")
    by_hyp: dict[str, list] = {}
    for v in r.verdicts:
        by_hyp.setdefault(v.criterion.split(":")[0] if not v.is_kill else "", []).append(v)
    for hid, vs in by_hyp.items():
        seen: list[tuple[str, str]] = []
        for v in sorted(vs, key=lambda x: x.tag.name):
            run = str(v.tag.data.get("run") or "")
            for d in verdict_disclosures(r, v.criterion, run, str(v.tag.data.get("base") or ""), seen,
                                         filed_before=v.earlier or None):
                if d not in out.get(hid, []):
                    out.setdefault(hid, []).append(d)
            seen.append((v.criterion, run))
    found = registry.unjudged_evidence(r)
    if found:
        out.setdefault("", []).append(f"evidence produced and not judged: {registry.unjudged_text(found)}")
    return out
