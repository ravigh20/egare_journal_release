# Published EGE-SR comparator on a common restricted problem

This is an independently implemented, fixed-stream-validated comparison with
**EGE-SR**, from Cyrille Kone, Emilie Kaufmann, and Laura Richert, *Bandit Pareto
Set Identification: the Fixed Budget Setting*, AISTATS 2024, PMLR 238:2548–2556.

- Paper: https://proceedings.mlr.press/v238/kone24a.html
- Author implementation: https://github.com/cyrille-kone/ege
- Pinned commit: `4acbd464ba114ced47ddf4df48fcbb29424cab8a`
- Reference entry: `main.ipynb`, code cell 4, function `ege_sr`, with `utils.py`.

No author code is vendored. `ege_sr.py` implements the published mathematical
quantities independently. The downloaded author repository is required only
for the reference-validation command. Its notebook and utility-file SHA-256
digests are recorded in `reference_validation.json`.

## Restricted scope and estimands

All eight candidates are known acceptable at the start. There are no Boolean
predicates, feasibility checks, unequal evaluation costs, architecture graphs,
or measured application effects in this experiment. Each observation is a
three-dimensional bounded reward vector costing one unit. This is the common
Pareto-identification special case that EGE-SR actually addresses; it does not
claim that EGE-SR solves the full EGARE shared-evidence problem.

The frozen design uses 30 independent seed blocks, 4000–4029. For each seed,
the 8×3 true means are independent Uniform(0.25, 0.85). Each coordinate is
`0.1 + 0.9 * Bernoulli((mean - 0.1) / 0.9)`. The support [0.1, 1] and margins
0.05 make every candidate acceptable even before sampling. Coordinates are
independent within this controlled distribution. The true continuous means
have no coordinate ties almost surely, so strict-all-coordinate and ordinary
Pareto definitions agree on the truth in this study. This does not remove
finite-sample empirical ties.

Each candidate has a separately seeded fixed stream. Policies and budgets use
the same prefix when they collect the same number of vectors. Budgets 2,000,
8,000, and 32,000 each start a fresh algorithm session; larger-budget EGE-SR
allocations are not obtained by truncating a single maximum-budget run. Seed
blocks, rather than checkpoints or sampled vectors, are the analysis units.

## Exact EGE-SR convention

For K candidates and budget T, let H = 1/2 + sum(1/i, i=2,...,K).
At elimination round r=1,...,K−1 each active arm reaches
`n_r = ceil((T-K)/(H*(K+1-r)))` total observations. Past observations are
retained. One arm is removed per round; any rounding residue is left unspent,
as in the reference implementation.

For active empirical vectors, define

- `M_ij = max_d(mean_i,d - mean_j,d)`;
- `g_i = max_{j != i} (-M_ij)`;
- `f_i = min_{j != i} min(M_ij, max(M_ji,0) + max(g_j,0))`.

The `g_j` index in the acceptance gap follows Lemma 1 and the authors' released
implementation. The displayed empirical formula in Section 3.1 appears to
print the i index at that position; the executable reference resolves the
convention used here. The rejection candidate maximizes g and the acceptance
candidate maximizes f. Reject when the two maximum gaps are equal; otherwise
take the larger. Within each maximum, choose the first active candidate in
index order. The remaining final arm is added to the accepted set.

The author's `utils.py` defines the global sentinel `inf = (1<<31)*1.0`.
The validation executes that exact namespace. Our vectorized formulas exclude
diagonals with mathematical infinities; these operations are equivalent to
the finite sentinel on the bounded reward/gap range used here. Finite equal
empirical vectors can be rejected, so the published terminal estimate is not
the ordinary empirical Pareto set in every tied case. The explicit tie case
in validation checks this behavior rather than silently replacing it.

## Validation against the author implementation

`validate_reference.py` executes the unmodified reference function with a
fixed-prefix sampler. `sys.settrace` passively records the removal decision at
each round and the function's return locals. It does not rewrite the algorithm,
alter a gap, or supply a different infinity sentinel. It compares:

1. Every sample request: candidate, starting index, and number of vectors.
2. Every round's active set, accept/reject choice, removed candidate, and counts.
3. Final sample counts, cumulative targets, accepted/rejected orders, and output.

