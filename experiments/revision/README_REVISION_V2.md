# Reviewer-response study: revision v2

This new study addresses allocation confounding and endpoint alignment in the
earlier studies. It preserves those archived studies and does not retune the
EGARE-CERT priority score or select seeds after observing their results.

## Frozen design

The design uses fresh mechanism seeds 3000–3029, 16 candidates with shared
predicates, probe-price multipliers 1, 16, and 64, and seven policies. Width
per cost and contraction per cost each appear both with and without the same
every-tenth-action fairness rule used by EGARE-CERT. Uniform allocation and
gates-first remain controls. All use the same bounded confidence sequences,
decision tolerances, candidate catalogs, and charged observation prefixes.

The score, batch size 64, alpha 0.05, n0=100, and per-objective noninferiority
and gain tolerances of 0.05 are unchanged. The design and source snapshots are
written before obtaining outcomes. This is a prospectively frozen response
to reviewer findings, not a publicly preregistered study. The timing pilot uses
only seed 2700 and is excluded from the scientific results.

The design contains 30 independent seed blocks, 90 price-conditioned
instances, and 630 policy runs. Price conditions and policies are paired;
they do not constitute independent architectures. All remain instances of
the declared finite simulation, not application measurements.

## Decision-aligned endpoints

The primary endpoints are **true-front recall** and **newly resolved candidate
fraction**. The latter subtracts the set of candidates already resolved by
common initial evidence. Budget zero is included explicitly.

The output also records the probability of any true-front certificate,
complete-front identification, empty-front closure separately, possible-front
reduction, and the decomposition into prerequisite exclusions, numerical
exclusions, dominance, and certified-front membership. A complete nonempty
front is counted only when both the lower and upper frontier sets equal the
true front; closing a truly empty front is a separate result.

Acceptable-candidate recall is secondary. A frontier-directed policy can
correctly stop before checking the prerequisite of an already dominated but
actually acceptable candidate. Complete acceptable-set recovery is therefore
not its stopping objective.

Cost to first frontier certificate and complete-front closure is recorded
at the first observed action achieving each event. Conditional means retain
their achieved-event denominator. Budget-restricted costs charge the budget
threshold to unreached events, avoiding a comparison based only on easier
successful instances. First-certificate costs exclude empty true fronts.

Descriptive continuous and paired-difference intervals use 2,000 bootstrap
resamples of seeds within a price condition. Binary rates use Wilson 95%
intervals, so zero observed successes do not produce a zero-width population
interval. No multiplicity-adjusted significance claim is made.

## Independent maintainability reference

The old sampler and expected maintainability shared a graph-count helper.
The current analytic expectation now uses independently enumerated affected
artifact sets and edit-incidence tables in `maintainability_reference.py`.
The sampled event still uses graph traversal. Explicit baseline/split fixtures,
all 96 configurations crossed with four tasks, and two mutation checks verify
that a defect in one path does not silently modify the other.

These checks validate implementation consistency of the declared model.
They do not establish that artifact reachability predicts developer effort.
Security and availability retain separate Boolean-event and probability
calculations. Historical frozen code and results remain unmodified.

## Strict evidence and complete raw observations

Current generators provide the context-and-definition binding on all initial
known predicates and every probe payload. The certification engine verifies
the producer-supplied binding. An old unbound attestation is not silently
reinterpreted as evidence for the new strict contract.

The study archives complete acquired paired-vector prefixes once per seed in
`raw/seed_*.json.gz`, plus exact indexed-row hashes on each event. The same
prefix may be used by different policies or prices, but each request is
charged and no policy receives another policy's data for free. Sharing a
generation cache does not change the observation law. Diagnostic elapsed
time per policy is not a fair runtime comparison.

`audit_revision_v2.py` reads the archived raw rows rather than regenerating
them with the simulator. It verifies compressed-file hashes, every indexed
sample block, bound probe payload, selected action, and checkpoint report.
It also checks the certificate semantics against archived analytic truth.
The audit is additional consistency evidence, not additional independent
empirical replications or validation of a real measurement instrument.

## Reproduction

From the project root, choose new output directories:

```bash
PYTHONPATH=src python -m pytest -q experiments/revision/test_maintainability_reference.py experiments/revision/test_revision_v2.py
PYTHONPATH=src python -m experiments.revision.run_revision_v2 --output results/revision_v2_reproduction --workers 4
PYTHONPATH=src python -m experiments.revision.audit_revision_v2 --study results/revision_v2_reproduction --output results/revision_v2_reproduction_audit --workers 4
PYTHONPATH=src python -m experiments.revision.report_revision_v2 --study results/revision_v2_reproduction
```

The stored design/source snapshot is at
`results/certification_revision_v2_20261201/code_snapshot/`. The snapshot
preserves the computational sources and package paths needed to repeat the
study. The figure/report program is a reporting-only addition and does not
alter the frozen study. Output code checks whether the computational source
hashes remain unchanged over execution.

The archived execution contains 199,688 after-action states, 630 initial
states, 2,520 reports, and 1,109,208 unique paired vectors. Raw replay checks
12,529,044 vector uses across policies and prices. These are repeated
observations/checks within 30 seed blocks, not independent sample sizes.

The retained results do not show an independent frontier benefit from
dependency pressure. At the highest predicate price, width with matched
fairness substantially improves over width alone; contraction with fairness
is competitive with the complete policy. No policy completes a nonempty
true front in the 26 applicable seed blocks at the largest budget. The
report retains these negative findings.

## Explicit historical replay

The current strict core intentionally rejects old initially known facts that
lack producer-supplied bindings. Do not add new bindings to historical files
or describe them as strict-contract evidence. To inspect the old study under
the contract actually used at the time, use the explicit legacy adapter:

```bash
PYTHONPATH=src python -m experiments.revision.replay_legacy_study --study results/certification_study --audit-source results/certification_audit/code_snapshot/audit_certificates.py --output results/legacy_main_replay --workers 4
PYTHONPATH=src python -m experiments.revision.replay_legacy_study --study results/certification_sensitivity --audit-source results/certification_sensitivity_audit/code_snapshot/audit_certificates.py --output results/legacy_secondary_replay --workers 4
```

This command verifies the frozen sampler/certifier hashes before loading
those archived versions and the archived semantic audit. It reproduces the
old reports without rewriting their attestations or claiming that they
satisfy the new contract. Its results are labeled historical legacy replay.
