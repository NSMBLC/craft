"""`craft` — the one rule engine. Every gate and computation lives here; the record lives in git (record.py)."""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import sys
from importlib import resources
from pathlib import Path
from typing import Optional

import typer

from . import __version__, decisions, git, hooks, registry, verify
from . import memory as mem
from . import record as rc
from .artifacts import review as rv
from .artifacts.closure import validate_closure
from .artifacts.hypothesis import DESIGN_FIELDS, criteria_table, is_idea, validate_hypothesis
from .artifacts.literature import validate_literature
from .artifacts.plan import validate_plan
from .artifacts.problem import kill_criteria, validate_problem
from .artifacts.verdict import extract, kill_judged_on, kill_met, label_for, load_evidence, missing_fields, render_verdict
from .cli_support import explain_text, status_text
from .human import confirm, require_human
from .paths import DEFAULT_CONFIG, PROGRAMME_MARKER, InvestigationPaths, Programme, find_programme_root
from .referee import build_round1_prompt, build_round2_prompt, credential_note, run_referee, sibling_ids
from .util import CraftError, now_iso, read_doc, split_frontmatter, write_yaml

app = typer.Typer(help="CRAFT: disciplined computational research inside a GenAI session.", no_args_is_help=True,
                  add_completion=False)
review_app = typer.Typer(help="Independent review (Journey 4). `craft review` reviews every hypothesis that is ready.",
                         invoke_without_command=True)


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"craft {__version__}")
        raise typer.Exit()


@app.callback()
def _root(version: bool = typer.Option(False, "--version", callback=_show_version, is_eager=True,
                                       help="Show the installed CRAFT version and exit.")) -> None:
    """CRAFT: disciplined computational research inside a GenAI session."""


app.add_typer(review_app, name="review")


def echo(msg: str = "") -> None:
    typer.echo(msg)


def _prog() -> Programme:
    prog = Programme(find_programme_root())
    if not git.is_repo(prog.root):
        raise CraftError(f"{prog.root} is not inside a git repository; CRAFT keeps its record in git (`git init`).")
    return prog


def _open() -> tuple[Programme, rc.InvRecord]:
    prog = _prog()
    return prog, rc.load(prog)


def _template(name: str) -> str:
    return resources.files("craft.templates").joinpath(name).read_text(encoding="utf-8")


def _local(ref: str, r: rc.InvRecord) -> str:
    """`inv-001/H1:C1` -> `H1:C1` for the open investigation."""
    ref_inv, local = registry.split_ref(ref)
    if ref_inv is not None and ref_inv != r.inv_id:
        raise CraftError(f"{ref} belongs to {ref_inv}, but the open investigation is {r.inv_id}")
    return local


def _no_holds(r: rc.InvRecord, action: str) -> verify.Check:
    c = verify.check(r)
    if c.holds:
        raise CraftError(f"cannot {action}: {r.inv_id} is on hold until the researcher looks at what happened and types "
                         "`/craft-resolve --note \"...\"`:\n  " + "\n  ".join(c.holds))
    return c


def _push(r: rc.InvRecord, names: list[str]) -> None:
    err = verify.push(r, names)
    if err:
        echo(f"Note: {err}.")


# ------------------------------------------------------------------ init

@app.command()
def init(host: str = typer.Option("claude-code", help="Host adapter to install."),
         path: Path = typer.Option(Path("."), help="Programme root (default: current directory).")) -> None:
    """Turn this directory into a CRAFT programme, or refresh an existing one: CRAFT's own block in
    CLAUDE.md, its slash commands and hooks are brought up to the installed version; your files and text are left alone."""
    root = path.resolve()
    if not git.is_repo(root if root.exists() else root.parent):
        raise CraftError(
            f"{root} is not inside a git repository. CRAFT keeps its record in git: run `git init`, add the "
            "programme's remote (`git remote add origin <url>`) and protect it against force-pushes and deleting or "
            "moving tags (see the README), then run `craft init` again."
        )
    outer = next((p for p in root.parents if (p / PROGRAMME_MARKER).exists()), None)
    if outer is not None:
        raise CraftError(
            f"{root} is inside the CRAFT programme at {outer}; a programme is never created inside another. "
            f"To refresh that programme, run `craft init` at its root (cd {outer} && craft init)."
        )
    root.mkdir(parents=True, exist_ok=True)
    created = []
    marker = root / PROGRAMME_MARKER
    if not marker.exists():
        cfg = dict(DEFAULT_CONFIG)
        cfg["host"] = host
        write_yaml(marker, cfg)
        created.append(PROGRAMME_MARKER)
    prog = Programme(root)
    for d in (prog.memory_dir, prog.archive_dir, prog.investigations_dir):
        if not d.exists():
            d.mkdir(parents=True)
            created.append(d.name + "/")
    mem.ensure_memory_files(prog)
    if host == "claude-code":
        created += _install_claude_code_adapter(root)
    else:
        raise CraftError(f"no adapter for host '{host}' yet (available: claude-code)")
    stamped = _stamp_version(marker)
    if stamped and PROGRAMME_MARKER not in created:
        created.append(stamped)
    echo(f"CRAFT {__version__} programme ready at {root}")
    for c in created:
        echo(f"  + {c}")
    if not created:
        echo("  (nothing to do; already up to date)")
    flagged = _unrecognised_report(prog)
    if flagged:
        echo("Files with fields CRAFT does not recognise (validation and the board flag them too):")
        for line in flagged:
            echo(f"  ! {line}")
    paths = [p for p in (PROGRAMME_MARKER, "memory", "CLAUDE.md", ".claude/settings.json", ".claude/skills")
             if (root / p).exists()]
    git.commit(root, paths, f"craft: programme initialised (CRAFT {__version__})")
    remote = verify.remote_name(prog)
    if not remote:
        echo("Remote: none yet. Add the programme's remote (`git remote add origin <url>`) and protect it against "
             "force-pushes and deleting or moving tags (see the README); verdicts are refused until there is one.")
    elif git.remote_url(root, remote) is None:
        echo(f"Remote: craft.yaml names '{remote}', which is not a git remote here (`git remote add {remote} <url>`).")
    else:
        echo(f"Remote: '{remote}' keeps the record. CRAFT cannot check its protection: it must refuse force-pushes "
             "and deleting or moving tags (see the README for the GitHub and GitLab settings).")
    echo("Next: open your GenAI session here. Your commands: /craft-approve, /craft-close, /craft-resolve, "
         "/craft-correct, /craft-status, /craft-explain <id>.")


_STAMP_RE = re.compile(r"^craft_version:[ \t]*['\"]?([^'\"\s#]*)['\"]?.*$", re.M)


