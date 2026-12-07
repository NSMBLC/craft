"""Researcher decisions, as functions shared by the CLI (terminal) and the prompt hook.

Each function performs one decision after `confirm(preview)` returns True. The CLI passes an
interactive y/N. The UserPromptSubmit hook passes an always-yes, because the researcher typing
the exact command as a message *is* the deliberate act; the hook is a process the model does
not control, and it only ever runs on text the researcher typed.

Each decision is a commit and a `craft/` tag, pushed to the protected remote.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Callable

from . import git, record, registry, verify
from .artifacts.closure import close_investigation, validate_closure
from .artifacts.problem import validate_problem
from .paths import Programme
from .util import CraftError, append_jsonl, now_iso, read_doc, read_jsonl

Confirm = Callable[[str], bool]


class Declined(CraftError):
    """The researcher answered no."""


def _template(name: str) -> str:
    from importlib import resources

    return resources.files("craft.templates").joinpath(name).read_text(encoding="utf-8")


def _no_holds(r: record.InvRecord, action: str) -> None:
    holds = verify.check(r).holds
    if holds:
        raise CraftError(f"cannot {action}: {r.inv_id} is on hold until you look at what happened and type "
                         "`/craft-resolve --note \"...\"`:\n  " + "\n  ".join(holds))


def _pushed(r: record.InvRecord, names: list[str]) -> str:
    err = verify.push(r, names)
    return f"\nNote: {err}." if err else ""


def approve_problem(prog: Programme, note: str, confirm: Confirm, via: str) -> str:
    r = record.load(prog)
    _no_holds(r, "approve the problem statement")
    reapproval = r.approved
    if reapproval and not r.problem_changed():
        raise CraftError("problem.md has not changed since you approved it; nothing to approve.")
    inv = r.inv
    v = validate_problem(inv.problem, int(prog.config["limits"]["problem_max_words"]))
    if not v.ok:
        raise CraftError("problem.md is not complete:\n" + v.render())
    fm, _ = read_doc(inv.problem)
    so = fm.get("so_that") or {}
    head = (f"Changed problem statement for {r.inv_id} (approved version: {r.problem_approvals[-1].name}):" if reapproval
            else f"Problem statement for {r.inv_id} ({r.rel('problem.md')}):")
    preview = "\n".join([
        head,
        f"  studying:    {fm.get('studying')}",
        f"  to find out: {fm.get('to_find_out')}",
        f"  so that:     {so.get('reader')} understands {so.get('understands')}",
        f"  cost:        {fm.get('cost_of_not_answering')}",
        f"  kill:        {[k.get('condition') for k in fm.get('kill_criteria', [])]}",
    ])
    if not confirm(preview + "\nApprove this problem statement?"):
        raise Declined("Not approved.")
    paths = [r.rel("problem.md")]
    created = ""
    if not reapproval and not inv.hypothesis_ids():
        inv.hypotheses_dir.mkdir(exist_ok=True)
        inv.hypothesis("H1").write_text(_template("hypothesis.md").replace("{id}", r.inv_id).replace("{hid}", "H1"),
                                        encoding="utf-8")
        paths.append(r.rel("hypotheses/H1.md"))
        created = " hypotheses/H1.md draft created."
    n = git.next_number(r.problem_approvals)
    git.commit(prog.root, paths, f"craft: {r.inv_id} problem statement approved by the researcher")
    tag = git.make_tag(prog.root, f"{record.tag_base(r.inv_id)}problem-{n}",
                       {"kind": "problem", "note": note, "via": via, "when": now_iso()})
    tail = _pushed(r, [tag.name])
    if reapproval:
        return preview + f"\nApproved ({tag.name}). Kill criteria and verdicts from now on use this version.{tail}"
    return preview + f"\nApproved ({tag.name}). The investigation is open.{created}{tail}"


def close(prog: Programme, note: str, confirm: Confirm, via: str) -> str:
    """The researcher closes whenever they choose; whatever is unfinished is routed to open questions."""
    r = record.load(prog)
    _no_holds(r, "close")
    if not r.approved:
        raise CraftError("the problem statement was never approved, so there is nothing to close into memory; "
                         "approve it first (`/craft-approve`), or delete the investigation folder if it is abandoned.")
    cv = validate_closure(r.inv.closure, r)
    if not cv.ok:
        raise CraftError("closure.md would lose anomalies as written; the agent fixes it (`craft validate closure`), "
                         "then close again:\n" + cv.render())
    k = r.kill_met
    lines = [f"Closing {r.inv_id}" + (f" (kill criterion {k.criterion} met)" if k else "") + ":"]
    for h in registry.all_hypotheses(r):
        if h.status == "dropped":
            continue
        crits = (", ".join(f"{c} {h.criteria_labels.get(c, 'untested')}" for c in h.criteria) if h.rec.registered
                 else "never registered")
        lines.append(f"  {h.id} {h.status}: {crits}" + (" [post-hoc criteria change recorded]" if h.post_hoc else ""))
    exps = registry.all_experiments(r)
    pending = [e.name for e in exps if e.status in ("planned", "started", "run") and not e.exploratory]
    if pending:
        lines.append(f"  experiments not finished: {', '.join(pending)}")
    if found := registry.unjudged_evidence(r, exps):
        lines.append(f"  evidence with no verdict (closes as untested unless judged first): {registry.unjudged_text(found)}")
    pq = registry.parked_questions(r.inv)
    if pq:
        n_ans = sum(q.answered for q in pq)
        lines.append(f"  questions.md: {len(pq) - n_ans} open, {n_ans} answered")
    if r.inv.closure.exists():
        cfm, _ = read_doc(r.inv.closure)
        lines.append(f"  anomalies: {len(cfm.get('anomalies') or [])}")
    preview = "\n".join(lines)
    if not confirm(preview + "\nClose and archive? Memory will be updated."):
        raise Declined("Not closed.")
    inv_rel = r.rel("")
    routed = close_investigation(prog, r, (note + " " if note else "") + f"[via {via}]")
    arch_rel = prog.relpath(prog.archive_dir / r.inv_id).as_posix()
    git.commit(prog.root, [inv_rel.rstrip("/"), arch_rel, prog.relpath(prog.memory_dir).as_posix()],
               f"craft: {r.inv_id} closed by the researcher")
    tag = git.make_tag(prog.root, f"{record.tag_base(r.inv_id)}closed", {"kind": "closed", "note": note, "via": via,
                                                                          "when": now_iso(), "routed": routed})
    r.refresh()
    tail = _pushed(r, [t.name for t in r.tags_under("")])
    return preview + (f"\nClosed. findings +{len(routed['finding'])}{_criterion_only(prog, routed['finding'])}, "
                      f"refuted +{len(routed['refuted'])}{_criterion_only(prog, routed['refuted'])}, "
                      f"open questions +{len(routed['open'])}. Archived to archive/{r.inv_id}/ ({tag.name}).{tail}")


def _criterion_only(prog: Programme, ids: list[str]) -> str:
    """How many of the entries closure just wrote are a criterion that disagrees with its hypothesis's outcome."""
    from . import memory as mem

    n = sum((mem.find_entry(prog, i) or {}).get("scope") == "criterion" for i in ids)
    return f" ({n} a criterion against its hypothesis's outcome, not a claim of it)" if n else ""


