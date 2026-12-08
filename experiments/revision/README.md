# Controlled SAM certification study

[Fixed-budget comparison](README_FIXED_BUDGET.md) documents separate policy initializations at 2,000, 8,000, and 32,000 units and their raw replay audit.

**Revision notice (2026-12-01).** The original main and secondary result
directories and their frozen source snapshots are retained unchanged. Current
generators now supply explicit predicate bindings and the maintainability oracle
uses a separate enumerated reference. The new fairness-factor study, complete
raw-row archive, and frontier-aligned endpoints are documented in
`README_REVISION_V2.md`. A historical replay must use its archived legacy
contract; a current strict replay must not silently rebind old attestations.

This study evaluates the finite-budget allocation algorithm in
`src/egare_empirical/certification.py`. It is a controlled stochastic
simulation with an exact evaluation oracle. It does not deploy a financial
application, estimate operational benefits, or establish transfer to a new
real-world software system.

## Reproduction

From the project root:

```bash
PYTHONPATH=src python -m pytest -q experiments/revision/test_simulator.py experiments/revision/test_runner.py
PYTHONPATH=src python -m experiments.revision.run_study --output results/certification_study_reproduction --workers 4
```

The output directory must not already exist. The runner writes the complete
study design and code digests before generating main outcomes. Pilot seeds
0–4 are disjoint from main seeds 1000–1029. The main design uses the published
normal-mixture confidence boundary, 64 paired samples per allocation block,
familywise error allocation 0.05, noninferiority margin 0.05 per objective,
minimum useful gain 0.05, and a fairness allocation every tenth action. Each
individual paired sample, rather than each block, incurs its declared cost.

All three modules use the Python standard library. The main EGARE package is
imported through `PYTHONPATH=src`; it has no additional runtime dependency for
this algorithm. Four worker processes improve execution time without changing
the streams or recorded decisions. Runtime fields are descriptive host
measurements and naturally differ between reproductions.

## Inputs exposed to a policy

`make_instance` constructs a public candidate catalog, public evidence catalog
and a separate oracle. A candidate exposes its six configuration choices,
fixed sample cost and required evidence identifiers. An evidence item exposes
its initial state, fixed probe cost and identity. Known true or false evidence
is a legitimate initial input; hidden evidence is returned only after a paid
probe. The scheduler never receives analytic means, hidden evidence truth or
the parameters used to produce outcomes.

All experiments in this simulator are authorized, bounded and resettable.
Unknown predicates concern the admissibility of a recommendation claim. They
are not execution-safety conditions. This permits a policy to measure an
otherwise safe candidate before acquiring every claim prerequisite. A known
false prerequisite removes the candidate from subsequent sampling and
recommendation. This assumption must be implemented independently before
using the algorithm on an application.

The candidate catalog is sampled without replacement from 95 nonbaseline
configurations: segmentation and identity controls are binary, replicas range
from one to three, and readiness routing, caching and service splitting are
binary. Candidate selection, mechanism parameters, evidence truth, evidence
visibility and costs use distinct deterministic random streams. The same seed
and candidate identifier have the same measurement cost across sharing
regimes. False prerequisites do not change the outcome mechanism. Therefore,
inadmissibility is not made artificially predictive of a harmful effect.

## Three outcome mechanisms

Each paired sample consists of one simulated attack trial, one simulated
request/fault trial and one sampled maintenance task. Scores are oriented so
that larger is better. A sample is the candidate score minus the baseline
score and lies in `[-1,1]` for every objective.

**Security.** An attack class is drawn from three predeclared probabilities.
The baseline exploit event has a class-specific probability. Segmentation
can block the first two classes; identity controls can block the first and
third. A cache creates an independent bypass event. The analytic security
score is one minus the resulting unauthorized-access probability. The event
simulator instead evaluates the individual Boolean exploit, control and
bypass events.

**Availability.** A request succeeds when there is no common outage, at least
one replica survives, routing succeeds, storage is available through the
database or an allowed cache hit, and each enabled control or link permits
the request. These independent within-objective components yield an exact
product expression. The event simulator tests the corresponding Boolean
events without calling the analytic expression. This is a finite reliability
model, not a queueing or latency model.

**Maintainability.** One of four task classes selects an initial artifact in
an explicit seven-node change-propagation graph. The number of reachable
artifacts determines the change burden. Service splitting removes declared
coupling edges; security controls, replication, readiness and caching add
explicit task-dependent configuration edits. The score is one minus the
number of changed artifacts divided by a fixed denominator of twelve. Exact
expectations sum over the four task classes. This is an artifact-count proxy,
not developer effort or a practitioner study.

Baseline and candidate use the same latent uniforms within a paired trial.
Across objectives, each objective chooses a common uniform vector with a
declared mixing probability; otherwise it uses its own vector. This parameter
is not a Pearson correlation coefficient. Uniform coordinates within each
vector remain independent, preserving the analytic marginal expectations.
Trials are independent over the per-candidate stream. The confidence bound
allows dependence among objective coordinates through a union error budget.

