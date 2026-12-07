"""Journey 9: keeping the record true. Each test builds its own small programme on git."""

from __future__ import annotations

import json
import re
import time

import pytest

from craft.util import read_jsonl, split_frontmatter

from ..conftest import Craft, make_programme
from .fake_referee import CYCLE_2
from .test_arc import HYP_FIXED_O2, PROBLEM_OK

PROBLEM = re.sub(r"memory_acknowledgements:.*?(?=\n---\n)", "memory_acknowledgements: []", PROBLEM_OK, flags=re.S)
INV = "inv-001"


def typed(c: Craft, prompt: str, session: str = "t") -> str:
    return c.hook_event("user-prompt-submit", prompt=prompt, hook_event_name="UserPromptSubmit", session_id=session).out


def referee(c: Craft) -> dict:
    script = c.root.parent / "cycle2.json"
    script.write_text(json.dumps(CYCLE_2))
    return {"CRAFT_REFEREE_BACKEND": "fake", "CRAFT_FAKE_REFEREE": str(script)}


def open_inv(c: Craft, inv: str = INV, hyp: str = HYP_FIXED_O2, problem: str = PROBLEM) -> str:
    """A framed, approved investigation whose H1 is registered by a clean review."""
    assert c("new", inv, "--topic", "does method A's accuracy advantage hold on larger inputs").code == 0
    c.write(f"investigations/{inv}/problem.md", problem.replace("id: inv-001", f"id: {inv}"))
    assert "Approved" in typed(c, "/craft-approve")
    c.write(f"investigations/{inv}/hypotheses/H1.md", hyp)
    r = c("review", env=referee(c))
    assert "H1 is now REGISTERED" in r.out, r.text
    return inv


def at(rel: str, inv: str = INV) -> str:
    return f"investigations/{inv}/{rel}"


def ev(c: Craft, rel: str, metric: str, values=None, run_seeds=None, **extra) -> str:
    """An evidence file with a run record at HEAD, committed on top of it."""
    body = {"metric": metric, "seeds": [1, 2, 3, 4, 5], "run": {"commit": c.head(), "command": "python code/run.py"}, **extra}
    if run_seeds is not None:
        body["run"]["seeds"] = run_seeds
    if values is not None:
        body["values"] = values
    p = c.write(rel, json.dumps(body))
    c.commit(f"evidence {rel}")
    return str(p)


def plan(c: Craft, exp: str, front: str, inv: str = INV) -> None:
    c.write(at(f"experiments/{exp}/plan.md", inv), f"---\n{front}\n---\n")
    c.commit(f"plan {exp}")


def board(c: Craft, inv: str = INV) -> dict:
    return json.loads(c("status", "--json").out)[inv]


def close(c: Craft) -> str:
    c.commit("before closing")
    out = typed(c, "/craft-close")
    assert "Closed." in out, out
    return out


def memory(c: Craft, kind: str) -> list[dict]:
    names = {"finding": "findings", "refuted": "refuted", "open": "open-questions"}
    return read_jsonl(c.root / "memory" / f"{names[kind]}.jsonl")


@pytest.mark.checkpoint("9.1")
def test_exploratory_work_that_ran_is_shown_as_run_and_kept(programme: Craft):
    c = programme
    open_inv(c)
    plan(c, "sweep", "description: ring vs complete circuit, pick by the 2x rule\nexploratory: true")
    assert board(c)["experiments"]["sweep"]["status"] == "planned"
    c.write(at("experiments/sweep/exploratory/results.json"), "{}")
    assert board(c)["experiments"]["sweep"]["status"] == "run"
    c.write(at("closure.md"), "---\nanomalies: []\nnotes: the sweep chose the ring circuit for every later run\n---\n")
    close(c)
    assert not any("sweep" in q["question"] for q in memory(c, "open"))  # not a thread nobody followed
    assert (c.root / "archive" / INV / "experiments" / "sweep" / "exploratory" / "results.json").exists()
    assert "ring circuit" in (c.root / "archive" / INV / "closure.md").read_text()


@pytest.mark.checkpoint("9.2")
def test_answered_questions_do_not_close_as_open(programme: Craft):
    c = programme
    open_inv(c)
    c.write(at("questions.md"), "# Questions\n- does the effect survive transpilation? answered: experiments/exp1/plan.md\n"
            "- is the gain driven by one crisis period?\n")
    plan(c, "exp1", "description: d\ntests: [H1:C1]")
    b = board(c)
    assert b["questions"] == ["is the gain driven by one crisis period?"]
    assert b["answered_questions"] == [{"question": "does the effect survive transpilation?", "pointer": "experiments/exp1/plan.md"}]
    assert "Open questions (questions.md): 1 (1 answered)" in c("status").out
    close(c)
    qs = [q["question"] for q in memory(c, "open")]
    assert not any("transpilation" in q for q in qs) and any("crisis period" in q for q in qs)


@pytest.mark.checkpoint("9.3")
def test_limitation_travels_with_the_verdict(programme: Craft):
    c = programme
    open_inv(c)
    plan(c, "exp1", "description: d\ntests: [H1:C1]")
    e = ev(c, at("experiments/exp1/evidence/c1.json"), "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95])
    assert "SUPPORTED" in c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e).out
    vfile = c.root / at("experiments/exp1/verdict-H1-C1.md")
    before = vfile.read_text()
    c.write(at("experiments/exp1/exploratory/hw-check.md"), "the executable circuit falls to 1.4x")
    c.write(at("experiments/exp1/verdict-H1-C1.limitations.md"),
            "---\nsource: experiments/exp1/exploratory/hw-check.md\n---\n"
            "Simulation computed the mixer exactly; the executable circuit falls below the threshold.\n")
    c.commit("limitation found after the verdict")
    assert vfile.read_text() == before  # the verdict itself never changes
    assert "LIMITATION written beside H1:C1 (exp1)" in c("status").out
    assert board(c)["holds"] == []
    close(c)
    f = memory(c, "finding")[0]
    assert f["limitations"][0]["text"].startswith("Simulation computed")
    assert "LIMITATION" in c("recall", "method accuracy advantage baseline").out
    x = c("explain", f["id"])
    assert x.code == 0 and "LIMITATION (beside the verdict)" in x.out and "limitations archive/" in x.out and "resolves" in x.out


