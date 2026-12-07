"""`craft migrate`: bring an investigation opened under CRAFT 0.5 onto the git record, once.

0.5 kept what happened in `state.json` (approvals, review rounds, the registered snapshot of each hypothesis,
verdicts, environment versions) and made record files read-only. 0.6 keeps the same facts as commits and
`craft/` tags. Migration writes them in that form:

1. the problem statement is tagged approved only if it is still the text the researcher approved (by hash);
   otherwise it waits for `/craft-approve` again;
2. review rounds are renamed to `c<cycle>-round-<n>.*` and tagged, and a registered hypothesis gets a
   registration tag on a commit that holds its recorded snapshot beside its clean round;
3. the current files follow in one commit (evidence included, so it comes after every registration), and each
   recorded verdict is tagged on it;
4. a `craft/<inv>/migrated` tag keeps the environment versions 0.5 approved and which verdicts ran under each,
   with the commit where `env.lock` and `state.json` last stood.

It is the researcher's command: the tags it writes are registrations and verdicts, made from a file the agent
could have edited, so only the researcher vouches for it. Archived investigations stay as they are.
"""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

from . import git, record
from .paths import Programme
from .util import CraftError, now_iso, sha256_file, split_frontmatter

_ROUND = re.compile(r"^round-(\d+)(.*)$")