def _stamp_version(marker: Path) -> str | None:
    """Record in craft.yaml which CRAFT version last wrote this programme's playbook, commands and hooks;
    the line is edited in place so the researcher's comments survive. Returns what changed, if anything."""
    text = marker.read_text(encoding="utf-8")
    line = f"craft_version: \"{__version__}\"  # the CRAFT that last ran `craft init` here"
    m = _STAMP_RE.search(text)
    if m is None:
        marker.write_text(text.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")
        return f"{PROGRAMME_MARKER} (stamped CRAFT {__version__}; written by an unversioned CRAFT before)"
    if m.group(1) == __version__:
        return None
    marker.write_text(text[:m.start()] + line + text[m.end():], encoding="utf-8")
    return f"{PROGRAMME_MARKER} (refreshed from CRAFT {m.group(1) or 'unknown'} to {__version__})"


def _install_claude_code_adapter(root: Path) -> list[str]:
    created = []
    adapter = resources.files("craft.adapters.claude_code")
    claude_dir = root / ".claude"
    claude_dir.mkdir(exist_ok=True)
    # settings.json: merge
    settings_path = claude_dir / "settings.json"
    ours = json.loads(adapter.joinpath("settings.json").read_text(encoding="utf-8"))
    if settings_path.exists():
        current = json.loads(settings_path.read_text(encoding="utf-8") or "{}")
        changed = _merge_settings(current, ours)
        if changed:
            settings_path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
            created.append(".claude/settings.json (merged CRAFT hooks and deny rules)")
    else:
        settings_path.write_text(json.dumps(ours, indent=2) + "\n", encoding="utf-8")
        created.append(".claude/settings.json")
    # CLAUDE.md: append block once
    block = adapter.joinpath("CLAUDE.md").read_text(encoding="utf-8")
    cm = root / "CLAUDE.md"
    if cm.exists():
        text = cm.read_text(encoding="utf-8")
        if "<!-- craft:begin -->" not in text:
            cm.write_text(text.rstrip("\n") + "\n\n" + block, encoding="utf-8")
            created.append("CLAUDE.md (appended CRAFT block)")
        else:
            import re as _re
            pattern = _re.compile(r"<!-- craft:begin -->.*?<!-- craft:end -->\n?", _re.S)
            if pattern.search(text) and pattern.search(text).group(0) != block:
                old_block = pattern.search(text).group(0)
                cm.write_text(pattern.sub(lambda m: block, text, count=1), encoding="utf-8")
                created.append("CLAUDE.md (refreshed CRAFT block; your own text untouched)" + _block_changes(old_block, block))
    else:
        cm.write_text(block, encoding="utf-8")
        created.append("CLAUDE.md")
    for name in ("craft-env", "craft-untaint", "craft-reject", "craft-reopen", "craft-decisions", "craft-glossary",
                 "craft-help"):
        retired = claude_dir / "skills" / name / "SKILL.md"
        if retired.exists() and "craft" in retired.read_text(encoding="utf-8").lower():
            shutil.rmtree(retired.parent)
            created.append(f"removed retired .claude/skills/{name}")
    for skill in adapter.joinpath("skills").iterdir():
        src = skill.joinpath("SKILL.md")
        if not src.is_file():
            continue
        skill_dir = claude_dir / "skills" / skill.name
        skill_dir.mkdir(parents=True, exist_ok=True)
        sk = skill_dir / "SKILL.md"
        content = src.read_text(encoding="utf-8")
        if not sk.exists():
            sk.write_text(content, encoding="utf-8")
            created.append(f".claude/skills/{skill.name}/SKILL.md (new)")
        elif sk.read_text(encoding="utf-8") != content:  # CRAFT's own commands: brought up to the installed version
            sk.write_text(content, encoding="utf-8")
            created.append(f".claude/skills/{skill.name}/SKILL.md (updated)")
    return created


def _block_changes(old: str, new: str) -> str:
    """What a refresh changed in the playbook block, in a few words: sections added/removed, lines changed."""
    import re as _re

    heads = lambda t: [h.strip() for h in _re.findall(r"^##\s+(.+)$", t, _re.M)]
    added = [h for h in heads(new) if h not in heads(old)]
    removed = [h for h in heads(old) if h not in heads(new)]
    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0))
    plus = sum(1 for d in diff if d.startswith("+") and not d.startswith("+++"))
    minus = sum(1 for d in diff if d.startswith("-") and not d.startswith("---"))
    parts = [f"{plus} line(s) added, {minus} removed"]
    if added:
        parts.append("new sections: " + "; ".join(added))
    if removed:
        parts.append("removed sections: " + "; ".join(removed))
    return " — " + ", ".join(parts) + ". Restart open sessions (or ask the agent to re-read CLAUDE.md)."


def _unrecognised_report(prog: Programme) -> list[str]:
    from .artifacts.fields import unrecognised

    out = []
    from .record import open_ids

    for inv_id in open_ids(prog):
        inv = InvestigationPaths(prog.investigation_dir(inv_id))
        files = [(inv.hypothesis(h), "hypothesis") for h in inv.hypothesis_ids()]
        files += [(inv.experiment_plan(e), "plan") for e in inv.experiment_names() if inv.experiment_plan(e).exists()]
        for path, kind in files:
            try:
                fm, _ = read_doc(path)
            except CraftError:
                continue
            for field_, msg in unrecognised(fm, kind):
                out.append(f"investigations/{inv_id}/{inv.rel(path)}: `{field_}` {msg}")
    return out


def _merge_settings(current: dict, ours: dict) -> bool:
    changed = False
    perms = current.setdefault("permissions", {})
    deny = perms.setdefault("deny", [])
    # Claude Code matches file rules only as Edit(path); earlier adapters also wrote Write(path)
    # rules, which trigger a warning at session start. Drop those.
    stale = [r for r in deny if r.startswith("Write(") and r.replace("Write(", "Edit(", 1) in ours["permissions"]["deny"]]
    for r in stale:
        deny.remove(r)
        changed = True
    for rule in ours["permissions"]["deny"]:
        if rule not in deny:
            deny.append(rule)
            changed = True
    allow = perms.setdefault("allow", [])
    for rule in ours["permissions"].get("allow", []):
        if rule not in allow:
            allow.append(rule)
            changed = True
    hooks_cfg = current.setdefault("hooks", {})
    for event, groups in ours["hooks"].items():
        existing = hooks_cfg.setdefault(event, [])
        for g in groups:
            present = {(eg.get("matcher"), h.get("command")) for eg in existing for h in eg.get("hooks", [])}
            if not all((g.get("matcher"), h["command"]) in present for h in g["hooks"]):
                existing.append(g)
                changed = True
    return changed


# ------------------------------------------------------------------ recall / new

@app.command()
def recall(text: str = typer.Argument(..., help="The idea, in the researcher's words.")) -> None:
    """Search programme memory (findings, refutations, open questions, archived investigations)."""
    prog = _prog()
    hits = mem.recall(prog, text)
    if not hits:
        echo("No related memory entries.")
        return
    echo(f"{len(hits)} related memory entr{'y' if len(hits) == 1 else 'ies'}:")
    for h in hits:
        echo(f"- {h.cite()}\n    overlap: {', '.join(h.overlap)}  -> {h.pointer}")
    if any(h.kind in prog.config['recall']['require_ack_kinds'] for h in hits):
        echo("Some entries must be acknowledged before a new investigation on this topic: "
             "`craft new <id> --topic ... --acknowledge <id> --justification \"what changed\"`.")