@pytest.mark.checkpoint("9.4")
def test_memory_correction_is_a_researcher_decision_shown_with_the_entry(programme: Craft):
    c = programme
    open_inv(c)
    close(c)
    q = memory(c, "open")
    target = next(x for x in q if "untested inv-001/H1" in x["question"])
    c.write("notes/why.md", "H1 was superseded by H3 in the follow-on investigation")
    c.commit("why")
    # the agent cannot record it
    assert c("correct", target["id"], "--note", "superseded by H3 in inv-002, not left untested").code != 0
    assert c.hook("Bash", command=f"craft correct {target['id']} --note x").code == 2
    assert c.hook("Write", file_path=str(c.root / "memory" / "corrections.jsonl"), content="{}").code == 2
    out = typed(c, f'/craft-correct {target["id"]} --note "superseded by H3 in inv-002, not left untested" --evidence notes/why.md')
    assert "Correction C-0001 recorded" in out, out
    assert read_jsonl(c.root / "memory" / "open-questions.jsonl") == q  # the entry itself is never rewritten
    assert "CORRECTED" in c("recall", "method accuracy advantage holds larger inputs").out
    x = c("explain", target["id"])
    assert "CORRECTED by the researcher" in x.out and "correction evidence notes/why.md: resolves" in x.out
    (c.root / "notes" / "why.md").write_text("changed")
    assert c("explain", target["id"]).code != 0


@pytest.mark.checkpoint("9.5")
def test_a_kill_pilot_does_not_block_registering_again(programme: Craft):
    c = programme
    open_inv(c)
    e = ev(c, at("experiments/pilot/evidence/k1.json"), "pilot_loss", [1.0, 1.1, 0.9, 1.0, 1.05])
    assert "KILL-NOT-MET" in c("verdict", "pilot", "--criterion", "K1", "--evidence", e).out
    h = c.root / at("hypotheses/H1.md")
    h.write_text(h.read_text().replace("threshold: 1.5", "threshold: 1.6"))
    c.commit("H1 needs a stricter threshold")
    r = c("review", "--hyp", "H1", env=referee(c))
    assert "Re-reviewing H1" in r.out and "H1 is now REGISTERED" in r.out, r.text
    assert board(c)["hypotheses"]["H1"]["registration"] == f"craft/{INV}/H1/reg-2"
    # the pilot, committed before reg-2, still only counts for K1; new evidence is judged against reg-2
    plan(c, "exp1", "description: d\ntests: [H1:C1]")
    e = ev(c, at("experiments/exp1/evidence/c1.json"), "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95])
    assert c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e).code == 0
    fm, _ = split_frontmatter((c.root / at("experiments/exp1/verdict-H1-C1.md")).read_text())
    assert fm["registration"] == f"craft/{INV}/H1/reg-2" and fm["threshold"] == 1.6
    # evidence on H1's own metric does block it
    h.write_text(h.read_text().replace("threshold: 1.6", "threshold: 1.4"))
    c.commit("lower it again")
    r = c("review", "--hyp", "H1", env=referee(c))
    assert r.code != 0 and "evidence bearing on its criteria" in r.err and "c1.json" in r.err


@pytest.mark.checkpoint("9.6")
def test_hypothesis_label_states_its_basis(programme: Craft, tmp_path):
    c = programme
    open_inv(c)
    plan(c, "exp1", "description: d\ntests: [H1:C1]")
    e = ev(c, at("experiments/exp1/evidence/c1.json"), "accuracy_gain", [1.38, 1.42, 1.40, 1.41, 1.39])
    r = c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e)
    assert "H1 is now refuted (by CRAFT's roll-up" in r.out and "the registered outcome rule, which is free text and governs" in r.out
    assert board(c)["hypotheses"]["H1"]["label_basis"] == "roll-up"
    assert "label by CRAFT roll-up" in c("status").out
    # a rule that says it is the mechanical roll-up is the label's basis
    c2 = make_programme(tmp_path / "second")
    open_inv(c2, hyp=HYP_FIXED_O2.replace("outcome_rule:\n", "outcome_rule:\n  mechanical: true\n"))
    plan(c2, "exp1", "description: d\ntests: [H1:C1]")
    e = ev(c2, at("experiments/exp1/evidence/c1.json"), "accuracy_gain", [1.38, 1.42, 1.40, 1.41, 1.39])
    r = c2("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e)
    assert "H1 is now refuted (by the registered outcome rule (mechanical))" in r.out, r.text
    assert board(c2)["hypotheses"]["H1"]["label_basis"] == "rule"


@pytest.mark.checkpoint("9.7")
def test_deterministic_metric_is_declared_at_registration(programme: Craft):
    c = programme
    hyp = HYP_FIXED_O2.replace("    conditions: same runs as C1, p50 latency of A over B\n",
                               "    conditions: same runs as C1, p50 latency of A over B\n"
                               "    deterministic: exact enumeration of the latency model on fixed inputs\n")
    open_inv(c, hyp=hyp)
    plan(c, "exp1", "description: d\ntests: [H1:C1, H1:C2]")
    # C1 is not deterministic: a single value is refused, and every missing field is named at once
    e = c.write(at("experiments/exp1/evidence/c1.json"), json.dumps({"metric": "accuracy_gain", "value": 2.0}))
    c.commit("bare evidence")
    r = c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(e))
    assert r.code != 0 and "Everything missing" in r.err
    assert "uncertainty for 'accuracy_gain'" in r.err and "seeds: missing" in r.err and "run: missing" in r.err
    assert "declared on the criterion (`deterministic: <why>`) before registration" in r.err
    # a zero-width interval still works, and the verdict says what it is
    e = ev(c, at("experiments/exp1/evidence/c1b.json"), "accuracy_gain", None, value=2.0, ci=[2.0, 2.0])
    r = c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e)
    assert r.code == 0 and "zero-width interval given; the criterion is not registered as deterministic" in r.out, r.text
    # C2 was registered as deterministic: one value suffices, and the verdict says so instead of an interval
    e = ev(c, at("experiments/exp1/evidence/c2.json"), "latency_ratio", None, value=1.1)
    r = c("verdict", "exp1", "--criterion", "H1:C2", "--evidence", e)
    assert r.code == 0 and "SUPPORTED" in r.out and "deterministic value 1.1" in r.out, r.text
    fm, body = split_frontmatter((c.root / at("experiments/exp1/verdict-H1-C2.md")).read_text())
    assert fm["ci95"] is None and fm["deterministic"].startswith("exact enumeration") and "no interval" in body


