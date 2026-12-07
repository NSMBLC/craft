# CRAFT 0.6.0 — redesign

0.6.0 rebuilds CRAFT on git with one enforcement rule: **prevent the researcher's decisions, gate the
verdict, disclose everything else.** It keeps the guarantees in `journeys.md` and drops the machinery
that protected them by blocking edits: the shell-parsing write gate, CRAFT's own hashes and records,
environment version numbers, and locked data folders. Breaking changes are marked in the changelog.

## Scope

One researcher with one agent, in one git repository with a protected remote. The researcher is
trusted; the protocol guards against an agent under pressure to produce results.

## Enforcement

| Level | What CRAFT does | Applies to |
|---|---|---|
| Prevent | Blocks the action | `approve`, `reject`, `close`, `reopen`, `correct`, `resolve` run by the agent; agent file-tool writes into `memory/` and the archive |
| Gate | `craft verdict` refuses until the record is consistent | Evidence committed after the registration tag; code, data and lock file committed; lock holds every approved package; criterion read at the tag |
| Disclose | Allowed, recorded, shown on the board, in `explain` and at closure | Criteria edited after registration; several runs for one criterion; generator code changed between runs; evidence under a lock file no approval covers; evidence never judged |
| Trust | The playbook | Plan before running; kill criteria first; park ideas; record why a criterion will not be judged as an anomaly in `closure.md` |

The list of disclosures grows only when a field report shows a gap.

## Git conventions

- **Registration** is a commit tagged `craft/<inv>/<H>/reg-<n>`; the verdict reads the criterion there.
- **Evidence** carries a run record: the commit that produced it, the command, the seeds. Its commit must
  descend from the registration tag.
- **Code and data** stay in one editable place; a version is the commit that produced the evidence.
- **The environment** is the lock file at the evidence commit. Package and interpreter changes are still
  proposed and approved by the researcher; the approval is a commit to the lock file.
- **A clean tree** is required for a verdict: what the evidence depends on must be committed.
- **A protected remote** keeps the record: registration tags and verdict commits are pushed to a remote that
  refuses force-pushes and tag deletion, on any host (GitLab, Gitea, Forgejo, Bitbucket, GitHub, or a bare
  repository with `receive.denyNonFastForwards` and `receive.denyDeletes`). The researcher names it in
  `craft.yaml`; `craft verify` compares local history with it, and a mismatch holds the investigation.

## Commands

Agent: `init`, `recall`, `new`, `validate`, `review`, `verdict` (with `--dry-run`), `propose`.
Both: `status`, `explain`, `verify`. Researcher, typed as slash commands: `/craft-approve`,
`/craft-reject`, `/craft-close`, `/craft-reopen`, `/craft-correct`, `/craft-resolve`.

Removed: `lock`, `data add|list` (git holds lock files and data; a dataset's derivation is a field of the
plan), `renumber` (`git mv` plus validation), `limitation` (a limitations file beside the verdict),
`literature add|carry|closest` (the agent writes the map; `validate` checks it), `lint` (folded into
`validate`), `decisions`, `glossary`, `/craft-help` (folded into `status`).

## Decisions

