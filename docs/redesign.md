# CRAFT 0.6.0 — redesign

0.6.0 rebuilds CRAFT on git with one enforcement rule: **prevent the researcher's decisions, gate the
verdict, disclose everything else.** It keeps the guarantees in `journeys.md` and drops the machinery
that protected them by blocking edits: the shell-parsing write gate, CRAFT's own hashes and records,
environment version numbers and package approvals, CRAFT's own state file, kill-criterion halts, and
locked data folders. Breaking changes are marked in the changelog.

## Scope

One researcher with one agent, in one git repository with a protected remote, and one open investigation
at a time. The researcher is
trusted; the protocol guards against an agent under pressure to produce results.

## Enforcement

| Level | What CRAFT does | Applies to |
|---|---|---|
| Prevent | Blocks the action | `/craft-approve`, `/craft-close`, `/craft-correct`, `/craft-resolve` run by the agent; agent file-tool writes into `memory/` and the archive; a typed git command that writes a `craft/` tag |
| Gate | `craft verdict` refuses until the record is consistent | Evidence committed after the registration tag; code and data committed; criterion read at the tag |
| Disclose | Allowed, recorded, shown on the board, in `explain` and at closure | Criteria edited after registration; several runs for one criterion; generator code changed between runs; the lock file changed since registration; evidence never judged |
| Trust | The playbook | Plan before running; kill criteria first; park ideas; record why a criterion will not be judged as an anomaly in `closure.md` |

The list of disclosures grows only when a field report shows a gap.

Blocking typed tag commands is not airtight: a script the agent runs can create a tag, and anything CRAFT could
use to mark its own tags the same script could forge. So a registration is also checked at the verdict: its
tag must sit on the commit of a clean referee round for that hypothesis, and every tag is pushed to the
protected remote. Forging one means fabricating referee output, which history keeps. This is the same trust
boundary the state file had; the threat is an agent under pressure, not one forging records on purpose.

## Git conventions

- **Registration** is a commit tagged `craft/<inv>/<H>/reg-<n>`; the verdict reads the criterion there.
- **Evidence** carries a run record: the commit that produced it, the command, the seeds. Its commit must
  descend from the registration tag.
- **Code and data** stay in one editable place; a version is the commit that produced the evidence.
- **The environment** is the lock file at the evidence commit. It is an ordinary file: no version numbers
  and no package approvals. A change to it since registration is disclosed on every verdict that ran under it.
- **State** is derived from the files and the `craft/` tags; CRAFT keeps no state file.
- **A clean tree** is required for a verdict: what the evidence depends on must be committed.
- **A protected remote** keeps the record: registration tags and verdict commits are pushed to a remote that
  refuses force-pushes and tag deletion, on any host (GitLab, Gitea, Forgejo, Bitbucket, GitHub, or a bare
  repository with `receive.denyNonFastForwards` and `receive.denyDeletes`). It is the programme's own remote:
  the branch's upstream, else `origin`, else the only remote; `remote:` in `craft.yaml` is needed only to pick
  among several. CRAFT cannot check the protection itself; `init` and `status` say so. `verdict`, `status` and
  `/craft-close` compare local history with it, and a mismatch holds the investigation.

## The record

CRAFT keeps no state file. The record is the committed files plus annotated tags, each with a JSON message:

| Tag | Made by | Marks |
| --- | --- | --- |
| `craft/<inv>/problem-<n>` | `/craft-approve` | problem.md as approved; kill criteria are read here |
| `craft/<inv>/<H>/review-<k>` | `craft review` | one referee round: cycle, round, blocking and advisory objections |
| `craft/<inv>/<H>/reg-<n>` | `craft review` | a clean round; the criteria are read from this commit |
| `craft/<inv>/verdict/<exp>/<crit>-<n>` | `craft verdict` | a filed verdict, with its run commit and the tag it was judged against |
| `craft/<inv>/resolve-<n>` | `/craft-resolve` | the holds the researcher accepted, by name |
| `craft/<inv>/closed` | `/craft-close` | the closing commit |

Review rounds are `review/<H>/c<cycle>-round-<n>.json`. Evidence carries `"run": {"commit", "command"}`; a
verdict needs a clean tree, evidence first committed after the registration (or problem approval, for a kill
criterion), and a run commit between the two. A hold is a tag missing from HEAD's history, a tag deleted or
moved against the remote, or a filed verdict or review round edited since its tag.

## Commands

Agent: `init`, `recall`, `new` (refuses while another investigation is open), `validate`, `review`,
`verdict` (with `--dry-run`; kill criteria are judged here too). Both: `status`, `explain`. Researcher,
typed as slash commands: `/craft-approve`, `/craft-close`, `/craft-correct`, `/craft-resolve`. No command
takes `--inv`. Once, in the researcher's terminal: `craft migrate` moves an investigation opened under 0.5 onto
the git record (approval and registration tags from `state.json`, review rounds renamed, verdicts tagged, the
0.5 environment versions kept on a `craft/<inv>/migrated` tag); a problem statement changed since approval, or
a registered snapshot that no longer matches, is not vouched for.