@pytest.mark.checkpoint("9.8")
def test_data_changed_between_runs_is_disclosed_with_both_commits(programme: Craft):
    c = programme
    open_inv(c)
    c.write("data/prices/etf.csv", "date,spy\n2026-01-02,100\n")
    c.commit("price snapshot")
    assert c.hook("Write", file_path=str(c.root / "data/prices/etf.csv"), content="x").code == 0  # data is an ordinary file
    plan(c, "exp1", "description: d\ntests: [H1:C1, H1:C2]")
    e1 = ev(c, at("experiments/exp1/evidence/c1.json"), "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95])
    assert c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e1).code == 0
    run1 = split_frontmatter((c.root / at("experiments/exp1/verdict-H1-C1.md")).read_text())[0]["run"]["commit"]
    c.write("data/prices/etf.csv", "date,spy\n2026-01-02,101\n")
    c.commit("snapshot corrected")
    e2 = ev(c, at("experiments/exp1/evidence/c2.json"), "latency_ratio", [1.05, 1.08, 1.06, 1.07, 1.04])
    r = c("verdict", "exp1", "--criterion", "H1:C2", "--evidence", e2)
    assert r.code == 0 and "DISCLOSED: code or data changed between the run behind H1:C1" in r.out, r.text
    fm, _ = split_frontmatter((c.root / at("experiments/exp1/verdict-H1-C2.md")).read_text())
    d = next(x for x in fm["disclosures"] if "changed between" in x)
    assert run1[:10] in d and fm["run"]["commit"][:10] in d  # both commits
    assert "DISCLOSED: code or data changed" in c("status").out
    close(c)
    f = next(x for x in memory(c, "finding") if x["lineage"]["criterion"] == "H1:C2")
    assert "DISCLOSED" in c("explain", f["id"]).out


@pytest.mark.checkpoint("9.9")
def test_a_lock_change_no_registration_saw_is_disclosed_on_every_verdict(programme: Craft):
    c = programme
    c.write("uv.lock", 'version = 1\n[[package]]\nname = "numpy"\n')
    c.commit("lock file")
    open_inv(c)
    plan(c, "exp1", "description: d\ntests: [H1:C1, H1:C2]")
    e = ev(c, at("experiments/exp1/evidence/c1.json"), "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95])
    assert "uv.lock" not in c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e).out  # registration saw this lock
    c.write("uv.lock", 'version = 1\n[[package]]\nname = "numpy"\n[[package]]\nname = "scipy"\n')
    c.commit("scipy")
    e = ev(c, at("experiments/exp1/evidence/c2.json"), "latency_ratio", [1.05, 1.08, 1.06, 1.07, 1.04])
    r = c("verdict", "exp1", "--criterion", "H1:C2", "--evidence", e)
    assert "lock file(s) uv.lock changed between reg-1" in r.out, r.text
    e = ev(c, at("experiments/exp1/evidence/c2b.json"), "latency_ratio", [1.05, 1.08, 1.06, 1.07, 1.04])
    r = c("verdict", "exp1", "--criterion", "H1:C2", "--evidence", e)
    assert "lock file(s) uv.lock changed between reg-1" in r.out and "filed 2 times" in r.out, r.text


@pytest.mark.checkpoint("9.11")
def test_a_parked_idea_validates_as_an_idea(programme: Craft):
    c = programme
    open_inv(c)
    c.write(at("hypotheses/H2.md"), "---\nclaim: noise-aware angles recover the gap.\norigin: researcher\n---\n")
    r = c("validate", "H2")
    assert r.code == 0 and "a parked idea (claim only), valid as an idea" in r.out and "[error]" not in r.out
    r = c("validate", "H2", "--full")
    assert r.code != 0 and "INCOMPLETE" in r.out and "rivals" in r.out
    assert board(c)["hypotheses"]["H2"]["complete"] is False and "draft (idea)" in c("status").out


@pytest.mark.checkpoint("9.12")
def test_memory_is_not_repeated_within_a_session(programme: Craft):
    c = programme
    from craft import memory as mem
    from craft.paths import Programme
    from craft.util import append_jsonl
    prog = Programme(c.root)
    append_jsonl(prog.memory_file("refuted"), {"id": "R-0001", "claim": "min variance beats max drawdown portfolios out of sample",
                                               "investigation": "inv-000", "closed": "2026-01-14T10:00:00+00:00"})
    mem.build_index(prog)
    sid = f"s-{time.time_ns()}"
    first = typed(c, "can min variance portfolios beat max drawdown ones?", sid)
    assert "R-0001" in first and "REFUTED" in first
    assert "<craft-memory>" not in typed(c, "set up the env for the min variance max drawdown backtest", sid)
    assert "R-0001" in typed(c, "can min variance portfolios beat max drawdown ones?", sid + "-new")


