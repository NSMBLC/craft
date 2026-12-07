"""`craft` — the one rule engine. Every gate, transition and computation lives here."""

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

from . import __version__, decisions, envlock, hooks, registry
from . import memory as mem
from .artifacts import review as rv
from .artifacts.hypothesis import DESIGN_FIELDS, criteria_table, is_idea, validate_hypothesis
from .artifacts.closure import validate_closure
from .artifacts.literature import add_source, carry_sources, lint_priority_claims, load_sources, validate_literature
from .artifacts.plan import validate_plan
from .artifacts.problem import kill_criteria, validate_problem
from .artifacts.verdict import (compare, extract, kill_judged_on, kill_met, label_for, load_evidence, missing_fields,
                                render_verdict)
from .cli_support import decision_cmd, decision_target, decisions_text, explain_text, load_context, status_text, verify_all
from .human import confirm, require_human
from .integrity import make_writable
from .paths import DEFAULT_CONFIG, PROGRAMME_MARKER, InvestigationPaths, Programme, find_programme_root
from .referee import build_round1_prompt, build_round2_prompt, credential_note, run_referee, sibling_ids
from .state import Acknowledgement, InvestigationState, Phase, ReviewRound, VerdictRef, new_state
from .util import CraftError, now_iso, read_doc, sha256_file, write_yaml

app = typer.Typer(help="CRAFT: disciplined computational research inside a GenAI session.", no_args_is_help=True,
                  add_completion=False)
lit_app = typer.Typer(help="Literature map: sources read in full, consulted from the abstract only, or set aside (Journey 2). Open at any time.", no_args_is_help=True)
review_app = typer.Typer(help="Independent review (Journey 4). `craft review` reviews every hypothesis that is ready.", invoke_without_command=True)
reopen_app = typer.Typer(help="Not needed: nothing is frozen, so there is nothing to reopen.", no_args_is_help=True)


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"craft {__version__}")
        raise typer.Exit()


@app.callback()
def _root(version: bool = typer.Option(False, "--version", callback=_show_version, is_eager=True,
                                       help="Show the installed CRAFT version and exit.")) -> None:
    """CRAFT: disciplined computational research inside a GenAI session."""


app.add_typer(lit_app, name="literature")
app.add_typer(lit_app, name="lit", hidden=True)
app.add_typer(review_app, name="review")
app.add_typer(reopen_app, name="reopen")

INV_OPT = typer.Option(None, "--inv", help="Investigation id (defaults to the only open one).")


def echo(msg: str = "") -> None:
    typer.echo(msg)


def _prog() -> Programme:
    return Programme(find_programme_root())


def _ctx(inv_id: Optional[str]) -> tuple[Programme, InvestigationPaths, InvestigationState]:
    prog = _prog()
    inv, state = load_context(prog, inv_id)
    return prog, inv, state


def _local_ref(ref: str, inv_id: Optional[str]) -> tuple[str, Optional[str]]:
    """`inv-001/H1:C1` -> (`H1:C1`, `inv-001`): a programme-wide reference also names the investigation."""
    ref_inv, local = registry.split_ref(ref)
    if ref_inv is None:
        return ref, inv_id
    if inv_id and inv_id != ref_inv:
        raise CraftError(f"{ref} is a hypothesis of {ref_inv}, but --inv names {inv_id}")
    return local, ref_inv


def _template(name: str) -> str:
    return resources.files("craft.templates").joinpath(name).read_text(encoding="utf-8")


def _write_record(inv: InvestigationPaths, state: InvestigationState, path: Path, text: str) -> str:
    """Write a file only `craft` writes, and record its hash so any later change is detected."""
    path.parent.mkdir(parents=True, exist_ok=True)
    make_writable(path)
    path.write_text(text, encoding="utf-8")
    digest = sha256_file(path)
    state.record(inv.rel(path), digest)
    return digest


# ------------------------------------------------------------------ init

@app.command()
def init(host: str = typer.Option("claude-code", help="Host adapter to install."),
         path: Path = typer.Option(Path("."), help="Programme root (default: current directory).")) -> None:
    """Turn this directory into a CRAFT programme, or refresh an existing one: CRAFT's own block in
    CLAUDE.md, its slash commands and hooks are brought up to the installed version; your files and text are left alone."""
    root = path.resolve()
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
    echo("Next: open your GenAI session here and type /craft-help to see your commands "
         "(/craft-approve, /craft-reject, /craft-close, /craft-resolve, /craft-status).")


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
    for name in ("craft-env", "craft-untaint"):
        retired = claude_dir / "skills" / name / "SKILL.md"
        if retired.exists() and "Researcher decision" in retired.read_text(encoding="utf-8"):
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
    for inv_id in prog.list_investigations():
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
        justification: list[str] = typer.Option([], "--justification", help="Why the acknowledged entry does not settle this (one per --acknowledge)."),
        lock: list[Path] = typer.Option([], "--lock", help="Environment lock file to record as v1 (e.g. uv.lock); repeat for each package manager (--lock uv.lock --lock Cargo.lock).")) -> None:
    """Create an investigation. Refuses while a refuted related claim is unacknowledged."""
    prog = _prog()
    if prog.investigation_dir(inv_id).exists() or (prog.archive_dir / inv_id).exists():
        raise CraftError(f"investigation id '{inv_id}' already exists")
    if len(acknowledge) != len(justification):
        raise CraftError("give exactly one --justification per --acknowledge")
    hits = mem.collisions(prog, topic)
    missing = [h for h in hits if h.id not in set(acknowledge)]
    if missing:
        lines = ["cannot create the investigation: programme memory holds related entries that must be "
                 "acknowledged with a justification first:"]
        for h in missing:
            lines.append(f"  - {h.cite()}")
        lines.append("Cite these to the researcher, ask what has changed, then re-run with "
                     "--acknowledge <id> --justification \"...\" for each.")
        raise CraftError("\n".join(lines))
    for ref in acknowledge:
        if mem.find_entry(prog, ref) is None:
            raise CraftError(f"--acknowledge {ref}: no such memory entry")
    root = prog.investigation_dir(inv_id)
    root.mkdir(parents=True)
    inv = InvestigationPaths(root)
    state = new_state(inv_id, topic)
    acks = []
    for ref, just in zip(acknowledge, justification):
        if not just.strip() or len(just.split()) < 4:
            raise CraftError(f"--justification for {ref} is too thin; state concretely what changed")
        state.acknowledgements.append(Acknowledgement(ref=ref, justification=just, when=now_iso()))
        entry = mem.find_entry(prog, ref) or {}
        acks.append({"ref": ref, "entry": entry.get("claim") or entry.get("question", ""), "justification": just})
    import yaml
    acks_yaml = yaml.safe_dump(acks, default_flow_style=False).strip() if acks else "[]"
    if acks:
        acks_yaml = "\n" + "\n".join("  " + line for line in acks_yaml.splitlines())
    text = _template("problem.md").replace("{id}", inv_id).replace("{acks}", acks_yaml)
    inv.problem.write_text(text, encoding="utf-8")
    inv.literature_dir.mkdir()
    inv.hypotheses_dir.mkdir()
    inv.review_dir.mkdir()
    inv.experiments_dir.mkdir()
    envlock.init_lock(inv, state, lock)
    state.save(root)
    echo(f"Created investigations/{inv_id}/ (phase: framing).")
    if acks:
        echo(f"Recorded {len(acks)} memory acknowledgement(s) in problem.md.")
    echo("Next: interview the researcher about readers and fill problem.md; `craft validate problem`; "
         "then the researcher types `/craft-approve`.")


# ------------------------------------------------------------------ validate / lint

@app.command()
def validate(artifact: str = typer.Argument("all", help="problem | literature | hypotheses | <hypothesis id, e.g. H2> | experiments | closure | all"),
             full: bool = typer.Option(False, "--full", help="For a parked idea: list everything a full draft still needs."),
             inv_id: Optional[str] = INV_OPT) -> None:
    """Check artifacts against their required shape. Reports; never rewrites.

    A parked idea (a claim only) is valid as an idea; `--full` lists what a draft needs. `all` lists
    incomplete drafts without failing; `hypotheses` or an id fails on them.
    """
    artifact, inv_id = _local_ref(artifact, inv_id)
    prog, inv, state = _ctx(inv_id)
    results, notes, ideas = [], [], []
    hyp_ids = inv.hypothesis_ids()
    if artifact == "plans":  # the unit is an experiment; its plan is experiments/<name>/plan.md
        artifact = "experiments"

    def hyp_result(h: str, strict: bool) -> None:
        if not full and is_idea(read_doc(inv.hypothesis(h))[0]):
            ideas.append(h)
            return
        rec = state.hypotheses.get(h)
        hv = validate_hypothesis(inv.hypothesis(h), drafting=not (rec and rec.registered_sha256))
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
        results += [validate_plan(inv, state, e) for e in inv.experiment_names() if inv.experiment_plan(e).exists()]
    if artifact == "closure" or (artifact == "all" and inv.closure.exists()):
        results.append(validate_closure(inv.closure, state))
    if not results and not notes and not ideas:
        if artifact in ("problem", "literature", "hypotheses", "hypothesis", "experiments", "all"):
            echo("Nothing to validate yet.")
            return
        raise CraftError(f"'{artifact}' is not problem, literature, hypotheses, experiments, closure, all, or a hypothesis "
                         f"id ({', '.join(hyp_ids) or 'none yet'})")
    ok = True
    for r in results:
        echo(r.render())
        ok = ok and r.ok
    from .artifacts.fields import unrecognised

    for h in ideas:
        echo(f"hypotheses/{h}.md: a parked idea (claim only), valid as an idea. To review it, flesh it out into a full "
             f"draft ({', '.join(DESIGN_FIELDS)}); `craft validate {h} --full` lists each missing element.")
        for field_, msg in unrecognised(read_doc(inv.hypothesis(h))[0], "hypothesis"):
            echo(f"  [warning] {field_}: {msg}")
    for r in notes:
        echo(f"{r.artifact}: incomplete draft (`craft validate {Path(r.artifact).stem}` for details)")
    linked = [inv.hypothesis(h) for h in hyp_ids] + [inv.experiment_plan(e) for e in inv.experiment_names()]
    for doc in linked if artifact in ("all", "hypotheses", "hypothesis", "experiments") or artifact in hyp_ids else []:
        if doc.exists() and (artifact not in hyp_ids or doc == inv.hypothesis(artifact)):
            for ref in registry.unresolved_refs(prog, inv, read_doc(doc)[0].get("derived_from") or ""):
                echo(f"  [warning] {inv.rel(doc)}: derived_from names {ref}, which is "
                     + ("no file in the investigation or the programme" if registry.is_path_ref(ref)
                        else "no hypothesis in the programme"))
    if artifact == "all":
        docs = [inv.problem, inv.lit_map] + [inv.hypothesis(h) for h in hyp_ids]
        for doc in docs:
            if doc.exists():
                for prob in lint_priority_claims(doc, inv.sources):
                    echo(f"  [error] {inv.rel(doc)}: {prob}")
                    ok = False
    if not ok:
        raise typer.Exit(code=1)