The analytic evaluator and event sampler perform distinct computations.
Tests compare event averages with analytic expectations, verify boundedness,
and verify that asking for a stream in different block sizes gives exactly
the same prefix. Every method sees the same per-candidate stream in the same
sample order; methods may decide how many observations to request.

## Comparison methods

| Method | Allocation rule | Certification rule |
| --- | --- | --- |
| EGARE-CERT | Dependency pressure times deterministic interval contraction, divided by cost, with fairness | Shared confidence-sequence certificates |
| Uniform | Least recently selected available action | Same certificates |
| Width per cost | Largest normalized current uncertainty divided by action cost | Same certificates |
| Gates first | Cheapest available predicate first, then width per cost | Same certificates |
| No shared evidence | EGARE-CERT with one paid copy of a shared predicate per candidate | Same certificates |

The no-sharing method is an ablation, not an independent published baseline.
It retains the original hidden truth, initial state and cost for each copy.
In the zero-sharing regime, its design and trajectory are identical to the
full algorithm; a regression test verifies this property. All allocation
rules use the same confidence construction and lower/upper candidate sets.
The experiment therefore isolates evidence allocation and reuse rather than
giving one policy a stronger statistical bound.

## Evaluation and uncertainty

The main grid has 30 independent mechanism seeds, three candidate counts
(8, 16, 32) and two evidence-sharing regimes. This yields 180 constructed
instances but only 30 independent seed blocks across the factorial settings.
Costs are heterogeneous in the main grid. Budget reports are retained at
2,000, 8,000 and 32,000 abstract cost units. A budget report is the last
completed action at or below its requested budget; unused remainder is
reported through the actual spent value.

The exact oracle computes the acceptable set from satisfied prerequisites,
noninferiority in all objectives and a useful gain in at least one. It then
computes the exact Pareto front within that set. Primary endpoints are
acceptable-set recall and resolved candidate fraction. Secondary endpoints
include front recall, reduction of the possible front, number of paired
samples and evidence cost. False acceptance, front membership, exclusion and
dominance certificates are checked separately. Confidence coverage is
checked at the reported budget checkpoints; the computational study does not
estimate a continuous-time failure probability from these checkpoints.

Intervals are 95% percentile bootstrap intervals from 2,000 instance-level
resamples within each factorial setting. Method differences resample paired
seed differences. Recall is undefined when its oracle denominator is empty;
those instances are excluded from that endpoint and the remaining sample
count is retained. The intervals are descriptive; no familywise significance
claim is made over the many displayed comparisons. Pooling all 180 instances
as independent would be incorrect.

Exact ties in an objective can prevent finite-sample dominance certification.
This is a real limitation of the specified exact-front problem. The study
retains unresolved candidates rather than silently replacing the problem
with approximate dominance or claiming ties from sample means.

## Output audit trail

`study_design.json` fixes parameters and code hashes. `instances/` stores each
public input, the separately labeled evaluation truth, exact algorithm
designs, action-event digests and budget reports. One example additionally
stores the stepwise allocation trace. `metrics.csv` and `metrics.json` contain
the complete endpoint table. `summary.json` contains stratified estimates and
paired comparisons.

Individual raw simulation rows can be reproduced exactly from the declared
generator, seed, candidate identifier and sample range. Each acquired block
has a digest of its complete indexed row content. Main-study output does not
duplicate every generated microevent in a second large raw-data file. This
choice provides deterministic replay, not independent validation that a real
measurement instrument was trustworthy.

## Secondary analysis after the main result

The main study revealed that width per cost and gates first were nearly
equivalent under its inexpensive-probe regime: a predicate cost at most 64
units, while a full 64-sample allocation cost at least 64. The secondary
analysis was motivated by this limitation. It preserves the algorithm and
freezes new cost/dependence factors before generating secondary outcomes.
It uses new seeds 2000–2029 rather than adjusting the algorithm against the
main outcomes.

```bash
PYTHONPATH=src python -m experiments.revision.run_sensitivity --output results/certification_sensitivity_reproduction --workers 4
```

The primary secondary grid fixes sixteen candidates and varies evidence
sharing and probe-cost multipliers 1, 16 and 64. Additional settings use
uniform costs and shared-randomness mixing probabilities zero and one.
There are 270 constructed instances from 30 new seed blocks. Six methods
include the earlier five and a no-dependency-pressure ablation. The latter
keeps the proposed method's every-tenth-action fairness rule so that it
changes only the pressure weighting. Each completed allocation action is
checked against the analytic oracle for false certificates and confidence
noncoverage. The complete secondary design is labeled as secondary, not
retrospectively presented as a preregistered primary experiment.

Exact main-study versions of the three computational source files are
preserved in `results/certification_study/code_snapshot/`, matching the
digests written before the main run. The current runner adds an optional
audit mode and the secondary ablation; these additions do not change the
main allocation policy. The later reviewer-response revision additionally
hardens predicate bindings and separates the maintainability reference, with
the original frozen files retained for historical replay. Per-method elapsed time includes
simulation prefix-cache generation and must not be used as a fair algorithm
runtime comparison. Shared streams and shared cache contents change data
generation cost while preserving every observed value.
