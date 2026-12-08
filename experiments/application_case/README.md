# Executable ledger application case

This case connects an actual EGARE graph to rendered executable artifacts,
local HTTP requests, SQLite ledger state, tested policy edits, scoped evidence
checks, and EGARE-CERT decisions. It is an **author-constructed laboratory
application**, not Bank of Anthos, a production bank, or an independently
selected external application. It addresses integration traceability; it does
not establish cross-application effectiveness.

## Reproduce

From the release root, with Python 3.12 and the legacy graph dependencies:

```bash
PYTHONPATH=src python -m unittest experiments.application_case.test_application -v
PYTHONPATH=src python -m experiments.application_case.run_case --output results/application_case_new_run
PYTHONPATH=src python -m experiments.application_case.audit_case results/application_case_new_run
```

The runner refuses a nonempty output directory. A new execution has different
wall-clock costs and may select a different acquisition sequence. The random
scenarios and candidate definitions are fixed by `protocol.json`; exact archived
decisions are reproduced by file replay rather than by expecting identical
timings on another computer.

All HTTP listeners bind to `127.0.0.1` on automatically assigned ports. The
application intentionally includes an insecure baseline and should remain a
disposable local test. No external network, cloud account, deployment cluster,
production credentials, or proprietary data is used.

## Architecture and intervention traceability

| Graph alternative | Rendered intervention | Runtime evidence | Intended tradeoff examined |
| --- | --- | --- | --- |
| Baseline | One worker, omitted owner authorization, three policy modules | Actual transfer requests and ledger rows | Deliberately permissive comparison |
| `auth` | Owner authorization; modern and legacy laboratory token formats accepted | Other-account requests denied without state changes | Security improvement with compatibility retained |
| `strict` | Owner authorization; legacy token format rejected | Legitimate legacy requests fail | Security improvement with an availability loss |
| `replicated` | Two HTTP workers, retry after primary 503 | Correct transfer through the second worker | Backend availability improvement; common store remains shared |
| `modular` | One shared policy module imported by three components | Concrete policy edits execute and pass component contracts | Fewer edited files for four predefined tasks |
| `combined` | Compatible owner authorization, two workers, shared policy module | All three measurement channels | Combined intervention in this small case |

`graphs/*.json` are validated `ArchitectureGraph` instances. The renderer reads
their explicit properties; it never consults graph scores. Every deployment has
`runtime.json`, executable policy modules, and an `intervention.diff` against the
baseline. Graph semantic hashes bind the candidates to the certification design.
`deployment_manifest.json` freezes every runtime and policy-module digest before
calibration; its own digest is included in the evidence context. A matching
runtime configuration alone cannot conceal a changed executable policy file.
Static EGARE findings remain in `static_audit.json` and are not numerical data.

## Measurements and independent checks

Each complete paired vector executes the same scenario on a reset baseline and
candidate. Execution order alternates. The three oriented differences are:

1. **Security:** a forbidden account transfer returns 403 and leaves the SQLite
   balances and transfer table unchanged. The oracle reads SQLite directly,
   rather than trusting the HTTP service's success flag.
2. **Availability:** a legitimate transfer returns 200, debits and credits the
   exact requested amount, preserves the total balance, and creates exactly one
   expected transfer record. Failures and transport errors remain failed
   observations. The workload includes no fault, a primary-worker 503, and a
   common-store 503. These are controlled service-response faults, not physical
   machine crashes.
3. **Maintainability:** execute an issuer, currency, minimum, or maximum policy
   change in a fresh artifact copy. Count the actually changed file hashes and
   execute all component policy modules against an independently specified
   expected result. A separate AST-based reference also checks the policy
   values. The score is `1 - changed_files / 3` if the contracts pass, otherwise
   zero. This is a narrow executable change-task measure, not developer time.