@app.command()
def renumber(old: str = typer.Argument(..., help="The unregistered hypothesis, e.g. H3."),
             new: str = typer.Argument(..., help="Its new number, e.g. H4."),
             inv_id: Optional[str] = INV_OPT) -> None:
    """Renumber an unregistered hypothesis and every reference to it (plans, other hypotheses, questions,
    closure, and other investigations' links). A reviewed or registered hypothesis keeps its identity."""
    old, inv_id = _local_ref(old, inv_id)
    new, inv_id = _local_ref(new, inv_id)
    prog, inv, state = _ctx(inv_id)
    state.require_untainted("renumber a hypothesis")
    state.require_phase(Phase.FRAMING, Phase.OPEN, action="renumber a hypothesis")
    for h in (old, new):
        if not re.fullmatch(r"H\d+", h):
            raise CraftError(f"'{h}' is not a hypothesis number (H<n>)")
    if not inv.hypothesis(old).exists():
        raise CraftError(f"no hypotheses/{old}.md in {state.id} ({', '.join(inv.hypothesis_ids()) or 'none'})")
    rec = state.hypotheses.get(old)
    if rec and (rec.registered_sha256 or rec.rounds or rec.cycles):
        raise CraftError(f"{state.id}/{old} has been {'registered' if rec.registered_sha256 else 'reviewed'}: its review "
                         "records name it, so it keeps its identity. A new idea derived from it is a new hypothesis "
                         f"with `derived_from: {state.id}/{old}`.")
    if inv.hypothesis(new).exists() or new in state.hypotheses:
        raise CraftError(f"{state.id}/{new} already exists; pick a free number")
    local = re.compile(rf"(?<![\w/.:-]){old}(?![\w/-]|\.\w)|(?<![\w.-]){re.escape(state.id)}/{old}(?![\w/-]|\.\w)"
                       rf"|(?<![\w.-])hypotheses/{old}\.md\b")
    qualified = re.compile(rf"(?<![\w.-]){re.escape(state.id)}/{old}(?![\w/-]|\.\w)")
    if inv.problem.exists() and local.search(inv.problem.read_text(encoding="utf-8")):
        raise CraftError(f"problem.md names {old} (a kill criterion judged from it?); the approved problem statement "
                         f"is not rewritten, so {old} keeps its number.")
    inv.hypothesis(old).rename(inv.hypothesis(new))
    if rec is not None:
        state.hypotheses[new] = state.hypotheses.pop(old)
    changed = [f"hypotheses/{old}.md -> hypotheses/{new}.md"]

    def rewrite(path: Path, pattern: re.Pattern, shown: str) -> None:
        if not path.is_file():
            return
        text = path.read_text(encoding="utf-8")
        out = pattern.sub(lambda m: f"hypotheses/{new}.md" if m.group(0).endswith(".md")
                          else f"{state.id}/{new}" if "/" in m.group(0) else new, text)
        if out != text:
            path.write_text(out, encoding="utf-8")
            changed.append(shown)

    own = [inv.hypothesis(h) for h in inv.hypothesis_ids()] + [inv.experiment_plan(e) for e in inv.experiment_names()]
    for path in own + [inv.questions, inv.closure, inv.lit_map]:
        rewrite(path, local, inv.rel(path))
    for other in prog.list_investigations():
        if other == state.id:
            continue
        o = InvestigationPaths(prog.investigation_dir(other))
        for path in [o.hypothesis(h) for h in o.hypothesis_ids()] + [o.experiment_plan(e) for e in o.experiment_names()] + [o.questions, o.closure]:
            rewrite(path, qualified, f"{other}/{o.rel(path)}")
    state.save(inv.root)
    echo(f"Renumbered {state.id}/{old} to {state.id}/{new}. Changed: " + "; ".join(changed) + ".")


@app.command()
def lint(doc: Optional[Path] = typer.Argument(None, help="A markdown document or a directory of them; default: the investigation's problem, literature map and hypotheses."),
         inv_id: Optional[str] = INV_OPT) -> None:
    """Flag bare priority claims ('no prior work addresses this') lacking a named closest work + delta."""
    prog, inv, state = _ctx(inv_id)
    if doc is None:
        docs = [d for d in [inv.problem, inv.lit_map] + [inv.hypothesis(h) for h in inv.hypothesis_ids()] if d.exists()]
    elif doc.is_dir():
        docs = sorted(p for p in doc.rglob("*.md") if p.is_file() and not any(x.startswith(".") for x in p.parts))
    elif doc.is_file():
        docs = [doc]
    else:
        raise CraftError(f"{doc} does not exist; give a markdown document or a directory (or nothing, to lint the investigation)")
    failed = False
    for d in docs:
        try:
            problems = lint_priority_claims(d, inv.sources)
        except UnicodeDecodeError:
            echo(f"{d}: skipped (not a text document)")
            continue
        for p in problems:
            echo(f"- {p}" if doc is not None and doc.is_file() else f"- {d}: {p}")
        failed = failed or bool(problems)
    if not docs:
        echo("no documents to lint.")
    elif not failed:
        echo(f"{docs[0] if len(docs) == 1 else f'{len(docs)} documents'}: no bare priority claims.")
    if failed:
        raise typer.Exit(code=1)


# ------------------------------------------------------------------ literature

@lit_app.command("add")
def lit_add(key: str, title: str = typer.Option(..., "--title"),
            fulltext: Optional[Path] = typer.Option(None, "--fulltext", help="Path to the full text you read."),
            abstract_only: bool = typer.Option(False, "--abstract-only", help="Consulted from the abstract only: citable for context, never backs a claim."),
            rejected: bool = typer.Option(False, "--rejected", help="Consulted and set aside as not relevant."),
            reason: Optional[str] = typer.Option(None, "--reason", help="One line: why only the abstract, or why it was set aside."),
            claims: str = typer.Option("", "--claims"), method: str = typer.Option("", "--method"),
            relation: str = typer.Option("", "--relation", help="supports | conflicts | orthogonal | mixed"),
            does_not_cover: str = typer.Option("", "--does-not-cover"),
            inv_id: Optional[str] = INV_OPT) -> None:
    """Record a source: used (full text on disk), abstract-only, or rejected (each with a one-line reason). Any time before closure."""
    prog, inv, state = _ctx(inv_id)
    state.require_phase(Phase.FRAMING, Phase.OPEN, Phase.CLOSING, action="add a source")
    if sum(bool(x) for x in (fulltext, abstract_only, rejected)) != 1:
        raise CraftError("give exactly one of --fulltext <path> (read in full), --abstract-only --reason (consulted from "
                         "the abstract; never backs a claim) or --rejected --reason (set aside)")
    entry = add_source(inv.sources, key, title, fulltext, reason, claims, method, relation, does_not_cover, rejected,
                       root=prog.root)
    what = {"used": "used (read in full)", "abstract-only": "abstract-only (citable for context; never backs a claim)",
            "rejected": "rejected (consulted and set aside)"}[entry["status"]]
    echo(f"Added {key} as {what}.")


@lit_app.command("carry")
def lit_carry(source_inv: str = typer.Argument(..., help="The investigation to carry sources from (archived or open)."),
              key: list[str] = typer.Option([], "--key", help="A source to carry (repeat); default: all of them."),
              inv_id: Optional[str] = INV_OPT) -> None:
    """Carry sources over from another investigation: records, full texts (hash-checked) and where they came from."""
    prog, inv, state = _ctx(inv_id)
    state.require_phase(Phase.FRAMING, Phase.OPEN, Phase.CLOSING, action="add a source")
    if source_inv == state.id:
        raise CraftError("that is this investigation")
    src_dir = next((d for d in (prog.archive_dir / source_inv, prog.investigation_dir(source_inv))
                    if (d / "literature" / "sources.yaml").exists()), None)
    if src_dir is None:
        raise CraftError(f"no investigation '{source_inv}' with a literature map (archived: "
                         f"{', '.join(prog.list_archived()) or 'none'}; open: {', '.join(prog.list_investigations())})")
    carried, skipped = carry_sources(prog.root, src_dir, source_inv, inv.literature_dir, inv.sources, key)
    echo(f"Carried {len(carried)} source(s) from {source_inv}" + (f": {', '.join(carried)}" if carried else "")
         + ". Each is marked `carried_from`; full texts were copied into literature/ after their hashes matched. "
         "The closest prior work and the delta are this investigation's own: set them with `craft literature closest`.")
    for s in skipped:
        echo(f"  not carried: {s}")


