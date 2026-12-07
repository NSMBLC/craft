"""What happened in an investigation, derived from git: CRAFT keeps no state file.

The record is the committed files plus annotated `craft/` tags, each carrying a JSON message:

  craft/<inv>/problem-<n>              the researcher approved problem.md as committed here
  craft/<inv>/<H>/review-<k>           review round k of H (cycle, round, blocking_open, advisory, backend)
  craft/<inv>/<H>/reg-<n>              H registered: its criteria are read from this commit
  craft/<inv>/verdict/<exp>/<crit>-<n> a verdict filed (several for one criterion are disclosed)
  craft/<inv>/resolve-<n>              the researcher cleared a hold, naming what they accepted
  craft/<inv>/closed                   the closing commit

Everything else (statuses, whose turn it is) is computed from these and the editable files (registry.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from . import git
from .paths import InvestigationPaths, Programme
from .util import split_frontmatter


def tag_base(inv_id: str) -> str:
    return f"{git.TAG_PREFIX}{inv_id}/"


def crit_slug(criterion: str) -> str:
    return criterion.replace(":", "-")


@dataclass
class Round:
    tag: git.Tag

    @property
    def cycle(self) -> int:
        return int(self.tag.data.get("cycle") or 1)

    @property
    def n(self) -> int:
        return int(self.tag.data.get("round") or 1)

    @property
    def blocking_open(self) -> list[str]:
        return list(self.tag.data.get("blocking_open") or [])

    @property
    def advisory(self) -> list[str]:
        return list(self.tag.data.get("advisory") or [])

    @property
    def when(self) -> str:
        return str(self.tag.data.get("when") or "")


@dataclass
class HypRecord:
    """What review recorded about one hypothesis. Its file stays editable throughout."""

    hid: str
    rounds_all: list[Round] = field(default_factory=list)
    regs: list[git.Tag] = field(default_factory=list)
    responses: dict[str, dict] = field(default_factory=dict)  # objection id -> {pointer, note}, current round

    @property
    def cycle(self) -> int:
        return max((r.cycle for r in self.rounds_all), default=0)

    @property
    def rounds(self) -> list[Round]:
        """The rounds of the current review cycle."""
        return [r for r in self.rounds_all if r.cycle == self.cycle]

    @property
    def cycles(self) -> int:
        return max(self.cycle - 1, 0)

    @property
    def reg(self) -> git.Tag | None:
        """The registration in force: the newest, unless a later review cycle took the hypothesis out of it."""
        if not self.regs:
            return None
        last = self.regs[-1]
        return last if int(last.data.get("cycle") or 1) >= self.cycle else None

    @property
    def registered(self) -> bool:
        return self.reg is not None

    @property
    def registered_at(self) -> str | None:
        return str(self.reg.data.get("when")) if self.reg else None

    @property
    def open_blocking(self) -> list[str]:
        return self.rounds[-1].blocking_open if self.rounds and not self.registered else []

    def exhausted(self, limit: int) -> bool:
        return bool(self.open_blocking) and len(self.rounds) >= limit


@dataclass
class Verdict:
    tag: git.Tag
    filed: int = 1                       # how many times this criterion was filed (a rerun is disclosed)
    earlier: list[str] = field(default_factory=list)  # labels of the earlier filings

    @property
    def experiment(self) -> str:
        return str(self.tag.data.get("experiment"))

    @property
    def criterion(self) -> str:
        return str(self.tag.data.get("criterion"))

    @property
    def label(self) -> str:
        return str(self.tag.data.get("label"))

    @property
    def file(self) -> str:
        """Relative to the investigation."""
        return str(self.tag.data.get("file"))

    @property
    def post_hoc(self) -> bool:
        return bool(self.tag.data.get("post_hoc"))

    @property
    def is_kill(self) -> bool:
        return self.label.startswith("kill-")


@dataclass
class InvRecord:
    prog: Programme
    inv_id: str
    inv: InvestigationPaths
    archived: bool = False

    @property
    def root(self) -> Path:
        return self.prog.root

    @cached_property
    def _tags(self) -> list[git.Tag]:
        return git.tags(self.root, tag_base(self.inv_id))

    def tags_under(self, sub: str) -> list[git.Tag]:
        base = tag_base(self.inv_id) + sub
        return [t for t in self._tags if t.name.startswith(base)]

    def refresh(self) -> None:
        for k in ("_tags", "hyps", "verdicts"):
            self.__dict__.pop(k, None)

    # ---- problem ------------------------------------------------------
    @property
    def problem_approvals(self) -> list[git.Tag]:
        return [t for t in self.tags_under("problem-")]

    @property
    def approved(self) -> bool:
        return bool(self.problem_approvals)

    def rel(self, inner: str) -> str:
        """Programme-relative path of a file inside the investigation, where it is now."""
        return self.prog.relpath(self.inv.root / inner).as_posix()

    def filed(self, inner: str) -> str:
        """Programme-relative path of a file inside the investigation while it was open (as tags recorded it)."""
        return f"{self.prog.investigations_dir.relative_to(self.root).as_posix()}/{self.inv_id}/{inner}"

    def problem_changed(self) -> bool:
        if not self.approved or not self.inv.problem.exists():
            return False
        then = git.show(self.root, self.problem_approvals[-1].name, self.filed("problem.md"))
        return then != self.inv.problem.read_text(encoding="utf-8")

    # ---- hypotheses -----------------------------------------------------
    @cached_property
    def hyps(self) -> dict[str, HypRecord]:
        out: dict[str, HypRecord] = {}
        base = tag_base(self.inv_id)
        for t in self._tags:
            m = re.fullmatch(re.escape(base) + r"([A-Za-z][\w-]*)/(review|reg)-\d+", t.name)
            if not m or m.group(1) in ("verdict",):
                continue
            rec = out.setdefault(m.group(1), HypRecord(m.group(1)))
            (rec.rounds_all.append(Round(t)) if m.group(2) == "review" else rec.regs.append(t))
        for rec in out.values():
            if rec.rounds and not rec.registered:
                rec.responses = read_responses(self.inv.review_responses(rec.hid, rec.cycle, rec.rounds[-1].n))
        return out

    def hyp(self, hid: str) -> HypRecord:
        return self.hyps.get(hid) or HypRecord(hid)

    def registered_text(self, hid: str) -> str | None:
        rec = self.hyp(hid)
        return git.show(self.root, rec.reg.name, self.filed(f"hypotheses/{hid}.md")) if rec.reg else None

    # ---- verdicts -------------------------------------------------------
    @cached_property
    def verdicts(self) -> list[Verdict]:
        """The latest filing per (experiment, criterion), with the count and earlier labels."""
        by: dict[tuple[str, str], list[git.Tag]] = {}
        for t in self.tags_under("verdict/"):
            by.setdefault((str(t.data.get("experiment")), str(t.data.get("criterion"))), []).append(t)
        return [Verdict(ts[-1], len(ts), [str(x.data.get("label")) for x in ts[:-1]]) for ts in by.values()]

    def verdicts_for(self, experiment: str | None = None) -> list[Verdict]:
        return [v for v in self.verdicts if experiment is None or v.experiment == experiment]

    def filings(self, criterion: str) -> list[git.Tag]:
        """Every verdict filed for one criterion, in any experiment."""
        return [t for t in self.tags_under("verdict/") if t.data.get("criterion") == criterion]

    @property
    def kill_met(self) -> Verdict | None:
        return next((v for v in self.verdicts if v.label == "kill-met"), None)

    @property
    def closed(self) -> bool:
        return self.archived or bool(self.tags_under("closed"))


def read_responses(path: Path) -> dict[str, dict]:
    """`## O1` sections with `- pointer:` and `- note:` lines, as `craft review respond` writes them."""
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    cur = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            out[cur] = {}
        elif cur and line.startswith("- ") and ":" in line:
            k, _, v = line[2:].partition(":")
            out[cur][k.strip()] = v.strip()
    return out


def open_ids(prog: Programme) -> list[str]:
    """Investigations under investigations/ (a folder with a problem.md)."""
    d = prog.investigations_dir
    if not d.exists():
        return []
    return sorted(p.name for p in d.iterdir() if (p / "problem.md").exists())


def archived_ids(prog: Programme) -> list[str]:
    d = prog.archive_dir
    if not d.exists():
        return []
    return sorted(p.name for p in d.iterdir() if (p / "problem.md").exists())


def load(prog: Programme, inv_id: str | None = None) -> InvRecord:
    """The open investigation (there is at most one), or a named one, open or archived."""
    from .util import CraftError

    if inv_id is None:
        ids = open_ids(prog)
        if not ids:
            raise CraftError("no open investigation. The agent starts one with `craft recall` then "
                             "`craft new <id> --topic ...`.")
        inv_id = ids[0]
    if (prog.investigations_dir / inv_id / "problem.md").exists():
        return InvRecord(prog, inv_id, InvestigationPaths(prog.investigation_dir(inv_id)))
    if (prog.archive_dir / inv_id / "problem.md").exists():
        return InvRecord(prog, inv_id, InvestigationPaths(prog.archive_dir / inv_id), archived=True)
    raise CraftError(f"no investigation '{inv_id}'")


def verdict_fm(rec: InvRecord, v: Verdict) -> dict:
    """The verdict as filed (read from its tag, not from today's file)."""
    text = git.show(rec.root, v.tag.name, rec.filed(v.file)) or ""
    return split_frontmatter(text)[0] if text else {}
