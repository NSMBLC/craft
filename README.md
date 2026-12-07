# CRAFT

[![CI](https://github.com/NSMBLC/craft/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NSMBLC/craft/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/NSMBLC/craft?label=release&sort=semver)](CHANGELOG.md)
![Python](https://img.shields.io/badge/python-%E2%89%A53.12-blue)
![Status](https://img.shields.io/badge/status-alpha-orange)

Disciplined computational research inside a GenAI session.

CRAFT keeps a research programme honest without making it linear. An investigation holds a
one-page problem statement and a growing registry of hypotheses, experiments, literature and
parked questions. You, the agent, or the results themselves can add a hypothesis at any point;
ideas can be parked for later; the literature can be searched again whenever you like.
Everything you *plan* stays editable.

CRAFT enforces in three ways, and only three. It *prevents* your decisions (approving the question,
closing, resolving a hold, correcting memory) from being taken by anyone else, and keeps the agent's file
tools out of memory and the archive. It *gates* every result at the verdict, checking the record against
git: a hypothesis's criteria are registered by an independent referee in a tagged commit before its data
exist, and evidence counts only if it was committed after that tag, from a clean tree, with a run record
naming the commit that produced it. Everything else it *discloses*: changing a threshold after the data,
rerunning a criterion, changing code, data or a lock file between runs, and evidence never judged are all
allowed, and all shown wherever the result is shown. The record is committed and pushed to a remote that
refuses rewritten history, so a verdict edited by hand, or a tag moved, puts the investigation on hold until
you have looked.

The spec is the nine user journeys in `docs/journeys.md` (the design and its trade-offs are in
`docs/redesign.md`); every numbered checkpoint maps to a test in `tests/acceptance/checkpoints.md`.

## Install (once per machine)

```
uv tool install git+https://github.com/NSMBLC/craft     # or: uv tool install -e . from a checkout
craft --version
```

Releases are tagged and published on the [Releases page](https://github.com/NSMBLC/craft/releases) with
their notes from `CHANGELOG.md`. While CRAFT is at 0.x, a minor version adds or changes behaviour and a
patch only fixes it.

To upgrade, install the release you want, then run `craft init` at the root of each programme:

```
uv tool install --force git+https://github.com/NSMBLC/craft@v0.6.0   # a pinned release
uv tool upgrade craft-research                                        # or: the latest, if installed unpinned
cd ~/research/scaling-study && craft init    # reports "from X to Y" and what changed
```

Coming from 0.5 with an investigation open: commit the programme, run `craft init`, add and protect its
remote (below), then run `craft migrate` once in your own terminal. It turns what 0.5 kept in `state.json`
into commits and tags: the approval (if the statement is still the one you approved), each registration from
its recorded snapshot, the review rounds and the verdicts. Evidence produced under 0.5 and not yet judged is
rerun after migrating. Archived investigations stay as they are.

Requires Python 3.12+, git, and, for the independent referee, the `claude` CLI on PATH (or set
`referee.backend: command` in `craft.yaml` to use any other model CLI). The referee uses your
Claude login: an `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` in your environment is ignored
unless you set `referee.use_api_key: true`, in which case `craft review` says it is billing that key.

## Set up a programme (once per research programme)

```
mkdir ~/research/scaling-study && cd ~/research/scaling-study && git init
craft init                                   # commits CRAFT's own files
git remote add origin <url> && git push -u origin HEAD   # skip if the repository already has its remote
claude                                       # open Claude Code here from now on
```

The record goes to the programme's own remote: the current branch's upstream, else `origin`, else the only
remote. There is nothing to configure unless the repository has several remotes and none of those applies;
then `remote: <name>` in `craft.yaml` says which. CRAFT pushes its `craft/` tags there and checks them against
it, so a tag deleted or moved locally is caught. Verdicts are refused while the repository has no remote.

A remote is not protected by default. Git, GitHub and GitLab all accept a force-push or a deleted or moved
tag from anyone who can push, and the agent pushes with your credentials. CRAFT cannot check the
protection from its side, so set it once on the host. On GitHub, add two rulesets under Settings → Rules →
Rulesets, with no bypass list:

- a **branch** ruleset on the default branch with *Block force pushes* and *Restrict deletions*;
- a **tag** ruleset on the pattern `craft/**` with *Restrict updates* and *Restrict deletions* (leave
  creations allowed: CRAFT creates and pushes these tags).

Other hosts have the same settings under other names (GitLab: protected branches and protected tags). A
self-hosted bare repository needs `git config receive.denyNonFastForwards true` and
`git config receive.denyDeletes true`.

`craft init` creates `craft.yaml`, `memory/`, `archive/`, `investigations/`, and installs the Claude Code
adapter: `.claude/settings.json` (hooks and deny rules), a `CLAUDE.md` block with the agent playbook, and the
`/craft` slash commands. Run again after upgrading, it brings CRAFT's own parts up to the installed version,
says what changed, flags fields CRAFT no longer reads, and leaves your own text alone. It refuses outside a
git repository and inside an existing programme.

## Every day

Talk to the agent in plain language: "park that as an idea", "let's test H2 next", "search the
literature again for X", "plan an experiment at 2M params", "that question was answered by exp4",
"note on that verdict that it only holds in simulation". It writes the files, commits its work and runs
`craft recall`, `craft new`, `craft validate`, `craft review`, `craft verdict` and `craft status`, and after
every result it suggests up to three follow-ups. One investigation is open at a time.

You read one-page artifacts and make four kinds of decisions as slash commands in the session:

```
/craft-approve                   # approve the one-page problem statement (again, after it changes)
/craft-close                     # close whenever you choose; memory is written here only
/craft-resolve --note "…"        # accept a hold after looking at what happened
/craft-correct <id> --note "…"   # correct a memory entry that turned out wrong (shown with it everywhere)
/craft-status  /craft-explain <id>   # answered directly
```

`/craft-status` is the board: every hypothesis (draft, in review, registered, supported, refuted,
inconclusive), every experiment (planned, started, run, done, abandoned), the open and answered questions,
every disclosure, any hold, and whose turn it is. It ends with a legend. A kill criterion is judged like
any criterion; once one is met, the next step is yours: close, or say what to pursue instead.

Typed as a slash command or message, a decision never reaches the model: Claude Code hands every prompt to
CRAFT's UserPromptSubmit hook first, which executes it and tells the model the outcome. The agent cannot do
this itself: the hook denies it running a decision or writing a `craft/` tag, and the CLI refuses inside an
agent tool call. That tag rule catches commands typed in the open; a registration made any other way still
has to sit on a clean referee round to count, and every tag is pushed to the protected remote.

## Layout of a programme

```
craft.yaml                     memory/findings.jsonl  refuted.jsonl  open-questions.jsonl  corrections.jsonl
investigations/<id>/           problem.md  questions.md  literature/sources.yaml  map.md  closure.md
  hypotheses/H1.md H2.md …     one per hypothesis; an idea is a file with just a claim (inv-001/H1 across the programme)
  experiments/<exp>/           plan.md  evidence/  exploratory/  verdict-H1-C1.md (+ .limitations.md)
  review/H1/                   c<cycle>-round-<n>.json  .prompt.md  -responses.md
archive/<id>/                  closed investigations, intact
git tags craft/<id>/…          problem-<n>, <H>/review-<k>, <H>/reg-<n>, verdict/<exp>/<criterion>-<n>, resolve-<n>, closed
```

## Development

```
uv sync
uv run pytest                                  # unit, kernel and acceptance (Journeys 1-8 arc, Journey 9, migrate), fake referee
CRAFT_REAL_REFEREE=1 uv run pytest -k real_referee -s   # runs the real referee via claude -p
```
