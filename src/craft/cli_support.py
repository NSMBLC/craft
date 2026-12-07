"""Helpers shared by the CLI and hooks: the board and `explain`."""

from __future__ import annotations

from . import record, registry, verify
from .paths import Programme
from .util import CraftError


def status_text(prog: Programme, remote: bool = True) -> str:
    lines = []
    ids = record.open_ids(prog)
    if not ids:
        lines.append("No open investigation. The agent starts one with `craft recall` then `craft new <id> --topic ...`.")
    for i in ids[:1]:
        r = record.load(prog, i)
        c = verify.check(r, remote=remote)
        lines.append(registry.board_text(r, c.holds, verify.disclosures(r) if r.approved else {}))
        lines += [f"    Note: {n}." for n in c.notes]
        if verify.remote_name(prog):
            lines.append(f"    Remote: {verify.remote_name(prog)} (keeps the record; CRAFT cannot check its protection)")
    if len(ids) > 1:
        lines.append(f"Other folders under investigations/ ({', '.join(ids[1:])}): only one investigation is open at a "
                     "time; archive or remove the extra folders.")
    archived = record.archived_ids(prog)
    if archived:
        lines.append(f"Archived investigations: {', '.join(archived)}")
    for i in archived:
        for h in verify.check(record.load(prog, i), remote=remote).holds:
            lines.append(f"  ON HOLD, archive/{i}: {h} (the researcher looks, then restores it or accepts it)")
    if ids:
        lines.append(registry.LEGEND)
    return "\n".join(lines)


def explain_text(prog: Programme, entry_id: str) -> tuple[str, int]:
    """Walk claim -> criterion -> observed -> files. Returns (text, number of broken links).

    `entry_id` is a memory entry id, or a hypothesis (`inv-001/H1`): then every entry about it is explained."""
    from . import memory as mem
    from .registry import HYP_REF_RE
    from .util import read_jsonl

    m = HYP_REF_RE.match(entry_id.strip())
    if m and not m.group("crit"):
        inv_id, hid = m.group("inv"), m.group("hid")
        about = [r for f in mem.MEMORY_FILES.values() for r in read_jsonl(prog.memory_dir / f)
                 if r.get("hypothesis") == hid and (inv_id is None or r.get("investigation") == inv_id)]
        invs = sorted({str(r.get("investigation")) for r in about})
        if inv_id is None and len(invs) > 1:
            raise CraftError(f"{hid} names a hypothesis in several investigations ({', '.join(invs)}); write it as "
                             f"<investigation>/{hid}, e.g. {invs[0]}/{hid}")
        if not about:
            from .record import open_ids

            where = ("an open investigation; it reaches memory when that investigation closes (`craft status`)"
                     if inv_id and inv_id in open_ids(prog) else "no memory entry")
            raise CraftError(f"{entry_id}: {where}")
        parts, broken = [], 0
        for r in about:
            text, b = explain_text(prog, r["id"])
            parts.append(text)
            broken += b
        return "\n\n".join(parts), broken
    rec = mem.find_entry(prog, entry_id)
    if rec is None:
        raise CraftError(f"no memory entry {entry_id}")
    out = [f"[{rec['kind']}] {entry_id}: {mem.entry_text(rec)}",
           f"  investigation: {rec.get('investigation')}  closed: {rec.get('closed', '')[:10]}"]
    if rec.get("post_hoc"):
        out.append("  POST-HOC: the criterion was changed after registration; the label is the pre-registered one")
    if rec.get("outcome_basis"):
        out.append(f"  hypothesis {rec.get('hypothesis')} {rec.get('hypothesis_outcome')}, {rec['outcome_basis']}")
    if rec.get("scope") == "criterion":
        out.append(f"  this entry is one criterion; the hypothesis claimed, and was {rec.get('hypothesis_outcome')} on: "
                   f"{rec.get('parent_claim')}")
    for lim in rec.get("limitations") or []:
        out.append(f"  LIMITATION (beside the verdict): {lim if isinstance(lim, str) else lim.get('text')}")
    for c in rec.get("corrections") or []:
        ev = c.get("evidence") or {}
        out.append(f"  CORRECTED by the researcher {c.get('when', '')[:10]}: {c.get('note')}"
                   + (f" [evidence {ev.get('path')}]" if ev else ""))
    if rec.get("answered_by"):
        out.append(f"  answered by: {rec['answered_by']}")
    lin = rec.get("lineage")
    if not lin:
        out.append("  (no evidence lineage: this entry is an open question or an anomaly)")
        broken = _check_correction_evidence(prog, rec, out)
        return "\n".join(out), broken
    broken = 0
    out.append(f"  criterion {lin['criterion']} in experiment {lin['experiment']}: observed {lin.get('observed')} vs threshold {lin.get('threshold')}")
    out += _lineage_links(prog, lin)
    broken += sum(1 for line in out if line.endswith("BROKEN"))
    for d in lin.get("disclosures") or []:
        out.append(f"  DISCLOSED: {d}")
    broken += _check_correction_evidence(prog, rec, out)
    out.append("Every link resolves." if not broken else f"{broken} link(s) do not resolve.")
    return "\n".join(out), broken


