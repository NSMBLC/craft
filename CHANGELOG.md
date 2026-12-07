# Changelog

CRAFT follows [semantic versioning](https://semver.org). While it is at 0.x, a minor version adds or
changes behaviour (a command, flag or field, a new refusal or warning, a change to what CRAFT writes) and a
patch only fixes behaviour back to what was intended. Breaking changes are marked **Breaking**. After
upgrading, run `craft init` at the root of each programme; it reports the version it refreshed from.

## 0.6.0 — 2026-12-07

**Breaking.** CRAFT keeps its record in git. It prevents only the researcher's decisions, gates every result
at the verdict, and discloses the rest. The source shrank from about 7,000 lines to 5,300. Investigations
opened under 0.5 move over with `craft migrate`; see the README.

- **Breaking:** a programme must be a git repository with a protected remote named in `craft.yaml`
  (`remote:`), one that refuses force-pushes and tag deletion. `craft init` refuses outside git.
- **Breaking:** `state.json` is gone. Approvals, review rounds, registrations, verdicts, accepted holds and
  closing are annotated `craft/` tags. A registration is the commit of a clean referee round. The verdict
  requires: a clean tree; evidence first committed after the registration tag (after the problem
  approval, for a kill criterion); and a run record (`"run": {"commit", "command"}`) between the two.
- **Breaking:** record files are no longer locked or hashed by CRAFT. A hold is now raised when:
  - a tag is missing from history, or deleted or moved on the remote;
  - a verdict, review round or cited evidence was edited after it was filed.
- **Breaking:** one investigation is open at a time; no command takes `--inv`.
- **Breaking:** these are gone: environment approvals (`propose`, `/craft-reject`, `env.lock`), `lock`,
  `data add|list`, `literature add|carry|closest`, `lint`, `limitation`, `renumber`, `verify`,
  `/craft-reopen`, `decisions`, `glossary` and `/craft-help`. In their place:
  - lock files and data are ordinary files, and changes are disclosed;
  - a dataset's derivation is a field of the experiment plan;
  - a limitation is a file beside its verdict;
  - renumbering is `git mv`, and validation flags stale references;
  - the board carries its own legend.
- **Breaking:** kill criteria are plain criteria judged by `craft verdict`. A met one makes closing the
  researcher's next step, and nothing halts. The `from`/`combine` fields are no longer read; a kill criterion
  spanning several results lists them under `inputs` in its evidence.
- **Breaking:** memory keeps findings, refutations and open questions; the answered and exploratory kinds go.
- **Breaking:** validators check structure only, and the referee judges design quality: the number of rival
  explanations, the literature, the closest prior work and novelty claims. Review files are
  `review/<H>/c<cycle>-round-<n>.*`.
- The board discloses five deviations:
  - criteria changed after registration;
  - a criterion filed more than once;
  - code or data changed between runs;
  - a lock file changed since registration;
  - evidence never judged.
- `craft migrate` (the researcher, once) moves a 0.5 investigation onto the git record.

## 0.5.0 — 2026-12-06

The board shows partly run experiments and uncommitted record files; environment changes can be proposed
as one decision.

- `craft status` notes, in a programme under git, how many files of the record (state, evidence, verdicts,
  reviews, memory, archive) are not committed and when the oldest was written. A nudge, never a block (#67).
- An experiment with output on disk (checkpoints, pilot or exploratory files) but no evidence yet shows as
  `started`, not `planned`, and the board shows how many files it wrote and when it last wrote; closure routes
  it as started but never finished (#7).
- `craft propose package numpy scipy pandas --reason ...` proposes several packages as one decision, and
  `craft propose python <version> --reason ...` proposes an interpreter change; both halt verdicts until the
  researcher decides, and the approval records every package or the interpreter in the environment history (#3).

## 0.4.1 — 2026-12-06

Fixes to the board's next step, misleading warnings and refusals, and kill-criterion ordering.

- The board no longer offers `/craft-close` alone when the researcher's choice is open: it says "say what
  to pursue next, or /craft-close". A draft that is started but not complete is the agent's turn to finish,
  not a wait on the researcher (#60).
- The playbook tells the agent to order a pilot so its kill criteria are run and judged first, before any
  other work (#63).
- Fractions and dates in `derived_from` ("6/6 solves hit maxiter", "25/10/2026") are no longer warned about
  as missing files (#66).
- A shell command refused because it moves into a directory through a variable (`cd "$S"`) now says that
  CRAFT cannot resolve it and that a literal path is the legitimate rephrase; `cd ~/...` is resolved (#65).

## 0.4.0 — 2026-12-04

An edited registered hypothesis is re-reviewed only when named, the referee names a blocking flaw wherever it
recurs, and closure words a criterion that disagrees with its hypothesis as that criterion (#32, #34, #35).

- `craft review` no longer re-reviews a registered hypothesis that was edited unless it is named
  (`--hyp H1`); a review that does not name it says how, and a named one says first that the
  hypothesis leaves registered and which review cycle starts. The board's "edited since registration"
  says the same (#35).
- At closure, a criterion whose label differs from its hypothesis's outcome goes to memory worded as that
  criterion, with its metric, threshold and observed value: a passed criterion of a refuted hypothesis
  (findings), a failed one of a supported hypothesis (refuted), an inconclusive one of a settled hypothesis
  (open questions). The hypothesis's claim is kept as context (`scope: criterion`, `parent_claim`, shown by
  `craft explain`), not as the entry's text, and the closure summary counts these apart (#32).
- The round-1 referee also sees the investigation's other hypotheses, as context only, and lists in each
  blocking objection's `also_in` where the same construction recurs ("H3 C2"). `craft review` prints it,
  warns when a named hypothesis is already registered (its registration stands), and the board flags that
  hypothesis until it is dealt with (#34).

## 0.3.1 — 2026-11-18

Fixes to package removal, `craft lint` and carrying literature.

- Removing a package is checked only in the lock files that held it: the same name in another package
  manager's lock (`regex` in `uv.lock` and `Cargo.lock`) no longer blocks the removal, and stays
  required where it remains (#53).
- `craft lint` with no argument lints the investigation's problem statement, literature map and
  hypotheses; it accepts a directory, and a missing path is a one-line error, not a traceback (#38).
- `craft literature add --fulltext` records a full text inside the programme relative to it, and
  `craft literature carry` finds an archived full text by its hash wherever it now is, including
  sources recorded with absolute paths (#33).

## 0.3.0 — 2026-11-18

Packages and lock files can be removed from the environment, decided by the researcher.

- `craft propose remove <package> --reason ...` proposes removing a package from the environment, and
  `craft propose remove <lock file>` a whole lock file recorded with others; verdicts halt until the
  researcher approves (with the lock files resolved without it) or rejects, and approved removals are no
  longer required in later locks (#49). `/craft-help` shows `/craft-approve --lock`.

## 0.2.1 — 2026-11-18

Fixes to the lock-file checks added in 0.2.0.

- An approved package must stay in the lock file it was found in; the same name in another package
  manager's lock (`regex` in both `uv.lock` and `Cargo.lock`) no longer counts (#45).
- A programme recorded from one lock file can replace it with another (`requirements.txt` to `uv.lock`);
  only a lock that leaves out one of several recorded together is refused.

## 0.2.0 — 2026-11-18

How criteria are judged, file pointers in `derived_from`, and environments recorded from several lock files.

- A criterion can declare what it is judged on (`judged_on: interval | point | upper_bound | lower_bound`) and,
  when the evidence supplies its own interval, how that interval is computed (`interval_method`, which the
  evidence must match); the verdict says which, and validation flags criteria that cannot be judged as
  written (#4). Kill criteria take `judged_on` too (point estimate by default, as before); for kills judged
  from verdicts it replaces `of:`, which still works.
- `judged_on: interval` on a registered criterion states the default and does not change the registration.
- A file pointer in `derived_from` (`hypotheses/H1.md#criteria`) is read as that file, not as a hypothesis of
  another investigation; only one naming no file is flagged, and `craft renumber` rewrites it (#36).
- `craft lock`, `craft new --lock` and `/craft-approve --lock` take several lock files, recorded together as
  one environment version (a Python and Rust project gives `uv.lock Cargo.lock`); approved packages are
  checked across all of them, and a later lock that leaves out an earlier one is refused (#42).

## 0.1.0 — 2026-10-26

First tagged release: the non-linear registry (several hypotheses and experiments, statuses derived, record
don't lock) with the fixes from UAT rounds 1 and 2.

- `craft --version`; `craft init` records the version in `craft.yaml` as `craft_version` and reports
  "from X to Y" when it refreshes a programme.
- Hypotheses have a programme-wide identity, `<inv>/H<n>`, accepted wherever one is referenced;
  `craft renumber` renames an unreviewed hypothesis (#10).
- Generated inputs are recorded by generator, seeds and environment (`craft data add --generated --seeds`),
  fetched inputs by the run that fetched them (`--fetched`) (#8).
- A kill criterion can be judged from recorded verdicts (`from:`, `of:`, `combine:`), with each cited
  verdict's hash checked by `craft verify` (#12).
- The shell screen judges each line of a command on its own and traces inline Python writes through
  function arguments (#2).
- `craft validate closure`, stray-file warnings for literature, and a refused close when anomalies would be
  lost (#14).
- `craft literature carry` brings sources and hash-checked full texts over from another investigation (#13).
- Pre-kill evidence can still be judged, unjudged evidence is shown, and data derivations reach the
  referee (#19, #20, #21).
