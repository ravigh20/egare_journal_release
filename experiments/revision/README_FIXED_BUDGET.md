# Fixed-budget follow-up

The comparison uses 30 paired mechanism seeds, three check prices and seven policies.
The scheduler receives 2,000, 8,000 or 32,000 cost units before the first action.
Each seed, price and starting budget begins from the same initial evidence and candidate streams.
The 630 original terminal runs already used a starting budget of 32,000.
The other 1,260 runs are new executions on the same seeds using the two smaller caps.
This correction measures the original scheduler and certificate rule preserved in the
hash-verified 2026-12-01 source snapshot. Subsequent certificate extensions have separate evaluations.

The earlier archive also reports interrupting a 32,000-unit policy after its last
completed affordable action at each threshold. Those historical trajectories remain
in their original directory. The new [summary](../../results/fixed_budget_sessions/summary.json)
includes both estimands, with a paired difference for each policy, price, cap and endpoint.

## Reproduce

From the implementation root, run the following using new output paths.

```bash
python experiments/revision/run_fixed_caps.py --output results/recomputed_caps --workers 4
python experiments/revision/audit_fixed_caps.py --study results/recomputed_caps --output results/recomputed_caps/audit.json --workers 4
```

The runner loads the original sampler, classifier, study design, and metric definitions
from the verified source snapshot. Each session uses the original generator and a
separate policy state. On completion, the runner compares every acquired row with
the historical stream. In the distributed runs, all 271,584 distinct candidate rows
were already present. A compressed trace per seed stores the selected actions, probe
payloads, charged batch identities, final reports and the digest of its source stream.
Distinct rows and charged uses differ because every policy pays to acquire its own prefix.

The [metrics](../../results/fixed_budget_sessions/metrics.csv) contain one row per seed,
policy, price, and terminal cap (1,890 rows). The [raw replay audit](../../results/fixed_budget_sessions/audit.json)
regenerates choices and final reports from the recorded actions and raw rows,
checks the oracle semantics after every action, and recomputes each reported mean.
The archive includes 30 seed blocks; individual actions are repeated observations within those blocks.
Figure 6 reads the fixed-budget summary. Figures 7–10 and Table VIII use the original 32,000-unit runs.