def _lineage_links(prog: Programme, lin: dict) -> list[str]:
    """Each file of a memory entry's lineage, checked against git: the verdict as its tag filed it, the evidence,
    the registered hypothesis at its registration tag, and the commit the evidence was produced at."""
    from . import git

    out = []
    vf = prog.root / lin["verdict_file"]
    ok = vf.exists()
    tag = lin.get("verdict_tag")
    if ok and tag:
        inv = str(lin["verdict_file"]).split("/")[1]
        filed = git.show(prog.root, tag, str(lin["verdict_file"]).replace(f"archive/{inv}/", f"investigations/{inv}/", 1))
        ok = filed is not None and filed == vf.read_text(encoding="utf-8")
    out.append(f"  verdict file {lin['verdict_file']} ({tag or 'untagged'}): {'resolves' if ok else 'BROKEN'}")
    for e in lin.get("evidence", []):
        path = e["path"] if isinstance(e, dict) else e
        out.append(f"  evidence {path}: {'resolves' if (prog.root / path).exists() else 'BROKEN'}")
    reg = lin.get("registration")
    if reg:
        out.append(f"  registered hypothesis at {reg}: {'resolves' if git.resolve(prog.root, reg) else 'BROKEN'}")
    run = (lin.get("run") or {}) if isinstance(lin.get("run"), dict) else {}
    if run.get("commit"):
        ok = git.resolve(prog.root, str(run["commit"])) is not None
        out.append(f"  produced at commit {str(run['commit'])[:10]} by `{run.get('command', '')}`: "
                   f"{'resolves' if ok else 'BROKEN'}")
    if lin.get("limitations_file"):
        ok = (prog.root / lin["limitations_file"]).exists()
        out.append(f"  limitations {lin['limitations_file']}: {'resolves' if ok else 'BROKEN'}")
    out.append(f"  seeds {lin.get('seeds')}" + (f"; filed {lin['filed']} times" if (lin.get("filed") or 1) > 1 else ""))
    return out


def _check_correction_evidence(prog: Programme, rec: dict, out: list[str]) -> int:
    broken = 0
    for c in rec.get("corrections") or []:
        ev = c.get("evidence")
        if ev:
            from . import git

            p = prog.root / ev["path"]
            ok = p.exists()
            if ok and ev.get("commit"):  # the evidence as it was committed when the correction cited it
                ok = git.show(prog.root, ev["commit"], ev["path"]) == p.read_text(encoding="utf-8")
            broken += 0 if ok else 1
            out.append(f"  correction evidence {ev['path']}: {'resolves' if ok else 'BROKEN'}")
    return broken