@app.command()
def new(inv_id: str = typer.Argument(..., metavar="ID"),
        topic: str = typer.Option(..., "--topic", help="The question in one line (used for recall)."),
        acknowledge: list[str] = typer.Option([], "--acknowledge", help="Memory entry id being acknowledged (repeatable)."),
        justification: list[str] = typer.Option([], "--justification", help="Why the acknowledged entry does not settle this (one per --acknowledge).")) -> None:
    """Start the investigation. One is open at a time; refuses while a refuted related claim is unacknowledged."""
    prog = _prog()
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]*", inv_id):
        raise CraftError(f"'{inv_id}' is not a usable id: letters, digits, '.', '_' and '-', starting with a letter or digit")
    current = rc.open_ids(prog)
    if current:
        raise CraftError(f"investigation {current[0]} is open; one investigation is open at a time. Finish it (the "
                         "researcher closes it with `/craft-close`) before starting another.")
    if prog.investigation_dir(inv_id).exists() or (prog.archive_dir / inv_id).exists() or git.tags(prog.root, rc.tag_base(inv_id)):
        raise CraftError(f"investigation id '{inv_id}' already exists")
    if len(acknowledge) != len(justification):
        raise CraftError("give exactly one --justification per --acknowledge")
    hits = mem.collisions(prog, topic)
    missing = [h for h in hits if h.id not in set(acknowledge)]
    if missing:
        lines = ["cannot create the investigation: programme memory holds related entries that must be "
                 "acknowledged with a justification first:"]
        lines += [f"  - {h.cite()}" for h in missing]
        lines.append("Cite these to the researcher, ask what has changed, then re-run with "
                     "--acknowledge <id> --justification \"...\" for each.")
        raise CraftError("\n".join(lines))
    acks = []
    for ref, just in zip(acknowledge, justification):
        entry = mem.find_entry(prog, ref)
        if entry is None:
            raise CraftError(f"--acknowledge {ref}: no such memory entry")
        if not just.strip() or len(just.split()) < 4:
            raise CraftError(f"--justification for {ref} is too thin; state concretely what changed")
        acks.append({"ref": ref, "entry": entry.get("claim") or entry.get("question", ""), "justification": just})
    import yaml

    acks_yaml = yaml.safe_dump(acks, default_flow_style=False).strip() if acks else "[]"
    if acks:
        acks_yaml = "\n" + "\n".join("  " + line for line in acks_yaml.splitlines())
    root = prog.investigation_dir(inv_id)
    root.mkdir(parents=True)
    inv = InvestigationPaths(root)
    inv.problem.write_text(_template("problem.md").replace("{id}", inv_id).replace("{acks}", acks_yaml),
                           encoding="utf-8")
    for d in (inv.literature_dir, inv.hypotheses_dir, inv.review_dir, inv.experiments_dir):
        d.mkdir()
        (d / ".gitkeep").write_text("", encoding="utf-8")
    git.commit(prog.root, [prog.relpath(root).as_posix()], f"craft: {inv_id} started ({topic})")
    echo(f"Created investigations/{inv_id}/ (framing) and committed it.")
    if acks:
        echo(f"Recorded {len(acks)} memory acknowledgement(s) in problem.md.")
    echo("Next: interview the researcher about readers and fill problem.md; `craft validate problem`; "
         "then the researcher types `/craft-approve`.")


# ------------------------------------------------------------------ validate

@app.command()
def validate(artifact: str = typer.Argument("all", help="problem | literature | hypotheses | <hypothesis id, e.g. H2> | experiments | closure | all"),
             full: bool = typer.Option(False, "--full", help="For a parked idea: list everything a full draft still needs.")) -> None:
    """Check artifacts against their required shape. Reports; never rewrites.

    A parked idea (a claim only) is valid as an idea; `--full` lists what a draft needs. `all` lists
    incomplete drafts without failing; `hypotheses` or an id fails on them.
    """
    prog, r = _open()
    inv = r.inv
    artifact = _local(artifact, r)
    results, notes, ideas = [], [], []
    hyp_ids = inv.hypothesis_ids()
    if artifact == "plans":
        artifact = "experiments"

    def hyp_result(h: str, strict: bool) -> None:
        if not full and is_idea(read_doc(inv.hypothesis(h))[0]):
            ideas.append(h)
            return
        hv = validate_hypothesis(inv.hypothesis(h), drafting=not r.hyp(h).registered)
        (results if hv.ok or strict else notes).append(hv)

    if artifact in ("problem", "all"):
        results.append(validate_problem(inv.problem, int(prog.config["limits"]["problem_max_words"])))
    if artifact in ("literature", "all"):
        if inv.sources.exists() or artifact == "literature":
            results.append(validate_literature(inv.sources, prog.root))
    if artifact in ("hypotheses", "hypothesis"):
        if not hyp_ids:
            raise CraftError("no hypotheses yet: write hypotheses/H1.md")
        for h in hyp_ids:
            hyp_result(h, strict=True)
    elif artifact in hyp_ids:
        hyp_result(artifact, strict=True)
    elif artifact == "all":
        for h in hyp_ids:
            hyp_result(h, strict=False)
    if artifact in ("experiments", "all"):
        results += [validate_plan(r, e) for e in inv.experiment_names() if inv.experiment_plan(e).exists()]
    if artifact == "closure" or (artifact == "all" and inv.closure.exists()):
        results.append(validate_closure(inv.closure, r))
    if not results and not notes and not ideas:
        if artifact in ("problem", "literature", "hypotheses", "hypothesis", "experiments", "all"):
            echo("Nothing to validate yet.")
            return
        raise CraftError(f"'{artifact}' is not problem, literature, hypotheses, experiments, closure, all, or a hypothesis "
                         f"id ({', '.join(hyp_ids) or 'none yet'})")
    ok = True
    for res in results:
        echo(res.render())
        ok = ok and res.ok
    from .artifacts.fields import unrecognised

    for h in ideas:
        echo(f"hypotheses/{h}.md: a parked idea (claim only), valid as an idea. To review it, flesh it out into a full "
             f"draft ({', '.join(DESIGN_FIELDS)}); `craft validate {h} --full` lists each missing element.")
        for field_, msg in unrecognised(read_doc(inv.hypothesis(h))[0], "hypothesis"):
            echo(f"  [warning] {field_}: {msg}")
    for res in notes:
        echo(f"{res.artifact}: incomplete draft (`craft validate {Path(res.artifact).stem}` for details)")
    linked = [inv.hypothesis(h) for h in hyp_ids] + [inv.experiment_plan(e) for e in inv.experiment_names()]
    for doc in linked if artifact in ("all", "hypotheses", "hypothesis", "experiments") or artifact in hyp_ids else []:
        if doc.exists() and (artifact not in hyp_ids or doc == inv.hypothesis(artifact)):
            for ref in registry.unresolved_refs(prog, inv, read_doc(doc)[0].get("derived_from") or ""):
                echo(f"  [warning] {inv.rel(doc)}: derived_from names {ref}, which is "
                     + ("no file in the investigation or the programme" if registry.is_path_ref(ref)
                        else "no hypothesis in the programme"))
    if not ok:
        raise typer.Exit(code=1)


# ------------------------------------------------------------------ review

class _NotDue(CraftError):
    """A hypothesis with nothing to review (registered and unchanged, dropped); quiet unless named."""


@review_app.callback()
def review_root(ctx: typer.Context,
                hyp: list[str] = typer.Option([], "--hyp", help="Review only this hypothesis (repeatable). Default: every one that is ready.")) -> None:
    """Run the independent referee on every hypothesis that is ready. A clean pass registers it (a tagged commit)."""
    if ctx.invoked_subcommand is None:
        _review(hyp)


def _review(hyp: list[str]) -> None:
    prog, r = _open()
    _no_holds(r, "request review")
    if not r.approved:
        raise CraftError("the problem statement has not been approved yet; hypotheses are reviewed after the "
                         "researcher types `/craft-approve`.")
    inv = r.inv
    if inv.sources.exists():
        lv = validate_literature(inv.sources, prog.root)
        if not lv.ok:
            raise CraftError("the literature map is not complete:\n" + lv.render())
    targets = [_local(h, r) for h in hyp] or inv.hypothesis_ids()
    if not targets:
        raise CraftError("no hypotheses to review: write hypotheses/H1.md first")
    due, skipped = [], []
    for hid in targets:
        try:
            step = _review_step(r, hid)
            if step == "new-cycle" and r.hyp(hid).registered:
                k = r.hyp(hid).cycle + 1
                if not hyp:  # an edited registered hypothesis is re-reviewed only when named
                    skipped.append(f"{hid}: registered, and edited since; `craft review --hyp {hid}` re-reviews it, "
                                   f"which takes it out of registered and starts review cycle {k}")
                    continue
                echo(f"Re-reviewing {hid}: edited since registration. It leaves registered now and starts review "
                     f"cycle {k}; a clean pass registers the edited version.")
            due.append((hid, step))
        except _NotDue as e:
            if hyp:
                raise CraftError(str(e)) from None
        except CraftError as e:
            if hyp:
                raise
            first = str(e).splitlines()[0]
            skipped.append(f"{hid}: {first}" + (f" (`craft validate {hid}` for details)" if "not complete" in first else ""))
    if not due:
        raise CraftError("nothing is ready for review:\n  " + ("\n  ".join(skipped) or "every hypothesis is registered and unchanged"))
    made: list[str] = []
    for hid, step in due:
        made += _run_review(prog, r, hid, step)
        r.refresh()
    _push(r, made)
    reviewed = [hid for hid, _ in due]
    for other in inv.hypothesis_ids():
        for by, oid, where in registry.named_by_siblings(r, other, reviewed):
            echo(f"Warning — {other} is registered, but the referee on {by} raised {by}:{oid} as blocking and found the "
                 f"same construction in {where}. {other}'s registration stands (CRAFT records, it does not lock); the "
                 f"researcher decides whether to fix it in hypotheses/{other}.md and re-review (`craft review --hyp {other}`).")
    for line in skipped:
        echo(f"Not reviewed — {line}")