@lit_app.command("closest")
def lit_closest(key: str, delta: str = typer.Option(..., "--delta", help="One paragraph: what this adds beyond it."),
                inv_id: Optional[str] = INV_OPT) -> None:
    """Name the single closest prior work and the delta against it (update it as the field moves)."""
    prog, inv, state = _ctx(inv_id)
    data = load_sources(inv.sources)
    if key not in {s.get("key") for s in data["sources"] if s.get("status") == "used"}:
        raise CraftError(f"'{key}' is not a used source (full text read)")
    data["closest_prior_work"] = key
    data["delta"] = delta
    write_yaml(inv.sources, data)
    echo(f"closest_prior_work = {key}")


# ------------------------------------------------------------------ approve (human)

@app.command()
def approve(what: Optional[str] = typer.Argument(None, help="problem | package (default: whatever is pending)"),
            inv_id: Optional[str] = INV_OPT, note: str = typer.Option("", "--note"),
            lock: list[Path] = typer.Option([], "--lock", help="(package) new lock file, repeatable for each package manager; default appends the package line.")) -> None:
    """RESEARCHER ONLY. Approve what the agent is waiting on: the problem statement or a package proposal."""
    require_human("approve")
    if what not in (None, "problem", "package"):
        raise CraftError("`craft approve [problem|package]`; hypotheses are registered by review, not approval")

    def run(prog):
        target = decision_target(prog, inv_id, "approve")
        subject = what or decisions.pending_subject(prog, target, "approve")
        if subject == "problem":
            return decisions.approve_problem(prog, target, note, _tty_confirm, "terminal")
        return decisions.env_approve(prog, target, lock, _tty_confirm, "terminal")

    echo(_decide(run))


@app.command()
def reject(what: Optional[str] = typer.Argument(None, help="package"), note: str = typer.Option(..., "--note"),
           inv_id: Optional[str] = INV_OPT) -> None:
    """RESEARCHER ONLY. Refuse the pending package proposal; execution continues with the current environment."""
    if what not in (None, "package"):
        raise CraftError("only a package proposal can be rejected")
    require_human("reject")

    def run(prog):
        target = decision_target(prog, inv_id, "reject")
        decisions.pending_subject(prog, target, "reject")
        return decisions.env_reject(prog, target, note, "terminal")

    echo(_decide(run))


def _tty_confirm(preview: str) -> bool:
    lines = preview.rsplit("\n", 1)
    if len(lines) == 2:
        echo(lines[0])
        return confirm(lines[1])
    return confirm(preview)


def _decide(fn) -> str:
    try:
        return fn(_prog())
    except decisions.Declined as e:
        echo(str(e))
        raise typer.Exit(code=1)


# ------------------------------------------------------------------ review

class _NotDue(CraftError):
    """A hypothesis with nothing to review (registered and unchanged, dropped); quiet unless named."""


@review_app.callback()
def review_root(ctx: typer.Context,
                hyp: list[str] = typer.Option([], "--hyp", help="Review only this hypothesis (repeatable). Default: every one that is ready."),
                inv_id: Optional[str] = INV_OPT) -> None:
    """Run the independent referee on every hypothesis that is ready. A clean pass registers it."""
    if ctx.invoked_subcommand is None:
        review_request(hyp, inv_id)


@review_app.command("request", hidden=True)
def review_request(hyp: list[str] = typer.Option([], "--hyp"), inv_id: Optional[str] = INV_OPT) -> None:
    """Alias of `craft review`."""
    prog, inv, state = _ctx(inv_id)
    state.require_untainted("request review")
    if state.phase == Phase.FRAMING:
        raise CraftError("the problem statement has not been approved yet; hypotheses are reviewed after the "
                         "researcher types `/craft-approve`.")
    state.require_phase(Phase.OPEN, action="request review")
    if inv.sources.exists():
        lv = validate_literature(inv.sources, prog.root)
        if not lv.ok:
            raise CraftError("the literature map is not complete:\n" + lv.render())
    targets = list(hyp) or inv.hypothesis_ids()
    if not targets:
        raise CraftError("no hypotheses to review: write hypotheses/H1.md first")
    due, skipped = [], []
    for hid in targets:
        try:
            step = _review_step(prog, inv, state, hid)
            if step == "new-cycle" and state.hyp(hid).registered_sha256:
                k = len(state.hyp(hid).cycles) + 2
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
    for hid, step in due:
        _run_review(prog, inv, state, hid, step)
    reviewed = [hid for hid, _ in due]
    for other in inv.hypothesis_ids():
        for by, oid, where in registry.named_by_siblings(state, other, reviewed):
            echo(f"Warning — {other} is registered, but the referee on {by} raised {by}:{oid} as blocking and found the "
                 f"same construction in {where}. {other}'s registration stands (CRAFT records, it does not lock); the "
                 f"researcher decides whether to fix it in hypotheses/{other}.md and re-review (`craft review --hyp {other}`).")
    for line in skipped:
        echo(f"Not reviewed — {line}")


def _review_step(prog: Programme, inv: InvestigationPaths, state: InvestigationState, hid: str) -> str:
    """What reviewing `hid` means right now: 'round1', 'round2' or 'new-cycle'. Raises with the reason otherwise."""
    path = inv.hypothesis(hid)
    if not path.exists():
        raise _NotDue(f"hypotheses/{hid}.md does not exist")
    fm, _ = read_doc(path)
    if fm.get("dropped"):
        raise _NotDue(f"{hid} is dropped ({fm['dropped']})")
    rec = state.hyp(hid)
    sha = sha256_file(path)
    limit = int(prog.config["limits"]["review_rounds"])

    def complete() -> None:
        if is_idea(fm):
            raise CraftError(f"{hid} is a parked idea (claim only); it is reviewed once it is fleshed out into a full draft")
        v = validate_hypothesis(path)
        if not v.ok:
            raise CraftError(f"{hid} is not complete enough to review:\n" + v.render())

    if rec.registered_sha256:
        if sha == rec.registered_sha256:
            raise _NotDue(f"{hid} is registered and unchanged")
        reg = inv.registered(hid)
        if reg.exists() and registry.judged_signature(fm) == registry.judged_signature(read_doc(reg)[0]):
            raise _NotDue(f"{hid} is registered; only provenance or notes changed since, which never touch the registration")
        bearing = registry.evidence_for(inv, state, hid)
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
        if rec.exhausted or len(rec.rounds) >= limit:
            if sha == last.hypothesis_sha256:
                raise CraftError(
                    f"review of {hid} is capped at {limit} rounds and round {last.n} left blocking objections unresolved "
                    f"({', '.join(last.blocking_open)}). The remaining items must be genuinely fixed in hypotheses/{hid}.md; "
                    f"then `craft review --hyp {hid}` starts a new review cycle. Arguing them down is not a path."
                )
            complete()
            return "new-cycle"
        missing = [i for i in last.blocking_open if i not in last.responses]
        if missing:
            raise CraftError(
                f"every blocking objection on {hid} must be answered before the next round: missing responses for "
                + ", ".join(f"{hid}:{m}" for m in missing)
                + ". Use `craft review respond <H:O> --pointer <doc#section> --note ...`."
            )
        return "round2"
    complete()
    return "round1"


def _new_cycle(inv: InvestigationPaths, state: InvestigationState, hid: str) -> None:
    """Archive the current review cycle (and any registration) under review/<id>/cycle-<k>/."""
    rec = state.hyp(hid)
    k = len(rec.cycles) + 1
    rdir = inv.hyp_review_dir(hid)
    dest = rdir / f"cycle-{k}"
    dest.mkdir(parents=True, exist_ok=True)
    for f in sorted(rdir.iterdir()):
        if f.is_file():
            old = inv.rel(f)
            shutil.move(str(f), str(dest / f.name))
            if old in state.records:
                state.records[inv.rel(dest / f.name)] = state.records.pop(old)
    rec.cycles.append([r.model_dump() for r in rec.rounds])
    rec.rounds = []
    rec.exhausted = False
    rec.registered_sha256 = None
    rec.registered_at = None


