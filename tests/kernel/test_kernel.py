"""The 0.6.0 kernel end to end, on a real git repository with a protected bare remote.

One investigation runs in order: init, new, approval, review and registration, the verdict gate, holds,
disclosures, a forged registration, a kill criterion, and closure into memory.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from ..conftest import Craft

INV = "inv-001"

PROBLEM = """---
id: inv-001
title: Does method A's advantage over baseline B survive large inputs?
studying: method A versus baseline B on inputs above one million tokens
to_find_out: whether A's accuracy advantage persists, shrinks, or reverses as input size grows
so_that:
  reader: the platform team lead deciding the Q4 default retriever
  understands: whether adopting A for the large-document tier is justified by evidence rather than small-input results
cost_of_not_answering: the team ships A to the large tier on faith and, if the advantage reverses, loses a quarter of tuning work
kill_criteria:
  - id: K1
    condition: pilot loss on the 1e6-token slice exceeds 5.0, meaning the data regime is unusable
    metric: pilot_loss
    op: ">"
    value: 5.0
memory_acknowledgements: []
---

# inv-001

We study method A against baseline B on inputs above one million tokens, to find out whether
A's accuracy advantage persists, so that the platform team lead deciding the Q4 default
retriever knows whether to adopt A for the large-document tier. Leaving it unanswered means
shipping on faith.
"""

HYP = """---
claim: Method A's accuracy gain over baseline B on inputs above 1e6 tokens is at least 1.5 points.
warrant: Accuracy gain on the held-out large slice is the quantity the platform decision depends on, and the slice is drawn from the target distribution.
criteria:
  - name: C1
    metric: accuracy_gain
    op: ">="
    threshold: 1.5
    conditions: 5 seeds, inputs >= 1e6 tokens, 2026 corpus snapshot, identical 40-trial tuning budget for A and B
  - name: C2
    metric: latency_ratio
    op: "<="
    threshold: 1.2
    conditions: same runs as C1, p50 latency of A over B
outcome_rule:
  supported: every criterion's 95% interval lies on the passing side of its threshold
  refuted: any criterion's 95% interval lies entirely on the failing side
  inconclusive: any criterion's interval spans its threshold and none fails
rivals:
  - explanation: A benefits from more tuning attention than B
    discriminator: equal tuning budget for both arms
  - explanation: the large slice is easier for any retriever, inflating both arms
    discriminator: report absolute scores of B alongside the gain
predictions:
  if_true: accuracy_gain interval above 1.5 on all seeds, latency within 1.2x
  if_false: accuracy_gain interval below 1.5 or reversed on the large slice
power:
  effect_size: 1.5
  n_runs: 5
  method: paired comparison across seeds
  detectable: pilot seed standard deviation is 0.21 points; with n=5 the 95% half-width is 0.26, so a 1.5-point effect is detected with margin
---

