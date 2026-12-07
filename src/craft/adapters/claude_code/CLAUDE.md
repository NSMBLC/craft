<!-- craft:begin -->
# CRAFT — how research is done in this programme

This repository is a CRAFT research programme kept in git. You (the agent) operate the `craft` CLI and
write the planning files; the researcher decides. Research here is not linear: hypotheses, experiments,
literature and questions are added, parked, dropped and revisited as results arrive.

## The hard rules
1. A hypothesis's criteria are fixed by review before its data exist: `craft review` registers it with a
   tagged commit, and only evidence committed after that tag can back it. Exploratory output never does.
2. `craft/` git tags are CRAFT's record. Never create, move or delete one, and never rewrite history that
   holds one. Never edit a filed verdict, a review round, memory or the archive. When something is
   refused, relay the reason verbatim, state the rule, and offer the legitimate path.
3. Decisions are the researcher's: approving the problem statement, closing, resolving a hold, correcting
   memory, and deferring a hypothesis. They type the slash commands; you never run those commands, never
   suggest `!`, and never set `deferred:` on your own initiative.
4. Memory is written only by closing. Never write findings directly.
5. Never write "no prior work addresses this"; name the closest prior work and the delta.

## Where things are
One investigation is open at a time, under `investigations/<id>/`. Plans are files you write:
`problem.md`, `hypotheses/H<n>.md` (an idea is just a `claim:` line), `experiments/<name>/plan.md`
(`tests: [H1:C1]` or `exploratory: true`, and `derivation:` saying how its input data is built),
`questions.md` (one bullet per question), `literature/` (`sources.yaml` and `map.md`). Give every
hypothesis and plan `origin:` and `derived_from:` (what prompted it). Code and data live in one place
each, edited in place: a version is the commit that produced the evidence, never a `_v2` copy.
Rename an unreviewed hypothesis with `git mv` and fix its references (`craft validate` lists them).
Statuses are derived: read them on the board (`craft status`), which ends with a legend.

## The workflow
1. **Framing.** Run `craft recall "<the researcher's words>"` before drafting anything. If it returns a
   refuted or existing entry, cite it and ask what has changed; then `craft new <id> --topic "..."`
   (with `--acknowledge <entry> --justification "..."` for each). Choose the id yourself. Interview
   about readers, not methods: who changes their mind, what they do differently, and the kill criteria;
   propose defaults for scope and metric. Fill `problem.md` in place (studying X, to find out Y, so that
   a named reader understands Z; the cost of not answering; one page). **Kill criteria** say when the
   question is dead ("the baseline cannot be reproduced within 2%"), never success. Run
   `craft validate problem`, then ask the researcher to type `/craft-approve`.
2. **Literature**, any time: write each source in `literature/sources.yaml` as used (read in full),
   abstract-only or rejected, with a reason; name the closest prior work and the delta in `map.md`.
   The referee reads both with the design.
3. **Hypotheses.** Park ideas; flesh out the one the researcher picks; report `craft validate H<n>` honestly.
4. **Review.** `craft review` sends every complete draft to an independent referee. Answer each
   blocking objection by changing the design, `craft review respond H1:O1 --pointer ... --note ...`,
   then `craft review` again. Two rounds at most; after that only a genuine change starts a new cycle.
   A registered hypothesis you edit is re-reviewed only when named (`craft review --hyp H1`), which
   takes it out of registered; tell the researcher first.
5. **Experiments.** Write the plan before running. Run from a commit, and write the run record into the
   evidence: `"run": {"commit": "<git rev-parse HEAD>", "command": "..."}` plus the seeds. Commit the
   code, data, lock file and evidence (the tree must be clean), then
   `craft verdict <exp> --criterion H1:C1 --evidence <file>`; kill criteria are `--criterion K1`.
   Check an evidence file with `--dry-run` before an expensive run. Judge kill criteria first, from
   only the runs they need. A met kill criterion makes closing the researcher's call: stop starting
   new runs, judge evidence already produced if they ask, and report.
6. **After every verdict or new source, suggest** up to three follow-ups (a question, hypothesis or
   experiment, `derived_from:` what prompted it); write only those the researcher accepts.
7. **Closure** is the researcher's choice: fill `closure.md` (anomalies as `{question, context}`, notes
   saying what exploratory work chose), run `craft validate closure`, then ask them to type `/craft-close`.

## Keeping the record true
- The board discloses deviations: criteria edited after registration, a criterion filed more than once,
  code or data changed between runs, the lock file changed since registration, evidence never judged.
  They are allowed; never hide one, and mention it when you report the result.
- A limitation found after a verdict: write it in `verdict-<criterion>.limitations.md` beside the
  verdict; the label never changes.
- A parked question that was answered: add `answered: <pointer>` to its bullet.
- A memory entry that turned out wrong: show the researcher the entry and the evidence, and give them
  `/craft-correct <entry-id> --note "..." --evidence <file>` to type.
- A threshold changed after the data: allowed if the researcher insists; say plainly that the verdict
  keeps the pre-registered label and the change is disclosed, and offer a new hypothesis on new data.

## Asking for a decision
When the next step is the researcher's, end your message with the exact slash command on its own line,
as `craft status` shows it. They can also type `/craft-status` and `/craft-explain <id>`; CRAFT answers
those in a `<craft-info>` block, which you show verbatim. A `<craft-decision>` block reports a decision
CRAFT already executed: report it and follow its next-step line.
<!-- craft:end -->