- The two-round review cap stays.
- A criterion that will not be judged closes as untested; its reason goes in `closure.md` (#22, #68).
- Released as 0.6.0.

## Checkpoint triage

All 67 checkpoints in `journeys.md`: 45 keep, 12 gate, 3 disclose, 6 convention, 1 dropped (9.20). A
guarantee not in this table is not rebuilt without a field report.

| # | Guarantee | Fate | How |
| --- | --- | --- | --- |
| 1.1 | A past refutation surfaces before a related investigation starts | Keep | `craft new` and `recall`, unchanged |
| 1.2 | The justification for revisiting a refutation is recorded in the framing | Keep | Problem statement field |
| 1.3 | The question has the studying / to find out / so that shape, with a cost | Keep | `validate` |
| 1.4 | Kill criteria are required before the framing is final | Keep | `validate` |
| 1.5 | The problem statement fits one page and is approved by the researcher | Keep | `/craft-approve` |
| 1.6 | Nothing advances without the researcher's approval; a later change waits for it | Keep | Prevent: researcher-only command |
| 1.7 | A pre-drafted statement is validated, not rewritten | Keep | `validate` reports, never rewrites |
| 2.1 | Sources are used, abstract-only or rejected, each with a reason | Keep | `validate` on the literature map |
| 2.2 | Each source says what it claims, how, and what it does not cover | Keep | `validate` |
| 2.3 | The map names the closest prior work and the delta | Keep | `validate` |
| 2.4 | Bare priority claims are flagged | Convention | Folded into `validate`; `lint` goes |
| 3.1 | A hypothesis with one rival is incomplete | Keep | `validate` |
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
| 6.1 | A new package is proposed and approved before use; verdicts record the environment | Keep | `propose` + `/craft-approve`; the environment is the lock file at the evidence commit |
| 6.2 | Every number in a verdict exists in a linked evidence file | Keep | Unchanged |
| 6.3 | Exploratory numbers never back a criterion | Keep | Only files under `evidence/` are accepted |
| 6.4 | Each verdict carries seeds, environment and data identifiers | Gate | Run record names the commit; seeds stay in the evidence |
| 6.5 | A met kill criterion halts the investigation | Keep | Unchanged |
| 7.1 | Closure routes outcomes to memory and the investigation to the archive | Keep | Unchanged, plus a closing commit |
| 7.2 | `explain` walks claim to criterion to observed to files, every link resolving | Keep | Links resolve through git |
| 7.3 | Memory survives every session | Keep | Unchanged |
| 7.4 | The researcher's moments are approving questions, approving designs, judging claims | Keep | Unchanged |
| 8.1 | Hypotheses are reviewed, registered and tested independently | Keep | Unchanged |
| 8.2 | Follow-ups say where they came from | Convention | `derived_from`, with a validator warning |
| 8.3 | Ideas, unrun experiments and parked questions reach open questions at closure | Keep | Unchanged |
| 8.4 | Editing a registered hypothesis is shown as post-hoc | Disclose | Diff against the registration tag |
| 8.5 | Results produced before a hypothesis existed cannot back it | Gate | Commit ancestry |
| 8.6 | The board shows every hypothesis, experiment, open question and whose turn it is | Keep | Simplified statuses |
| 8.7 | On a fresh clone, verification passes and still catches a hand-edited verdict | Gate | Verdict commits checked against history |
| 9.1 | Exploratory work that ran is recorded as run | Keep | Unchanged |
| 9.2 | Parked questions marked answered close as answered | Convention | `answered:` on the bullet |
| 9.3 | A limitation travels with its verdict | Convention | A limitations file next to the verdict; `limitation` command goes |
| 9.4 | Only the researcher records corrections to memory | Keep | Prevent: researcher-only command |
| 9.5 | Kill-pilot evidence does not block re-registering a hypothesis | Gate | Simpler: re-registration is a new tag; older evidence just cannot back it |
| 9.6 | The hypothesis label says whether it comes from the rule or a roll-up | Keep | Unchanged |
| 9.7 | Deterministic criteria need no interval; missing fields are listed at once | Keep | Unchanged |
| 9.8 | Changed input data is detected and each verdict records the data used | Disclose | Data at the evidence commit; a change between runs is shown. The agent may now edit data |
| 9.9 | The environment record only describes an environment and keeps approved packages | Gate | Verdict checks the lock at the evidence commit holds every approved package |
| 9.10 | A bare researcher command reaches the one investigation waiting on it | Keep | Unchanged |
| 9.11 | A one-line idea validates as an idea | Keep | Unchanged |
| 9.12 | Relevant memory is shown once per session | Keep | Unchanged |
| 9.13 | Only edits to judged fields count as edits to a registered hypothesis | Keep | Drives the post-hoc disclosure |
| 9.14 | Abandoned or deferred hypotheses are not shown as pending work | Keep | Unchanged |
| 9.15 | Every status word has a glossary line | Convention | Short legend in `status` and the playbook; `glossary` goes |
| 9.16 | `init` refreshes CRAFT's own text only and refuses a nested programme | Keep | Plus: refuses outside a git repository |
| 9.17 | A dry run checks evidence without recording anything | Keep | Unchanged |
| 9.18 | After a kill, evidence already produced can still be judged | Keep | Unchanged |
| 9.19 | How input data was derived is stated and shown to the referee | Keep | A derivation field in the plan; `data add` goes |
| 9.20 | Literature carries to a new investigation by hash | Drop | The agent copies the entries; the map is validated afresh |
| 9.21 | `closure.md` is validated so anomalies reach memory | Keep | Unchanged |
| 9.22 | A kill-check verdict is not filed twice; a cited verdict that changed is caught | Gate | Verdict commits in history |
| 9.23 | Generated inputs are recorded by seeds; fetched inputs before the evidence that uses them | Gate | Seeds in the run record; fetched data committed before the evidence commit |
| 9.24 | An unregistered hypothesis can be renumbered with every reference | Convention | `git mv` plus a validator check that references resolve |
| 9.25 | Kill criteria state how they are judged | Keep | Unchanged |
