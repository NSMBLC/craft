"""`craft migrate`: an investigation opened under CRAFT 0.5 moves onto the git record, once, by the researcher.

The fixture is an investigation CRAFT 0.5.0 produced: problem approved, H1 registered with a supported verdict
on C1 and unjudged evidence for C2, H2 in review with a blocking objection, one approved environment version."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from craft.util import split_frontmatter

from ..conftest import Craft

FIXTURE = Path(__file__).parent.parent / "fixtures" / "v05" / "inv-001"
INV = "investigations/inv-001"


@pytest.fixture
def old(programme: Craft) -> Craft:
    shutil.copytree(FIXTURE, programme.root / INV)
    return programme


def board(c: Craft) -> dict:
    return json.loads(c("status", "--json").out)["inv-001"]


def test_migration_is_the_researchers_and_writes_the_record_in_git(old: Craft):
    c = old
    assert c("migrate").code != 0  # the agent cannot vouch for a registration made from state.json
    assert c.hook("Bash", command="craft migrate").code == 2
    r = c("migrate", human=True)
    assert r.code == 0, r.text
    assert "problem statement: approved (craft/inv-001/problem-1)" in r.out
    assert "H1: 1 review round(s); registered (craft/inv-001/H1/reg-1)" in r.out
    assert "H2: 1 review round(s); not registered" in r.out
    inv = c.root / INV
    assert not (inv / "state.json").exists() and not (inv / "env.lock").exists()
    assert not (inv / "review/H1/registered.md").exists()
    assert (inv / "review/H1/c1-round-1.json").exists() and (inv / "review/H2/c1-round-1.prompt.md").exists()
    assert c.git("status", "--porcelain") == ""
    # the registration tag holds the snapshot 0.5 recorded, beside its clean round
    assert c.git("show", f"craft/inv-001/H1/reg-1:{INV}/hypotheses/H1.md") + "\n" == (inv / "hypotheses/H1.md").read_text()
    assert "craft/inv-001/H1/reg-1" in c.git("ls-remote", "--tags", "origin")
    # the board reads it all back: nothing on hold, the verdict kept, H2 still in review, C2's evidence unjudged
    b = board(c)
    assert b["phase"] == "open" and b["holds"] == []
    assert b["hypotheses"]["H1"]["status"] == "registered" and b["hypotheses"]["H1"]["criteria"]["C1"] == "supported"
    assert b["hypotheses"]["H2"]["status"] == "in review" and b["hypotheses"]["H2"]["open_blocking"]
    assert any("not judged" in d for d in b["disclosures"].get("", []))
    # 0.5 evidence has no run record: a verdict needs it rerun after migration
    r = c("verdict", "exp1", "--criterion", "H1:C2", "--evidence", str(inv / "experiments/exp1/evidence/c2.json"))
    assert r.code != 0 and "run: missing" in r.err
    c.write(f"{INV}/experiments/exp1/evidence/c2b.json", json.dumps(
        {"metric": "latency_ratio", "values": [1.05, 1.08, 1.06, 1.07, 1.04], "seeds": [1, 2, 3, 4, 5],
         "run": {"commit": c.head(), "command": "python code/run.py"}}))
    c.commit("rerun after migration")
    r = c("verdict", "exp1", "--criterion", "H1:C2", "--evidence", str(inv / "experiments/exp1/evidence/c2b.json"))
    assert r.code == 0 and "SUPPORTED" in r.out, r.text
    fm, _ = split_frontmatter((inv / "experiments/exp1/verdict-H1-C2.md").read_text())
    assert fm["registration"] == "craft/inv-001/H1/reg-1"
    # what 0.5 knew about the environment is kept on the migrated tag
    msg = json.loads(c.git("tag", "-l", "--format=%(contents)", "craft/inv-001/migrated"))
    assert msg["env_versions"][0]["version"] == 1 and msg["env_versions"][0]["lock_sha256"]
    assert msg["verdict_env_version"] == {"exp1/H1:C1": 1}
    assert c.git("show", f"{msg['state_commit']}:{INV}/env.lock")  # the commit where env.lock last stood
    # and it runs once
    r = c("migrate", human=True)
    assert r.code != 0 and "nothing to migrate" in r.err


def test_a_problem_changed_since_approval_waits_for_the_researcher(old: Craft):
    c = old
    p = c.root / INV / "problem.md"
    p.write_text(p.read_text().replace("loses a quarter of tuning work", "loses half a year of tuning work"))
    r = c("migrate", human=True)
    assert r.code == 0 and "CHANGED since the researcher approved it" in r.out, r.text
    assert board(c)["phase"] == "framing" and board(c)["next"]["command"] == "/craft-approve"


def test_a_registration_whose_snapshot_changed_is_not_vouched_for(old: Craft):
    c = old
    snap = c.root / INV / "review/H1/registered.md"
    snap.write_text(snap.read_text().replace("threshold: 1.5", "threshold: 1.2"))
    r = c("migrate", human=True)
    assert r.code != 0 and "no longer the registered snapshot" in r.err


def test_an_investigation_on_hold_is_resolved_first(old: Craft):
    c = old
    sp = c.root / INV / "state.json"
    s = json.loads(sp.read_text())
    s.update(tainted=True, taint_reasons=["verdict file edited"])
    sp.write_text(json.dumps(s))
    r = c("migrate", human=True)
    assert r.code != 0 and "integrity hold" in r.err and not c.git("tag", "-l", "craft/*")


def test_uncommitted_work_outside_the_investigation_is_not_swept_in(old: Craft):
    c = old
    c.write("code/run.py", "print('wip')\n")
    r = c("migrate", human=True)
    assert r.code != 0 and "code/run.py" in r.err
