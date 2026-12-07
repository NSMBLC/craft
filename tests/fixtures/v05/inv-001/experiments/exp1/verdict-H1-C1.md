---
experiment: exp1
hypothesis: H1
criterion: H1:C1
label: supported
rationale: entire 95% interval [1.898, 2.082] satisfies >= 1.5
metric: accuracy_gain
op: '>='
threshold: 1.5
observed: 1.9899999999999998
ci95:
- 1.8979304958197338
- 2.0820695041802657
n: 5
unit: null
uncertainty_source: values
deterministic: null
judged_on: interval
interval_method: t interval over per-run values
evidence:
- path: experiments/exp1/evidence/c1.json
  sha256: 5a5411e14a63da106f490dd65a79ed61ef6a379677e46658685fbcaa3698d871
exploratory_links: []
exploratory_note: null
seeds:
- 1
- 2
- 3
- 4
- 5
data_ids:
- corpus-2026-09-snapshot
data_records: []
env_version: 1
env_lock_sha256: aa7caf4f90248898255a479a47da4743f318749b6dd589fa069ead3f730760fd
hypothesis_registered_sha256: 8ad2eb00b1f43c4b1a81bc81f1175ccaaa94c616057f110ffb671d09ee3c0345
hypothesis_registered_at: '2026-12-07T05:57:23+00:00'
problem_sha256: d78589ac6023992feea0a73bff31246aa9aa134fd3769fc7dc740695fd2c89af
post_hoc: null
created: '2026-12-07T05:57:24+00:00'
kill_triggered: null
---
# Verdict — exp1 / H1:C1: **SUPPORTED**

Criterion H1:C1 (as registered 2026-12-07T05:57:23+00:00): accuracy_gain >= 1.5 under: 5 seeds, inputs >= 1e6 tokens, 2026 corpus snapshot, identical 40-trial tuning budget for A and B
Observed: 1.99 (95% CI [1.89793, 2.08207], n=5) — entire 95% interval [1.898, 2.082] satisfies >= 1.5

Evidence: `experiments/exp1/evidence/c1.json` (sha256 5a5411e14a63)
Reproducibility: seeds [1, 2, 3, 4, 5]; data ['corpus-2026-09-snapshot']; env v1 (aa7caf4f9024); hypothesis H1 as registered (8ad2eb00b1f4)
