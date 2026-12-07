"""Closing an investigation: route outcomes and open threads to memory, archive intact (Journey 7).

Routing: a supported criterion -> findings; refuted -> refuted (a criterion whose label differs from its
hypothesis's outcome is worded as that criterion alone, the parent claim kept as context); inconclusive, untested registered
criteria, draft ideas, unfinished experiments, open questions.md bullets, closure.md anomalies and a
met kill criterion -> open questions. Answered questions.md bullets, exploratory work and dropped hypotheses go
nowhere but stay in the archive.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from .. import memory as mem
from .. import registry
from ..paths import MEMORY_FILES, InvestigationPaths, Programme

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..record import InvRecord
from ..util import CraftError, append_jsonl, now_iso, read_doc, split_frontmatter


def _next_id(prog: Programme, prefix: str) -> str:
    existing = 0
    for fname in MEMORY_FILES.values():
        for rec in mem.read_jsonl(prog.memory_dir / fname):
            if str(rec.get("id", "")).startswith(prefix + "-"):
                try:
                    existing = max(existing, int(rec["id"].split("-")[-1]))
                except ValueError:
                    pass
    return f"{prefix}-{existing + 1:04d}"


def close_investigation(prog: Programme, r: "InvRecord", note: str) -> dict:
    """Route outcomes and open threads to memory and move the investigation to the archive. The caller checked
    the researcher, the holds and closure.md, and commits the result."""
    from ..record import verdict_fm

    inv = r.inv
    prob_fm, _ = read_doc(inv.problem)
    closure_fm: dict = {}
    if inv.closure.exists():
        closure_fm, _ = read_doc(inv.closure)
    when = now_iso()
    archive_root = prog.archive_dir / r.inv_id
    if archive_root.exists():
        raise CraftError(f"archive/{r.inv_id} already exists")
    arch = f"archive/{r.inv_id}"

    keywords = mem.tokenize(" ".join(str(prob_fm.get(k, "")) for k in ("title", "studying", "to_find_out")))[:40]
    routed: dict[str, list[str]] = {k: [] for k in MEMORY_FILES}

    def put(kind: str, prefix: str, rec: dict) -> None:
        rec = {"id": _next_id(prog, prefix), **rec, "investigation": r.inv_id, "closed": when}
        rec.setdefault("keywords", keywords)
        append_jsonl(prog.memory_file(kind), rec)
        routed[kind].append(rec["id"])

    hyps = {h.id: h for h in registry.all_hypotheses(r)}
    waiting = registry.unjudged_evidence(r)
    for v in r.verdicts:
        if v.is_kill:
            continue  # kill checks are not claims; a met kill is routed below
        hid, _, cname = v.criterion.partition(":")
        h = hyps.get(hid)
        crit = h.criteria.get(cname, {}) if h else {}
        vfm = verdict_fm(r, v)
        claim_text, scoped = criterion_text(h, v.criterion, v.label, crit, vfm.get("observed"))
        tags = _tags(h, v.post_hoc) | scoped
        lim = inv.verdict_limitations(v.experiment, v.criterion)
        lineage = {
            "hypothesis": hid,
            "criterion": v.criterion,
            "experiment": v.experiment,
            "verdict_file": f"{arch}/{v.file}",
            "verdict_tag": v.tag.name,
            "evidence": [f"{arch}/{e['path']}" for e in vfm.get("evidence", []) if isinstance(e, dict)],
            "run": vfm.get("run"),
            "observed": vfm.get("observed"),
            "threshold": vfm.get("threshold"),
            "seeds": vfm.get("seeds"),
            "registration": vfm.get("registration"),
            "post_hoc": vfm.get("post_hoc"),
            "filed": v.filed,
            "disclosures": vfm.get("disclosures") or [],
        }
        if lim.exists():
            lineage["limitations_file"] = f"{arch}/{inv.rel(lim)}"
            lfm, lbody = split_frontmatter(lim.read_text(encoding="utf-8"))
            tags["limitations"] = [{"text": " ".join(lbody.split())[:500], "source": (lfm or {}).get("source"),
                                    "file": lineage["limitations_file"]}]
        if v.label == "supported":
            put("finding", "F", {"claim": claim_text, **tags, "lineage": lineage})
        elif v.label == "refuted":
            put("refuted", "R", {"claim": claim_text, **tags, "lineage": lineage})
        else:
            put("open", "Q", {"question": claim_text if scoped else f"inconclusive: {claim_text}", **tags,
                              "context": vfm.get("rationale", ""), "lineage": lineage})

    for h in hyps.values():
        if h.status == "dropped" or not h.claim:
            continue
        if not h.rec.registered:
            put("open", "Q", {"question": f"untested idea {h.ref}: {h.claim}", **_tags(h, False),
                              "context": "drafted but never registered by review"})
        elif h.status == "registered" and h.untested:
            why = registry.not_tested_reason(r, h)
            have = {k: v for k, v in waiting.items() if k.split(":")[0] == h.id}
            put("open", "Q", {"question": f"untested {h.ref}: {h.claim} [{', '.join(h.untested)} never judged]",
                              **_tags(h, h.post_hoc), "context": f"registered {h.rec.registered_at}; "
                              + (f"not tested by decision ({why})" if why else "no verdict before closure")
                              + (f"; evidence exists but was not judged: {registry.unjudged_text(have)}" if have else ""),
                              **({"unjudged_evidence": [f"{arch}/{rel}" for v in have.values() for _, rel in v]} if have else {})})

    for e in registry.all_experiments(r):
        src = {"origin": str(e.plan.get("origin") or "researcher"),
               "derived_from": registry.qualify_text(str(e.plan.get("derived_from") or ""), r.inv_id)}
        if e.exploratory:
            continue  # exploratory work stays in the archive; closure.md notes say what it chose
        if e.status in ("planned", "started", "run") and e.description:
            if e.status == "planned":
                what = "planned but never run"
            elif e.status == "started":
                what = f"started but never finished ({e.outputs} output file(s), last written {e.last_output}; no evidence)"
            elif e.verdicts:
                what = f"run; judged {', '.join(e.verdicts)}; no verdict for {', '.join(t for t in e.tests if t not in e.verdicts)}"
            else:
                what = "run but not judged"
            put("open", "Q", {"question": f"experiment {e.name} was {what}: {e.description}",
                              **src, "context": f"tests {', '.join(e.tests) or 'nothing'}"})

    for q in registry.parked_questions(inv):
        if not q.answered:
            put("open", "Q", {"question": q.text, "context": "parked in questions.md"})

    for a in closure_fm.get("anomalies") or []:
        if isinstance(a, dict) and a.get("question"):
            put("open", "Q", {"question": a["question"], "context": a.get("context", "")})

    if (k := r.kill_met) is not None:
        kfm = verdict_fm(r, k)
        put("open", "Q", {"question": f"killed by {k.criterion}: {prob_fm.get('to_find_out', r.inv_id)}",
                          "context": f"kill criterion met (observed {kfm.get('observed')}); verdict {arch}/{k.file}"})

    prog.archive_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(inv.root), str(archive_root))
    mem.build_index(prog)
    return routed


def criterion_text(h: "registry.HypView | None", criterion: str, label: str, crit: dict, observed) -> tuple[str, dict]:
    """The memory text for one judged criterion, and the tags that mark it as criterion-scoped.

    A criterion whose label differs from its hypothesis's outcome (a passed criterion of a refuted
    hypothesis, a failed one of a supported hypothesis, an inconclusive one of a settled hypothesis)
    establishes only itself: the text says what it measured, and the parent claim is kept as context,
    never as the entry's own text (#32)."""
    test = f"{crit.get('metric')} {crit.get('op')} {crit.get('threshold')}"
    if h and h.status in registry.OUTCOMES and h.status != label:
        text = (f"{criterion} {label}: {test}" + (f" (observed {observed})" if observed is not None else "")
                + f", a criterion of {h.ref}, which was {h.status} overall")
        return text, {"scope": "criterion", "parent_claim": h.claim}
    return f"{h.claim if h else ''} [{criterion}: {test}]", {}


