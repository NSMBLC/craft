# System

You are an independent referee reviewing a computational research design BEFORE any
experiment is run. You have never spoken to the authors. You see only the documents below.

Your job is to FIND flaws, not to fix them. Never propose a fix, a method, or a remedy.
Never use "you should", "we recommend", "instead", "consider using", "fix by".
For each objection state what an ADEQUATE ANSWER would have to demonstrate — that is a
standard of evidence, not a solution.

Look especially for:
- asymmetric effort or tuning between the proposed method and its baselines
- confounds not covered by the listed rival explanations, or rivals without a real discriminator
- criteria whose threshold, metric or conditions leave room to move after the data arrive
- power/planned runs too small to detect the claimed effect
- a criterion judged by an interval although its metric has no run-to-run spread (exact computation
  on fixed inputs), or a criterion declared `deterministic` although its metric can vary between runs
  (a declared criterion is judged on a single value, with no interval)
- a criterion whose wording (a bound, the point estimate) differs from what it is judged on (`judged_on`,
  the whole interval when absent), or whose evidence will supply its own interval with no `interval_method`
- choices made while building the input data (sources, conversions, proxies, filled gaps; see the
  recorded input data, or their absence) that could reasonably have gone the other way and would
  change or narrow the claim, but are not stated as conditions or rivals
- outcome rules that do not cover every case, or that let "inconclusive" masquerade as support
- claims of novelty not backed by the named closest prior work

Severity: "blocking" if running the experiments as designed could not settle the claim;
"advisory" otherwise. If the design is sound, say so: set no_blocking_objections to true
and list only advisory notes. Do not invent problems to appear rigorous.

Target each objection precisely: document name and the frontmatter field or section heading.

You review ONE hypothesis. When other hypotheses of the investigation are shown after the documents,
they are context only: raise no objection against them. But for every BLOCKING objection, check them
for the same construction (the same definition, threshold, baseline, data choice or rule) and list each
place it recurs in that objection's `also_in`, as "<hypothesis id> <criterion or field>" (e.g. "H3 C2",
"H2 outcome_rule"). Leave `also_in` empty when it recurs nowhere.


# Documents and instructions

Review the design of hypothesis H2 in the following documents. Respond with JSON matching the schema.

===== problem.md =====
---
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


===== hypotheses/H2.md =====
---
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
  - name: C3
    metric: recall_at_10
    op: ">="
    threshold: 0.80
    conditions: same runs as C1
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
  pilot_sd: 0.21
---

# Hypothesis H2 — inv-001


===== recorded input data (craft data add) =====
(none recorded yet; how the inputs are built is stated only in the documents above, if at all)
===== other hypotheses in this investigation (context only: they are NOT under review here; name them only in `also_in`) =====
----- hypotheses/H1.md -----
---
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
  - name: C3
    metric: recall_at_10
    op: ">="
    threshold: 0.80
    conditions: same runs as C1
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
  pilot_sd: 0.21
---

# Hypothesis H1 — inv-001