@pytest.mark.checkpoint("9.13")
def test_provenance_and_notes_never_touch_a_registration(programme: Craft):
    c = programme
    open_inv(c)
    h = c.root / at("hypotheses/H1.md")
    h.write_text(h.read_text().replace("claim:", "origin: agent\nderived_from: experiments/exp0/verdict-H0-C1.md\nclaim:", 1)
                 + "\nNote: the hardware stage depends on this result.\n")
    c.commit("provenance and a note")
    assert board(c)["hypotheses"]["H1"]["status"] == "registered" and "edited since registration" not in c("status").out
    r = c("review", "--hyp", "H1", env=referee(c))
    assert r.code != 0 and "nothing review judged has changed" in r.err
    assert board(c)["hypotheses"]["H1"]["registration"] == f"craft/{INV}/H1/reg-1"
    # a judged field does count
    h.write_text(h.read_text().replace("paired comparison across seeds", "paired t-test across seeds"))
    assert "edited since registration" in c("status").out


@pytest.mark.checkpoint("9.13")
def test_an_edited_registered_hypothesis_is_re_reviewed_only_when_named(programme: Craft):
    c = programme
    open_inv(c)
    h = c.root / at("hypotheses/H1.md")
    h.write_text(h.read_text().replace("paired comparison across seeds", "paired t-test across seeds"))
    c.commit("judged edit")
    assert "`craft review --hyp H1` re-reviews it and restarts its cycle" in c("status").out
    r = c("review", env=referee(c))
    assert r.code != 0 and "H1: registered, and edited since; `craft review --hyp H1` re-reviews it" in r.err
    assert board(c)["hypotheses"]["H1"]["status"] == "registered"
    r = c("review", "--hyp", "H1", env=referee(c))
    assert r.code == 0 and "Re-reviewing H1: edited since registration" in r.out and "cycle 2" in r.out, r.text
    assert board(c)["hypotheses"]["H1"]["registration"] == f"craft/{INV}/H1/reg-2"


@pytest.mark.checkpoint("9.14")
def test_abandoned_or_deferred_hypotheses_are_not_pending_work(programme: Craft):
    c = programme
    open_inv(c)
    plan(c, "noisy", "description: long noisy simulation\ntests: [H1]")
    assert board(c)["next"]["who"] == "agent"
    plan(c, "noisy", "description: long noisy simulation\ntests: [H1]\nabandoned: a noise-free gate made it irrelevant")
    b = board(c)
    assert b["next"]["command"] == "say what to pursue next, or /craft-close" and "not being tested" in b["next"]["why"]
    assert b["hypotheses"]["H1"]["not_tested"].startswith("experiments abandoned: noisy")
    out = c("status").out
    assert "registered (not being tested)" in out and "closes as an open question unless a new experiment is planned" in out
    plan(c, "noisy2", "description: rerun at the new gate\ntests: [H1]")
    assert board(c)["next"]["who"] == "agent"
    h = c.root / at("hypotheses/H1.md")
    h.write_text(h.read_text().replace("claim:", "deferred: QPU time reserved for November\nclaim:", 1))
    b = board(c)
    assert b["hypotheses"]["H1"]["status"] == "registered" and b["hypotheses"]["H1"]["not_tested"] == "deferred: QPU time reserved for November"
    assert b["next"]["command"] == "say what to pursue next, or /craft-close" and "edited since registration" not in c("status").out
    close(c)
    q = next(x for x in memory(c, "open") if x["question"].startswith("untested inv-001/H1"))
    assert "not tested by decision (deferred: QPU time reserved for November)" in q["context"]


@pytest.mark.checkpoint("9.15")
def test_the_board_carries_its_own_legend(programme: Craft):
    c = programme
    open_inv(c)
    out = c("status").out
    legend = out[out.index("Statuses:"):]
    for word in ("idea", "draft", "in review", "registered", "supported", "refuted", "inconclusive", "planned", "started",
                 "run", "done", "abandoned", "deferred", "dropped", "limitation", "/craft-correct", "/craft-resolve",
                 "post-hoc", "At closure"):
        assert word in legend, word
    assert "Statuses:" in typed(c, "/craft-status")


@pytest.mark.checkpoint("9.16")
def test_refresh_reports_changes_and_never_nests(programme: Craft, tmp_path):
    c = programme
    open_inv(c)
    sub = c.root / at("experiments/pilot")
    sub.mkdir(parents=True)
    r = c("init", "--path", str(sub))
    assert r.code != 0 and "inside the CRAFT programme at" in r.err and not (sub / "craft.yaml").exists()
    # outside a git repository it refuses, and says how to set up the protected remote
    bare = tmp_path / "not-a-repo"
    bare.mkdir()
    r = Craft(bare)("init", "--path", str(bare))
    assert r.code != 0 and "git" in r.err and "remote" in r.err and not (bare / "craft.yaml").exists()
    # a refresh brings CRAFT's own files up to date, says what changed, and leaves the researcher's text alone
    cm = c.root / "CLAUDE.md"
    cm.write_text("# My notes\n\n" + cm.read_text().replace("## The hard rules", "## Old rules"))
    skill = c.root / ".claude" / "skills" / "craft" / "SKILL.md"
    skill.write_text("old")
    c.write(at("hypotheses/H2.md"), "---\nclaim: an idea.\nwaits_on: [H1]\n---\n")
    r = c("init", "--path", str(c.root))
    assert r.code == 0, r.text
    assert "refreshed CRAFT block" in r.out and "new sections: The hard rules" in r.out and "removed sections: Old rules" in r.out
    assert ".claude/skills/craft/SKILL.md (updated)" in r.out and skill.read_text() != "old"
    assert cm.read_text().startswith("# My notes")
    assert "hypotheses/H2.md: `waits_on` was removed" in r.out
    assert "[warning] waits_on: was removed" in c("validate", "H2").out
    assert "fields CRAFT does not read: waits_on" in c("status").out