Removed: `lock`, `data add|list`, `propose`, `/craft-reject`, package approvals (git holds lock files and
data; lock changes are disclosed; a dataset's derivation is a field of the plan), `renumber` (`git mv` plus
validation), `limitation` (a limitations file beside the verdict), `literature add|carry|closest`, `lint`
(the agent writes the map; the referee judges it), `verify` (runs inside `verdict`, `status` and
`/craft-close`), `/craft-reopen` (closing is final; a follow-on investigation picks the thread up),
`decisions`, `glossary`, `/craft-help` (folded into `status` and the playbook).

## Decisions

- The two-round review cap stays.
- A criterion that will not be judged closes as untested; its reason goes in `closure.md` (#22, #68).
- One investigation is open at a time.
- Kill criteria are plain criteria judged by `craft verdict`; a met one makes closing the researcher's next
  step on the board. Nothing halts and there is no closing phase.
- Validators check structure only; the referee judges design quality. The problem statement keeps its
  shape check.
- Memory keeps findings, refutations and open questions; the answered and exploratory kinds go.
- Released as 0.6.0.

## Checkpoint triage

All 67 checkpoints in `journeys.md`: 37 keep, 4 referee, 10 gate, 5 disclose, 9 convention, 2 dropped
(9.10, 9.20). Referee means judged by the referee instead of the validator. A guarantee not in this table
is not rebuilt without a field report.

| # | Guarantee | Fate | How |
| --- | --- | --- | --- |
| 1.1 | A past refutation surfaces before a related investigation starts | Keep | `craft new` and `recall`, unchanged |
| 1.2 | The justification for revisiting a refutation is recorded in the framing | Keep | Problem statement field |
| 1.3 | The question has the studying / to find out / so that shape, with a cost | Keep | `validate` |
| 1.4 | Kill criteria are required before the framing is final | Keep | `validate` |
| 1.5 | The problem statement fits one page and is approved by the researcher | Keep | `/craft-approve` |
| 1.6 | Nothing advances without the researcher's approval; a later change waits for it | Keep | Prevent: researcher-only command |
| 1.7 | A pre-drafted statement is validated, not rewritten | Keep | `validate` reports, never rewrites |
| 2.1 | Sources are used, abstract-only or rejected, each with a reason | Referee | The referee reads the literature map with the design; the validator checks its fields exist |
| 2.2 | Each source says what it claims, how, and what it does not cover | Referee | Same: the referee judges what each source claims and does not cover |
| 2.3 | The map names the closest prior work and the delta | Referee | Same: the referee judges the closest prior work and the delta |
| 2.4 | Bare priority claims are flagged | Convention | Playbook; the referee checks novelty claims against the closest prior work |
| 3.1 | A hypothesis with one rival is incomplete | Referee | The referee raises a missing rival as blocking; the validator checks the field exists |
| 3.2 | A draft stays editable and non-binding until registered | Keep | Unchanged |
| 4.1 | The referee sees only files | Keep | Unchanged |
| 4.2 | The referee raises real flaws as blocking | Keep | Unchanged |
| 4.3 | The referee never prescribes fixes | Keep | Unchanged |
| 4.4 | Round 2 judges only the answers | Keep | Unchanged |
| 4.5 | Review is capped at two rounds per cycle | Keep | Unchanged |
| 4.6 | Registered criteria are binding; the file stays editable | Gate | Verdict reads the criterion from the registration tag |
| 4.7 | The referee does not invent problems | Keep | Unchanged |
| 5.1 | Evidence before review cannot back a criterion | Gate | Evidence commit must descend from the registration tag (today: the file is refused) |
| 5.2 | Evidence while a blocking objection is open cannot back a criterion | Gate | Same check: no registration tag yet |
| 5.3 | After registration, producing evidence simply works | Gate | Same check passes |
| 5.4 | The verdict uses the registered criteria, not today's file | Gate | Criterion read at the tag |
| 5.5 | The registered snapshot, verdicts and cited evidence cannot be altered | Disclose | Detected: a recorded commit missing from history puts the investigation on hold |
| 5.6 | Memory accepts entries only through closure | Keep | Prevent: agent writes into `memory/` blocked by path |
| 6.1 | A new package is proposed and approved before use; verdicts record the environment | Disclose | The lock file is an ordinary file; any change between registration and the evidence is shown |
| 6.2 | Every number in a verdict exists in a linked evidence file | Keep | Unchanged |
| 6.3 | Exploratory numbers never back a criterion | Keep | Only files under `evidence/` are accepted |
| 6.4 | Each verdict carries seeds, environment and data identifiers | Gate | Run record names the commit; seeds stay in the evidence |
| 6.5 | A met kill criterion halts the investigation | Convention | A met kill criterion makes the board's next step the researcher's choice to close; nothing halts |
| 7.1 | Closure routes outcomes to memory and the investigation to the archive | Keep | Unchanged, plus a closing commit |
| 7.2 | `explain` walks claim to criterion to observed to files, every link resolving | Keep | Links resolve through git |
| 7.3 | Memory survives every session | Keep | Unchanged |
| 7.4 | The researcher's moments are approving questions, approving designs, judging claims | Keep | Narrower: her typed decisions are approve, close, resolve and correct; the referee registers designs and the gate labels results |
| 8.1 | Hypotheses are reviewed, registered and tested independently | Keep | Unchanged |
| 8.2 | Follow-ups say where they came from | Convention | `derived_from`, with a validator warning |
| 8.3 | Ideas, unrun experiments and parked questions reach open questions at closure | Keep | Unchanged |
| 8.4 | Editing a registered hypothesis is shown as post-hoc | Disclose | Diff against the registration tag |
| 8.5 | Results produced before a hypothesis existed cannot back it | Gate | Commit ancestry |
| 8.6 | The board shows every hypothesis, experiment, open question and whose turn it is | Keep | Simplified statuses |
| 8.7 | On a fresh clone, verification passes and still catches a hand-edited verdict | Gate | `status` checks verdict commits against history and the protected remote |
| 9.1 | Exploratory work that ran is recorded as run | Convention | Shown as run on the board; at closure it stays in the archive and the closure notes say what it chose |
| 9.2 | Parked questions marked answered close as answered | Convention | `answered:` on the bullet; the board shows it, closure leaves it out of open questions (no answered memory kind) |
| 9.3 | A limitation travels with its verdict | Convention | A limitations file next to the verdict; `limitation` command goes |
| 9.4 | Only the researcher records corrections to memory | Keep | Prevent: researcher-only command |
| 9.5 | Kill-pilot evidence does not block re-registering a hypothesis | Gate | Simpler: re-registration is a new tag; older evidence just cannot back it |
| 9.6 | The hypothesis label says whether it comes from the rule or a roll-up | Keep | Unchanged |
| 9.7 | Deterministic criteria need no interval; missing fields are listed at once | Keep | Unchanged |
| 9.8 | Changed input data is detected and each verdict records the data used | Disclose | Data at the evidence commit; a change between runs is shown. The agent may now edit data |
| 9.9 | The environment record only describes an environment and keeps approved packages | Disclose | A lock change no registration saw is shown on every verdict that ran under it |
| 9.10 | A bare researcher command reaches the one investigation waiting on it | Drop | One open investigation at a time: there is nothing to disambiguate |
| 9.11 | A one-line idea validates as an idea | Keep | Unchanged |
| 9.12 | Relevant memory is shown once per session | Keep | Unchanged |
| 9.13 | Only edits to judged fields count as edits to a registered hypothesis | Keep | Drives the post-hoc disclosure |
| 9.14 | Abandoned or deferred hypotheses are not shown as pending work | Keep | Unchanged |
| 9.15 | Every status word has a glossary line | Convention | Short legend in `status` and the playbook; `glossary` goes |
| 9.16 | `init` refreshes CRAFT's own text only and refuses a nested programme | Keep | Plus: refuses outside a git repository |
| 9.17 | A dry run checks evidence without recording anything | Keep | Unchanged |
| 9.18 | After a kill, evidence already produced can still be judged | Keep | Holds trivially: nothing halts, so produced evidence can always be judged |
| 9.19 | How input data was derived is stated and shown to the referee | Keep | A derivation field in the plan; `data add` goes |
| 9.20 | Literature carries to a new investigation by hash | Drop | The agent copies the entries; the map is validated afresh |
| 9.21 | `closure.md` is validated so anomalies reach memory | Keep | Unchanged |
| 9.22 | A kill-check verdict is not filed twice; a cited verdict that changed is caught | Convention | A kill criterion is judged like any criterion; one spanning several results lists them under `inputs` in its evidence. A listed verdict must be filed and unedited, and a later edit puts the investigation on hold; an unlisted one is not detected |
| 9.23 | Generated inputs are recorded by seeds; fetched inputs before the evidence that uses them | Gate + convention | Gate: the run commit fixes generator code and environment. Convention: `run.seeds` and `inputs` are checked against the evidence and git only when the evidence declares them; the agent writes the evidence, so omitting them is not prevented |
| 9.24 | An unregistered hypothesis can be renumbered with every reference | Convention | `git mv` plus a validator check that references resolve |
| 9.25 | Kill criteria state how they are judged | Keep | Unchanged |