def _archived(inv: InvestigationPaths, arch: str, pointer: str) -> str:
    """A pointer to a file in the investigation, rewritten to where closing archives it."""
    path = pointer.split("#", 1)[0].strip()
    if path and (inv.root / path).exists():
        return f"{arch}/{pointer.strip()}"
    return pointer


def _tags(h: "registry.HypView | None", post_hoc: bool) -> dict:
    if h is None:
        return {"post_hoc": post_hoc}
    tags = {"hypothesis": h.id, "hypothesis_ref": h.ref, "origin": h.origin,
            "derived_from": registry.qualify_text(h.derived_from, h.inv_id), "post_hoc": post_hoc}
    if h.status in registry.OUTCOMES:
        tags["hypothesis_outcome"] = h.status
        tags["outcome_basis"] = h.label_basis()
    return tags


CLOSURE_FIELDS = {"anomalies", "notes"}
ANOMALY_FIELDS = {"question", "context"}


def validate_closure(path: Path, r=None):
    """closure.md: each anomaly is {question, context} and becomes an open question at closure. A
    malformed one would be lost when the investigation is archived, so it is an error."""
    from .common import Validation, nonempty

    v = Validation("closure.md")
    if not path.exists():
        v.warn("closure.md", "not written yet; closing works without it, but anomalies seen during the "
                             "investigation reach memory only through it")
        return v
    fm, _ = read_doc(path)
    for k in fm:
        if k not in CLOSURE_FIELDS:
            v.warn(k, "is not a closure field CRAFT reads (anomalies, notes); it would not reach memory")
    anomalies = fm.get("anomalies")
    if anomalies is None:
        v.warn("anomalies", "missing; write `anomalies: []` when there were none")
    elif not isinstance(anomalies, list):
        v.error("anomalies", "must be a list of {question, context}")
    else:
        for i, a in enumerate(anomalies, 1):
            if not isinstance(a, dict):
                v.error(f"anomalies[{i}]", "must be {question: ..., context: ...}, not plain text; as written it "
                                           "would not become an open question")
                continue
            if not nonempty(a.get("question")):
                v.error(f"anomalies[{i}].question", "missing: the open question this anomaly leaves")
            if not nonempty(a.get("context")):
                v.warn(f"anomalies[{i}].context", "empty: say where it was seen (an experiment, a file, a verdict)")
            for k in a:
                if k not in ANOMALY_FIELDS:
                    v.warn(f"anomalies[{i}].{k}", "is not an anomaly field CRAFT reads (question, context)")
    if fm.get("notes") is not None and not isinstance(fm.get("notes"), str):
        v.error("notes", "must be text")
    k = r.kill_met if r is not None else None
    if k is not None and not nonempty(fm.get("notes")):
        v.warn("notes", f"kill criterion {k.criterion} was met: say in a sentence what that means for the question")
    return v