def _review_step(r: rc.InvRecord, hid: str) -> str:
    """What reviewing `hid` means right now: 'round1', 'round2' or 'new-cycle'. Raises with the reason otherwise."""
    path = r.inv.hypothesis(hid)
    if not path.exists():
        raise _NotDue(f"hypotheses/{hid}.md does not exist")
    fm, _ = read_doc(path)
    if fm.get("dropped"):
        raise _NotDue(f"{hid} is dropped ({fm['dropped']})")
    rec = r.hyp(hid)
    limit = int(r.prog.config["limits"]["review_rounds"])

    def complete() -> None:
        if is_idea(fm):
            raise CraftError(f"{hid} is a parked idea (claim only); it is reviewed once it is fleshed out into a full draft")
        v = validate_hypothesis(path)
        if not v.ok:
            raise CraftError(f"{hid} is not complete enough to review:\n" + v.render())

    if rec.registered:
        reg_fm = split_frontmatter(r.registered_text(hid) or "")[0]
        if registry.judged_signature(fm) == registry.judged_signature(reg_fm):
            raise _NotDue(f"{hid} is registered; nothing review judged has changed since ({rec.reg.name})")
        bearing = registry.evidence_for(r, hid)
        if bearing:
            raise CraftError(
                f"{hid} changed after evidence bearing on its criteria was produced ({', '.join(bearing[:5])}), so it cannot "
                "be registered again: criteria fixed after the data are not a pre-registration. Its verdicts stay computed "
                "against the registered version, and any criteria change is shown as post-hoc. To test the new version "
                f"confirmatorily, write it as a new hypothesis (derived_from: {hid}) and review that. (Evidence that reports "
                f"only other metrics, such as a kill-criterion pilot, does not block re-registration.)"
            )
        complete()
        return "new-cycle"
    if rec.rounds and rec.open_blocking:
        last = rec.rounds[-1]
        if rec.exhausted(limit):
            then = git.show(r.root, last.tag.name, r.filed(f"hypotheses/{hid}.md"))
            if then == path.read_text(encoding="utf-8"):
                raise CraftError(
                    f"review of {hid} is capped at {limit} rounds and round {last.n} left blocking objections unresolved "
                    f"({', '.join(last.blocking_open)}). The remaining items must be genuinely fixed in hypotheses/{hid}.md; "
                    f"then `craft review --hyp {hid}` starts a new review cycle. Arguing them down is not a path."
                )
            complete()
            return "new-cycle"
        missing = [i for i in last.blocking_open if i not in rec.responses]
        if missing:
            raise CraftError(
                f"every blocking objection on {hid} must be answered before the next round: missing responses for "
                + ", ".join(f"{hid}:{m}" for m in missing)
                + ". Use `craft review respond <H:O> --pointer <doc#section> --note ...`."
            )
        return "round2"
    complete()
    return "new-cycle" if rec.rounds else "round1"


def _run_review(prog: Programme, r: rc.InvRecord, hid: str, step: str) -> list[str]:
    """One referee round, committed with the investigation and tagged; a clean round is also the registration."""
    rec = r.hyp(hid)
    inv = r.inv
    path = inv.hypothesis(hid)
    limit = int(prog.config["limits"]["review_rounds"])
    if step == "round2":
        cycle, n = rec.cycle, len(rec.rounds) + 1
    else:
        cycle, n = rec.cycle + 1, 1
        if rec.cycle:
            echo(f"{hid}: starting review cycle {cycle} (earlier rounds stay in review/{hid}/ and their tags).")
    cfg = prog.config["referee"]
    backend = os.environ.get("CRAFT_REFEREE_BACKEND") or cfg.get("backend", "claude")
    note = credential_note(cfg, backend)
    if note:
        echo(f"{hid}: {note}")
    if n == 1:
        siblings = sibling_ids(inv, hid)
        sys_p, user_p = build_round1_prompt(inv, hid, siblings)
        data = _run_checked(cfg, sys_p, user_p, rv.ROUND1_SCHEMA, n, hid, lambda d: rv.check_round1(d, siblings))
        objections = data.get("objections", [])
        blocking = [o["id"] for o in objections if o["severity"] == "blocking"]
        advisory = [o["id"] for o in objections if o["severity"] == "advisory"]
    else:
        prev = rec.rounds[-1]
        round1 = json.loads(inv.review_round(hid, cycle, 1).read_text(encoding="utf-8"))
        old = git.show(r.root, prev.tag.name, r.filed(f"hypotheses/{hid}.md")) or ""
        diff = "".join(difflib.unified_diff(old.splitlines(True), path.read_text(encoding="utf-8").splitlines(True),
                                            f"hypotheses/{hid}.md (round {prev.n})", f"hypotheses/{hid}.md (now)"))
        sys_p, user_p = build_round2_prompt(inv, hid, round1, rec.responses, diff)
        data = _run_checked(cfg, sys_p, user_p, rv.ROUND2_SCHEMA, n, hid, lambda d: rv.check_round2(d, prev.blocking_open))
        objections = []
        blocking = [j["id"] for j in data.get("judgements", []) if j["decision"] == "unresolved" and j["id"] in prev.blocking_open]
        advisory = prev.advisory
    rp = inv.review_round(hid, cycle, n)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    inv.review_prompt(hid, cycle, n).write_text(f"# System\n\n{sys_p}\n\n# Documents and instructions\n\n{user_p}\n",
                                                encoding="utf-8")
    when = now_iso()
    clean = not blocking
    git.commit(prog.root, [r.rel("").rstrip("/")],
               f"craft: {r.inv_id} {hid} review cycle {cycle} round {n}" + (" (registered)" if clean else ""))
    k = git.next_number([x.tag for x in rec.rounds_all])
    rtag = git.make_tag(prog.root, f"{rc.tag_base(r.inv_id)}{hid}/review-{k}",
                        {"kind": "review", "hypothesis": hid, "cycle": cycle, "round": n, "blocking_open": blocking,
                         "advisory": advisory, "backend": backend, "when": when, "file": inv.rel(rp)})
    made = [rtag.name]
    echo(f"{hid}: review round {n} ({backend}) written to {prog.relpath(rp)} ({rtag.name})")
    if n == 1:
        for o in objections:
            echo(f"  [{o['severity']}] {hid}:{o['id']} ({o['category']}) -> {o['target']['document']} § {o['target']['section']}")
            echo(f"      {o['statement']}")
            echo(f"      adequate answer: {o['adequate_answer']}")
            if o.get("also_in"):
                echo(f"      same construction in: {', '.join(o['also_in'])}")
    else:
        for j in data.get("judgements", []):
            echo(f"  {hid}:{j['id']}: {j['decision']} — {j['reason']}")
    if clean:
        g = git.next_number(rec.regs)
        reg = git.make_tag(prog.root, f"{rc.tag_base(r.inv_id)}{hid}/reg-{g}",
                           {"kind": "registration", "hypothesis": hid, "cycle": cycle, "round": n, "review": rtag.name,
                            "when": when})
        made.append(reg.name)
        adv = f" {len(advisory)} advisory note(s) recorded." if advisory else ""
        echo(f"{hid}: no blocking objections.{adv} {hid} is now REGISTERED ({reg.name}): its criteria are binding as "
             "committed there, evidence committed after it may back them, and verdicts read the criteria from that tag. "
             "The file stays editable; a later change to its criteria is shown as post-hoc in every verdict.")
        return made
    echo(f"{hid}: {len(blocking)} blocking objection(s) open: {', '.join(blocking)}.")
    if n >= limit:
        echo(f"Round cap reached for {hid}: these must be genuinely fixed in hypotheses/{hid}.md; then "
             f"`craft review --hyp {hid}` starts a new cycle.")
    else:
        echo(f"Change the design, then `craft review respond {hid}:<id> --pointer <doc#section> --note ...` for each, "
             "then `craft review` again for round 2.")
    return made


