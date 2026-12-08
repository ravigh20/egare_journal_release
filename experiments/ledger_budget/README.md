# A costly ledger release contract under a fixed budget

This follow-up uses the existing single-host HTTP/SQLite ledger and its typed strict, modular and combined deployments. A joint release decision for the central policy requires a compatibility sign-off on both builds that will ship it. The sign-off runs 400 separate valid transfers, covering every combination of 100 supported amounts, two legitimate token formats and two builds. It checks the accounts and transfer record through SQLite. Each independent session can pay for the complete gate once. The published price was measured across three calibration runs. A fresh sign-off has its own evidence record, bound to the design and source before collecting its observations.

The new study contains 21,504 complete SAM pairs across eight independently seeded scenario blocks, 3,072 separate paired availability trials at three legacy-client shares, and 96 calibration pairs. All four allocation rules receive the same action menu and candidate-specific measurement prefixes. The two budgets each start a separate session. The common release sign-off and calibration are held fixed across the eight blocks, which represent independent workload realizations of the same application.

The full source of the locally frozen protocol is [protocol.json](protocol.json). The recorded copy, source hashes and pre-calibration timestamp are in [frozen.json](../../results/ledger_budget/frozen.json). This was a locally frozen response to review. It has no public preregistration. The collector and design were prepared before calibration and study measurements. The analyzer verifies the recorded primitives after collection.

## Reproduce the policy results from the supplied measurements

Run from the release root in a Python 3.12+ environment with the graph adapter's Pydantic 2 dependency installed. The project can be installed with `python -m pip install -e '.[legacy,test]'`.

```bash
PYTHONPATH=src:. python -m experiments.ledger_budget.evaluate results/ledger_budget /tmp/egare-ledger-analysis
PYTHONPATH=src:. python -m experiments.ledger_budget.historical_costs results/application_case /tmp/egare-ledger-analysis/historical_costs.json
```

The analyzer checks the hashes of every measured file and reproduces the seeded scenarios. It reconstructs security and availability from recorded status codes and raw SQLite state, checks policy-task scores against component values and file digests, and validates complete coverage of the release acceptance matrix. Each policy receives only the measurement prefix it acquires. The graphs supplied to a session are bound by the pre-calibration design and exact rendered graph identities. The archive records the absence of a credential or the selected legitimate client profile; ephemeral signing material is local to the runtime.

[summary.json](../../results/ledger_budget/analysis/summary.json) records every policy, cap, denominator and mean. The [session records](../../results/ledger_budget/analysis/sessions.jsonl.gz) also contain the acquisition sequence, cumulative calibrated and realized durations, the first certificate, and the complete final report including its unresolved comparisons. Costs to first certificate are charged at the cap when a block provides no certificate. Each 1,024-pair sensitivity estimate has a fixed-sample descriptive Wilson interval for availability loss. The sensitivity samples do not enter the adaptive scheduler.

## Collect new measurements

Choose a new destination. Collection opens local loopback services, writes resettable SQLite databases inside temporary directories, and archives the observations. Calibration is sequential. Parallel workers operate independent service instances for their assigned blocks. Dataset collection duration differs from the sum of measured task work in a policy replay. Hardware, scheduler load, reset time, and concurrency influence measured durations. A new run can therefore select a different action order under its own measured prices.

```bash
PYTHONPATH=src:. python -m experiments.ledger_budget.measure /tmp/egare-ledger-run --workers 4
PYTHONPATH=src:. python -m experiments.ledger_budget.attest /tmp/egare-ledger-run
PYTHONPATH=src:. python -m experiments.ledger_budget.evaluate /tmp/egare-ledger-run /tmp/egare-ledger-run/analysis
```

The four study policies were EGARE-CERT, width with matched fairness, gates first, and uniform rotation among eligible actions. At the lower cap no policy certified any of the eight first frontier members. At the higher cap every policy certified the combined configuration in all eight instances, with higher mean cost to the first certificate for the dependency-pressure rule. The complete denominator and independently initialized cap must accompany an interpretation of the means. Security and maintainability remain narrow laboratory proxies, and this study has no independent production application.

## Decision at a diagnostic 6.50-second cap

After reviewing the first eight blocks, the authors chose a 6.50-calibration-second cap between the mean first-certificate costs just observed. The conditional test then froze its cap, endpoints and eight previously unused block IDs before collecting fresh observations. Each candidate retains its own independently seeded stream. Each policy starts with an unresolved gate and an empty sample history and pays the applicable original calibrated price when it acquires evidence. The deployment, workload distribution, gate definition and baseline remain identical. No data from blocks 5200–5207 enters any of the fresh streams.

The [follow-on specification](deadline.json), [pre-collection freeze](../../results/ledger_deadline/frozen.json), and [outcomes](../../results/ledger_deadline/summary.json) distinguish post-selection of the deadline from evaluation on fresh blocks. The original cost contrasts motivated the chosen cap, which restricts any interpretation to this targeted question.

```bash
PYTHONPATH=src:. python -m experiments.ledger_budget.deadline analyze results/ledger_budget results/ledger_deadline
# Collect an independent repetition in a fresh directory, using the archived calibration.
PYTHONPATH=src:. python -m experiments.ledger_budget.deadline collect results/ledger_budget /tmp/egare-new-deadline --workers 4
PYTHONPATH=src:. python -m experiments.ledger_budget.deadline analyze results/ledger_budget /tmp/egare-new-deadline
```