def resolve(prog: Programme, note: str, confirm: Confirm, via: str) -> str:
    """Accept what is on hold, by name. The hold's causes stay in history; the tag says who accepted them."""
    r = record.load(prog)
    holds = verify.check(r).holds
    if not holds:
        return f"{r.inv_id} is not on hold."
    preview = f"On hold, {r.inv_id}:\n  " + "\n  ".join(holds)
    if not confirm(preview + "\nAccept these as the record? This is tagged with your note."):
        raise Declined("Not resolved.")
    n = git.next_number(r.tags_under("resolve-"))
    tag = git.make_tag(prog.root, f"{record.tag_base(r.inv_id)}resolve-{n}",
                       {"kind": "resolve", "note": note, "via": via, "when": now_iso(), "accepted": holds})
    return preview + f"\nResolved ({tag.name}).{_pushed(r, [tag.name])}"


def correct(prog: Programme, entry_id: str, note: str, evidence: Path | None, confirm: Confirm, via: str) -> str:
    """Record a correction to a memory entry. Memory stays append-only: the entry is never rewritten,
    and the correction is shown wherever the entry is (recall, explain, `craft new` acknowledgements)."""
    from . import memory as mem

    rec = mem.find_entry(prog, entry_id)
    if rec is None:
        raise CraftError(f"no memory entry {entry_id}")
    if len(note.split()) < 4:
        raise CraftError("--note is too thin; say what is wrong with the entry and what is true instead")
    ev = None
    if evidence is not None:
        p = evidence if evidence.is_absolute() else prog.root / evidence
        rel = prog.relpath(p)
        if rel is None or not p.is_file():
            raise CraftError(f"--evidence {evidence}: not a file inside the programme")
        if rel.as_posix() in git.dirty(prog.root):
            raise CraftError(f"--evidence {evidence}: commit it first, so the correction cites it as it stands")
        ev = {"path": rel.as_posix(), "commit": git.last_commit_of(prog.root, rel.as_posix())}
    preview = "\n".join([f"Memory entry {entry_id} [{rec['kind']}]: {mem.entry_text(rec)}",
                          f"  correction: {note}"] + ([f"  evidence:   {ev['path']}"] if ev else []))
    if not confirm(preview + "\nRecord this correction? The entry stays as written; the correction is shown with it."):
        raise Declined("Not recorded.")
    n = len(read_jsonl(prog.memory_corrections)) + 1
    append_jsonl(prog.memory_corrections, {"id": f"C-{n:04d}", "entry": entry_id, "note": note, "evidence": ev,
                                           "when": now_iso(), "via": via})
    mem.build_index(prog)
    git.commit(prog.root, [prog.relpath(prog.memory_dir).as_posix()], f"craft: correction C-{n:04d} on {entry_id}")
    return preview + f"\nCorrection C-{n:04d} recorded on {entry_id}."