def _run_checked(cfg, sys_p, user_p, schema, n, hid, checker) -> dict:
    data = run_referee(cfg, sys_p, user_p, schema, n, hid)
    problems = checker(data)
    if problems:
        data = run_referee(cfg, sys_p + "\n\nYour previous output was rejected: " + "; ".join(problems), user_p, schema, n, hid)
        problems = checker(data)
        if problems:
            raise CraftError("referee output rejected twice: " + "; ".join(problems))
    return data


@review_app.command("respond")
def review_respond(objection_id: str = typer.Argument(..., help="Objection, e.g. H1:O2 (or O2 when unambiguous)."),
                   pointer: str = typer.Option(..., "--pointer", help="doc#section that changed, e.g. hypotheses/H1.md#criteria"),
                   note: str = typer.Option(..., "--note")) -> None:
    """File the author's response to a blocking objection (a pointer to the design change)."""
    prog, r = _open()
    if ":" in objection_id:
        hid, oid = _local(objection_id, r).split(":", 1)
    else:
        hits = [h for h, rec in r.hyps.items() if objection_id in rec.open_blocking]
        if len(hits) != 1:
            raise CraftError(f"{objection_id} is open on {len(hits)} hypotheses ({', '.join(hits) or 'none'}); write it as <H>:{objection_id}")
        hid, oid = hits[0], objection_id
    rec = r.hyp(hid)
    if oid not in rec.open_blocking:
        raise CraftError(f"{oid} is not an open blocking objection on {hid} (open: {', '.join(rec.open_blocking) or 'none'})")
    if rec.exhausted(int(prog.config["limits"]["review_rounds"])):
        raise CraftError(f"{hid}'s review is capped; fix the design and start a new cycle with `craft review --hyp {hid}`")
    last = rec.rounds[-1]
    rf = r.inv.review_responses(hid, last.cycle, last.n)
    prior = rf.read_text(encoding="utf-8") if rf.exists() else ""
    one = " ".join(note.split())
    rf.write_text(prior + f"## {oid}\n\n- pointer: {pointer}\n- note: {one}\n- when: {now_iso()}\n\n", encoding="utf-8")
    responses = rc.read_responses(rf)
    remaining = [i for i in last.blocking_open if i not in responses]
    echo(f"Response to {hid}:{oid} filed. Remaining unanswered on {hid}: {', '.join(remaining) or 'none'}.")


# ------------------------------------------------------------------ verdict