The actual transmitted request payloads, raw before/after ledger state,
statuses, task contracts, changed files,
artifact hashes, complete scores, differences, scenario, and elapsed time are
retained in every study trial. The oracles do not use static EGARE quality scores
or the scheduler's decisions. Negative tests reject a false HTTP success without
conservation, a 403 that nevertheless changes the ledger, a stale policy
component, and reuse of an attestation from an old application context.

Authorization uses actual HMAC-SHA256 signatures under an ephemeral trusted
laboratory issuer key, plus an account-ownership comparison. The protocol binds
the key's digest, not its secret. Attack requests include a valid other-account
token and a token whose principal was changed without a new signature. The
attacker model excludes host and issuer-key access. The two accepted token
formats are deliberately minimal laboratory formats, not an OIDC implementation.

## Costs and evidence

The protocol is saved before calibration. Calibration then measures complete
paired-vector times and three repetitions of each evidence checker. Medians
become positive frozen accounting costs in seconds. The acquisition design is
saved before collecting study and held-out vectors. Calibration observations
never enter a confidence sequence. Known static graph facts are common initial
inputs; their historical acquisition cost is not charged to the online budget.

Evidence checks have explicit meanings, protocol/source scope, costs, raw files,
and mandatory predicate-definition bindings. The shared checks cover graph
rendering, transaction conservation, owner checking, primary failover, and the
central-policy task contracts. Calibration checker results are not reused as
session attestations; the final scoped checks are executed and archived anew.

The budget uses the frozen calibration costs. It is **not** the measured total
wall time of an adaptive deployment. Actual collection time and each trial's
observed time are separately reported. A useful next external study would model
variable acquisition cost and collect system-specific verifier failure rates.

## Study and replay

The default frozen case has five alternatives, 24 calibration vectors per
alternative, 2,048 study vectors per alternative, and 256 separately seeded
held-out vectors per alternative. Numerical bounds are `[-1,1]`, the three
noninferiority tolerances and minimum gains are 0.05, and the per-session error
allocation is 0.05. These are illustrative laboratory decision tolerances.

EGARE-CERT, width per cost with matched fairness, and contraction per cost with
matched fairness replay the same measured per-candidate prefixes and evidence
files. This is **offline prefix replay**. The policy does not inspect future
observations. A finite recorded stream can be exhausted; every such occurrence
is reported explicitly rather than silently replenished or treated as success.

The held-out observations are descriptive external-to-the-acquisition-prefix
measurements. They are not an exact-mean oracle, and the case does not assign a
true Pareto front, count false certificates against noisy empirical means, or
claim an empirical validation of the nominal 95% guarantee from one application.
The soundness statement remains conditional on the fixed-context bounded-stream
and correct-predicate assumptions.

## Result files

| File or directory | Purpose |
| --- | --- |
| `protocol.json` | Frozen protocol, source hashes, environment, distributions, tolerances |
| `source_snapshot/` | Application and instrument source used to collect the run |
| `graphs/` and `deployments/` | Graphs, executable renderer output, intervention diffs |
| `deployment_manifest.json` | Precalibration runtime and executable-policy digests, bound into context |
| `calibration.json` | Real calibration observations and fixed costs |
| `design.json`, `static_audit.json` | Bound acquisition design and separate static graph findings |
| `corpus/`, `corpus_index.json` | Full raw measured paired trials and exact file digests |
| `heldout/` | Separately seeded observations unused by acquisition |
| `probes/` | Newly executed scoped predicate checks |
| `replays/` | Exact ingested slices, event-file references, verified reports |
| `summary.json` | Descriptive effect means, decisions, costs, exhaustion, limitations |
| `raw_measurement_audit.json` | Re-derived raw outcome arithmetic, artifact binding, and exact prefix replay checks |

This case is intentionally transparent and small. Broader validation still
requires independently selected systems, realistic fault modes and workloads,
application-specific verifier reliability, measured human maintenance work,
and stronger architecture diversity.
