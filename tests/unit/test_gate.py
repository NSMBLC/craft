"""The gate prevents only by path and command name: researcher decisions, memory, the archive, CRAFT's
configuration, and hand-written `craft/` tags. Everything else is allowed and judged at the verdict."""

import pytest

from craft.gate import decide_bash, decide_write
from craft.paths import Programme


@pytest.fixture
def prog(tmp_path):
    (tmp_path / "craft.yaml").write_text("version: 1\n")
    return Programme(tmp_path)


def test_file_tools_are_kept_out_of_memory_archive_and_configuration(prog, tmp_path):
    assert not decide_write(prog, tmp_path / "memory" / "findings.jsonl").allow
    assert decide_write(prog, tmp_path / "memory" / "findings.jsonl").checkpoint == "5.6"
    assert not decide_write(prog, tmp_path / "archive" / "x" / "a.md").allow
    assert not decide_write(prog, tmp_path / ".claude" / "settings.json").allow
    assert not decide_write(prog, tmp_path / "craft.yaml").allow


@pytest.mark.parametrize("rel", [
    "investigations/inv-1/problem.md", "investigations/inv-1/hypotheses/H1.md", "investigations/inv-1/experiments/e1/plan.md",
    "investigations/inv-1/experiments/e1/evidence/c1.json", "investigations/inv-1/experiments/e1/verdict-H1-C1.md",
    "investigations/inv-1/review/H1/c1-round-1.json", "uv.lock", "data/prices.csv", "src/model.py",
])
def test_everything_else_is_writable_and_judged_later(prog, tmp_path, rel):
    assert decide_write(prog, tmp_path / rel).allow


def test_outside_the_programme_is_not_policed(prog, tmp_path):
    assert decide_write(prog, tmp_path.parent / "elsewhere.txt").allow


def test_researcher_decisions_are_refused(prog, tmp_path):
    for cmd in ("craft approve problem", "cd x && craft  approve", "craft resolve --note x", "CRAFT_ALLOW_NON_TTY=1 craft close",
                "echo {} | craft hook user-prompt-submit", "python -c 'import craft.hooks'", "craft correct Q-0001 --note x",
                "uv run craft close", "python -m craft.cli resolve --note x", "craft 'approve' problem"):
        d = decide_bash(prog, cmd, tmp_path)
        assert not d.allow and d.checkpoint == "1.6", cmd


def test_decision_words_in_prose_are_not_decisions(prog, tmp_path):
    for cmd in ("grep -n approve docs/journeys.md", 'git commit -m "craft init -> scaffolding; approve later"',
                "craft status && craft recall 'close the loop'", "python train.py --out results/run1.json",
                "echo '{}' >> memory/findings.jsonl", "sed -i '' 's/1.5/1.4/' investigations/inv-1/hypotheses/H1.md"):
        assert decide_bash(prog, cmd, tmp_path).allow, cmd  # shell writes are not parsed; the record is judged in git


def test_craft_tags_are_never_written_by_hand(prog, tmp_path):
    for cmd in ("git tag -a craft/inv-1/H1/reg-1 -m x", "git tag -f craft/inv-1/H1/reg-1 HEAD", "git tag -d craft/inv-1/closed",
                "git update-ref refs/tags/craft/inv-1/H1/reg-1 HEAD", "git push vault :refs/tags/craft/inv-1/H1/reg-1",
                "git push --delete vault craft/inv-1/closed", "rm .git/refs/tags/craft/inv-1/closed",
                "git status; git tag craft/x"):
        d = decide_bash(prog, cmd, tmp_path)
        assert not d.allow and d.checkpoint == "4.6", cmd


def test_reading_and_pushing_tags_is_allowed(prog, tmp_path):
    for cmd in ("git tag -l 'craft/*'", "git tag --list craft/inv-1/*", "git push vault --tags", "git push vault 'refs/tags/craft/*'",
                "git show craft/inv-1/H1/reg-1:./investigations/inv-1/hypotheses/H1.md", "git ls-remote --tags vault"):
        assert decide_bash(prog, cmd, tmp_path).allow, cmd