The suite contains 30 random bounded-stream cases using seeds 5100–5109 at
the three study budgets, plus equal-vector ties, a one-dimensional ordered
case, an all-tradeoff case, and a small-budget case with zero-increment rounds.
The executed validation reports 34 matching cases, 226 matching rounds, and
1,085 matching sample calls. This is finite validation, not a universal proof
of implementation equivalence. The seeds are separate from the study seeds.

## Policy outputs and common confidence readout

Three policies are evaluated: EGE-SR, EGARE-CERT, and uniform allocation across
all candidates. Uniform allocation is an actual allocation control; it does
not use certificate-directed pruning. EGE-SR and uniform continue their fixed
allocations even if the passive confidence reader has enough evidence to stop.
EGARE-CERT retains its own defined stopping rule and may spend less than the
nominal budget. Actual costs are reported.

EGE-SR returns its published accepted set plus the final survivor. Uniform
returns the ordinary empirical Pareto set. For EGARE-CERT a secondary plug-in
set is computed from the final sampled means solely to make the terminal
estimation comparison explicit; it is not substituted for its certified output.
Exact-set accuracy of these estimates is reported separately from certificates.

Every acquired vector is also fed to the same `CertificationState` confidence
reader: alpha 0.05, n0=100, the same declared support, and the same margins.
For EGE-SR this reader is passive and never changes an allocation or removal.
The EGE calculations use full-round NumPy sums, matching the published
reference; splitting observations into confidence-reader blocks does not
change EGE's arithmetic. Passive-reader invariance is tested explicitly.

The certificate endpoints are certified-front recall, probability of obtaining
any front certificate, complete-front identification, cost at the first
observed certificate, and actual total cost. First-event costs are inspected
after blocks of at most 64 acquired vectors and are therefore measured at that
granularity. Conditional first-certificate costs are labeled with the number
of successful and censored sessions; failures are not assigned an invented
event cost. EGE's within-round collection visits one arm's complete allocation
before the next arm, following the reference notebook. Its first-certificate
cost therefore depends on this collection order and the nominal budget that
sets the first-round allocation. It is an order-specific descriptive diagnostic,
not an intrinsic anytime-efficiency guarantee for the published algorithm.
All confidence intervals and certificates are checked against the
known analytic means at checkpoints. Any observed coverage or certificate
failure is retained in the raw result rather than discarded.

## Reproduction

Run from the release root with its Python environment and `PYTHONPATH=src`.
Fetch the separately licensed author source outside the release:

```bash
git clone https://github.com/cyrille-kone/ege /path/to/ege_reference
git -C /path/to/ege_reference checkout 4acbd464ba114ced47ddf4df48fcbb29424cab8a
PYTHONPATH=src python -m experiments.published_comparison.validate_reference \
  --reference /path/to/ege_reference \
  --output results/published_comparison/reference_validation.json
PYTHONPATH=src python -m pytest -q experiments/published_comparison/test_comparison.py
PYTHONPATH=src python -m experiments.published_comparison.run \
  --output results/published_comparison
PYTHONPATH=src python -m experiments.published_comparison.audit \
  --reference /path/to/ege_reference \
  --output results/published_comparison
```

The runner refuses to overwrite a frozen/executed directory. To repeat the
study, use a new output directory and first write the reference-validation
record into that directory. Before generating any study seed, the runner
archives the design, timestamps its freeze, hashes and copies our relevant
source files, and records the reference-validation digest. It checks that
those sources did not change before producing the final summary.

Each seed has a compressed raw NPZ file containing the analytic means and
binary outcomes. Each policy/budget JSON records its raw-file hash, design,
all acquired prefix identities, checkpoint sets, final confidence report, and
terminal estimate. EGE-SR records every elimination round and empirical gap.
`summary.json` reports seed-block means and percentile bootstrap 95% intervals
from 10,000 resamples, plus paired EGARE-CERT-minus-comparator differences.
These intervals describe this small controlled seed distribution; they do not
establish application generalization or superiority on the full mixed-evidence
problem. Percentile intervals for all-zero or all-one binary observations can
collapse; they are not exact binomial uncertainty bounds and should be read
with their event counts. No outcomes are used for policy tuning or selecting
study budgets.

The post-study audit verifies each raw-file digest, reconstructs every acquired
prefix and confidence checkpoint, and reproduces all 270 final reports. It
also checks all 90 actual study EGE-SR runs against the same pinned author
function. `replay_audit.json` records these counts and source hashes. Replaying
an observation does not add another independent validation trial.