@pytest.mark.checkpoint("9.17")
def test_evidence_can_be_checked_before_the_real_run(programme: Craft):
    c = programme
    open_inv(c)
    dry = c.write("scratch/synthetic.json", json.dumps({"metric": "accuracy_gain", "value": 1.2}))
    r = c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(dry), "--dry-run")
    assert r.code != 0 and "would NOT be accepted" in r.out and "uncertainty for 'accuracy_gain'" in r.out and "seeds: missing" in r.out
    c.write("scratch/synthetic.json", json.dumps({"metric": "accuracy_gain", "values": [1.0, 1.1, 0.9], "seeds": [1, 2, 3],
                                                  "run": {"commit": c.head(), "command": "python code/run.py"}}))
    tags = c.git("tag", "-l", "craft/*")
    r = c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(dry), "--dry-run")
    assert r.code == 0 and "would be accepted" in r.out and "3 per-run values" in r.out, r.text
    assert "SUPPORTED" not in r.out and "REFUTED" not in r.out and "INCONCLUSIVE" not in r.out  # never a label
    assert c.git("tag", "-l", "craft/*") == tags and not (c.root / at("experiments/exp1/verdict-H1-C1.md")).exists()
    c.write(at("hypotheses/H2.md"), HYP_FIXED_O2)
    assert "as drafted; not registered yet" in c("verdict", "x", "--criterion", "H2:C1", "--evidence", str(dry), "--dry-run").out
    c.write("scratch/k1.json", json.dumps({"metric": "pilot_loss", "values": [1.0, 1.2], "seeds": [1, 2],
                                           "run": {"commit": c.head(), "command": "x"}}))
    assert c("verdict", "x", "--criterion", "K1", "--evidence", str(c.root / "scratch" / "k1.json"), "--dry-run").code == 0


def test_an_investigation_with_nothing_registered_says_so(programme: Craft):
    c = programme
    assert c("new", "inv-p", "--topic", "a paused question about drawdowns").code == 0
    c.write("investigations/inv-p/problem.md", PROBLEM.replace("id: inv-001", "id: inv-p"))
    typed(c, "/craft-approve")
    nxt = board(c, "inv-p")["next"]
    assert nxt["why"].startswith("no hypothesis is registered yet") and "every registered hypothesis" not in nxt["why"]
    assert nxt["who"] == "researcher" and nxt["command"] == "say what to pursue next, or /craft-close"
    # a draft the agent started is the agent's to finish, not a reason to wait on the researcher (#60)
    c.write("investigations/inv-p/hypotheses/H1.md", "---\nclaim: drawdowns shrink under the new rule\nwarrant: x\n---\n")
    nxt = board(c, "inv-p")["next"]
    assert nxt["who"] == "agent" and nxt["command"] == "craft validate H1" and "started but not complete" in nxt["why"], nxt
    assert "Waiting on the agent: craft validate H1" in c("status").out