@app.command()
def verdict(experiment: str,
            criterion: str = typer.Option(..., "--criterion", help="H1:C1 (or C1 when unambiguous), or a kill criterion id like K1."),
            evidence: Path = typer.Option(..., "--evidence", help="Evidence file under experiments/<exp>/evidence/, committed."),
            metric: Optional[str] = typer.Option(None, "--metric", help="Metric key in the evidence file (default: the criterion's metric)."),
            exploratory: list[Path] = typer.Option([], "--exploratory", help="Exploratory dirs/files to link for transparency (never evidence)."),
            seed: list[str] = typer.Option([], "--seed"),
            dry_run: bool = typer.Option(False, "--dry-run", help="Check that an evidence file (anywhere, e.g. a dry run on "
                                         "synthetic data) would be accepted for this criterion. Records nothing; shows no label.")) -> None:
    """The gate: check the evidence against git, compute the label against the registered criterion, commit and tag it."""
    prog, r = _open()
    criterion = _local(criterion, r)
    if dry_run:
        return _dry_run(r, criterion, evidence, metric, seed)
    _no_holds(r, "file a verdict")
    if not verify.remote_name(r):
        raise CraftError("the repository has no remote to keep the record, so it could be rewritten unseen. The "
                         "researcher adds the programme's remote (`git remote add origin <url>`, protected against "
                         "force-pushes and deleting or moving tags); verdicts are filed once there is one. With several "
                         "remotes, `remote:` in craft.yaml says which.")
    if not r.approved:
        raise CraftError("the problem statement has not been approved yet; verdicts come after `/craft-approve` and review.")
    inv = r.inv
    kills = {k["id"]: k for k in _approved_kills(r)}
    is_kill = ":" not in criterion and criterion in kills
    if is_kill:
        k = kills[criterion]
        if k.get("metric") is None:
            raise CraftError(f"kill criterion {criterion} names no metric, op and value, so it is judged by the researcher, "
                             "not computed; report what you observed and let them decide.")
        base_tag, key = r.problem_approvals[-1], criterion
        crit = {"metric": k["metric"], "op": k["op"], "threshold": k["value"], "deterministic": k.get("deterministic"),
                "interval_method": k.get("interval_method")}
        hv = None
    else:
        hid, cname = _resolve_criterion(r, criterion, kills)
        key = f"{hid}:{cname}"
        hv = registry.hyp_view(r, hid)
        if not hv.rec.registered:
            raise CraftError(
                f"{hid} is not registered (status: {hv.status}); verdicts are computed only against criteria that review "
                f"fixed before the data. Run `craft review` first. {registry.blocked_reason(r)}")
        base_tag = hv.rec.reg
        _registration_stands(r, hid, base_tag)
        reg_crits = criteria_table(hv.registered_fm)
        if cname not in reg_crits:
            raise CraftError(f"{cname} is not a criterion of {hid} as registered at {base_tag.name} ({', '.join(reg_crits)})")
        crit = reg_crits[cname]
        view = registry.exp_view(r, experiment)
        if view.has_plan and view.exploratory:
            raise CraftError(f"experiment {experiment} is planned as exploratory; exploratory results never back a criterion.")
        if view.has_plan and view.tests and key not in view.tests:
            raise CraftError(f"experiments/{experiment}/plan.md tests {', '.join(view.tests)}, not {key}; an experiment "
                             "backs the criteria its plan named, so plan the experiment for this criterion.")
    ev = _resolve_evidence(inv, experiment, evidence)
    ev_rel = prog.relpath(ev).as_posix()
    dirty = git.dirty(prog.root)
    if dirty:
        shown = ", ".join(dirty[:8]) + (f" and {len(dirty) - 8} more" if len(dirty) > 8 else "")
        raise CraftError(f"the working tree has uncommitted changes ({shown}). A verdict needs everything the evidence "
                         "depends on committed: commit the code, data, lock file and evidence, then file the verdict.")
    base = base_tag.commit
    first = git.first_commit_of(prog.root, ev_rel)
    if first is None:
        raise CraftError(f"{inv.rel(ev)} is not committed; commit it (with the code and data that produced it) first.")
    what = f"{hid} was registered ({base_tag.name})" if hv else f"the problem statement was approved ({base_tag.name})"
    if first == base or not git.is_ancestor(prog.root, base, first):
        raise CraftError(
            f"{inv.rel(ev)} was committed at {first[:10]}, which does not come after {what}: data that existed before "
            f"the criteria were fixed cannot back them. Move it to experiments/{experiment}/exploratory/ and rerun.")
    data = load_evidence(ev)
    name = metric or crit["metric"]
    det = crit.get("deterministic") or None
    problems = missing_fields(data, name, seed, det, crit.get("interval_method"))
    if problems:
        raise CraftError(f"{inv.rel(ev)} cannot back a verdict yet. Everything missing:\n  - " + "\n  - ".join(problems))
    run = _run_record(prog, data, base, first, what, inv.rel(ev))
    inputs = _inputs(r, data, first, inv.rel(ev))
    m = extract(data, name, det)
    seeds = seed or m.seeds or []
    if run.get("seeds") is not None:
        extra = [x for x in seeds if x not in run["seeds"] and str(x) not in map(str, run["seeds"])]
        if extra:
            raise CraftError(f"{inv.rel(ev)} used seeds {', '.join(map(str, extra))}, which its run record does not list "
                             f"(run.seeds: {run['seeds']}); inputs generated from seeds are determined by the generator's "
                             "commit and those seeds, so rerun with the seeds recorded.")
    links = _exploratory_links(inv, experiment, exploratory)
    if is_kill:
        op, value, judged_on = crit["op"], float(crit["threshold"]), kill_judged_on(k)
        met, x, how = kill_met(op, value, m.point, None if m.deterministic else m.ci_low,
                               None if m.deterministic else m.ci_high, judged_on)
        label = "kill-met" if met else "kill-not-met"
        rationale = f"{how} {x:.6g} {'meets' if met else 'does not meet'} the kill condition {op} {value}"
        post_hoc = None
    else:
        op, thr, judged_on = crit["op"], float(crit["threshold"]), crit.get("judged_on") or "interval"
        label, rationale = label_for(m, op, thr, judged_on)
        post_hoc = _post_hoc(hv, cname, crit, data, metric)
    earlier = [str(t.data.get("label")) for t in r.filings(key)]
    siblings = [] if is_kill else [(v.criterion, str(v.tag.data.get("run") or "")) for v in r.verdicts
                                   if not v.is_kill and v.criterion.split(":")[0] == hid and v.criterion != key]
    disclosed = verify.verdict_disclosures(r, key, run["commit"], base_tag.name, siblings,
                                           post_hoc["note"] if post_hoc and post_hoc.get("changed") else None,
                                           earlier or None)
    vfm = {
        "experiment": experiment, "criterion": key, "label": label, "rationale": rationale,
        "metric": m.metric, "op": op, "threshold": float(crit["threshold"]),
        "observed": m.point, "ci95": None if m.deterministic else [m.ci_low, m.ci_high], "n": m.n, "unit": m.unit,
        "uncertainty_source": m.source, "deterministic": m.deterministic,
        "judged_on": None if m.deterministic else judged_on, "interval_method": m.interval_method,
        "evidence": [{"path": inv.rel(ev), "commit": first}],
        "run": run, "seeds": seeds, "inputs": inputs or None,
        "registration" if hv else "problem_approval": base_tag.name,
        "exploratory_links": links,
        "exploratory_note": "linked for transparency; none of these numbers are evidence for any criterion" if links else None,
        "post_hoc": post_hoc,
        "disclosures": disclosed,
        "created": now_iso(),
    }
    if is_kill:
        vfm.update({"hypothesis": None, "kind": "kill-criterion", "condition": k.get("condition")})
    else:
        vfm["hypothesis"] = hid
    if m.source == "ci" and m.ci_low == m.ci_high:
        vfm["uncertainty_note"] = "zero-width interval given; the criterion is not registered as deterministic"
    elif m.source == "ci" and not crit.get("interval_method"):
        vfm["uncertainty_note"] = (f"the evidence supplied its own interval ({m.interval_method or 'method not stated'}) "
                                   "and the criterion registers no interval_method, so CRAFT cannot check that it was "
                                   "computed as registered")
    title = "Kill check" if is_kill else "Verdict"
    body = [f"# {title} — {experiment} / {key}: **{label.upper()}**", ""]
    if is_kill:
        body.append(f"Kill criterion {key} (as approved at {base_tag.name}): {k.get('condition')} ({m.metric} {op} {value})")
    else:
        judged = "" if m.deterministic or judged_on == "interval" else f"; judged on the {judged_on.replace('_', ' ')}"
        body.append(f"Criterion {key} (as registered at {base_tag.name}): {m.metric} {op} {thr}{judged} under: {crit.get('conditions')}")
    body += [f"Observed: {_observed(m)} — {rationale}", "",
             f"Evidence: `{inv.rel(ev)}` (committed at {first[:10]})",
             f"Produced at commit {run['commit'][:10]} by `{run['command']}`; seeds {seeds}"]
    if vfm.get("uncertainty_note"):
        body += ["", f"NOTE: {vfm['uncertainty_note']} (the interval was supplied, not estimated)."]
    for d in disclosed:
        body += ["", f"DISCLOSED: {d}"]
    if post_hoc and not post_hoc.get("changed"):
        body += ["", "NOTE: " + post_hoc["note"]]
    if links:
        body += ["", "Exploratory (not evidence): " + ", ".join(f"`{x}`" for x in links)]
    vpath = inv.verdict(experiment, key)
    vpath.write_text(render_verdict(vfm, body), encoding="utf-8")
    v_rel = prog.relpath(vpath).as_posix()
    git.commit(prog.root, [v_rel], f"craft: {r.inv_id} verdict {key} ({experiment}): {label}")
    n = git.next_number([t for t in r.filings(key) if t.data.get("experiment") == experiment])
    tag = git.make_tag(prog.root, f"{rc.tag_base(r.inv_id)}verdict/{experiment}/{rc.crit_slug(key)}-{n}",
                       {"kind": "verdict", "experiment": experiment, "criterion": key, "label": label,
                        "file": inv.rel(vpath), "run": run["commit"], "base": base_tag.name, "evidence": inv.rel(ev), "inputs": [i["path"] for i in inputs if i["path"].rsplit("/", 1)[-1].startswith("verdict-")],
                        "post_hoc": bool(post_hoc and post_hoc.get("changed")), "when": vfm["created"]})
    r.refresh()
    _push(r, [t.name for t in r.tags_under("")])
    echo(f"{title} for {key} ({experiment}): {label.upper()} — {rationale}. Written to {inv.rel(vpath)} ({tag.name})."
         + (f" NOTE: {vfm['uncertainty_note']}." if vfm.get("uncertainty_note") else ""))
    for d in disclosed:
        echo(f"DISCLOSED: {d}")
    if is_kill:
        if label == "kill-met":
            echo(f"KILL CRITERION {key} MET. The researcher decides whether to close the investigation or what to "
                 "pursue instead; tell them, write closure.md (anomalies -> open questions), and do not start new runs "
                 "unless they say so. Evidence already produced can still be judged.")
            found = registry.unjudged_evidence(r)
            if found:
                echo(f"Evidence already produced that still has no verdict (judge it before closing): {registry.unjudged_text(found)}")
        return
    for kk in kills.values():
        if kk.get("metric") and kk["metric"] in _metric_names(data) and not any(v.criterion == kk["id"] and v.tag.data.get("evidence") == inv.rel(ev) for v in r.verdicts):
            echo(f"This evidence also reports {kk['metric']}, the metric of kill criterion {kk['id']}: judge it with "
                 f"`craft verdict {experiment} --criterion {kk['id']} --evidence {evidence}` before planning more work.")
    hv = registry.hyp_view(r, hid)
    left = f"; still untested: {', '.join(hv.untested)}" if hv.untested else ""
    basis = f" ({hv.label_basis()})" if hv.label_basis() else ""
    echo(f"{hid} is now {hv.status}{basis}{left}. Propose up to three follow-ups grounded in this result (a question in "
         "questions.md, a hypothesis in hypotheses/, or an experiment plan) with "
         f"`derived_from: {inv.rel(vpath)}`, and write the ones the researcher accepts.")


