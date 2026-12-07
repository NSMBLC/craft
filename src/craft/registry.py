"""Derived views: hypothesis and experiment statuses, whose turn it is, and the board.

Nothing here is stored. Statuses come from the editable files (hypotheses/, experiments/*/plan.md,
questions.md) combined with what git records (record.py: review rounds, registrations, verdicts).
The researcher never sets a status by hand.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .artifacts.hypothesis import criteria_table, is_idea, validate_hypothesis
from .paths import InvestigationPaths, natural_key
from .record import HypRecord, InvRecord, verdict_fm
from .util import CraftError, read_doc, split_frontmatter

OUTCOMES = ("supported", "refuted", "inconclusive")


def _fm(path: Path) -> dict:
    try:
        return read_doc(path)[0]
    except CraftError:
        return {}


def _as_judged(c) -> dict:
    """A criterion as it is judged: `judged_on: interval` is the default spelled out, so adding it changes nothing."""
    if not isinstance(c, dict):
        return c
    return {k: v for k, v in c.items() if not (k == "judged_on" and v == "interval")}


def criteria_signature(fm: dict) -> str:
    """What pre-registration protects: the criteria table and the outcome rule."""
    crit = sorted((_as_judged(c) for c in criteria_table(fm).values()), key=lambda c: c["name"])
    return json.dumps({"criteria": crit, "outcome_rule": fm.get("outcome_rule")}, sort_keys=True, default=str)


# What review judges and registration fixes. Everything else in a hypothesis file (origin, derived_from,
# dropped, notes in the body) is provenance or commentary: editing it never touches the registration.
JUDGED_FIELDS = ("claim", "warrant", "criteria", "outcome_rule", "rivals", "predictions", "power")


def judged_signature(fm: dict) -> str:
    out = {k: fm.get(k) for k in JUDGED_FIELDS}
    if isinstance(out["criteria"], list):
        out["criteria"] = [_as_judged(c) for c in out["criteria"]]
    return json.dumps(out, sort_keys=True, default=str)



# ------------------------------------------------------------------ hypotheses

# A hypothesis is `H<n>` inside its investigation and `<investigation>/H<n>` anywhere in the programme;
# a criterion adds `:C<n>`. Every command that takes one accepts either form.
HYP_REF_RE = re.compile(r"^(?:(?P<inv>[A-Za-z0-9][\w.-]*)/)?(?P<hid>H\d+)(?::(?P<crit>[\w*]+))?$")
_BARE_HYP_RE = re.compile(r"(?<![\w/.:-])(H\d+)(?=(?::[\w*]+)?(?![\w/-]|\.\w))")


def split_ref(ref: str) -> tuple[str | None, str]:
    """(investigation or None, local ref) for `inv-001/H1:C1`, `H1:C1`, `inv-001/H1` or `H1`; any other text
    is returned unchanged with None."""
    m = HYP_REF_RE.match(str(ref).strip())
    if not m:
        return None, str(ref)
    return m.group("inv"), str(ref).strip().split("/", 1)[-1]


_ANY_HYP_RE = re.compile(r"(?<![\w/.:-])(?:([A-Za-z0-9][\w.-]*)/)?(H\d+)(?![\w/-]|\.\w)")
# A file pointer (`hypotheses/H1.md#criteria`, `experiments/exp1/plan.md`): a path with a directory or a file extension.
_PATH_RE = re.compile(r"(?<![\w/.:-])((?:[\w.-]+/)+[\w.-]+|[\w-]+\.(?:md|jsonl?|ya?ml|csv|txt|py|ipynb|pdf))(#[\w.:-]*)?(?![\w/])")


def unresolved_refs(prog, inv: InvestigationPaths, text: str) -> list[str]:
    """References in `text` that name nothing: a hypothesis (`H2`, `inv-001/H1`) with no hypothesis file, open or
    archived, or a file pointer (`hypotheses/H1.md#criteria`) that is in neither the investigation nor the programme."""
    from .paths import InvestigationPaths as _IP

    out = []
    text = str(text or "")
    for m in _PATH_RE.finditer(text):
        rel = m.group(1)
        if _ANY_HYP_RE.fullmatch(rel):
            continue  # `inv-001/H1` is a hypothesis reference, checked below
        if re.fullmatch(r"[\d./-]+", rel):
            continue  # prose, not a path: a fraction ("6/6 solves") or a date ("25/10/2026") (#66)
        if not any((root / rel).exists() for root in (inv.root, prog.root)):
            out.append(m.group(0))
    text = _PATH_RE.sub(lambda m: m.group(0) if _ANY_HYP_RE.fullmatch(m.group(1)) else " ", text)
    for m in _ANY_HYP_RE.finditer(text):
        other, hid = m.group(1), m.group(2)
        if other is None:
            found = inv.hypothesis(hid).exists()
        else:
            found = any(_IP(root).hypothesis(hid).exists()
                        for root in (prog.investigation_dir(other), prog.archive_dir / other))
        if not found:
            out.append(m.group(0))
    return out


def is_path_ref(ref: str) -> bool:
    """True when `ref` (from `unresolved_refs`) is a file pointer rather than a hypothesis reference."""
    return not _ANY_HYP_RE.fullmatch(ref)


def qualify_text(text: str, inv_id: str) -> str:
    """Every bare `H<n>` (or `H<n>:C<n>`) in `text` written as `<inv>/H<n>`, so it stays unambiguous once it
    leaves its investigation (memory, links from other investigations)."""
    return _BARE_HYP_RE.sub(lambda m: f"{inv_id}/{m.group(1)}", text)


@dataclass
class HypView:
    id: str
    path: Path
    exists: bool
    fm: dict
    rec: HypRecord
    status: str                    # draft | in review | registered | supported | refuted | inconclusive | dropped
    complete: bool                 # the draft passes `craft validate`
    registered_fm: dict = field(default_factory=dict)
    criteria_labels: dict[str, str] = field(default_factory=dict)  # registered criterion name -> label
    post_hoc: bool = False         # criteria/outcome rule changed since registration
    changed_since_registration: bool = False  # a judged field changed (provenance and notes do not count)
    idea: bool = False             # a claim only: parked, valid as an idea
    inv_id: str = ""

    @property
    def ref(self) -> str:
        """The programme-wide identity: `<investigation>/H<n>`."""
        return f"{self.inv_id}/{self.id}" if self.inv_id else self.id

    @property
    def claim(self) -> str:
        return str((self.registered_fm or self.fm).get("claim") or "").strip()

    @property
    def origin(self) -> str:
        return str(self.fm.get("origin") or "researcher")

    @property
    def derived_from(self) -> str:
        return str(self.fm.get("derived_from") or "")

    @property
    def criteria(self) -> dict[str, dict]:
        """The binding criteria: as registered when registered, else as currently drafted."""
        return criteria_table(self.registered_fm if self.registered_fm else self.fm)

    @property
    def untested(self) -> list[str]:
        return [c for c in self.criteria if c not in self.criteria_labels]

    @property
    def outcome_rule(self) -> dict:
        rule = (self.registered_fm or self.fm).get("outcome_rule")
        return rule if isinstance(rule, dict) else {}

    @property
    def rule_is_mechanical(self) -> bool:
        """The registered rule says it is exactly CRAFT's roll-up, so the label *is* the rule's."""
        return self.outcome_rule.get("mechanical") is True

    def label_basis(self) -> str:
        """Where the hypothesis-level label comes from, said plainly next to the label."""
        if self.status not in OUTCOMES:
            return ""
        if self.rule_is_mechanical:
            return "by the registered outcome rule (mechanical)"
        text = str(self.outcome_rule.get(self.status) or "").strip()
        return (f"by CRAFT's roll-up of criterion labels, not the registered outcome rule, which is free text and "
                f"governs; it says {self.status} means: \"{text}\"")


def hyp_view(r: InvRecord, hid: str) -> HypView:
    inv = r.inv
    path = inv.hypothesis(hid)
    rec = r.hyp(hid)
    exists = path.exists()
    fm = _fm(path) if exists else {}
    complete = exists and validate_hypothesis(path).ok
    reg_text = r.registered_text(hid) if rec.registered else None
    reg_fm = split_frontmatter(reg_text)[0] if reg_text else {}
    v = HypView(hid, path, exists, fm, rec, "draft", complete, reg_fm, idea=exists and is_idea(fm), inv_id=r.inv_id)
    for vr in r.verdicts:
        h, _, c = vr.criterion.partition(":")
        if h == hid and c:
            v.criteria_labels[c] = vr.label
    if not exists or fm.get("dropped"):
        v.status = "dropped"
        return v
    if rec.registered:
        v.changed_since_registration = judged_signature(fm) != judged_signature(reg_fm)
        v.post_hoc = criteria_signature(fm) != criteria_signature(reg_fm)
        v.status = outcome(v) or "registered"
    elif rec.rounds and rec.open_blocking:
        v.status = "in review"
    return v


def outcome(v: HypView) -> str | None:
    """Mechanical roll-up of criterion labels: any refuted -> refuted; all supported -> supported;
    all judged otherwise -> inconclusive; not all judged -> None. It is the hypothesis's label only
    when the registered outcome rule says `mechanical: true`; otherwise it is shown with that caveat."""
    labels = [v.criteria_labels.get(c) for c in v.criteria]
    if not labels or any(lbl is None for lbl in labels):
        return "refuted" if "refuted" in labels else None
    if "refuted" in labels:
        return "refuted"
    if all(lbl == "supported" for lbl in labels):
        return "supported"
    return "inconclusive"


def all_hypotheses(r: InvRecord) -> list[HypView]:
    ids = set(r.inv.hypothesis_ids()) | set(r.hyps)
    return [hyp_view(r, h) for h in sorted(ids, key=natural_key)]


# ------------------------------------------------------------------ experiments

@dataclass
class ExpView:
    name: str
    plan: dict
    has_plan: bool
    tests: list[str]               # "H1:C1" keys
    exploratory: bool
    abandoned: str
    evidence: list[str]            # paths relative to the investigation
    verdicts: dict[str, str]       # criterion key -> label
    status: str                    # planned | started | run | done | abandoned
    explored: list[str] = field(default_factory=list)  # files under exploratory/ (never evidence)
    outputs: int = 0               # files written in the experiment besides plan.md (evidence, exploratory, checkpoints)
    last_output: str = ""          # date the newest of them was written (#7)

    @property
    def description(self) -> str:
        return str(self.plan.get("description") or self.plan.get("title") or "").strip()


def plan_tests(r: InvRecord, plan: dict) -> list[str]:
    """Normalise `tests:` entries. `H1` alone means every criterion of H1."""
    out: list[str] = []
    raw = plan.get("tests") or []
    if isinstance(raw, str):
        raw = [raw]
    for t in raw:
        t = str(t).strip()
        if t.startswith(f"{r.inv_id}/"):
            t = t[len(r.inv_id) + 1:]
        if not t:
            continue
        if ":" in t or "/" in t:
            out.append(t)
            continue
        crits = list(hyp_view(r, t).criteria) or []
        out += [f"{t}:{c}" for c in crits] if crits else [f"{t}:*"]
    return out


def exp_view(r: InvRecord, name: str) -> ExpView:
    inv = r.inv
    plan_path = inv.experiment_plan(name)
    has_plan = plan_path.exists()
    plan = _fm(plan_path) if has_plan else {}
    ev_dir = inv.evidence_dir(name)
    evidence = sorted(inv.rel(p) for p in ev_dir.rglob("*") if p.is_file()) if ev_dir.exists() else []
    ex_dir = inv.exploratory_dir(name)
    explored = sorted(inv.rel(p) for p in ex_dir.rglob("*") if p.is_file()) if ex_dir.exists() else []
    verdicts = {v.criterion: v.label for v in r.verdicts_for(name)}
    tests = plan_tests(r, plan)
    abandoned = str(plan.get("abandoned") or "")
    if abandoned:
        status = "abandoned"
    elif tests and all(t in verdicts for t in tests):
        status = "done"
    elif not tests and verdicts:
        status = "done"
    elif evidence or (plan.get("exploratory") and explored):
        status = "run"  # an exploratory experiment has run once its exploratory/ area has output
    else:
        status = "planned"
    exp_dir = inv.experiment(name)
    written = [p for p in exp_dir.rglob("*") if p.is_file() and p != plan_path and not p.name.startswith(".")
               and not p.name.startswith("verdict-")] if exp_dir.exists() else []
    if status == "planned" and written:
        status = "started"  # output on disk (checkpoints, pilot files) but no evidence yet: a partial run (#7)
    last = ""
    if written:
        from datetime import date

        last = date.fromtimestamp(max(p.stat().st_mtime for p in written)).isoformat()
    return ExpView(name, plan, has_plan, tests, bool(plan.get("exploratory")), abandoned, evidence, verdicts, status,
                   explored, len(written), last)


def all_experiments(r: InvRecord) -> list[ExpView]:
    names = set(r.inv.experiment_names()) | {v.experiment for v in r.verdicts}
    views = [exp_view(r, n) for n in sorted(names, key=natural_key)]
    return [e for e in views if e.has_plan or e.evidence or e.verdicts or e.explored]


def not_tested_reason(r: InvRecord, h: HypView, exps: list[ExpView] | None = None) -> str:
    """Why a registered hypothesis with unjudged criteria is not pending work, or "" when it is.

    Deferred by the researcher's decision (`deferred: <reason>` in its file), or every experiment that
    tests it was abandoned. Either way it closes as an open question; planning a new experiment (or
    removing `deferred`) makes it pending again. A hypothesis with no experiment yet is pending work.
    """
    if h.status != "registered" or not h.untested:
        return ""
    if str(h.fm.get("deferred") or "").strip():
        return f"deferred: {str(h.fm['deferred']).strip()}"
    testing = [e for e in (exps if exps is not None else all_experiments(r))
               if any(t.split(":")[0] == h.id for t in e.tests)]
    if testing and all(e.status == "abandoned" for e in testing):
        names = "; ".join(f"{e.name} ({e.abandoned})" for e in testing)
        return f"experiments abandoned: {names}"
    return ""


def evidence_for(r: InvRecord, hid: str) -> list[str]:
    """Evidence files that bear on `hid`'s own criteria; once one exists, criteria changes are post-hoc.

    A file bears on it when a verdict on one of its criteria cites it, or when it reports a metric that
    the registered or the current version of `hid` judges (data seen before the criteria were fixed).
    Evidence that reports only other metrics (a kill-criterion pilot, another hypothesis) does not.
    A file that cannot be read counts as bearing: when in doubt, the record stays conservative.
    """
    from .artifacts.verdict import load_evidence

    hv = hyp_view(r, hid)
    metrics = {str(c.get("metric")) for fm in (hv.registered_fm, hv.fm) for c in criteria_table(fm).values() if c.get("metric")}
    cited = set()
    for v in r.verdicts:
        if v.criterion.split(":")[0] == hid:
            cited |= {e.get("path") for e in verdict_fm(r, v).get("evidence", []) if isinstance(e, dict)}
    out = []
    for e in all_experiments(r):
        for rel in e.evidence:
            if rel in cited:
                out.append(rel)
                continue
            try:
                data = load_evidence(r.inv.root / rel)
            except (CraftError, ValueError, OSError):
                out.append(rel)
                continue
            if metrics & _reported_metrics(data):
                out.append(rel)
    return out


def unjudged_evidence(r: InvRecord, exps: list[ExpView] | None = None) -> dict[str, list[tuple[str, str]]]:
    """Criteria that have evidence but no verdict: "H1:C1" -> [(experiment, evidence path), ...].

    An evidence file counts for a criterion when its experiment's plan tests the criterion and the
    file reports the criterion's registered metric. "Not judged yet" is a different fact from "never
    tested", so the board and closure name these criteria.
    """
    from .artifacts.verdict import load_evidence

    out: dict[str, list[tuple[str, str]]] = {}
    hyps: dict[str, HypView] = {}
    for e in exps if exps is not None else all_experiments(r):
        if e.exploratory or e.status == "abandoned" or not e.evidence:
            continue
        reported = {}
        for rel in e.evidence:
            try:
                reported[rel] = _reported_metrics(load_evidence(r.inv.root / rel))
            except (CraftError, ValueError, OSError):
                reported[rel] = set()
        for key in e.tests:
            hid, _, cname = key.partition(":")
            if key in e.verdicts or cname == "*":
                continue
            hv = hyps.setdefault(hid, hyp_view(r, hid))
            if not hv.rec.registered or cname in hv.criteria_labels:
                continue
            metric = str(hv.criteria.get(cname, {}).get("metric") or "")
            files = [rel for rel, names in reported.items() if metric and metric in names]
            if files:
                out.setdefault(key, []).extend((e.name, rel) for rel in files)
    return out


def unjudged_text(found: dict[str, list[tuple[str, str]]]) -> str:
    return "; ".join(f"{k} ({', '.join(f'{exp}: {rel}' for exp, rel in v)})" for k, v in found.items())


def _reported_metrics(data: dict) -> set[str]:
    names = set()
    if isinstance(data.get("metrics"), dict):
        names |= {str(k) for k in data["metrics"]}
    if data.get("metric"):
        names.add(str(data["metric"]))
    for k, v in data.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            names.add(str(k))
        elif isinstance(v, list) and k.endswith("_values"):
            names.add(str(k)[: -len("_values")])
    return names


# ------------------------------------------------------------------ questions

_BULLET_RE = re.compile(r"^\s*[-*]\s+(?:\[([ xX])\]\s+)?(.+?)\s*$")
_ANSWERED_RE = re.compile(r"\s*[—–-]?\s*\banswered(?:\s+by)?\s*:\s*(.*)$", re.I)


@dataclass
class Question:
    text: str
    answered: bool = False
    pointer: str = ""  # what answered it: a verdict file, experiment, source (lit:<key>) or note


def parked_questions(inv: InvestigationPaths) -> list[Question]:
    """Bullets in questions.md. `answered: <pointer>` (or a checked box) marks one answered; on closure the rest
    become open questions."""
    if not inv.questions.exists():
        return []
    _, body = split_frontmatter(inv.questions.read_text(encoding="utf-8"))
    out = []
    for line in body.splitlines():
        m = _BULLET_RE.match(line)
        if not m:
            continue
        text, pointer = m.group(2), ""
        a = _ANSWERED_RE.search(text)
        if a:
            text, pointer = text[: a.start()].strip(), a.group(1).strip()
        out.append(Question(text, bool(a) or m.group(1) in ("x", "X"), pointer))
    return out


def questions(inv: InvestigationPaths) -> list[str]:
    """The parked questions still open."""
    return [q.text for q in parked_questions(inv) if not q.answered]


# ------------------------------------------------------------------ whose turn

def phase(r: InvRecord) -> str:
    if r.closed:
        return "closed"
    return "open" if r.approved else "framing"


# the researcher's turn when the choice is open: closing is one answer, not the recommended one (#60)
CHOOSE_OR_CLOSE = "say what to pursue next, or /craft-close"


def next_action(r: InvRecord, holds: list[str] | None = None) -> tuple[str, str, str]:
    """(who, command, sentence): whose turn it is, the exact command they type, and why.

    `who` is "researcher", "agent", or "nobody" (closed). Researcher commands are given in slash
    form; agent commands in `craft ...` form.
    """
    ph = phase(r)
    if ph == "closed":
        return ("nobody", "", "closed and archived")
    if holds:
        return ("researcher", "/craft-resolve --note \"...\"", "the investigation is on hold: " + "; ".join(holds))
    if ph == "framing":
        return ("researcher", "/craft-approve",
                "the one-page problem statement awaits the researcher's reading and approval "
                "(the agent first fills it in and runs `craft validate problem`)")
    if r.problem_changed():
        return ("researcher", "/craft-approve",
                "problem.md changed since the researcher approved it; the change is recorded once they read and approve it")
    exps = all_experiments(r)
    if (k := r.kill_met) is not None:
        found = unjudged_evidence(r, exps)
        have = (f" Evidence without a verdict, which can still be judged: {unjudged_text(found)}." if found else "")
        return ("researcher", CHOOSE_OR_CLOSE,
                f"kill criterion {k.criterion} was met ({k.experiment}).{have} The researcher decides whether to close "
                "the investigation or what to pursue instead; the agent writes closure.md before closing")
    limit = int(r.prog.config["limits"]["review_rounds"])
    hyps = [h for h in all_hypotheses(r) if h.status != "dropped"]
    for h in hyps:
        if h.status == "in review" and h.rec.exhausted(limit):
            return ("agent", f"craft review --hyp {h.id}",
                    f"{h.id}'s review reached the {limit}-round cap with {', '.join(h.rec.open_blocking)} unresolved; "
                    f"change {h.id} genuinely, then `craft review --hyp {h.id}` starts a new review cycle")
    for h in hyps:
        if h.status == "in review":
            missing = [o for o in h.rec.open_blocking if o not in h.rec.responses]
            if missing:
                return ("agent", f"craft review respond {h.id}:{missing[0]} --pointer <doc#section> --note \"...\"",
                        f"{h.id} has open blocking objections ({', '.join(missing)}); change the design and answer each")
            return ("agent", "craft review", f"every blocking objection on {h.id} is answered; request the next round")
    ready = [h.id for h in hyps if h.status == "draft" and h.complete]
    if ready:
        return ("agent", "craft review", f"draft(s) {', '.join(ready)} are complete; request the independent review")
    parked = {h.id: why for h in hyps if (why := not_tested_reason(r, h, exps))}
    running = [h for h in hyps if h.status == "registered" and h.untested and h.id not in parked]
    if running:
        found = unjudged_evidence(r, exps)
        what = "; ".join(f"{h.id} ({', '.join(h.untested)})" for h in running)
        have = f" Evidence without a verdict: {unjudged_text(found)}." if found else ""
        return ("agent", "craft verdict <exp> --criterion <H:C> --evidence <file>",
                f"registered criteria still need evidence: {what}.{have} Run the experiments, commit, file verdicts, and "
                "propose follow-ups")
    if not hyps:
        return ("agent", "write hypotheses/H1.md",
                "no hypotheses yet: draft one (or several, or park one-line ideas) in hypotheses/")
    started = [h.id for h in hyps if h.status == "draft" and not h.idea and h.claim]  # not the empty template
    if started:
        return ("agent", f"craft validate {started[0]}",
                f"draft(s) {', '.join(started)} are started but not complete; finish them (`craft validate <H>` lists "
                "what is missing), then `craft review`")
    ideas = [h.id for h in hyps if h.status == "draft"]
    if not any(h.rec.registered for h in hyps):
        return ("researcher", CHOOSE_OR_CLOSE,
                "no hypothesis is registered yet" + (f" (ideas parked: {', '.join(ideas)})" if ideas else "") + ". The "
                "researcher picks one for the agent to complete and send to review, or closes the investigation")
    tail = f"; ideas parked: {', '.join(ideas)}" if ideas else ""
    if parked:
        tail += "; not being tested (each closes as an open question): " + "; ".join(f"{k} ({v})" for k, v in parked.items())
    return ("researcher", CHOOSE_OR_CLOSE,
            "every registered hypothesis being tested has its verdicts" + tail + ". The researcher picks what to "
            "pursue next (the agent drafts it), or closes the investigation")


def blocked_reason(r: InvRecord, holds: list[str] | None = None) -> str:
    who, cmd, why = next_action(r, holds)
    if who == "nobody":
        return "Closed."
    return f"{why}. Waiting on the {who}: `{cmd}`."


# ------------------------------------------------------------------ board

def _short(text: str, n: int = 60) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


LEGEND = ("Statuses: draft (being written; idea = a claim only) -> in review -> registered (criteria fixed by review) -> "
          "supported / refuted / inconclusive (from verdicts); dropped (closes nowhere). Experiments: planned -> started "
          "-> run -> done, or abandoned. Stopping: abandoned (an experiment) or deferred (a hypothesis, by decision) -> "
          "open question with the reason; dropped -> nowhere. Fixing the record: a limitation file beside a verdict travels "
          "with it; /craft-correct annotates a memory entry; /craft-resolve accepts a hold. Disclosed: post-hoc criteria, "
          "reruns, code, data or lock changes. At closure: supported criteria -> findings, refuted -> refuted, everything "
          "unfinished -> open questions.")


def board_text(r: InvRecord, holds: list[str] | None = None, disclosures: dict[str, list[str]] | None = None) -> str:
    """The board. `disclosures` maps a hypothesis id (or "" for the investigation) to its deviations."""
    who, cmd, why = next_action(r, holds)
    ph = phase(r)
    hold = " [ON HOLD]" if holds else ""
    lines = [f"- {r.inv_id} — {ph}{hold}", f"    {why}."]
    if who != "nobody":
        lines.append(f"    Waiting on the {who}: {cmd}")
    if ph == "framing":
        return "\n".join(lines)
    disclosures = disclosures or {}
    hyps = all_hypotheses(r)
    exps = all_experiments(r)
    waiting = unjudged_evidence(r, exps)
    limit = int(r.prog.config["limits"]["review_rounds"])
    lines.append("    Hypotheses:" if hyps else "    Hypotheses: none yet")
    from .artifacts.fields import unrecognised

    for h in hyps:
        status = h.status
        parked = not_tested_reason(r, h, exps)
        if parked:
            status = "registered (not being tested)"
        if status == "draft" and not h.complete:
            status = "draft (idea)" if h.idea else "draft (incomplete)"
        if status == "in review":
            status = f"in review (round {len(h.rec.rounds)}, open {', '.join(h.rec.open_blocking)})"
        crits = ", ".join(f"{c} {h.criteria_labels.get(c, 'evidence, not judged' if f'{h.id}:{c}' in waiting else '—')}"
                          for c in h.criteria) if h.rec.registered else ""
        flags = []
        lims = [v for v in r.verdicts if v.criterion.split(":")[0] == h.id
                and r.inv.verdict_limitations(v.experiment, v.criterion).exists()]
        if lims:
            flags.append("LIMITATION written beside " + ", ".join(f"{v.criterion} ({v.experiment})" for v in lims))
        if parked:
            flags.append(f"{parked}; closes as an open question unless a new experiment is planned"
                         + (" or `deferred` is removed" if parked.startswith("deferred") else ""))
        odd = [f for f, _ in unrecognised(h.fm, "hypothesis")]
        if odd:
            flags.append("fields CRAFT does not read: " + ", ".join(odd))
        named = named_by_siblings(r, h.id)
        if named:
            flags.append("registered, but a later referee found the same construction blocking: "
                         + ", ".join(f"{o}:{oid} names {where}" for o, oid, where in named))
        if not h.post_hoc and h.changed_since_registration:
            flags.append(f"edited since registration (`craft review --hyp {h.id}` re-reviews it and restarts its cycle)")
        flags += [f"DISCLOSED: {d}" for d in disclosures.get(h.id, [])]
        src = f"{h.origin}" + (f" <- {h.derived_from}" if h.derived_from else "")
        lines.append(f"      {h.id:<6} {status:<14} {_short(h.claim)}")
        detail = "; ".join(x for x in [crits, *flags, f"origin {src}"] if x)
        lines.append(f"             {detail}")
        if h.status in OUTCOMES and not h.rule_is_mechanical:  # the rule branch in full: it governs, the label is a roll-up
            lines.append(f"             label by CRAFT roll-up; the registered rule for {h.status} says: "
                         f"\"{' '.join(str(h.outcome_rule.get(h.status, '')).split())}\"")
    kills = [v for v in r.verdicts if v.is_kill]
    if kills:
        lines.append("    Kill criteria: " + ", ".join(f"{v.criterion} {v.label.removeprefix('kill-').replace('-', ' ')} "
                                                      f"({v.experiment})" for v in kills))
    if exps:
        lines.append("    Experiments:")
    for e in exps:
        tests = [t.replace(":*", " (no criteria yet)") for t in e.tests]
        what = "exploratory" if e.exploratory else ("tests " + ", ".join(tests) if tests else "")
        judged = ", ".join(f"{k} {v}" for k, v in e.verdicts.items())
        odd = [f for f, _ in unrecognised(e.plan, "plan")]
        unjudged = [k for k in waiting if any(x == e.name for x, _ in waiting[k])]
        extra = "; ".join(x for x in [what, judged, f"{len(e.evidence)} evidence file(s)" if e.evidence else "",
                                       "evidence, not judged: " + ", ".join(unjudged) if unjudged else "",
                                       "fields CRAFT does not read: " + ", ".join(odd) if odd else "",
                                       f"{len(e.explored)} exploratory file(s)" if e.explored else "",
                                       f"{e.outputs} output file(s), last written {e.last_output}"
                                       if e.last_output and e.status in ("started", "run") else "",
                                       f"abandoned: {e.abandoned}" if e.abandoned else ""] if x)
        lines.append(f"      {e.name:<14} {e.status:<9} {extra}")
    for d in disclosures.get("", []):
        lines.append(f"    DISCLOSED: {d}")
    pq = parked_questions(r.inv)
    qs = [q for q in pq if not q.answered]
    done = [q for q in pq if q.answered]
    if pq:
        tail = f" ({len(done)} answered)" if done else ""
        lines.append(f"    Open questions (questions.md): {len(qs)}{tail}")
        for q in qs[:5]:
            lines.append(f"      - {_short(q.text, 80)}")
        for q in done[:3]:
            lines.append(f"      - answered: {_short(q.text, 60)} <- {q.pointer or '(no pointer given)'}")
        if qs:
            lines.append("      (when one is answered, add `answered: <pointer>` to its bullet)")
    return "\n".join(lines)


def public(r: InvRecord, holds: list[str] | None = None, disclosures: dict[str, list[str]] | None = None) -> dict:
    """Compact machine-readable view for `craft status --json`."""
    who, cmd, why = next_action(r, holds)
    limit = int(r.prog.config["limits"]["review_rounds"])
    return {
        "id": r.inv_id,
        "phase": phase(r),
        "holds": holds or [],
        "problem_changed": r.problem_changed(),
        "hypotheses": {
            h.id: {
                "status": h.status, "complete": h.complete, "rounds": len(h.rec.rounds),
                "cycles": h.rec.cycles, "open_blocking": h.rec.open_blocking, "exhausted": h.rec.exhausted(limit),
                "registered_at": h.rec.registered_at, "registration": h.rec.reg.name if h.rec.reg else None,
                "criteria": h.criteria_labels, "post_hoc": h.post_hoc,
                "origin": h.origin, "derived_from": h.derived_from,
                "label_basis": "rule" if h.rule_is_mechanical else ("roll-up" if h.status in OUTCOMES else None),
                "not_tested": not_tested_reason(r, h) or None,
            } for h in all_hypotheses(r)
        },
        "experiments": {e.name: {"status": e.status, "tests": e.tests, "verdicts": e.verdicts, "evidence": len(e.evidence),
                                 "outputs": e.outputs, "last_output": e.last_output or None,
                                 "exploratory": e.exploratory, "exploratory_files": len(e.explored)}
                        for e in all_experiments(r)},
        "questions": questions(r.inv),
        "answered_questions": [{"question": q.text, "pointer": q.pointer} for q in parked_questions(r.inv) if q.answered],
        "verdicts": [{"experiment": v.experiment, "criterion": v.criterion, "label": v.label, "file": v.file,
                      "filed": v.filed, "tag": v.tag.name} for v in r.verdicts],
        "disclosures": disclosures or {},
        "next": {"who": who, "command": cmd, "why": why},
        "blocked": blocked_reason(r, holds),
    }


def named_by_siblings(r: InvRecord, hid: str, reviewed: list[str] | None = None) -> list[tuple[str, str, str]]:
    """Blocking objections on other hypotheses that name the same construction in `hid` (their `also_in`),
    raised after `hid` was registered: (other hypothesis, objection id, where in `hid`). Only from the
    hypotheses in `reviewed` when given (#34)."""
    rec = r.hyp(hid)
    if not rec.registered:
        return []
    from .artifacts.review import also_in_target

    out = []
    for other, orec in r.hyps.items():
        if other == hid or not orec.rounds or (reviewed is not None and other not in reviewed):
            continue
        first = orec.rounds[0]
        if (rec.registered_at or "") > first.when:
            continue
        path = r.inv.review_round(other, first.cycle, 1)
        try:
            objections = json.loads(path.read_text(encoding="utf-8")).get("objections", []) if path.exists() else []
        except ValueError:
            objections = []
        for o in objections:
            if o.get("severity") != "blocking":
                continue
            out += [(other, o["id"], e) for e in o.get("also_in") or [] if also_in_target(e) == hid]
    return out