def _writable(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            try:
                p.chmod(p.stat().st_mode | stat.S_IWUSR)
            except OSError:
                pass
    root.chmod(root.stat().st_mode | stat.S_IWUSR)


def _rename_rounds(hdir: Path, current_cycle: int) -> list[str]:
    """review/<H>/round-<n>.* -> c<current>-round-<n>.*, and review/<H>/cycle-<k>/X -> c<k>-X. Returns notes."""
    notes = []
    for f in sorted(p for p in hdir.iterdir() if p.is_file()):
        m = _ROUND.match(f.name)
        if m:
            f.rename(hdir / f"c{current_cycle}-round-{m.group(1)}{m.group(2)}")
    for d in sorted(p for p in hdir.iterdir() if p.is_dir() and p.name.startswith("cycle-")):
        k = d.name.removeprefix("cycle-")
        for f in sorted(d.iterdir()):
            m = _ROUND.match(f.name)
            dest = hdir / (f"c{k}-round-{m.group(1)}{m.group(2)}" if m else f"c{k}-{f.name}")
            f.rename(dest)
        d.rmdir()
        notes.append(f"review/{hdir.name}/{d.name}/ -> c{k}-*")
    return notes


def migrate(prog: Programme, via: str) -> str:
    root = prog.root
    if not git.is_repo(root):
        raise CraftError("migration needs the programme in a git repository; run `git init` and `craft init` first.")
    pending = [i for i in sorted(p.name for p in prog.investigations_dir.iterdir()
                                 if (p / "state.json").exists())] if prog.investigations_dir.exists() else []
    if not pending:
        raise CraftError("no investigation under investigations/ has a 0.5 state.json; nothing to migrate.")
    if len(pending) > 1:
        raise CraftError(f"{len(pending)} investigations are open ({', '.join(pending)}); 0.6 keeps one open at a time. "
                         "Close all but one with CRAFT 0.5 first, then migrate the one left.")
    inv_id = pending[0]
    inv_root = prog.investigation_dir(inv_id)
    rel_inv = f"investigations/{inv_id}"
    if git.tags(root, record.tag_base(inv_id)):
        raise CraftError(f"{inv_id} already has craft/ tags; it is migrated.")
    outside = [p for p in git.dirty(root) if not p.startswith(rel_inv + "/")]
    if outside:
        shown = ", ".join(outside[:8]) + (f" and {len(outside) - 8} more" if len(outside) > 8 else "")
        raise CraftError(f"uncommitted changes outside {rel_inv}/ ({shown}): commit them (or add them to .gitignore) "
                         "first, so the migration commits only the investigation.")
    state = json.loads((inv_root / "state.json").read_text(encoding="utf-8"))
    if state.get("tainted"):
        raise CraftError(f"{inv_id} is on integrity hold in 0.5 ({'; '.join(state.get('taint_reasons') or [])}); "
                         "resolve it with CRAFT 0.5 first (`/craft-resolve`), then migrate.")
    _writable(inv_root)
    base = record.tag_base(inv_id)
    made: list[str] = []
    lines = [f"Migrating {inv_id} from CRAFT 0.5:"]

    # 1. the problem statement, if it is still the approved text
    problem_tag = None
    problem = inv_root / "problem.md"
    approved = state.get("problem_sha256")
    kept = [f"{rel_inv}/{f}" for f in ("problem.md", "state.json", "env.lock", "env.proposal.yaml") if (inv_root / f).exists()]
    git.commit(root, kept, f"craft: {inv_id} as recorded by CRAFT 0.5")
    if approved and problem.exists() and sha256_file(problem) == approved:
        last = (state.get("approvals") or [{}])[-1]
        problem_tag = git.make_tag(root, f"{base}problem-1", {"kind": "problem", "note": "migrated from 0.5", "via": via,
                                                              "when": last.get("when") or now_iso(), "migrated": True})
        made.append(problem_tag.name)
        lines.append(f"  problem statement: approved ({problem_tag.name})")
    elif approved:
        lines.append("  problem statement: CHANGED since the researcher approved it; it waits for `/craft-approve`")
    else:
        lines.append("  problem statement: not approved yet")

    # 2. review rounds and registrations, one hypothesis at a time
    reg_tags: dict[str, str] = {}
    hyps = state.get("hypotheses") or {}
    for hid in sorted(hyps, key=lambda h: int(h[1:]) if h[1:].isdigit() else 0):
        rec = hyps[hid]
        cycles = rec.get("cycles") or []
        current = len(cycles) + 1
        hdir = inv_root / "review" / hid
        if not hdir.exists() or not (rec.get("rounds") or cycles):
            continue
        for note in _rename_rounds(hdir, current):
            lines.append(f"  {note}")
        hfile = inv_root / "hypotheses" / f"{hid}.md"
        now_text = hfile.read_text(encoding="utf-8") if hfile.exists() else None
        snap = hdir / "registered.md"
        registered = bool(rec.get("registered_sha256"))
        if registered:
            if not snap.exists() or sha256_file(snap) != rec["registered_sha256"]:
                raise CraftError(f"{rel_inv}/review/{hid}/registered.md is missing or no longer the registered snapshot; "
                                 "migration cannot vouch for the registration. Restore it from a backup, or re-review "
                                 f"{hid} after migrating without it.")
            hfile.write_text(snap.read_text(encoding="utf-8"), encoding="utf-8")
        git.commit(root, [f"{rel_inv}/review/{hid}", f"{rel_inv}/hypotheses/{hid}.md"],
                   f"craft: {inv_id} {hid} review record from CRAFT 0.5" + (" (registered snapshot)" if registered else ""))
        k = 0
        last_tag = None
        for c, rounds in [(i + 1, cyc) for i, cyc in enumerate(cycles)] + [(current, rec.get("rounds") or [])]:
            for rnd in rounds:
                k += 1
                n = int(rnd.get("n") or 1)
                last_tag = git.make_tag(root, f"{base}{hid}/review-{k}", {
                    "kind": "review", "hypothesis": hid, "cycle": c, "round": n,
                    "blocking_open": list(rnd.get("blocking_open") or []), "advisory": list(rnd.get("advisory") or []),
                    "backend": rnd.get("backend") or "", "when": rnd.get("when") or "", "migrated": True,
                    "file": f"review/{hid}/c{c}-round-{n}.json"})
                made.append(last_tag.name)
        if registered and last_tag is not None and not last_tag.data["blocking_open"]:
            reg = git.make_tag(root, f"{base}{hid}/reg-1", {
                "kind": "registration", "hypothesis": hid, "cycle": last_tag.data["cycle"], "round": last_tag.data["round"],
                "review": last_tag.name, "when": rec.get("registered_at") or "", "migrated": True})
            made.append(reg.name)
            reg_tags[hid] = reg.name
            lines.append(f"  {hid}: {k} review round(s); registered ({reg.name})")
        else:
            lines.append(f"  {hid}: {k} review round(s); not registered")
        if now_text is not None:
            hfile.write_text(now_text, encoding="utf-8")
        if snap.exists():
            snap.unlink()

    # 3. the current files, then each recorded verdict
    env = state.get("env") or {}
    for gone in ("state.json", "env.lock", "env.proposal.yaml"):
        if (inv_root / gone).exists():
            (inv_root / gone).unlink()
    final = git.commit(root, [rel_inv], f"craft: {inv_id} migrated to the git record (state.json and env.lock retired)")
    filings: dict[tuple[str, str], int] = {}
    verdict_env: dict[str, int | None] = {}
    unjudgeable = []
    for v in state.get("verdicts") or []:
        exp, crit, vrel = str(v.get("experiment")), str(v.get("criterion")), str(v.get("file"))
        vpath = inv_root / vrel
        if not vpath.exists():
            unjudgeable.append(f"{crit} ({exp}): {vrel} is missing")
            continue
        fm, _ = split_frontmatter(vpath.read_text(encoding="utf-8"))
        fm = fm or {}
        ev = next((e.get("path") for e in fm.get("evidence") or [] if isinstance(e, dict)), "")
        hid = crit.split(":")[0] if ":" in crit else None
        base_tag = reg_tags.get(hid, "") if hid else (problem_tag.name if problem_tag else "")
        n = filings[(exp, crit)] = filings.get((exp, crit), 0) + 1
        t = git.make_tag(root, f"{base}verdict/{exp}/{record.crit_slug(crit)}-{n}", {
            "kind": "verdict", "experiment": exp, "criterion": crit, "label": str(v.get("label")), "file": vrel,
            "run": "", "base": base_tag, "evidence": ev, "post_hoc": bool(v.get("post_hoc")),
            "when": v.get("when") or "", "migrated": True}, rev=final)
        made.append(t.name)
        verdict_env[f"{exp}/{crit}"] = fm.get("env_version")
    if filings:
        lines.append(f"  verdicts: {sum(filings.values())} filing(s) tagged on {final[:10]}")

    # 4. what 0.5 recorded about the environment, mapped to the commit where it last stood
    mt = git.make_tag(root, f"{base}migrated", {
        "kind": "migrated", "from": "0.5", "via": via, "when": now_iso(), "state_commit": git.resolve(root, f"{final}~1"),
        "env_versions": [{"version": h.get("version"), "lock_sha256": h.get("lock_sha256") or h.get("sha256"), "note": h.get("note", ""),
                          "added": h.get("added"), "when": h.get("when")} for h in env.get("history") or []],
        "verdict_env_version": verdict_env, "data_ids": sorted((state.get("data") or {}).keys())}, rev=final)
    made.append(mt.name)
    if env.get("history"):
        lines.append(f"  environment: {len(env['history'])} version(s) recorded in {mt.name}; from now on the lock files "
                     "are ordinary files and a change after registration is disclosed on each verdict")
    for u in unjudgeable:
        lines.append(f"  NOT tagged: {u}")
    lines.append("  Evidence produced under 0.5 and not yet judged has no run record and predates the migrated "
                 "registrations' commits, so a verdict needs it rerun from a commit after migration.")

    r = record.load(prog, inv_id)
    from . import verify

    err = verify.push(r, made)
    lines.append(f"Done: {len(made)} tag(s) written." + (f" {err}" if err else ""))
    return "\n".join(lines)