def _approved_kills(r: rc.InvRecord) -> list[dict]:
    """Kill criteria as the researcher last approved them (problem.md at the newest approval tag)."""
    text = git.show(r.root, r.problem_approvals[-1].name, r.filed("problem.md")) if r.approved else None
    return kill_criteria(split_frontmatter(text)[0]) if text else []


def _registration_stands(r: rc.InvRecord, hid: str, reg) -> None:
    """A registration tag must sit on the commit of a clean referee round for this hypothesis."""
    review = str(reg.data.get("review") or "")
    rnd = next((x for x in r.hyp(hid).rounds_all if x.tag.name == review), None)
    ok = rnd is not None and rnd.tag.commit == reg.commit and not rnd.blocking_open
    if ok:
        rel = f"review/{hid}/c{rnd.cycle}-round-{rnd.n}.json"
        text = git.show(r.root, reg.name, r.filed(rel))
        ok = text is not None
        if ok and rnd.n == 1:
            try:
                ok = not [o for o in json.loads(text).get("objections", []) if o.get("severity") == "blocking"]
            except ValueError:
                ok = False
    if not ok:
        raise CraftError(f"{reg.name} does not sit on a clean referee round for {hid} (its commit holds no review round "
                         "without blocking objections), so it is not a registration CRAFT made. Ask the researcher; "
                         f"`craft review --hyp {hid}` registers it properly.")


def _run_record(prog: Programme, data: dict, base: str, first: str, what: str, ev_rel: str) -> dict:
    run = data.get("run") or {}
    sha = git.resolve(prog.root, str(run.get("commit") or ""))
    if sha is None:
        raise CraftError(f"{ev_rel}: run.commit {run.get('commit')!r} is not a commit in this repository; record "
                         "`git rev-parse HEAD` as it was when the run started.")
    if not git.is_ancestor(prog.root, base, sha):
        raise CraftError(f"{ev_rel} was produced at commit {sha[:10]}, which does not come after {what}: the code and "
                         "data that produced it predate the fixed criteria. Rerun from a later commit.")
    if not git.is_ancestor(prog.root, sha, first):
        raise CraftError(f"{ev_rel} was committed at {first[:10]}, which does not descend from its run commit "
                         f"{sha[:10]}; commit the evidence on top of the commit that produced it.")
    out = {"commit": sha, "command": str(run.get("command"))}
    if run.get("seeds") is not None:
        out["seeds"] = list(run["seeds"])
    return out


def _inputs(r: rc.InvRecord, data: dict, first: str, ev_rel: str) -> list[dict]:
    """Files the evidence names under `inputs`: data it read (a fetched file included) or verdicts it combines.
    Each must be committed no later than the evidence, and a cited verdict must be one CRAFT filed, unedited."""
    root = r.prog.root
    out = []
    for raw in data.get("inputs") or []:
        rel = str(raw.get("path") if isinstance(raw, dict) else raw)
        path = r.inv.root / rel if (r.inv.root / rel).exists() else root / rel
        prel = r.prog.relpath(path).as_posix() if path.exists() else rel
        fc = git.first_commit_of(root, prel) if path.exists() else None
        if fc is None:
            raise CraftError(f"{ev_rel} names input {rel}, which is not a committed file. Commit an input the moment it is "
                             "fetched, then produce the evidence from it.")
        if not git.is_ancestor(root, fc, first):
            raise CraftError(f"{ev_rel} was committed at {first[:10]}, before its input {rel} was committed ({fc[:10]}): "
                             "evidence cannot cite an input recorded after it. Rerun after committing the input.")
        inner = r.inv.rel(path) if path.is_relative_to(r.inv.root) else prel
        if path.name.startswith("verdict-") and path.suffix == ".md":
            v = next((v for v in r.verdicts if v.file == inner), None)
            if v is None:
                raise CraftError(f"{ev_rel} cites {rel}, which is not a filed verdict; file it with `craft verdict` first.")
            if git.show(root, v.tag.name, r.filed(inner)) != path.read_text(encoding="utf-8"):
                raise CraftError(f"{ev_rel} cites {rel}, which was edited after it was filed ({v.tag.name}).")
        out.append({"path": inner, "commit": fc})
    return out


def _dry_run(r: rc.InvRecord, criterion: str, evidence: Path, metric: Optional[str], seed: list[str]) -> None:
    """Would `craft verdict` accept this evidence file for this criterion? A format check only: it never
    records anything and never computes a label, so it cannot be used to look at a result early."""
    pfm, _ = read_doc(r.inv.problem)
    kills = {k["id"]: k for k in kill_criteria(pfm)}
    if ":" not in criterion and criterion in kills:
        k = kills[criterion]
        crit, label = {"metric": k.get("metric"), "deterministic": k.get("deterministic"),
                       "interval_method": k.get("interval_method")}, f"kill criterion {criterion}"
        if not crit["metric"]:
            raise CraftError(f"kill criterion {criterion} names no metric; it is judged by the researcher")
    else:
        if ":" in criterion:
            hid, cname = criterion.split(":", 1)
        else:
            hits = [h.id for h in registry.all_hypotheses(r) if criterion in h.criteria]
            if len(hits) != 1:
                raise CraftError(f"'{criterion}' names {len(hits)} criteria; write it as <H>:{criterion}")
            hid, cname = hits[0], criterion
        hv = registry.hyp_view(r, hid)
        if cname not in hv.criteria:
            raise CraftError(f"{hid} has no criterion {cname} ({', '.join(hv.criteria) or 'none'})")
        crit = hv.criteria[cname]
        label = f"{hid}:{cname} ({'as registered' if hv.rec.registered else 'as drafted; not registered yet'})"
    ev = evidence.resolve()
    if not ev.is_file():
        raise CraftError(f"{evidence} does not exist")
    data = load_evidence(ev)
    name = metric or crit["metric"]
    det = crit.get("deterministic") or None
    problems = missing_fields(data, name, seed, det, crit.get("interval_method"))
    if problems:
        echo(f"DRY RUN — {evidence} would NOT be accepted for {label}. Everything missing:")
        for p in problems:
            echo(f"  - {p}")
        raise typer.Exit(code=1)
    m = extract(data, name, det)
    stated = m.interval_method or (f"method not stated; the evidence states it as \"interval_method\" (flat shape: "
                                   f"\"{name}_interval_method\")")
    how = {"values": f"{m.n} per-run values (t interval)",
           "ci": f"a supplied interval ({stated})"
                 + ("" if crit.get("interval_method") else "; the criterion registers no interval_method, so the verdict "
                    "will note that the method was not checked"),
           "deterministic": f"a single value (deterministic: {det})"}[m.source]
    how += (", judged on: point (deterministic)" if m.source == "deterministic"
            else f", judged on: {crit.get('judged_on') or 'interval'}")
    echo(f"DRY RUN — {evidence} would be accepted for {label}: metric {name} with {how}; seeds and run record present. "
         "Nothing was recorded and no label was computed. For the real verdict the file must be under "
         "experiments/<exp>/evidence/, committed after registration, with a clean working tree.")