@pytest.mark.checkpoint("9.18")
def test_a_kill_still_lets_existing_evidence_be_judged(programme: Craft):
    c = programme
    open_inv(c)
    plan(c, "run1", "description: one run feeding H1 and K1\ntests: [H1:C1, H1:C2]")
    d = at("experiments/run1/evidence")
    e1 = ev(c, f"{d}/c1.json", "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95])
    k1 = ev(c, f"{d}/k1.json", "pilot_loss", [6.0, 6.1, 5.9, 6.0, 6.05])
    assert "C1 evidence, not judged" in c("status").out and "C2 —" in c("status").out
    r = c("verdict", "run1", "--criterion", "K1", "--evidence", k1)
    assert "KILL CRITERION K1 MET" in r.out and "still has no verdict" in r.out and "H1:C1 (run1:" in r.out, r.text
    assert board(c)["next"]["who"] == "researcher"
    assert "SUPPORTED" in c("verdict", "run1", "--criterion", "H1:C1", "--evidence", e1).out
    assert board(c)["next"]["command"].endswith("/craft-close")
    close(c)
    assert any("H1:C1" in f["lineage"]["criterion"] for f in memory(c, "finding"))
    qs = [q["question"] for q in memory(c, "open")]
    assert any("no verdict for H1:C2" in q for q in qs), qs


@pytest.mark.checkpoint("9.19")
def test_how_data_were_derived_reaches_the_referee(programme: Craft):
    from craft.paths import InvestigationPaths
    from craft.referee import build_round1_prompt

    c = programme
    open_inv(c)
    how = "US-listed funds converted to CAD at the daily rate, so unhedged"
    plan(c, "exp1", f"description: d\ntests: [H1:C1]\nderivation: {how}")
    c.write(at("hypotheses/H2.md"), HYP_FIXED_O2)
    _, user = build_round1_prompt(InvestigationPaths(c.root / at("")), "H2")
    assert how in user


@pytest.mark.checkpoint("9.21")
def test_closure_and_literature_are_validated(programme: Craft):
    c = programme
    open_inv(c)
    c.write(at("literature/stray.pdf"), "downloaded, never read")
    r = c("validate", "literature")
    assert "literature/stray.pdf" in r.out and "no source records" in r.out
    c.write(at("closure.md"), "---\nanomalies:\n  - latency spiked on one node\nnotes: ''\n---\n")
    r = c("validate", "closure")
    assert r.code != 0 and "anomalies[1]" in r.out and "not plain text" in r.out
    c.commit("closure draft")
    out = typed(c, "/craft-close")
    assert "Closed." not in out and "would lose anomalies" in out, out
    c.write(at("closure.md"), "---\nanomalies:\n  - question: why did latency spike on one node?\n    context: exp1 logs\nnotes: ''\n---\n")
    assert c("validate", "closure").code == 0
    close(c)
    assert any("latency spike" in q["question"] for q in memory(c, "open"))


@pytest.mark.checkpoint("9.22")
def test_a_kill_criterion_spanning_several_results_cites_them(programme: Craft):
    c = programme
    k2 = ("  - id: K2\n    condition: under both runs the gain's worst upper bound stays below 0.5\n"
          "    metric: worst_upper_bound\n    op: \"<\"\n    value: 0.5\n")
    open_inv(c, problem=PROBLEM.replace("memory_acknowledgements: []", k2 + "memory_acknowledgements: []"))
    for run in ("run1", "run2"):
        plan(c, run, f"description: {run} of H1:C1\ntests: [H1:C1]")
    ex = at("experiments")
    e1 = ev(c, f"{ex}/run1/evidence/c1.json", "accuracy_gain", [0.1, 0.2, 0.15, 0.1, 0.2])
    e2 = ev(c, f"{ex}/run2/evidence/c1.json", "accuracy_gain", [0.2, 0.1, 0.1, 0.15, 0.2])
    assert "REFUTED" in c("verdict", "run1", "--criterion", "H1:C1", "--evidence", e1).out
    cites = ["experiments/run1/verdict-H1-C1.md", "experiments/run2/verdict-H1-C1.md"]
    early = ev(c, f"{ex}/run2/evidence/k2-early.json", "worst_upper_bound", [0.27, 0.28, 0.26, 0.27, 0.28], inputs=cites[:1] + ["experiments/run2/evidence/c1.json"])
    assert c("verdict", "run2", "--criterion", "K2", "--evidence", early).code == 0  # inputs that are committed files are fine
    bad = ev(c, f"{ex}/run2/evidence/k2-bad.json", "worst_upper_bound", [0.27, 0.28, 0.26, 0.27, 0.28], inputs=cites)
    r = c("verdict", "run2", "--criterion", "K2", "--evidence", bad)
    assert r.code != 0 and "verdict-H1-C1.md" in r.err  # run2's verdict is not filed yet
    assert "REFUTED" in c("verdict", "run2", "--criterion", "H1:C1", "--evidence", e2).out
    k = ev(c, f"{ex}/run2/evidence/k2.json", "worst_upper_bound", [0.27, 0.28, 0.26, 0.27, 0.28], inputs=cites)
    r = c("verdict", "run2", "--criterion", "K2", "--evidence", k)
    assert "KILL CRITERION K2 MET" in r.out, r.text
    fm, _ = split_frontmatter((c.root / f"{ex}/run2/verdict-K2.md").read_text())
    assert [x["path"] for x in fm["inputs"]] == cites
    assert board(c)["holds"] == []
    cited = c.root / f"{ex}/run1/verdict-H1-C1.md"
    cited.write_text(cited.read_text() + "\nedited\n")
    holds = board(c)["holds"]
    assert any("verdict-K2.md was judged from experiments/run1/verdict-H1-C1.md" in h for h in holds), holds


@pytest.mark.checkpoint("9.23")
def test_generated_and_fetched_inputs_are_recorded(programme: Craft):
    c = programme
    open_inv(c)
    plan(c, "run1", "description: generated instances and a fetched calibration\ntests: [H1:C1, H1:C2]")
    c.write("gen/instances.py", "import random\ndef make(seed):\n    return random.Random(seed).random()\n")
    c.commit("generator")
    d = at("experiments/run1/evidence")
    # inputs generated from seeds: the run record's seeds are the only ones the evidence may use
    e1 = ev(c, f"{d}/c1.json", "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95], run_seeds=[1, 2, 3])
    r = c("verdict", "run1", "--criterion", "H1:C1", "--evidence", e1)
    assert r.code != 0 and "used seeds 4, 5" in r.err, r.text
    e1 = ev(c, f"{d}/c1b.json", "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95], run_seeds=[1, 2, 3, 4, 5])
    r = c("verdict", "run1", "--criterion", "H1:C1", "--evidence", e1)
    assert "SUPPORTED" in r.out, r.text
    fm, _ = split_frontmatter((c.root / at("experiments/run1/verdict-H1-C1.md")).read_text())
    assert fm["run"]["seeds"] == [1, 2, 3, 4, 5] and fm["run"]["commit"]
    # a fetched input is committed right after fetching; evidence committed before it cannot cite it
    early = ev(c, f"{d}/c2-early.json", "latency_ratio", [1.0, 1.1, 1.0, 1.05, 1.0], inputs=["calib/today.json"])
    c.write("calib/today.json", '{"offset": 0.02}')
    c.commit("calibration fetched")
    r = c("verdict", "run1", "--criterion", "H1:C2", "--evidence", early)
    assert r.code != 0 and "before its input calib/today.json was committed" in r.err, r.text
    late = ev(c, f"{d}/c2.json", "latency_ratio", [1.0, 1.1, 1.0, 1.05, 1.0], inputs=["calib/today.json"])
    assert "SUPPORTED" in c("verdict", "run1", "--criterion", "H1:C2", "--evidence", late).out
    fm, _ = split_frontmatter((c.root / at("experiments/run1/verdict-H1-C2.md")).read_text())
    assert fm["inputs"][0]["path"] == "calib/today.json" and fm["inputs"][0]["commit"]
    assert board(c)["holds"] == []


@pytest.mark.checkpoint("9.24")
def test_hypotheses_have_programme_wide_identity_and_can_be_renumbered(programme: Craft):
    c = programme
    open_inv(c)
    h = at("hypotheses")
    c.write(f"{h}/H2.md", "---\nclaim: the gain comes from longer documents alone\nderived_from: H3\n---\n")
    c.write(f"{h}/H3.md", "---\nclaim: the gain shrinks on code-heavy inputs\nderived_from: inv-001/H1\n---\n# H3\n")
    plan(c, "run1", "description: the main run\ntests: [inv-001/H1:C1]")
    assert c("validate", "inv-001/H1").code == 0
    # a file pointer resolves as that file; only one that names nothing is flagged
    c.write(f"{h}/H5.md", "---\nclaim: a follow-up\nderived_from: hypotheses/H3.md#criteria, from "
            "experiments/run1/plan.md and notes/missing.md\n---\n")
    out = c("validate").out
    assert "names hypotheses/" not in out and "names experiments/" not in out, out
    assert "derived_from names notes/missing.md, which is no file in the investigation or the programme" in out, out
    # fractions and dates in prose are not paths (#66)
    c.write(f"{h}/H6.md", "---\nclaim: another follow-up\nderived_from: 6/6 solves hit maxiter on 25/10/2026 in run 1.5/2\n---\n")
    out = c("validate").out
    assert "names 6/6" not in out and "names 25/10" not in out and "names 1.5/2" not in out, out
    # renumbering is a rename; validation flags every reference left pointing at the old number
    c.commit("ideas")
    c.git("mv", f"{h}/H3.md", f"{h}/H4.md")
    out = c("validate").out
    assert "hypotheses/H2.md: derived_from names H3, which is no hypothesis in the programme" in out, out
    c.write(f"{h}/H2.md", "---\nclaim: the gain comes from longer documents alone\nderived_from: H4\n---\n")
    c.write(f"{h}/H5.md", "---\nclaim: a follow-up\nderived_from: hypotheses/H4.md#criteria\n---\n")
    assert "names H3" not in c("validate").out
    e = ev(c, at("experiments/run1/evidence/c1.json"), "accuracy_gain", [1.9, 2.0, 2.1, 2.0, 1.95])
    assert "SUPPORTED" in c("verdict", "run1", "--criterion", "inv-001/H1:C1", "--evidence", e).out
    close(c)
    finding = next(f for f in memory(c, "finding") if f["hypothesis"] == "H1")
    assert finding["hypothesis_ref"] == "inv-001/H1"
    qs = {q["question"]: q for q in memory(c, "open")}
    assert any(q.startswith("untested idea inv-001/H4") for q in qs)
    assert next(q for k, q in qs.items() if k.startswith("untested idea inv-001/H2"))["derived_from"] == "inv-001/H4"
    assert finding["id"] in c("explain", "inv-001/H1").out
    # the next investigation's references reach the archived one by its full identity
    assert c("new", "inv-002", "--topic", "does the gain hold on code-heavy inputs").code == 0
    c.write("investigations/inv-002/hypotheses/H1.md", "---\nclaim: code-heavy inputs shrink it\nderived_from: inv-001/H4\n---\n")
    c.write("investigations/inv-002/hypotheses/H2.md", "---\nclaim: an idea\nderived_from: inv-001/H9 and H1\n---\n")
    out = c("validate").out
    assert "derived_from names inv-001/H9, which is no hypothesis" in out and "names inv-001/H4" not in out and "names H1," not in out, out
    r = c("explain", "inv-002/H1")
    assert r.code != 0 and "open investigation" in r.err


H1_C1 = "    conditions: 5 seeds, inputs >= 1e6 tokens, 2026 corpus snapshot, identical 40-trial tuning budget for A and B\n"
H1_C2 = "    conditions: same runs as C1, p50 latency of A over B\n"
H1_C3 = "    conditions: same runs as C1\n"


@pytest.mark.checkpoint("9.25")
def test_each_criterion_states_how_it_is_judged(programme: Craft):
    from craft.artifacts.hypothesis import validate_hypothesis

    c = programme
    method = "Percentile bootstrap, 10000 resamples over seeds"
    hyp = (HYP_FIXED_O2.replace(H1_C1, H1_C1 + "    judged_on: lower_bound\n").replace(H1_C2, H1_C2 + "    judged_on: point\n")
           .replace(H1_C3, H1_C3 + f"    interval_method: \"{method}\"\n"))
    bad = c.write("bad/H1.md", hyp.replace("judged_on: lower_bound", "judged_on: upper_bound")
                  .replace("judged_on: point", "judged_on: median"))
    errs = {e.field: e.problem for e in validate_hypothesis(bad).errors}
    assert "not '>='" in errs["criteria[0].judged_on"] and "must be one of" in errs["criteria[1].judged_on"], errs
    hint = c.write("hint/H1.md", HYP_FIXED_O2.replace(H1_C1, "    conditions: the upper bound of the gain's interval\n"))
    warned = lambda path, f: any(w.field == f for w in validate_hypothesis(path).findings if w.severity == "warning")
    assert warned(hint, "criteria[0].judged_on")
    picks = c.write("picks/H1.md", HYP_FIXED_O2.replace(H1_C1, "    conditions: the seed with the largest lower bound is "
                                                         "reported; met iff its whole interval lies at or above 1.5\n"))
    assert not warned(picks, "criteria[0].judged_on")
    boot = c.write("boot/H1.md", HYP_FIXED_O2.replace(H1_C1, "    conditions: 2000 paired re-draws with seed 7\n"))
    assert warned(boot, "criteria[0].interval_method")
    for p in ("bad", "hint", "picks", "boot"):
        c.git("rm", "-rq", "--cached", "--ignore-unmatch", p)
        import shutil
        shutil.rmtree(c.root / p)
    open_inv(c, hyp=hyp)
    plan(c, "exp1", "description: d\ntests: [H1:C1, H1:C2, H1:C3]")
    d = at("experiments/exp1/evidence")
    e = ev(c, f"{d}/c1.json", "accuracy_gain", [1.2, 1.8, 1.5, 1.9, 1.4])
    r = c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", e)
    assert "REFUTED" in r.out and "lower bound of the 95% interval" in r.out, r.text
    fm, body = split_frontmatter((c.root / at("experiments/exp1/verdict-H1-C1.md")).read_text())
    assert fm["judged_on"] == "lower_bound" and "judged on the lower bound" in body
    e = ev(c, f"{d}/c2.json", "latency_ratio", [1.1, 1.3, 1.15, 1.25, 1.2])
    r = c("verdict", "exp1", "--criterion", "H1:C2", "--evidence", e)
    assert "SUPPORTED" in r.out and "point estimate" in r.out, r.text
    e = ev(c, f"{d}/c3a.json", "recall_at_10", [0.85, 0.86, 0.84, 0.85, 0.87])
    r = c("verdict", "exp1", "--criterion", "H1:C3", "--evidence", e)
    assert r.code != 0 and "registers its interval as" in r.err, r.text
    e = ev(c, f"{d}/c3b.json", "recall_at_10", None, value=0.85, ci=[0.83, 0.87], interval_method="t over seeds")
    r = c("verdict", "exp1", "--criterion", "H1:C3", "--evidence", e)
    assert r.code != 0 and 'the evidence says "t over seeds"' in r.err, r.text
    e = ev(c, f"{d}/c3c.json", "recall_at_10", None, value=0.85, ci=[0.83, 0.87], interval_method=method.lower())
    assert "SUPPORTED" in c("verdict", "exp1", "--criterion", "H1:C3", "--evidence", e).out
    fm, body = split_frontmatter((c.root / at("experiments/exp1/verdict-H1-C3.md")).read_text())
    assert fm["interval_method"] == method.lower() and "percentile bootstrap" in body
    e = c.write(f"{d}/c1b.json", json.dumps({"metric": "accuracy_gain", "value": 1.8, "ci": [1.6, 2.0], "seeds": [1],
                                             "run": {"commit": c.head(), "command": "x"}}))
    r = c("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(e), "--dry-run")
    assert "registers no interval_method" in r.out and "judged on: lower_bound" in r.out, r.text
    # spelling out the default on a registered criterion changes nothing about the registration
    h1 = c.root / at("hypotheses/H1.md")
    h1.write_text(h1.read_text().replace(H1_C3, H1_C3 + "    judged_on: interval\n"))
    assert "edited since registration" not in c("status").out and not board(c)["hypotheses"]["H1"]["post_hoc"]


@pytest.mark.checkpoint("9.25")
def test_each_kill_criterion_states_how_it_is_judged(programme: Craft):
    from craft.artifacts.problem import validate_problem

    c = programme
    kills = ("  - id: K2\n    condition: the ratio's whole interval is below 2\n    metric: median_ratio\n"
             "    op: \"<\"\n    value: 2\n    judged_on: interval\n"
             "  - id: K3\n    condition: the ratio's point estimate is below 2\n    metric: median_ratio\n"
             "    op: \"<\"\n    value: 2\n")
    problem = PROBLEM.replace("memory_acknowledgements: []", kills + "memory_acknowledgements: []")
    bad = c.root.parent / "bad-problem.md"
    bad.write_text(problem.replace("judged_on: interval", "judged_on: lower_bound"))
    assert any(e.field == "kill_criteria[1].judged_on" for e in validate_problem(bad).errors)
    open_inv(c, problem=problem)
    e = ev(c, at("experiments/pilot/evidence/ratio.json"), "median_ratio", [1.6, 1.9, 2.1, 1.7, 1.8])
    r = c("verdict", "pilot", "--criterion", "K2", "--evidence", e)
    assert "KILL-NOT-MET" in r.out and "whole 95% interval" in r.out, r.text
    r = c("verdict", "pilot", "--criterion", "K3", "--evidence", e)
    assert "KILL CRITERION K3 MET" in r.out and "point estimate" in r.out, r.text
    fm, _ = split_frontmatter((c.root / at("experiments/pilot/verdict-K2.md")).read_text())
    assert fm["judged_on"] == "interval" and fm["label"] == "kill-not-met"


def _sibling_flaw(also_in: list[str]) -> dict:
    return {"no_blocking_objections": False, "summary": "the criterion can never pass", "objections": [{
        "id": "O1", "category": "measurement", "severity": "blocking",
        "target": {"document": "hypotheses/H2.md", "section": "criteria"},
        "statement": "C1's threshold lies outside the range its metric can take, so the criterion can never pass.",
        "adequate_answer": "A threshold inside the metric's attainable range.", "also_in": also_in}]}


@pytest.mark.checkpoint("4.2")
def test_a_blocking_flaw_is_named_in_sibling_hypotheses(programme: Craft):
    c = programme
    open_inv(c)
    c.write(at("hypotheses/H2.md"), HYP_FIXED_O2)
    script = c.root.parent / "siblings.json"
    env = {"CRAFT_REFEREE_BACKEND": "fake", "CRAFT_FAKE_REFEREE": str(script)}
    script.write_text(json.dumps({"H2:1": _sibling_flaw(["H9 C1"])}))
    r = c("review", "--hyp", "H2", env=env)
    assert r.code != 0 and "also_in names 'H9 C1', which is not one of the other hypotheses shown (H1)" in r.err, r.text
    script.write_text(json.dumps({"H2:1": _sibling_flaw(["H1 C1"])}))
    r = c("review", "--hyp", "H2", env=env)
    assert r.code == 0, r.text
    assert "same construction in: H1 C1" in r.out
    assert "Warning — H1 is registered, but the referee on H2 raised H2:O1 as blocking and found the same construction in H1 C1" in r.out
    text = next((c.root / at("review/H2")).glob("*prompt*")).read_text()
    assert "----- hypotheses/H1.md -----" in text and "NOT under review here" in text
    assert board(c)["hypotheses"]["H1"]["status"] == "registered"
    assert "a later referee found the same construction blocking: H2:O1 names H1 C1" in c("status").out


def test_a_partly_run_experiment_shows_as_started_with_its_last_output(programme: Craft):
    c = programme
    open_inv(c)
    plan(c, "pilot", "description: DE solves feeding K1\ntests: [H1:C1]")
    assert board(c)["experiments"]["pilot"]["status"] == "planned"
    c.write(at("experiments/pilot/exploratory/solve-001.json"), "{}")
    c.write(at("experiments/pilot/checkpoints/state-6.pkl"), "x")
    e = board(c)["experiments"]["pilot"]
    assert e["status"] == "started" and e["outputs"] == 2 and e["last_output"], e
    out = c("status").out
    assert "pilot" in out and "started" in out and f"2 output file(s), last written {e['last_output']}" in out, out
    out = close(c)
    assert "experiments not finished: pilot" in out
    q = next(q["question"] for q in memory(c, "open") if "pilot" in q["question"])
    assert "started but never finished (2 output file(s)" in q, q
