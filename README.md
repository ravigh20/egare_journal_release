# EGARE-CERT: Shared Evidence Acquisition for Partial Certification of Architecture Trade-offs

Release **0.4.0** extends the recovered EGARE graph engine with shared prerequisite acquisition, bounded paired Security–Availability–Maintainability observations, and partial acceptable/Pareto certificates. The release includes the IEEE Access research manuscript, editable figures, implementation, strict evidence replay, fresh controlled comparisons, a faithfully validated published comparator, and an executable controlled application case.

This visual edition presents the existing experiments through 13 main figures and two supplementary figures. It follows one decision from a shared prerequisite and a paired measurement through certification, policy comparison, and a measured ledger-service case. The evidence supports reuse of verified facts and partial decisions under a budget. The matched controls found no consistent additional frontier benefit from weighting actions by their unresolved dependencies. The manuscript is a preprint.

The [supplementary material](manuscript/EGARE_CERT_Supplementary_Material.pdf) accompanies the article. The [revision record](docs/SUBMISSION_REVISION.md) describes the final-evidence reporting check.

## Install and replay a current decision

Use Python 3.12 or later. From this directory:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[legacy,test,paper,comparison]'

python -m egare_empirical certification-replay \
  --design results/worked_example_strict_v2/design.json \
  --events results/worked_example_strict_v2/events.json \
  --raw-root results/worked_example_strict_v2 \
  --output results/worked_example_replayed.local.json
```

The deterministic illustration returns A and B as the certified frontier after the shared predicate excludes C and D. Its 80,000 constructed vectors illustrate certificate logic; they are not application measurements. Replay verifies archived bytes, origin, explicit predicate bindings, graph/context identity, and stream order. It launches no experiment. The bundled example replay was recorded with report schema 1.0. The current schema 1.1 reproduces its decision and evidence trace, with an additional unresolved-evidence field and a different report hash. Choose fresh output names when reproducing results.


## Reproduce the revised analyses

Run these commands from the installed release root. Use a fresh output directory for local analyses. The fixed-budget driver requires the historical study archives included in this package. The separate ledger README gives collection, raw-record validation, and replay commands.

```bash
python experiments/revision/run_fixed_caps.py --output /tmp/egare-fixed-12 --workers 4
python experiments/revision/audit_fixed_caps.py --study /tmp/egare-fixed-12 --output /tmp/egare-fixed-12/audit.json --workers 4
python -m experiments.implication_audit --output /tmp/egare-implication-12
python -m experiments.certificate_validation.audit --output /tmp/egare-grid-12.json
python -m pytest -q tests experiments
```

Normal CLI calls use report schema 1.1. Historical checks explicitly select a hash-verified reader for schema 1.0. Archived experimental timings depend on the collection environment. The paper reports charged and observed task durations separately. The [earlier release guide](docs/history/README_v0.3.md) documents the original experiments; its numerical reports remain available under their original paths.

See [figure sources and data](docs/VISUAL_EDITION.md), [source attribution](docs/SOURCE_ATTRIBUTION.md), and [prior EGARE provenance](prior_work/provenance.json).
