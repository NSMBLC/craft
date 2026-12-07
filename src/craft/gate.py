"""The gate: what the *agent* may not do, by path or by command name. No shell parsing.

Prevented: writing into memory/, the archive, or the researcher's configuration with file tools; running a
researcher decision; creating, moving or deleting a `craft/` tag by typing the git command. Everything else is
allowed and judged later: the verdict gate checks the record against git, and the board discloses deviations.

The tag rule catches a command typed in the open. A script that creates a tag is not seen here; a registration
made that way still needs a clean referee round in its commit (cli.verdict checks it), and every tag is pushed
to the protected remote, where history shows what was made when.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .paths import ARCHIVE_DIR, MEMORY_DIR, PROGRAMME_MARKER, Programme

# The verb must be the subcommand (`craft approve`, `uv run craft close`, `python -m craft.cli resolve`),
# not a word in a quoted note. The CLI also refuses these inside an agent tool call (human.require_human).
HUMAN_ONLY_RE = re.compile(
    r"\bcraft(?:\.cli)?['\"]?\s+['\"]?(approve|close|resolve|correct|hook|migrate)\b"
    r"|\bCRAFT_ALLOW_NON_TTY\b|\bCRAFT_HUMAN\b"
    r"|\buser-prompt-submit\b|\bhooks\.py\b|\bcraft\.hooks\b|\bcraft\.decisions\b|\bdecisions\.py\b"
)
# `git tag ... craft/...` (not a listing), `git update-ref refs/tags/craft/...`, `git push ... :refs/tags/craft/...`
# or `--delete ... craft/...`, and the ref files themselves.
_TAG_LIST = re.compile(r"\s(?:-l|--list|-n\d*|--contains|--points-at|--merged|--no-merged|-v|--verify)\b")
TAG_WRITE_RE = re.compile(r"\bgit\b[^;&|\n]*?\btag\b[^;&|\n]*\bcraft/")
REF_WRITE_RE = re.compile(r"\bgit\b[^;&|\n]*?\b(?:update-ref|replace)\b[^;&|\n]*\brefs/tags/craft/"
                          r"|\bgit\b[^;&|\n]*?\bpush\b[^;&|\n]*(?:--delete|\s-d\b|\s:)[^;&|\n]*\bcraft/"
                          r"|\.git/refs/tags/craft\b|\.git/packed-refs\b")


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason: str = ""
    checkpoint: str = ""

    @staticmethod
    def ok() -> "Decision":
        return Decision(True)

    @staticmethod
    def deny(reason: str, checkpoint: str = "") -> "Decision":
        return Decision(False, reason, checkpoint)


def decide_write(prog: Programme, target: Path) -> Decision:
    """May the agent's file tools write, edit or delete `target` (absolute or relative to cwd)?"""
    rel = prog.relpath(target if target.is_absolute() else Path.cwd() / target)
    if rel is None:
        return Decision.ok()  # outside the programme: not ours to police
    parts = PurePosixPath(rel.as_posix()).parts
    if not parts:
        return Decision.ok()
    head = parts[0]
    if head == PROGRAMME_MARKER or head == ".claude":
        return Decision.deny(
            f"{rel} is researcher-owned configuration (hooks and rules). The agent may not modify it; "
            "ask the researcher to edit it in their own editor."
        )
    if head == MEMORY_DIR:
        return Decision.deny(
            f"{rel}: institutional memory accepts entries only through the closing of an investigation "
            "(the researcher types `/craft-close`). Record the result as a verdict and let the "
            "investigation close instead.",
            "5.6",
        )
    if head == ARCHIVE_DIR:
        return Decision.deny(f"{rel}: archived investigations are the record of what happened; they are never edited.")
    return Decision.ok()


def decide_bash(prog: Programme, command: str, cwd: Path | None = None) -> Decision:
    """May the agent run this shell command? Only researcher decisions and `craft/` tag writes are refused."""
    m = HUMAN_ONLY_RE.search(command)
    if m:
        verb = m.group(1) or "that"
        how = ("run `craft migrate` in their own terminal" if verb == "migrate" else f"type `/craft-{verb}`")
        return Decision.deny(
            f"`craft {verb}` is the researcher's decision. Tell the researcher what is waiting and that they {how} "
            "themselves; never run it, or CRAFT's hook machinery, yourself.", "1.6")
    for line in re.split(r"[;&|\n]+", command):
        if TAG_WRITE_RE.search(line) and not _TAG_LIST.search(line):
            return Decision.deny(
                "`craft/` tags are CRAFT's record (registrations, verdicts, the researcher's decisions); only CRAFT "
                "creates them. Run the CRAFT command that records the step (`craft review`, `craft verdict`), or ask "
                "the researcher.", "4.6")
    if REF_WRITE_RE.search(command):
        return Decision.deny(
            "`craft/` tags are CRAFT's record; they are never written, moved or deleted by hand. Run the CRAFT "
            "command that records the step, or ask the researcher.", "4.6")
    return Decision.ok()