def _resolve_criterion(r: rc.InvRecord, ref: str, kills: dict) -> tuple[str, str]:
    """`H1:C1`, or a bare `C1` when exactly one registered hypothesis has it."""
    if ":" in ref:
        hid, cname = ref.split(":", 1)
        return hid, cname
    hits = [h.id for h in registry.all_hypotheses(r) if h.rec.registered and ref in h.criteria]
    if len(hits) == 1:
        return hits[0], ref
    if not hits:
        raise CraftError(
            f"'{ref}' is neither a criterion of a registered hypothesis (write it as H1:C1) nor a kill criterion "
            f"in the approved problem.md ({', '.join(kills) or 'none'})")
    raise CraftError(f"'{ref}' is a criterion of several hypotheses ({', '.join(hits)}); write it as <H>:{ref}")


def _post_hoc(hv: registry.HypView, cname: str, reg: dict, data: dict, metric: Optional[str]) -> dict | None:
    """If the criteria were changed after registration, say how, and what the changed criterion would conclude."""
    if not hv.post_hoc:
        return None
    cur = criteria_table(hv.fm).get(cname)
    if cur is None:
        return {"changed": True, "note": f"{cname} was removed from hypotheses/{hv.id}.md after registration. "
                                         "The label above is the pre-registered one."}
    keys = ("metric", "op", "threshold", "conditions", "judged_on", "interval_method")
    diffs = [f"{k} {reg.get(k)!r} -> {cur.get(k)!r}" for k in keys if reg.get(k) != cur.get(k)]
    if not diffs:
        return {"changed": False, "note": f"other criteria or the outcome rule of {hv.id} changed after registration; "
                                          f"{cname} itself is unchanged."}
    out = {"changed": True, "now": {k: cur.get(k) for k in keys}}
    try:
        m2 = extract(data, metric if metric and cur.get("metric") == reg.get("metric") else cur["metric"],
                     cur.get("deterministic") or None)
        label2, _ = label_for(m2, cur["op"], float(cur["threshold"]), cur.get("judged_on"))
        out["label_under_changed_criterion"] = label2
        tail = f" Under the changed criterion this would be {label2.upper()}."
    except (CraftError, KeyError, TypeError, ValueError):
        tail = " The changed criterion cannot be evaluated from this evidence file."
    out["note"] = (f"{hv.id}:{cname} was changed after registration ({'; '.join(diffs)}).{tail} "
                   "The label above is the pre-registered one.")
    return out


def _exploratory_links(inv: InvestigationPaths, experiment: str, exploratory: list[Path]) -> list[str]:
    links = []
    for x in exploratory:
        xr = x.resolve()
        try:
            xr.relative_to(inv.exploratory_dir(experiment).resolve())
        except ValueError:
            raise CraftError(f"--exploratory {x} must be under experiments/{experiment}/exploratory/")
        links.append(inv.rel(xr))
    return links


def _observed(m) -> str:
    if m.deterministic:
        return f"{m.point:.6g} (deterministic: {m.deterministic}; no interval)"
    method = f", {m.interval_method}" if m.source == "ci" and m.interval_method else ""
    return f"{m.point:.6g} (95% CI [{m.ci_low:.6g}, {m.ci_high:.6g}], n={m.n}{method})"


def _resolve_evidence(inv: InvestigationPaths, experiment: str, evidence: Path) -> Path:
    ev = evidence.resolve()
    try:
        ev.relative_to(inv.evidence_dir(experiment).resolve())
    except ValueError:
        where = "exploratory" if "exploratory" in ev.parts else "outside"
        raise CraftError(
            f"evidence must live under experiments/{experiment}/evidence/. {ev} is {where} that area"
            + (": exploratory numbers are never evidence for a criterion, however good they look." if where == "exploratory" else ".")
        )
    if not ev.exists():
        raise CraftError(f"{ev} does not exist")
    return ev


def _metric_names(data: dict) -> set[str]:
    return registry._reported_metrics(data)


# ------------------------------------------------------------------ researcher decisions (terminal)

def _tty_confirm(preview: str) -> bool:
    lines = preview.rsplit("\n", 1)
    if len(lines) == 2:
        echo(lines[0])
        return confirm(lines[1])
    return confirm(preview)


def _decide(fn) -> None:
    try:
        echo(fn(_prog()))
    except decisions.Declined as e:
        echo(str(e))
        raise typer.Exit(code=1)


@app.command()
def approve(what: Optional[str] = typer.Argument(None, help="problem (the only thing approved)"),
            note: str = typer.Option("", "--note")) -> None:
    """RESEARCHER ONLY. Approve the problem statement, or a changed version of it."""
    require_human("approve")
    if what not in (None, "problem"):
        raise CraftError("only the problem statement is approved; hypotheses are registered by review, and the lock "
                         "file is an ordinary file")
    _decide(lambda prog: decisions.approve_problem(prog, note, _tty_confirm, "terminal"))


@app.command()
def close(note: str = typer.Option("", "--note")) -> None:
    """RESEARCHER ONLY. Close the investigation whenever you choose: outcomes and open threads go to memory, files to the archive."""
    require_human("close")
    _decide(lambda prog: decisions.close(prog, note, _tty_confirm, "terminal"))


@app.command()
def migrate() -> None:
    """Bring the investigation opened under CRAFT 0.5 onto the git record (once; the researcher runs it)."""
    require_human("migrate")
    from . import migrate as mig

    prog = _prog()
    echo(mig.migrate(prog, "terminal"))


@app.command()
def resolve(note: str = typer.Option(..., "--note")) -> None:
    """RESEARCHER ONLY. Accept what put the investigation on hold, after looking at what happened."""
    require_human("resolve")
    _decide(lambda prog: decisions.resolve(prog, note, _tty_confirm, "terminal"))


@app.command()
def correct(entry_id: str = typer.Argument(..., help="Memory entry id, e.g. Q-0004 or F-0002."),
            note: str = typer.Option(..., "--note"),
            evidence: Optional[Path] = typer.Option(None, "--evidence")) -> None:
    """RESEARCHER ONLY. Record a correction to a memory entry; the entry stays as written."""
    require_human("correct")
    _decide(lambda prog: decisions.correct(prog, entry_id, note, evidence, _tty_confirm, "terminal"))


# ------------------------------------------------------------------ status / explain

@app.command()
def status(as_json: bool = typer.Option(False, "--json")) -> None:
    """The board: hypotheses, experiments, open questions, disclosures, holds, and whose turn it is."""
    prog = _prog()
    if as_json:
        out = {}
        for i in rc.open_ids(prog)[:1]:
            r = rc.load(prog, i)
            c = verify.check(r)
            out[i] = registry.public(r, c.holds, verify.disclosures(r) if r.approved else {})
        echo(json.dumps(out, indent=2))
        return
    echo(status_text(prog))


@app.command()
def explain(entry_id: str = typer.Argument(..., help="Memory entry id, e.g. F-0001 or R-0002, or a hypothesis, e.g. inv-001/H1")) -> None:
    """Walk the chain claim -> criterion -> observed -> files and commits, checking every link resolves."""
    text, broken = explain_text(_prog(), entry_id)
    echo(text)
    if broken:
        raise typer.Exit(code=1)


@app.command(hidden=True)
def hook(event: str = typer.Argument(..., help="pre-tool-use | user-prompt-submit | session-start | stop")) -> None:
    """Claude Code hook entry point (reads the hook JSON on stdin)."""
    fn = hooks.EVENTS.get(event)
    if fn is None:
        raise CraftError(f"unknown hook event '{event}'")
    raise typer.Exit(code=fn())


def main() -> None:
    try:
        code = app(standalone_mode=False)  # click returns a typer.Exit code instead of raising it here
        if isinstance(code, int) and code:
            sys.exit(code)
    except CraftError as e:
        typer.echo(f"craft: {e}", err=True)
        sys.exit(e.exit_code)
    except typer.Exit as e:
        sys.exit(e.exit_code)
    except typer.Abort:
        sys.exit(1)


if __name__ == "__main__":
    main()