def _run_review(prog: Programme, inv: InvestigationPaths, state: InvestigationState, hid: str, step: str) -> None:
    if step == "new-cycle":
        _new_cycle(inv, state, hid)
        k = len(state.hyp(hid).cycles)
        echo(f"{hid}: starting review cycle {k + 1} (earlier rounds kept in review/{hid}/cycle-{k}/).")
    rec = state.hyp(hid)
    path = inv.hypothesis(hid)
    limit = int(prog.config["limits"]["review_rounds"])
    n = len(rec.rounds) + 1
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
        rnd = ReviewRound(n=n, when=now_iso(), backend=backend, hypothesis_sha256=sha256_file(path), objections=objections,
                          blocking_open=[o["id"] for o in objections if o["severity"] == "blocking"],
                          advisory=[o["id"] for o in objections if o["severity"] == "advisory"])
    else:
        prev = rec.rounds[-1]
        round1 = json.loads(inv.review_round(hid, 1).read_text(encoding="utf-8"))
        snap = inv.review_snapshot(hid, prev.n)
        old = snap.read_text(encoding="utf-8") if snap.exists() else ""
        diff = "".join(difflib.unified_diff(old.splitlines(True), path.read_text(encoding="utf-8").splitlines(True),
                                            f"hypotheses/{hid}.md (round {prev.n})", f"hypotheses/{hid}.md (now)"))
        sys_p, user_p = build_round2_prompt(inv, hid, round1, prev.responses, diff)
        data = _run_checked(cfg, sys_p, user_p, rv.ROUND2_SCHEMA, n, hid, lambda d: rv.check_round2(d, prev.blocking_open))
        judgements = data.get("judgements", [])
        unresolved = [j["id"] for j in judgements if j["decision"] == "unresolved" and j["id"] in prev.blocking_open]
        rnd = ReviewRound(n=n, when=now_iso(), backend=backend, hypothesis_sha256=sha256_file(path), judgements=judgements,
                          blocking_open=unresolved, advisory=prev.advisory)
    rp = inv.review_round(hid, n)
    _write_record(inv, state, rp, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    _write_record(inv, state, inv.review_prompt(hid, n), f"# System\n\n{sys_p}\n\n# Documents and instructions\n\n{user_p}\n")
    _write_record(inv, state, inv.review_snapshot(hid, n), path.read_text(encoding="utf-8"))
    rec.rounds.append(rnd)

    echo(f"{hid}: review round {n} ({rnd.backend}) written to {rp.relative_to(prog.root)}")
    if n == 1:
        for o in rnd.objections:
            echo(f"  [{o['severity']}] {hid}:{o['id']} ({o['category']}) -> {o['target']['document']} § {o['target']['section']}")
            echo(f"      {o['statement']}")
            echo(f"      adequate answer: {o['adequate_answer']}")
            if o.get("also_in"):
                echo(f"      same construction in: {', '.join(o['also_in'])}")
    else:
        for j in rnd.judgements:
            echo(f"  {hid}:{j['id']}: {j['decision']} — {j['reason']}")
    if not rnd.blocking_open:
        digest = _write_record(inv, state, inv.registered(hid), path.read_text(encoding="utf-8"))
        rec.registered_sha256 = digest
        rec.registered_at = now_iso()
        rec.exhausted = False
        rec.registrations.append({"when": rec.registered_at, "sha256": digest, "cycle": len(rec.cycles) + 1, "round": n})
        state.save(inv.root)
        adv = f" {len(rnd.advisory)} advisory note(s) recorded." if rnd.advisory else ""
        echo(f"{hid}: no blocking objections.{adv} {hid} is now REGISTERED (sha256 {digest[:12]}): its criteria are binding, "
             "evidence may be produced for it, and verdicts are computed against this version. The file stays editable; "
             "a later change to its criteria is shown as post-hoc in every verdict.")
        return
    if n >= limit:
        rec.exhausted = True
    state.save(inv.root)
    echo(f"{hid}: {len(rnd.blocking_open)} blocking objection(s) open: {', '.join(rnd.blocking_open)}.")
    if rec.exhausted:
        echo(f"Round cap reached for {hid}: these must be genuinely fixed in hypotheses/{hid}.md; then "
             f"`craft review --hyp {hid}` starts a new cycle.")
    else:
        echo(f"Change the design, then `craft review respond {hid}:<id> --pointer <doc#section> --note ...` for each, "
             "then `craft review` again for round 2.")


def _run_checked(cfg, sys_p, user_p, schema, n, hid, checker) -> dict:
    data = run_referee(cfg, sys_p, user_p, schema, n, hid)
    problems = checker(data)
    if problems:
        data = run_referee(cfg, sys_p + "\n\nYour previous output was rejected: " + "; ".join(problems), user_p, schema, n, hid)
        problems = checker(data)
        if problems:
            raise CraftError("referee output rejected twice: " + "; ".join(problems))
    return data


def _resolve_objection(state: InvestigationState, ref: str) -> tuple[str, str]:
    """`H1:O2`, or a bare `O2` when exactly one hypothesis in review has it open."""
    if ":" in ref:
        hid, oid = ref.split(":", 1)
        return hid, oid
    hits = [h for h, r in state.hypotheses.items() if ref in r.open_blocking]
    if len(hits) == 1:
        return hits[0], ref
    if not hits:
        raise CraftError(f"{ref} is not an open blocking objection on any hypothesis")
    raise CraftError(f"{ref} is open on several hypotheses ({', '.join(hits)}); write it as <H>:{ref}")


@review_app.command("respond")
def review_respond(objection_id: str = typer.Argument(..., help="Objection, e.g. H1:O2 (or O2 when unambiguous)."),
                   pointer: str = typer.Option(..., "--pointer", help="doc#section that changed, e.g. hypotheses/H1.md#criteria"),
                   note: str = typer.Option(..., "--note"), inv_id: Optional[str] = INV_OPT) -> None:
    """File the author's response to a blocking objection (a pointer to the design change)."""
    prog, inv, state = _ctx(inv_id)
    hid, oid = _resolve_objection(state, objection_id)
    rec = state.hypotheses.get(hid)
    if rec is None or not rec.rounds or oid not in rec.rounds[-1].blocking_open:
        open_ = ", ".join(rec.rounds[-1].blocking_open) if rec and rec.rounds else "none"
        raise CraftError(f"{oid} is not an open blocking objection on {hid} (open: {open_})")
    if rec.exhausted:
        raise CraftError(f"{hid}'s review is capped; fix the design and start a new cycle with `craft review --hyp {hid}`")
    rnd = rec.rounds[-1]
    when = now_iso()
    rnd.responses[oid] = {"pointer": pointer, "note": note, "when": when}
    rf = inv.review_responses(hid, rnd.n)
    prior = rf.read_text(encoding="utf-8") if rf.exists() else ""
    _write_record(inv, state, rf, prior + f"## {oid}\n\n- pointer: {pointer}\n- note: {note}\n- when: {when}\n\n")
    state.save(inv.root)
    remaining = [i for i in rnd.blocking_open if i not in rnd.responses]
    echo(f"Response to {hid}:{oid} filed. Remaining unanswered on {hid}: {', '.join(remaining) or 'none'}.")


@review_app.command("show")
def review_show(inv_id: Optional[str] = INV_OPT) -> None:
    """Print each hypothesis's review rounds and registration."""
    prog, inv, state = _ctx(inv_id)
    if not any(r.rounds or r.cycles for r in state.hypotheses.values()):
        echo("No review rounds yet.")
        return
    for hid, rec in state.hypotheses.items():
        for k, cyc in enumerate(rec.cycles, start=1):
            echo(f"{hid} cycle {k}: {len(cyc)} round(s) (review/{hid}/cycle-{k}/)")
        for r in rec.rounds:
            echo(f"{hid} round {r.n} ({r.when}) open blocking: {', '.join(r.blocking_open) or 'none'}; advisory: {', '.join(r.advisory) or 'none'}")
        if rec.registered_at:
            echo(f"{hid} registered at {rec.registered_at} (sha256 {rec.registered_sha256[:12]})")


# ------------------------------------------------------------------ env

@app.command()
def lock(files: list[Path] = typer.Argument(..., help="Lock file(s) to record (uv.lock, requirements.txt, environment.yml); give every package manager's lock together, e.g. uv.lock Cargo.lock."),
         inv_id: Optional[str] = INV_OPT) -> None:
    """Record the resolved environment lock before the first verdict (a new version; approved packages must be in it)."""
    prog, inv, state = _ctx(inv_id)
    if state.verdicts:
        raise CraftError("verdicts have been filed against the current environment; changes go through "
                         "`craft propose package` (add) or `craft propose remove` (remove)")
    envlock.init_lock(inv, state, files)
    state.save(inv.root)
    echo(f"env.lock v{state.env.version} recorded (sha256 {state.env.lock_sha256[:12]}).")


@app.command()
def propose(what: str = typer.Argument(..., help="package (add one or several) | remove (a package or a recorded lock file) | python (change the interpreter)"),
            names: list[str] = typer.Argument(..., help="Packages (and versions) to add; or the package or lock file to remove; or the interpreter version."),
            reason: str = typer.Option(..., "--reason"), inv_id: Optional[str] = INV_OPT) -> None:
    """Propose an environment change: add packages, remove one (or a whole lock file), or change the interpreter; execution halts until the researcher decides."""
    if what not in ("package", "remove", "python"):
        raise CraftError("`craft propose package <name>... --reason ...` adds packages (one or several, as one decision); "
                         "`craft propose remove <package or lock file> --reason ...` removes one; "
                         "`craft propose python <version> --reason ...` changes the interpreter")
    prog, inv, state = _ctx(inv_id)
    action = {"package": "add", "remove": "remove", "python": "interpreter"}[what]
    prop = envlock.propose(inv, state, names, reason, action=action)
    state.save(inv.root)
    approve_cmd = decision_cmd(prog, state.id, "/craft-approve")
    if prop["action"] in ("remove", "remove-file"):
        kept = [f for f in envlock.recorded_files(state) if f != prop["package"]]
        approve_cmd += "".join(f" --lock {f}" for f in kept) if kept else ""
        echo(f"Resolve the lock files without {prop['package']} first; the researcher's approval records them."
             if prop["action"] == "remove" else f"The approval records the remaining lock files ({', '.join(kept)}).")
    echo(f"Proposed {envlock.describe(prop)} (env v{state.env.version} -> v{state.env.version + 1}). "
         f"Verdicts are halted: no verdicts can be filed until the researcher types `{approve_cmd}` "
         f"(or `{decision_cmd(prog, state.id, '/craft-reject')} --note ...`). End your message with that command on its own line and wait.")


data_app = typer.Typer(help="Input data that criteria depend on, recorded by hash and checked by `craft verify`.", no_args_is_help=True)
app.add_typer(data_app, name="data")


@data_app.command("add")
def data_add(path: Path = typer.Argument(..., help="A data file or directory inside the programme (with --generated: the generator code)."),
             data_id: str = typer.Option(..., "--id", help="The data_id evidence files will name, e.g. prices-2026-09-snapshot."),
             note: str = typer.Option("", "--note", help="What it is and where it came from."),
             derivation: str = typer.Option("", "--derivation", help="How it was built: sources, transformations, and "
                                            "choices that could have gone the other way. The referee sees it."),
             generated: bool = typer.Option(False, "--generated", help="The inputs are generated by this code from seeds; "
                                            "record the generator, the seeds and the environment."),
             seeds: list[str] = typer.Option([], "--seeds", help="With --generated: the seeds, e.g. 1-50 or 1,2,7."),
             command: str = typer.Option("", "--command", help="With --generated: how the generator is run."),
             fetched: bool = typer.Option(False, "--fetched", help="The run fetched these inputs just now; record them "
                                          "before anything uses them (call this from the runner, right after fetching)."),
             inv_id: Optional[str] = INV_OPT) -> None:
    """Record an input snapshot by hash. A change to it is detected and held for the researcher."""
    from . import data as data_mod

    if generated and fetched:
        raise CraftError("--generated and --fetched describe different inputs; record each under its own id")
    if (seeds or command) and not generated:
        raise CraftError("--seeds and --command describe generated inputs; add --generated")
    prog, inv, state = _ctx(inv_id)
    state.require_untainted("record data")
    state.require_phase(Phase.FRAMING, Phase.OPEN, Phase.CLOSING, action="record data")
    source = "generated" if generated else "fetched" if fetched else ""
    rec, new = data_mod.add(prog, state, path, data_id, note, derivation, source, data_mod.parse_seeds(seeds), command)
    state.save(inv.root)
    how = data_mod.described(rec)
    echo(f"Data '{data_id}' {'recorded' if new else 'already recorded, unchanged'}: {rec['path']} ({data_mod.shown_hash(rec)})"
         + (f", {how}" if how else "") + ". "
         + (f"Evidence naming data_id '{data_id}' may use only these seeds; the generator is held like recorded data. "
            if generated else f"Only evidence produced from now on can cite '{data_id}'. " if fetched else "")
         + f"Evidence naming data_id '{data_id}' is checked against it; `craft verify` detects any change."
         + ("" if rec.get("derivation") else " No derivation recorded: add `--derivation \"...\"` (sources, "
            "transformations, choices that could have gone the other way) so the referee can review them."))


@data_app.command("list")
def data_list(inv_id: Optional[str] = INV_OPT) -> None:
    """The recorded input data of an investigation."""
    from . import data as data_mod

    prog, inv, state = _ctx(inv_id)
    if not state.data:
        echo("No input data recorded yet (`craft data add <path> --id <data_id>`).")
    for did, rec in state.data.items():
        echo(f"{did}: {rec['path']} ({data_mod.shown_hash(rec)}, recorded {rec['when'][:10]})"
             + (f" — {rec['note']}" if rec.get("note") else ""))
        if data_mod.described(rec):
            echo(f"    {data_mod.described(rec)}")
        if rec.get("derivation"):
            echo(f"    derivation: {rec['derivation']}")
        if rec["kind"] == "dir":
            for name, f in sorted(rec["files"].items()):
                echo(f"    {name}: sha256 {f['sha256']}")


def _check_data(prog: Programme, state: InvestigationState, data_ids: list, seeds: list | None = None,
                ev: Path | None = None) -> list[dict]:
    """Full check of every recorded data id the evidence names; their hashes go into the verdict."""
    from . import data as data_mod

    out = []
    for did in data_ids:
        rec = state.data.get(str(did))
        if rec is None:
            continue
        p = data_mod.check(prog, str(did), rec, full=True)
        if p:
            raise CraftError(f"{p}. A verdict cannot cite data that differs from what was recorded; the researcher "
                             "reviews what happened (`craft verify`), and new data is recorded under a new id.")
        used = data_mod.use_problems(str(did), rec, seeds or [], ev.stat().st_mtime if ev else None)
        if used:
            raise CraftError(f"{ev.name if ev else 'the evidence'} cannot back a verdict: " + "; ".join(used))
        out.append({"id": str(did), "path": rec["path"], "sha256": rec["sha256"],
                    **({"derivation": rec["derivation"]} if rec.get("derivation") else {}),
                    **({"how": data_mod.described(rec)} if rec.get("source") else {}),
                    **({"file_sha256": rec["files"]["."]["sha256"]} if rec["kind"] == "file" else {})})
    return out


# ------------------------------------------------------------------ verdict

@app.command()
def verdict(experiment: str, criterion: str = typer.Option(..., "--criterion", help="H1:C1 (or C1 when unambiguous), or a kill criterion id like K1."),
            evidence: Optional[Path] = typer.Option(None, "--evidence", help="Evidence file under experiments/<exp>/evidence/ "
                                                    "(not for a kill criterion judged `from:` recorded verdicts)."),
            metric: Optional[str] = typer.Option(None, "--metric", help="Metric key in the evidence file (default: the criterion's metric)."),
            exploratory: list[Path] = typer.Option([], "--exploratory", help="Exploratory dirs/files to link for transparency (never evidence)."),
            seed: list[str] = typer.Option([], "--seed"), data_id: list[str] = typer.Option([], "--data-id"),
            dry_run: bool = typer.Option(False, "--dry-run", help="Check that an evidence file (anywhere, e.g. a dry run on "
                                         "synthetic data) would be accepted for this criterion. Records nothing; shows no label."),
            inv_id: Optional[str] = INV_OPT) -> None:
    """Compute a verdict for one criterion from an evidence file, against the registered threshold."""
    criterion, inv_id = _local_ref(criterion, inv_id)
    prog, inv, state = _ctx(inv_id)
    pfm, _ = read_doc(inv.problem)
    kills = {k["id"]: k for k in kill_criteria(pfm)}
    from_results = ":" not in criterion and criterion in kills and kills[criterion].get("from") is not None
    if from_results and evidence is not None:
        raise CraftError(f"kill criterion {criterion} is judged from the recorded verdicts it names "
                         f"({', '.join(kills[criterion]['from'])}), not from an evidence file; drop --evidence.")
    if evidence is None and not from_results:
        raise CraftError("--evidence is required: the evidence file under experiments/<exp>/evidence/ this criterion is judged on.")
    if dry_run:
        if from_results:
            return _kill_sources_dry_run(inv, state, kills[criterion])
        return _dry_run(prog, inv, state, criterion, evidence, metric, seed, data_id)
    state.require_untainted("file a verdict")
    if state.phase == Phase.FRAMING:
        raise CraftError("the problem statement has not been approved yet; verdicts come after `/craft-approve` and review.")
    closing = state.phase == Phase.CLOSING
    state.require_phase(Phase.OPEN, Phase.CLOSING, action="file a verdict")
    if state.env.pending_proposal:
        raise CraftError(f"verdicts are halted: the proposal {envlock.describe(state.env.pending_proposal)} awaits the researcher's `/craft-approve` (or `/craft-reject --note ...`).")
    if ":" not in criterion and criterion in kills:
        if closing:
            raise CraftError(f"investigation {state.id} is closing (kill criterion {state.kill.criterion} was met); "
                             "no further kill checks.")
        if from_results:
            return _kill_from_results(inv, state, experiment, kills[criterion])
        return _kill_check(prog, inv, state, experiment, kills[criterion], evidence, metric, seed, data_id)
    hid, cname = _resolve_criterion(inv, state, criterion, kills)
    key = f"{hid}:{cname}"
    _refuse_if_cited(inv, state, experiment, key)
    hv = registry.hyp_view(inv, state, hid)
    if not hv.rec.registered_sha256:
        raise CraftError(
            f"{hid} is not registered (status: {hv.status}); verdicts are computed only against criteria that review "
            f"fixed before the data. Run `craft review` first. {registry.blocked_reason(inv, state)}"
        )
    reg_crits = criteria_table(hv.registered_fm)
    if cname not in reg_crits:
        raise CraftError(f"{cname} is not a criterion of {hid} as registered ({', '.join(reg_crits)})")
    crit = reg_crits[cname]
    view = registry.exp_view(inv, state, experiment)
    if view.has_plan and view.exploratory:
        raise CraftError(f"experiment {experiment} is planned as exploratory; exploratory results never back a criterion.")
    if view.has_plan and view.tests and key not in view.tests:
        raise CraftError(f"experiments/{experiment}/plan.md tests {', '.join(view.tests)}, not {key}; an experiment "
                         "backs the criteria its plan named, so plan the experiment for this criterion.")
    ev = _resolve_evidence(inv, experiment, evidence)
    if ev.stat().st_mtime < registry.parse_iso(hv.rec.registered_at):
        raise CraftError(
            f"{inv.rel(ev)} was produced before {hid} was registered ({hv.rec.registered_at}): data that existed before "
            f"the criteria were fixed cannot back them. Move it to experiments/{experiment}/exploratory/ and rerun."
        )
    if closing and ev.stat().st_mtime >= registry.parse_iso(state.kill.when) + 1:  # kill.when has whole seconds
        raise CraftError(
            f"investigation {state.id} is closing (kill criterion {state.kill.criterion} was met {state.kill.when}) and "
            f"{inv.rel(ev)} was produced after that; only evidence that existed when the kill was recorded can still be judged."
        )
    links = _exploratory_links(inv, experiment, exploratory)
    data = load_evidence(ev)
    det = crit.get("deterministic") or None
    _require_complete(inv, ev, data, metric or crit["metric"], seed, data_id, det, crit.get("interval_method"))
    m = extract(data, metric or crit["metric"], det)
    op, thr, judged_on = crit["op"], float(crit["threshold"]), crit.get("judged_on") or "interval"
    label, rationale = label_for(m, op, thr, judged_on)
    seeds, data_ids = _repro(m, seed, data_id)
    data_records = _check_data(prog, state, data_ids, seeds, ev)
    post_hoc = _post_hoc(hv, cname, crit, data, metric)

    killed = None
    for k in [] if closing else kill_criteria(pfm):
        if k.get("from") is None and k["metric"] in _metric_names(data):
            km = extract(data, k["metric"], k.get("deterministic") or None)
            hit, _, _ = kill_met(k["op"], float(k["value"]), km.point, None if km.deterministic else km.ci_low,
                                 None if km.deterministic else km.ci_high, kill_judged_on(k))
            if hit:
                killed = (k, km)
                break

    ev_rel = inv.rel(ev)
    vfm = {
        "experiment": experiment, "hypothesis": hid, "criterion": key, "label": label, "rationale": rationale,
        "metric": m.metric, "op": op, "threshold": thr,
        "observed": m.point, "ci95": None if m.deterministic else [m.ci_low, m.ci_high], "n": m.n, "unit": m.unit,
        "uncertainty_source": m.source, "deterministic": m.deterministic,
        "judged_on": None if m.deterministic else judged_on, "interval_method": m.interval_method,
        "evidence": [{"path": ev_rel, "sha256": sha256_file(ev)}],
        "exploratory_links": links,
        "exploratory_note": "linked for transparency; none of these numbers are evidence for any criterion" if links else None,
        "seeds": seeds, "data_ids": data_ids, "data_records": data_records,
        "env_version": state.env.version, "env_lock_sha256": state.env.lock_sha256,
        "hypothesis_registered_sha256": hv.rec.registered_sha256, "hypothesis_registered_at": hv.rec.registered_at,
        "problem_sha256": state.problem_sha256,
        "post_hoc": post_hoc,
        "created": now_iso(),
        "kill_triggered": {"criterion": killed[0]["id"], "condition": killed[0]["condition"], "observed": killed[1].point} if killed else None,
    }
    if m.source == "ci" and m.ci_low == m.ci_high:
        vfm["uncertainty_note"] = "zero-width interval given; the criterion is not registered as deterministic"
    elif m.source == "ci" and not crit.get("interval_method"):
        vfm["uncertainty_note"] = (f"the evidence supplied its own interval ({m.interval_method or 'method not stated'}) "
                                   "and the criterion registers no interval_method, so CRAFT cannot check that it was "
                                   "computed as registered")
    judged = "" if m.deterministic or judged_on == "interval" else f"; judged on the {judged_on.replace('_', ' ')}"
    body = [f"# Verdict — {experiment} / {key}: **{label.upper()}**", "",
            f"Criterion {key} (as registered {hv.rec.registered_at}): {m.metric} {op} {thr}{judged} under: {crit.get('conditions')}",
            f"Observed: {_observed(m)} — {rationale}", "",
            "Evidence: " + ", ".join(f"`{e['path']}` (sha256 {e['sha256'][:12]})" for e in vfm["evidence"]),
            f"Reproducibility: seeds {seeds}; data {data_ids}; env v{state.env.version} ({(state.env.lock_sha256 or '')[:12]}); "
            f"hypothesis {hid} as registered ({hv.rec.registered_sha256[:12]})"]
    body += _data_lines(state, data_ids, data_records)
    if vfm.get("uncertainty_note"):
        body += ["", f"NOTE: {vfm['uncertainty_note']} (the interval was supplied, not estimated)."]
    if post_hoc:
        body += ["", "POST-HOC: " + post_hoc["note"]]
    if links:
        body += ["", "Exploratory (not evidence): " + ", ".join(f"`{l}`" for l in links)]
    if killed:
        body += ["", f"KILL CRITERION {killed[0]['id']} MET: {killed[0]['condition']} (observed {killed[1].point:.6g}). Execution halted."]
    vpath = inv.verdict(experiment, key)
    _write_record(inv, state, vpath, render_verdict(vfm, body))
    state.record(ev_rel, vfm["evidence"][0]["sha256"])
    rel_v = inv.rel(vpath)
    state.verdicts = [v for v in state.verdicts if not (v.experiment == experiment and v.criterion == key)]
    state.verdicts.append(VerdictRef(experiment=experiment, criterion=key, label=label, file=rel_v, when=now_iso(),
                                     post_hoc=bool(post_hoc and post_hoc.get("changed"))))
    echo(f"Verdict for {key} ({experiment}): {label.upper()} — {rationale}. Written to {rel_v}."
         + (f" NOTE: {vfm['uncertainty_note']}." if vfm.get("uncertainty_note") else ""))
    if not state.data:
        echo(f"No input data is recorded for this investigation: record what data {', '.join(map(str, data_ids))} "
             "names with `craft data add <path> --id <data_id>`, so a changed snapshot is caught.")
    if post_hoc:
        echo("POST-HOC: " + post_hoc["note"])
    if killed:
        _route_to_closing(inv, state, killed[0], killed[1].point, ev_rel)
        echo(f"KILL CRITERION {killed[0]['id']} MET ({killed[0]['condition']}; observed {killed[1].point:.6g}). "
             "Remaining experiments are halted; the investigation is routed to closure. " + _after_kill(inv, state))
        return
    state.save(inv.root)
    hv = registry.hyp_view(inv, state, hid)
    left = f"; still untested: {', '.join(hv.untested)}" if hv.untested else ""
    basis = f" ({hv.label_basis()})" if hv.label_basis() else ""
    if closing:
        echo(f"{hid} is now {hv.status}{basis}{left}. The investigation is closing: " + _after_kill(inv, state))
        return
    echo(f"{hid} is now {hv.status}{basis}{left}. Propose up to three follow-ups grounded in this result (a question in "
         "questions.md, a hypothesis in hypotheses/, or an experiment plan) with "
         f"`derived_from: {rel_v}`, and write the ones the researcher accepts.")
    for k in kill_criteria(pfm):
        if k.get("from") is not None and not any(v.criterion == k["id"] for v in state.verdicts):
            try:
                cited, missing = _kill_sources(inv, state, k)
            except CraftError as e:
                echo(f"Kill criterion {k['id']} cannot be judged from its cited verdicts yet: {e}")
                continue
            if not missing and any(c["experiment"] == experiment and c["criterion"] == key for c in cited):
                echo(f"Kill criterion {k['id']} is judged from {', '.join(k['from'])}, all now recorded: run "
                     f"`craft verdict {experiment} --criterion {k['id']}` (no --evidence) before planning more work.")


@app.command()
def limitation(experiment: str, criterion: str = typer.Option(..., "--criterion", help="The judged criterion, e.g. H1:C1."),
               text: str = typer.Option(..., "--text", help="What the verdict does not show, in one or two sentences."),
               source: str = typer.Option(..., "--source", help="Where it was found: a file in the investigation, lit:<key>, or a note."),
               question: Optional[str] = typer.Option(None, "--question", help="The parked question in questions.md it settles (its text, or a unique part of it)."),
               inv_id: Optional[str] = INV_OPT) -> None:
    """Attach a limitation found after a verdict. The verdict and its label never change; the limitation
    travels with it to the board, closure, memory, recall and explain."""
    criterion, inv_id = _local_ref(criterion, inv_id)
    prog, inv, state = _ctx(inv_id)
    state.require_untainted("record a limitation")
    state.require_phase(Phase.OPEN, Phase.CLOSING, action="record a limitation")
    key = criterion
    if ":" not in key and not any(v.criterion == key and v.experiment == experiment for v in state.verdicts):
        pfm, _ = read_doc(inv.problem)
        key = ":".join(_resolve_criterion(inv, state, criterion, {k["id"]: k for k in kill_criteria(pfm)}))
    ref = next((v for v in state.verdicts if v.experiment == experiment and v.criterion == key), None)
    if ref is None:
        judged = ", ".join(v.criterion for v in state.verdicts_for(experiment)) or "none"
        raise CraftError(f"no verdict for {key} in experiment {experiment} (judged there: {judged})")
    if len(text.split()) < 4:
        raise CraftError("--text is too thin; say concretely what the verdict does not show")
    src_path = source.split("#", 1)[0].strip()
    if ("/" in src_path or src_path.endswith((".md", ".json", ".yaml", ".py"))) and not src_path.startswith("lit:"):
        if not (inv.root / src_path).exists() and not (prog.root / src_path).exists():
            raise CraftError(f"--source {source}: no such file in the investigation or programme")
    entry = {"text": text, "source": source, "when": now_iso()}
    if question:
        hits = [q for q in registry.parked_questions(inv) if question.strip().lower() in q.text.lower()]
        if len(hits) != 1:
            listed = "; ".join(q.text for q in registry.parked_questions(inv)) or "none"
            raise CraftError(f"--question must match exactly one question in questions.md ({len(hits)} match; parked: {listed})")
        entry["question"] = hits[0].text
    ref.limitations.append(entry)
    lines = [f"# Limitations — {experiment} / {key}", "",
             f"The verdict ({ref.file}) and its label ({ref.label}) are unchanged. These were found afterwards:", ""]
    lines += [f"- {e['when']}: {e['text']} (source: {e['source']})" + (f" — settles the question: {e['question']}" if e.get("question") else "")
              for e in ref.limitations]
    _write_record(inv, state, inv.verdict_limitations(experiment, key), "\n".join(lines) + "\n")
    state.save(inv.root)
    echo(f"Limitation recorded on {key} ({experiment}); its label stays {ref.label.upper()}. It is shown with the verdict "
         f"on the board, at closure, in memory, recall and `craft explain`. ({inv.rel(inv.verdict_limitations(experiment, key))})"
         + (f" The question \"{entry['question']}\" now shows as answered by it." if question else ""))


@app.command()
def correct(entry_id: str = typer.Argument(..., help="Memory entry id, e.g. Q-0004 or F-0002."),
            note: str = typer.Option(..., "--note", help="What is wrong with the entry and what is true instead."),
            evidence: Optional[Path] = typer.Option(None, "--evidence", help="A file in the programme that shows it."),
            ) -> None:
    """RESEARCHER ONLY. Record a correction to a memory entry; the entry stays as written, and the correction is shown wherever it is."""
    require_human("correct")
    echo(_decide(lambda prog: decisions.correct(prog, entry_id, note, evidence, _tty_confirm, "terminal")))


def _dry_run(prog: Programme, inv: InvestigationPaths, state: InvestigationState, criterion: str, evidence: Path,
             metric: Optional[str], seed: list[str], data_id: list[str]) -> None:
    """Would `craft verdict` accept this evidence file for this criterion? A format check only: it never
    records anything and never computes a label, so it cannot be used to look at a result early."""
    from .artifacts.verdict import _block

    pfm, _ = read_doc(inv.problem)
    kills = {k["id"]: k for k in kill_criteria(pfm)}
    if ":" not in criterion and criterion in kills:
        crit, label = kills[criterion], f"kill criterion {criterion}"
    else:
        if ":" in criterion:
            hid, cname = criterion.split(":", 1)
        else:
            hits = [h.id for h in registry.all_hypotheses(inv, state) if criterion in h.criteria]
            if len(hits) != 1:
                raise CraftError(f"'{criterion}' names {len(hits)} criteria; write it as <H>:{criterion}")
            hid, cname = hits[0], criterion
        hv = registry.hyp_view(inv, state, hid)
        if cname not in hv.criteria:
            raise CraftError(f"{hid} has no criterion {cname} ({', '.join(hv.criteria) or 'none'})")
        crit = hv.criteria[cname]
        label = f"{hid}:{cname} ({'as registered' if hv.rec.registered_sha256 else 'as drafted; not registered yet'})"
    ev = evidence.resolve()
    if not ev.is_file():
        raise CraftError(f"{evidence} does not exist")
    data = load_evidence(ev)
    name = metric or crit["metric"]
    det = crit.get("deterministic") or None
    problems = missing_fields(data, name, seed, data_id, det, crit.get("interval_method"))
    for did in (data_id or [(_block(data, name) or {}).get("data_id") or data.get("data_id")]):
        rec = state.data.get(str(did)) if did else None
        if rec:
            from . import data as data_mod

            p = data_mod.check(prog, str(did), rec, full=True)
            if p:
                problems.append(p)
            used_seeds = seed or (_block(data, name) or {}).get("seeds") or data.get("seeds") or []
            problems += data_mod.use_problems(str(did), rec, used_seeds, None)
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
    echo(f"DRY RUN — {evidence} would be accepted for {label}: metric {name} with {how}; seeds and data_id present. "
         "Nothing was recorded and no label was computed. For the real verdict the file must be under "
         "experiments/<exp>/evidence/ and produced after registration.")


def _resolve_criterion(inv: InvestigationPaths, state: InvestigationState, ref: str, kills: dict) -> tuple[str, str]:
    """`H1:C1`, or a bare `C1` when exactly one registered hypothesis has it."""
    if ":" in ref:
        hid, cname = ref.split(":", 1)
        return hid, cname
    hits = [h.id for h in registry.all_hypotheses(inv, state) if h.rec.registered_sha256 and ref in h.criteria]
    if len(hits) == 1:
        return hits[0], ref
    if not hits:
        raise CraftError(
            f"'{ref}' is neither a criterion of a registered hypothesis (write it as H1:C1) nor a mechanically "
            f"checkable kill criterion in problem.md ({', '.join(kills) or 'none'})"
        )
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


def _data_lines(state: InvestigationState, data_ids: list, data_records: list[dict]) -> list[str]:
    lines = [f"Data {r['id']}: {r['path']} as recorded ("
             + (f"sha256 {r['file_sha256']}" if r.get("file_sha256") else f"manifest sha256 {r['sha256'][:12]}") + ")"
             + (f"; {r['how']}" if r.get("how") else "")
             + (f"; derived: {r['derivation']}" if r.get("derivation") else "")
             for r in data_records]
    if state.data:
        unrecorded = [str(d) for d in data_ids if str(d) not in state.data]
        if unrecorded:
            lines.append(f"Data not recorded with `craft data add`: {', '.join(unrecorded)} (its contents are not integrity-checked)")
    return lines


def _require_complete(inv: InvestigationPaths, ev: Path, data: dict, metric: str, seed: list[str], data_id: list[str],
                      deterministic: str | None, interval_method: str | None = None) -> None:
    problems = missing_fields(data, metric, seed, data_id, deterministic, interval_method)
    if problems:
        raise CraftError(f"{inv.rel(ev)} cannot back a verdict yet. Everything missing:\n  - " + "\n  - ".join(problems))


def _observed(m) -> str:
    if m.deterministic:
        return f"{m.point:.6g} (deterministic: {m.deterministic}; no interval)"
    method = f", {m.interval_method}" if m.source == "ci" and m.interval_method else ""
    return f"{m.point:.6g} (95% CI [{m.ci_low:.6g}, {m.ci_high:.6g}], n={m.n}{method})"


def _repro(m, seed: list[str], data_id: list[str]) -> tuple[list, list]:
    seeds = seed or (m.seeds if m.seeds else [])
    data_ids = data_id or ([m.data_id] if m.data_id else [])
    return seeds, data_ids


def _after_kill(inv: InvestigationPaths, state: InvestigationState) -> str:
    """What is still to do once a kill fires: evidence that already exists is judged before anything is archived."""
    found = registry.unjudged_evidence(inv, state)
    first = ("Evidence produced before the kill still has no verdict, and can still be judged (nothing new can run): "
             f"{registry.unjudged_text(found)}. Judge each with `craft verdict`; then " if found else "")
    return first + "fill closure.md (anomalies -> open questions), then the researcher types `/craft-close`."


def _route_to_closing(inv: InvestigationPaths, state: InvestigationState, k: dict, observed: float, evidence: str) -> None:
    state.kill.triggered = True
    state.kill.criterion = k["id"]
    state.kill.when = now_iso()
    state.kill.evidence = evidence
    state.kill.observed = observed
    state.phase = Phase.CLOSING
    state.save(inv.root)
    if not inv.closure.exists():
        inv.closure.write_text(_template("closure.md").replace("{id}", state.id), encoding="utf-8")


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


def _kill_check(prog, inv, state, experiment: str, k: dict, evidence: Path, metric, seed, data_id) -> None:
    """Evaluate one kill criterion from problem.md against an evidence file (Journey 6.5)."""
    _refuse_if_cited(inv, state, experiment, k["id"])
    ev = _resolve_evidence(inv, experiment, evidence)
    data = load_evidence(ev)
    det = k.get("deterministic") or None
    _require_complete(inv, ev, data, metric or k["metric"], seed, data_id, det, k.get("interval_method"))
    m = extract(data, metric or k["metric"], det)
    op, value, judged_on = k["op"], float(k["value"]), kill_judged_on(k)
    met, x, what = kill_met(op, value, m.point, None if m.deterministic else m.ci_low,
                            None if m.deterministic else m.ci_high, judged_on)
    label = "kill-met" if met else "kill-not-met"
    seeds, data_ids = _repro(m, seed, data_id)
    data_records = _check_data(prog, state, data_ids, seeds, ev)
    ev_rel = inv.rel(ev)
    vfm = {
        "experiment": experiment, "criterion": k["id"], "kind": "kill-criterion", "label": label,
        "condition": k.get("condition"), "metric": m.metric, "op": op, "value": value,
        "observed": m.point, "ci95": None if m.deterministic else [m.ci_low, m.ci_high], "n": m.n, "unit": m.unit,
        "uncertainty_source": m.source, "deterministic": m.deterministic,
        "judged_on": None if m.deterministic else judged_on, "interval_method": m.interval_method, "compared": x,
        "evidence": [{"path": ev_rel, "sha256": sha256_file(ev)}],
        "seeds": seeds, "data_ids": data_ids, "data_records": data_records,
        "env_version": state.env.version, "env_lock_sha256": state.env.lock_sha256,
        "problem_sha256": state.problem_sha256,
        "created": now_iso(),
    }
    body = [f"# Kill check — {experiment} / {k['id']}: **{label.upper()}**", "",
            f"Kill criterion {k['id']}: {k.get('condition')}  ({m.metric} {op} {value}, judged on the {what})",
            f"Observed: {_observed(m)}", "",
            "Evidence: " + ", ".join(f"`{e['path']}` (sha256 {e['sha256'][:12]})" for e in vfm["evidence"]),
            f"Reproducibility: seeds {seeds}; data {data_ids}; env v{state.env.version} ({(state.env.lock_sha256 or '')[:12]})"]
    body += _data_lines(state, data_ids, data_records)
    vpath = inv.verdict(experiment, k["id"])
    _write_record(inv, state, vpath, render_verdict(vfm, body))
    state.record(ev_rel, vfm["evidence"][0]["sha256"])
    rel_v = inv.rel(vpath)
    state.verdicts = [v for v in state.verdicts if not (v.experiment == experiment and v.criterion == k["id"])]
    state.verdicts.append(VerdictRef(experiment=experiment, criterion=k["id"], label=label, file=rel_v, when=now_iso()))
    if met:
        _route_to_closing(inv, state, k, x, ev_rel)
        echo(f"KILL CRITERION {k['id']} MET ({k.get('condition')}; {what} {x:.6g} {op} {value}). Written to {rel_v}. "
             "Remaining experiments are halted; the investigation is routed to closure. " + _after_kill(inv, state))
        return
    state.save(inv.root)
    echo(f"Kill criterion {k['id']} NOT met ({what} {x:.6g}, kill if {op} {value}; point estimate {m.point:.6g}). "
         f"Recorded in {rel_v}; execution continues.")


def _kill_sources(inv: InvestigationPaths, state: InvestigationState, k: dict) -> tuple[list[dict], list[str]]:
    """The recorded verdicts a `from:` kill criterion names (each with the value it compares), and those not
    recorded yet. `H1:C1` must name exactly one verdict; `exp-a:H1:C1` picks one experiment's."""
    cited, missing = [], []
    for ref in k["from"]:
        parts = str(ref).removeprefix(f"{state.id}/").split(":")
        exp, key = (parts[0], ":".join(parts[1:])) if len(parts) == 3 else (None, str(ref))
        hits = [v for v in state.verdicts if v.criterion == key and (exp is None or v.experiment == exp)]
        if not hits:
            missing.append(str(ref))
            continue
        if len(hits) > 1:
            raise CraftError(f"kill criterion {k['id']} cites {ref}, which has verdicts in several experiments "
                             f"({', '.join(v.experiment for v in hits)}); name one in problem.md as <exp>:{key}")
        v = hits[0]
        fm, _ = read_doc(inv.root / v.file)
        of = kill_judged_on(k)
        ci = fm.get("ci95")
        if of != "point" and not ci:
            raise CraftError(f"kill criterion {k['id']} is judged on each cited verdict's {of.replace('_', ' ')}, but {v.file} "
                             f"has no interval ({'deterministic' if fm.get('deterministic') else 'none recorded'}); use "
                             "`judged_on: point`.")
        if fm.get("metric") != k["metric"]:
            raise CraftError(f"kill criterion {k['id']} is about {k['metric']}, but {v.file} measured {fm.get('metric')}; "
                             "cite verdicts on the kill criterion's metric.")
        hit, value, _ = kill_met(k["op"], float(k["value"]), float(fm["observed"]), *(map(float, ci) if ci else (None, None)), of)
        cited.append({"ref": str(ref), "experiment": v.experiment, "criterion": key, "label": v.label, "path": v.file,
                      "sha256": state.records.get(v.file), "value": value, "hit": hit})
    return cited, missing


def _kill_sources_dry_run(inv: InvestigationPaths, state: InvestigationState, k: dict) -> None:
    cited, missing = _kill_sources(inv, state, k)
    have = ", ".join(c["ref"] for c in cited) or "none"
    echo(f"DRY RUN — kill criterion {k['id']} is judged from recorded verdicts: recorded {have}"
         + (f"; not recorded yet: {', '.join(missing)}" if missing else "; all recorded")
         + ". Nothing was recorded and no label was computed.")
    if missing:
        raise typer.Exit(code=1)


def _kill_from_results(inv: InvestigationPaths, state: InvestigationState, experiment: str, k: dict) -> None:
    """Judge a kill criterion from the verdicts it names (Journey 6.5): each cited verdict's recorded value is
    compared with the kill's; the kill check records which verdicts, as hashed, it was judged from."""
    cited, missing = _kill_sources(inv, state, k)
    if missing:
        raise CraftError(f"kill criterion {k['id']} is judged from {', '.join(k['from'])}; not recorded yet: "
                         f"{', '.join(missing)}. Judge those first.")
    if experiment not in {c["experiment"] for c in cited}:
        raise CraftError(f"record kill criterion {k['id']} under an experiment it is judged from "
                         f"({', '.join(sorted({c['experiment'] for c in cited}))}), not {experiment}.")
    _refuse_if_cited(inv, state, experiment, k["id"])
    op, value, of, how = k["op"], float(k["value"]), kill_judged_on(k), k.get("combine", "all")
    hits = [c["hit"] for c in cited]
    met = all(hits) if how == "all" else any(hits)
    label = "kill-met" if met else "kill-not-met"
    vfm = {
        "experiment": experiment, "criterion": k["id"], "kind": "kill-criterion", "label": label,
        "condition": k.get("condition"), "metric": k["metric"], "op": op, "value": value, "judged_on": of, "combine": how,
        "from_verdicts": [{x: c[x] for x in ("ref", "path", "sha256", "label", "value")} for c in cited],
        "env_version": state.env.version, "env_lock_sha256": state.env.lock_sha256,
        "problem_sha256": state.problem_sha256,
        "created": now_iso(),
    }
    body = [f"# Kill check — {experiment} / {k['id']}: **{label.upper()}**", "",
            f"Kill criterion {k['id']}: {k.get('condition')}  ({how} of: {of.replace('_', ' ')} of {k['metric']} {op} {value})", "",
            "Judged from recorded verdicts (no evidence file):"]
    body += [f"- {c['ref']}: {of.replace('_', ' ')} {c['value']:.6g} ({'meets' if h else 'does not meet'} {op} {value}); "
             f"`{c['path']}` (sha256 {(c['sha256'] or '')[:12]}, label {c['label']})" for c, h in zip(cited, hits)]
    vpath = inv.verdict(experiment, k["id"])
    _write_record(inv, state, vpath, render_verdict(vfm, body))
    rel_v = inv.rel(vpath)
    state.verdicts = [v for v in state.verdicts if not (v.experiment == experiment and v.criterion == k["id"])]
    state.verdicts.append(VerdictRef(experiment=experiment, criterion=k["id"], label=label, file=rel_v, when=now_iso()))
    shown = "; ".join(f"{c['ref']} {c['value']:.6g}" for c in cited)
    if met:
        _route_to_closing(inv, state, k, max(c["value"] for c in cited) if op in ("<", "<=") else min(c["value"] for c in cited), rel_v)
        echo(f"KILL CRITERION {k['id']} MET ({k.get('condition')}; {of}: {shown}; {how} {op} {value}). Written to {rel_v}. "
             "Remaining experiments are halted; the investigation is routed to closure. " + _after_kill(inv, state))
        return
    state.save(inv.root)
    echo(f"Kill criterion {k['id']} NOT met ({of}: {shown}; kill if {how} {op} {value}). Recorded in {rel_v}; execution continues.")


def _refuse_if_cited(inv: InvestigationPaths, state: InvestigationState, experiment: str, key: str) -> None:
    """A verdict a kill check was judged from is part of that record: it is not filed again."""
    target = inv.rel(inv.verdict(experiment, key))
    for v in state.verdicts:
        if v.file == target or not (inv.root / v.file).exists():
            continue
        fm, _ = read_doc(inv.root / v.file)
        if any(c.get("path") == target for c in fm.get("from_verdicts") or []):
            raise CraftError(f"kill criterion {v.criterion} was judged from {target} ({v.file}); that verdict is part of "
                             "its record and is not filed again.")


def _metric_names(data: dict) -> set[str]:
    names = set()
    if isinstance(data.get("metrics"), dict):
        names |= set(data["metrics"].keys())
    if data.get("metric"):
        names.add(data["metric"])
    return names


# ------------------------------------------------------------------ close (human)

@app.command()
def close(inv_id: Optional[str] = INV_OPT, note: str = typer.Option("", "--note"),
          incomplete: bool = typer.Option(False, "--incomplete", hidden=True, help="Accepted for compatibility; closing is always allowed.")) -> None:
    """RESEARCHER ONLY. Close the investigation whenever you choose: outcomes and open threads go to memory, files to the archive."""
    require_human("close")
    echo(_decide(lambda prog: decisions.close(prog, decision_target(prog, inv_id, "close"), note, _tty_confirm, "terminal")))


# ------------------------------------------------------------------ reopen (retired) / resolve (human)

@reopen_app.command("problem")
def reopen_problem(inv_id: Optional[str] = INV_OPT, note: str = typer.Option("", "--note")) -> None:
    """Not needed: problem.md stays editable after approval; the researcher re-approves a changed version."""
    echo(decisions.REOPEN_RETIRED)


@reopen_app.command("review")
def reopen_review(inv_id: Optional[str] = INV_OPT, note: str = typer.Option("", "--note")) -> None:
    """Not needed: after a capped review, change the hypothesis and `craft review --hyp <id>` starts a new cycle."""
    echo(decisions.REOPEN_RETIRED)


@app.command()
def resolve(inv_id: Optional[str] = INV_OPT, note: str = typer.Option(..., "--note"),
            accept_current: bool = typer.Option(False, "--accept-current", help="Re-record hashes of the current record files (logged).")) -> None:
    """RESEARCHER ONLY. Clear an integrity hold after reviewing what happened."""
    require_human("resolve")
    echo(_decide(lambda prog: decisions.untaint(prog, decision_target(prog, inv_id, "resolve"), note, accept_current,
                                                _tty_confirm, "terminal")))


# ------------------------------------------------------------------ status / explain / decisions / verify

@app.command()
def status(inv_id: Optional[str] = INV_OPT, as_json: bool = typer.Option(False, "--json")) -> None:
    """The board: each investigation's hypotheses, experiments, open questions, and whose turn it is."""
    prog = _prog()
    if as_json:
        out = {}
        for i in prog.list_investigations():
            inv, st = load_context(prog, i)
            out[i] = registry.public(inv, st)
        echo(json.dumps(out, indent=2))
        return
    echo(status_text(prog, inv_id))


@app.command()
def explain(entry_id: str = typer.Argument(..., help="Memory entry id, e.g. F-0001 or R-0002, or a hypothesis, e.g. inv-001/H1")) -> None:
    """Walk the chain claim -> criterion -> observed -> files, verifying every link resolves."""
    text, broken = explain_text(_prog(), entry_id)
    echo(text)
    if broken:
        raise typer.Exit(code=1)


@app.command()
def glossary(term: Optional[str] = typer.Argument(None, help="One word, e.g. deferred; default: all of them.")) -> None:
    """The words CRAFT uses: what each means, and what happens to it at closure."""
    from .glossary import glossary_text

    echo(glossary_text(term))


@app.command("decisions")
def decisions_cmd(inv_id: Optional[str] = INV_OPT) -> None:
    """The researcher's recorded decisions (what they read and approved, and through which channel)."""
    echo(decisions_text(_prog(), inv_id))


@app.command()
def verify() -> None:
    """Integrity of every recorded file: reviews, registrations, verdicts, cited evidence, env.lock, input data, memory, archive."""
    prog = _prog()
    problems = verify_all(prog, full=True)
    if problems:
        for p in problems:
            echo(f"- {p}")
        raise typer.Exit(code=1)
    echo("All recorded files intact.")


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