# ------------------------------------------------------------- typed-prompt dispatch

# Accepted forms: `/craft-approve` (slash skill), `/craft approve`, `craft approve`, each with options.
# Read-only queries (status, explain) use the same channel.
DECISION_VERBS = ("approve", "close", "resolve", "correct")
QUERY_VERBS = ("status", "explain")
TYPED_RE = re.compile(r"^\s*(?:/craft[-\s]\s*|craft\s+)(approve|close|resolve|correct|status|explain)\b(.*)$", re.S)


def parse_typed(prompt: str) -> tuple[str, dict] | None:
    """Recognise a researcher decision typed verbatim as a single-line message.

    Returns (verb, options) or None when the message is anything else (the model handles it).
    """
    text = prompt.strip()
    if "\n" in text:
        return None
    m = TYPED_RE.match(text)
    if not m:
        return None
    verb = m.group(1)
    try:
        toks = shlex.split(m.group(2))
    except ValueError:
        return None
    opts: dict = {"note": "", "subject": None, "arg": None, "evidence": None}
    if verb == "explain":
        if len(toks) != 1 or toks[0].startswith("-"):
            return None
        opts["arg"] = toks[0]
        return "explain", opts
    if toks and not toks[0].startswith("-"):
        opts["subject"] = toks.pop(0)
    if verb == "correct":
        if not opts["subject"]:
            return None
    elif opts["subject"] not in (None, "problem" if verb == "approve" else None):
        return None
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "--note" and i + 1 < len(toks):
            opts["note"] = toks[i + 1]
            i += 2
        elif t == "--evidence" and i + 1 < len(toks) and verb == "correct":
            opts["evidence"] = Path(toks[i + 1])
            i += 2
        else:
            return None
    return verb, opts


def run_typed(prog: Programme, verb: str, o: dict) -> str:
    """Execute a typed decision. Typing the command is the confirmation."""
    def typed_confirm(_preview: str) -> bool:
        return True

    via = "typed prompt"
    if verb == "approve":
        return approve_problem(prog, o["note"], typed_confirm, via)
    if verb == "close":
        return close(prog, o["note"], typed_confirm, via)
    if verb == "resolve":
        if not o["note"]:
            raise CraftError('`/craft-resolve` needs --note "what happened"')
        return resolve(prog, o["note"], typed_confirm, via)
    if verb == "correct":
        if not o["note"]:
            raise CraftError('`/craft-correct <entry-id>` needs --note "what is wrong and what is true instead"')
        return correct(prog, o["subject"], o["note"], o["evidence"], typed_confirm, via)
    raise CraftError(f"unknown decision '{verb}'")


def run_query(prog: Programme, verb: str, o: dict) -> str:
    """Read-only questions the researcher may ask directly; answered without the model."""
    from .cli_support import explain_text, status_text

    if verb == "status":
        return status_text(prog)
    if verb == "explain":
        text, _broken = explain_text(prog, o["arg"])
        return text
    raise CraftError(f"unknown query '{verb}'")