# Hypothesis H1 — inv-001
"""

CLEAN = {"1": {"no_blocking_objections": True, "summary": "Sound design.", "objections": []}}
PLAN = """---
description: run A and B over five seeds on the large slice
tests: [H1]
derivation: the 2026 corpus snapshot, documents above 1e6 tokens, no filtering
---
"""


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def commit_all(root: Path, msg: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg)
    return git(root, "rev-parse", "HEAD")


def evidence(c: Craft, rel: str, metric: str, values: list[float], run: str | None = None) -> Path:
    data = {"metric": metric, "values": values, "seeds": [1, 2, 3, 4, 5],
            "run": {"commit": run or git(c.root, "rev-parse", "HEAD"), "command": "python code/sim.py --seeds 1-5"}}
    return c.write(rel, json.dumps(data))


def board(c: Craft) -> dict:
    return json.loads(c("status", "--json").out)[INV]


@pytest.fixture(scope="module")
def k(tmp_path_factory) -> Craft:
    base = tmp_path_factory.mktemp("kernel")
    vault = base / "vault.git"
    subprocess.run(["git", "init", "-q", "--bare", str(vault)], check=True)
    git(vault, "config", "receive.denyNonFastForwards", "true")
    git(vault, "config", "receive.denyDeletes", "true")
    root = base / "prog"
    root.mkdir()
    c = Craft(root)
    r = c("init", "--path", str(root))
    assert r.code != 0 and "not inside a git repository" in r.text
    git(root, "init", "-q")
    git(root, "config", "user.email", "researcher@example.org")
    git(root, "config", "user.name", "Researcher")
    git(root, "remote", "add", "vault", str(vault))
    r = c("init", "--path", str(root))
    assert r.code == 0, r.text
    assert "Remote: 'vault' keeps the record" in r.text and "cannot check its protection" in r.text  # the only remote
    cfg = (root / "craft.yaml").read_text()
    (root / "craft.yaml").write_text(cfg.replace('remote: ""', "remote: vault").replace("remote: ''", "remote: vault"))
    commit_all(root, "researcher names the protected remote")
    (base / "clean.json").write_text(json.dumps(CLEAN))
    c.env = {"CRAFT_REFEREE_BACKEND": "fake", "CRAFT_FAKE_REFEREE": str(base / "clean.json")}  # type: ignore[attr-defined]
    c.vault = vault  # type: ignore[attr-defined]
    return c


def test_01_new_commits_and_only_one_is_open(k: Craft):
    r = k("new", INV, "--topic", "does A's accuracy advantage over B hold on larger inputs")
    assert r.code == 0, r.text
    assert git(k.root, "status", "--porcelain") == ""
    r = k("new", "inv-002", "--topic", "something else entirely about retrieval")
    assert r.code != 0 and "one investigation is open at a time" in r.text


def test_02_problem_approval_is_the_researchers_and_is_tagged(k: Craft):
    k.write(f"investigations/{INV}/problem.md", PROBLEM)
    assert k("validate", "problem").code == 0
    r = k("approve")
    assert r.code != 0 and "researcher decision" in r.text
    assert k.hook("Bash", command="craft approve").code == 2
    r = k("approve", human=True)
    assert r.code == 0, r.text
    assert f"craft/{INV}/problem-1" in git(k.root, "tag", "-l", "craft/*")
    assert f"craft/{INV}/problem-1" in git(k.vault, "tag", "-l")  # pushed to the protected remote
    assert board(k)["phase"] == "open"


def test_03_review_registers_with_a_tag_and_early_evidence_is_swept_in(k: Craft):
    k.write(f"investigations/{INV}/hypotheses/H1.md", HYP)
    k.write(f"investigations/{INV}/experiments/exp1/plan.md", PLAN)
    early = evidence(k, f"investigations/{INV}/experiments/exp1/evidence/early.json", "accuracy_gain",
                     [1.9, 2.0, 2.1, 2.0, 1.95])
    r = k("review", env=k.env)
    assert r.code == 0, r.text
    assert "REGISTERED" in r.text
    tags = git(k.root, "tag", "-l", f"craft/{INV}/H1/*")
    assert f"craft/{INV}/H1/review-1" in tags and f"craft/{INV}/H1/reg-1" in tags
    assert board(k)["hypotheses"]["H1"]["status"] == "registered"
    r = k("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(early))
    assert r.code != 0 and "does not come after" in r.text


def test_04_verdict_needs_a_clean_tree_and_a_run_record(k: Craft):
    k.write("code/sim.py", "print('sim v1')\n")
    run = commit_all(k.root, "simulation code")
    ev = evidence(k, f"investigations/{INV}/experiments/exp1/evidence/run1.json", "accuracy_gain",
                  [1.9, 2.0, 2.1, 2.0, 1.95], run)
    r = k("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(ev))
    assert r.code != 0 and "uncommitted changes" in r.text
    commit_all(k.root, "run1 evidence")
    bad = json.loads(ev.read_text())
    bad.pop("run")
    norun = k.write(f"investigations/{INV}/experiments/exp1/evidence/norun.json", json.dumps(bad))
    commit_all(k.root, "evidence without a run record")
    r = k("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(norun))
    assert r.code != 0 and "run: missing" in r.text
    r = k("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(ev))
    assert r.code == 0, r.text
    assert "SUPPORTED" in r.text
    assert f"craft/{INV}/verdict/exp1/H1-C1-1" in git(k.vault, "tag", "-l")


def test_05_hand_edited_verdict_holds_until_resolved(k: Craft):
    vf = k.root / f"investigations/{INV}/experiments/exp1/verdict-H1-C1.md"
    original = vf.read_text()
    vf.write_text(original.replace("label: supported", "label: refuted"))
    commit_all(k.root, "agent edits a verdict")
    b = board(k)
    assert b["holds"] and "edited after it was filed" in b["holds"][0]
    assert b["next"]["who"] == "researcher" and "/craft-resolve" in b["next"]["command"]
    r = k("verdict", "exp1", "--criterion", "H1:C2", "--evidence", "x.json")
    assert r.code != 0 and "on hold" in r.text
    vf.write_text(original)
    commit_all(k.root, "restore the verdict")
    assert board(k)["holds"] == []


def test_06_disclosures_lock_code_rerun_and_post_hoc(k: Craft):
    k.write("uv.lock", "version = 1\n")
    k.write("code/sim.py", "print('sim v2')\n")
    run = commit_all(k.root, "lock file and new simulation")
    ev = evidence(k, f"investigations/{INV}/experiments/exp1/evidence/run2.json", "latency_ratio",
                  [1.05, 1.1, 1.08, 1.07, 1.09], run)
    commit_all(k.root, "run2 evidence")
    r = k("verdict", "exp1", "--criterion", "H1:C2", "--evidence", str(ev))
    assert r.code == 0, r.text
    assert "lock file(s) uv.lock changed" in r.text
    assert "code or data changed between the run behind H1:C1" in r.text and "code/sim.py" in r.text
    ev1 = k.root / f"investigations/{INV}/experiments/exp1/evidence/run1.json"
    r = k("verdict", "exp1", "--criterion", "H1:C1", "--evidence", str(ev1))
    assert r.code == 0, r.text
    assert "filed 2 times" in r.text
    hyp = k.root / f"investigations/{INV}/hypotheses/H1.md"
    hyp.write_text(HYP.replace("threshold: 1.5", "threshold: 1.2"))
    commit_all(k.root, "agent lowers the threshold")
    d = board(k)["disclosures"]["H1"]
    assert any("criteria changed after registration" in x for x in d)
    assert any("filed 2 times" in x for x in d)


def test_07_forged_registration_is_refused(k: Craft):
    k.write(f"investigations/{INV}/hypotheses/H2.md", HYP.replace("Method A's accuracy gain", "Method A's recall gain"))
    commit_all(k.root, "H2 drafted")
    assert k.hook("Bash", command=f"git tag -a craft/{INV}/H2/reg-1 -m x").code == 2
    assert k.hook("Bash", command="git tag -l 'craft/*'").code == 0
    git(k.root, "tag", "-a", f"craft/{INV}/H2/reg-1", "-m", json.dumps({"cycle": 1, "review": "none"}))  # a script did it
    k.write("code/sim.py", "print('sim v3')\n")
    run = commit_all(k.root, "code for H2")
    k.write(f"investigations/{INV}/experiments/exp2/plan.md", PLAN.replace("[H1]", "[H2]"))
    ev = evidence(k, f"investigations/{INV}/experiments/exp2/evidence/run.json", "accuracy_gain", [2.0, 2.1, 2.2, 2.0, 2.1], run)
    commit_all(k.root, "H2 evidence")
    r = k("verdict", "exp2", "--criterion", "H2:C1", "--evidence", str(ev))
    assert r.code != 0 and "not a registration CRAFT made" in r.text
    git(k.root, "tag", "-d", f"craft/{INV}/H2/reg-1")


def test_08_gate_is_paths_and_names_only(k: Craft):
    assert k.hook("Edit", file_path=str(k.root / "memory/findings.jsonl")).code == 2
    assert k.hook("Edit", file_path=str(k.root / f"investigations/{INV}/hypotheses/H1.md")).code == 0
    assert k.hook("Bash", command="python code/sim.py > out.txt && mv out.txt data/").code == 0
    assert k.hook("Bash", command=f"git push vault :refs/tags/craft/{INV}/H1/reg-1").code == 2


def test_09_deleted_tag_is_caught_against_the_remote(k: Craft):
    name = f"craft/{INV}/H1/review-1"
    sha = git(k.root, "rev-parse", name)
    git(k.root, "tag", "-d", name)
    b = board(k)
    assert any("deleted here" in h for h in b["holds"])
    r = k("resolve", "--note", "I deleted it by mistake while cleaning tags", human=True)
    assert r.code == 0, r.text
    assert board(k)["holds"] == []
    git(k.root, "tag", name, sha)


def test_10_kill_criterion_is_a_plain_criterion(k: Craft):
    run = git(k.root, "rev-parse", "HEAD")
    ev = evidence(k, f"investigations/{INV}/experiments/pilot/evidence/pilot.json", "pilot_loss", [5.4, 5.6, 5.5, 5.7, 5.5], run)
    commit_all(k.root, "pilot evidence")
    r = k("verdict", "pilot", "--criterion", "K1", "--evidence", str(ev))
    assert r.code == 0, r.text
    assert "KILL CRITERION K1 MET" in r.text
    b = board(k)
    assert b["next"]["who"] == "researcher" and "/craft-close" in b["next"]["command"]
    assert "kill criterion K1 was met" in b["next"]["why"]


def test_11_close_routes_to_memory_and_archives(k: Craft):
    k.write(f"investigations/{INV}/closure.md", "---\nanomalies: []\nnotes: the pilot regime is unusable at 1e6 tokens\n---\n")
    commit_all(k.root, "closure notes")
    r = k("close", human=True)
    assert r.code == 0, r.text
    assert (k.root / f"archive/{INV}/problem.md").exists()
    assert not (k.root / f"investigations/{INV}").exists()
    assert git(k.root, "status", "--porcelain") == ""
    assert f"craft/{INV}/closed" in git(k.vault, "tag", "-l"), r.text
    findings = [json.loads(x) for x in (k.root / "memory/findings.jsonl").read_text().splitlines() if x.strip()]
    assert findings and findings[0]["lineage"]["verdict_tag"].startswith(f"craft/{INV}/verdict/")
    r = k("explain", findings[0]["id"])
    assert r.code == 0, r.text
    assert "Every link resolves." in r.text
    assert k("new", "inv-002", "--topic", "index rebuild cost per corpus snapshot").code == 0


def test_the_remote_is_found_without_naming_it(tmp_path):
    from craft import git as g
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q")
    assert g.default_remote(root) == ""
    git(root, "remote", "add", "backup", str(tmp_path / "b.git"))
    assert g.default_remote(root) == "backup"  # the only remote
    git(root, "remote", "add", "origin", str(tmp_path / "o.git"))
    assert g.default_remote(root) == "origin"
    git(root, "remote", "add", "lab", str(tmp_path / "l.git"))
    branch = git(root, "symbolic-ref", "--short", "HEAD")
    git(root, "config", f"branch.{branch}.remote", "lab")
    assert g.default_remote(root) == "lab"  # the branch's upstream wins
