"""Finite-mechanism SAM benchmark with an exact, separate evaluation oracle.

This is a simulation of attack trials, fault trials and maintenance tasks. It
does not execute a banking application or estimate real deployment outcomes.
The analytic oracle and event simulator implement the same declared model by
different computations: weighted probabilities versus sampled Boolean events.
Schedulers receive only ``public_candidates`` and ``public_evidence``. Every
sample is one bounded baseline/candidate contrast for all three objectives.
Shared random numbers pair the two configurations; they are not extra data.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import product
import math
import random
from typing import Any

from .maintainability_reference import reference_change_counts

METRICS = ("security", "availability", "maintainability")
NOTICE = ("Controlled stochastic simulation with analytic ground truth. "
          "No runtime financial-system measurements or cross-system efficacy "
          "claims are represented by these data.")
_ACTION_NAMES = ("segmentation", "identity", "replicas", "readiness", "cache", "split")


def _seed(seed: int, label: str) -> int:
    return int.from_bytes(sha256(f"{seed}:{label}".encode()).digest()[:16], "big")


@dataclass(frozen=True)
class Configuration:
    segmentation: int = 0
    identity: int = 0
    replicas: int = 1
    readiness: int = 0
    cache: int = 0
    split: int = 0

    def __post_init__(self) -> None:
        for name in ("segmentation", "identity", "readiness", "cache", "split"):
            if getattr(self, name) not in (0, 1):
                raise ValueError(f"{name} must be 0 or 1")
        if self.replicas not in (1, 2, 3):
            raise ValueError("replicas must be 1, 2 or 3")


@dataclass(frozen=True)
class Mechanism:
    attack_weights: tuple[float, float, float]
    exploit_probabilities: tuple[float, float, float]
    segmentation_efficacy: float
    identity_efficacy: float
    cache_bypass: float
    common_failure: float
    replica_failure: float
    route_failure: float
    ready_route_failure: float
    database_failure: float
    cache_hit: float
    legitimate_block: float
    identity_failure: float
    split_link_failure: float
    change_weights: tuple[float, float, float, float]
    correlation: float


@dataclass(frozen=True)
class BenchmarkInstance:
    instance_id: str
    public_candidates: tuple[dict[str, Any], ...]
    public_evidence: tuple[dict[str, Any], ...]
    metadata: dict[str, Any]
    oracle: "EvaluationOracle"

    def public_specification(self) -> dict[str, Any]:
        """A fresh JSON-safe specification containing no numerical truth."""
        return {
            "instance_id": self.instance_id,
            "candidates": [dict(x, configuration=dict(x["configuration"]),
                                required_evidence=list(x["required_evidence"]))
                           for x in self.public_candidates],
            "evidence": [dict(x) for x in self.public_evidence],
            "metadata": dict(self.metadata),
        }


def _choose(u: float, probabilities: tuple[float, ...]) -> int:
    total = 0.0
    for index, p in enumerate(probabilities):
        total += p
        if u < total:
            return index
    return len(probabilities) - 1  # floating-point sum at one


def _change_count(c: Configuration, task: int) -> int:
    """Reachability in a declared change-propagation graph plus config edits.

    Nodes 0..6 are frontend, account API, ledger API, shared schema, shared
    configuration, reporting and observability. A split removes the shared
    schema/configuration coupling; edges describe change propagation, not
    request calls. Added controls incur explicit configuration touches.
    """
    edges = ({0: (1, 2), 1: (3, 4), 2: (3, 4, 5), 3: (1, 2, 5),
              4: (0, 1, 2, 5, 6), 5: (), 6: ()}
             if not c.split else
             {0: (1,), 1: (), 2: (5,), 3: (2,),
              4: (6,), 5: (), 6: ()})
    roots = (3, 4, 2, 0)
    seen, todo = set(), [roots[task]]
    while todo:
        node = todo.pop()
        if node not in seen:
            seen.add(node)
            todo.extend(edges[node])
    # A fixed twelve-artifact denominator applies to all configurations.
    extra = (c.segmentation if task in (0, 1) else 0)
    extra += c.identity if task in (1, 3) else 0
    extra += c.cache if task in (0, 2) else 0
    extra += int(c.replicas > 1) if task == 1 else 0
    extra += c.readiness if task == 1 else 0
    return len(seen) + extra


def analytic_scores(c: Configuration, m: Mechanism) -> tuple[float, float, float]:
    """Exact expectation by probability algebra and finite task enumeration."""
    attack = 0.0
    for attack_type, (weight, exploit) in enumerate(zip(m.attack_weights, m.exploit_probabilities)):
        segment_survival = 1.0 - c.segmentation * m.segmentation_efficacy if attack_type < 2 else 1.0
        identity_survival = 1.0 - c.identity * m.identity_efficacy if attack_type != 1 else 1.0
        attack += weight * exploit * segment_survival * identity_survival
    attack = 1.0 - (1.0 - attack) * (1.0 - c.cache * m.cache_bypass)
    security = 1.0 - attack
    route = m.ready_route_failure if c.readiness else m.route_failure
    storage = 1.0 - m.database_failure * (1.0 - c.cache * m.cache_hit)
    availability = ((1.0 - m.common_failure) * (1.0 - m.replica_failure ** c.replicas)
                    * (1.0 - route) * storage * (1.0 - c.segmentation * m.legitimate_block)
                    * (1.0 - c.identity * m.identity_failure)
                    * (1.0 - c.split * m.split_link_failure))
    # Independently enumerated reference counts: do not reuse the event-side
    # graph traversal, or a traversal defect would corrupt observation and truth.
    counts = reference_change_counts(**asdict(c))
    maintainability = sum(w * (1.0 - counts[task] / 12.0)
                          for task, w in enumerate(m.change_weights))
    return security, availability, maintainability


def _event(c: Configuration, m: Mechanism, s: list[float], a: list[float],
           v: list[float]) -> tuple[float, float, float]:
    """One simulated event triple; no analytic mean enters this calculation."""
    attack_type = _choose(s[0], m.attack_weights)
    unauthorized = s[1] < m.exploit_probabilities[attack_type]
    if c.segmentation and attack_type < 2 and s[2] < m.segmentation_efficacy:
        unauthorized = False
    if c.identity and attack_type != 1 and s[3] < m.identity_efficacy:
        unauthorized = False
    if c.cache and s[4] < m.cache_bypass:
        unauthorized = True
    available = a[0] >= m.common_failure
    available = available and any(a[i + 1] >= m.replica_failure for i in range(c.replicas))
    route_failure = m.ready_route_failure if c.readiness else m.route_failure
    available = available and a[4] >= route_failure
    available = available and (a[5] >= m.database_failure or (c.cache and a[6] < m.cache_hit))
    available = available and (not c.segmentation or a[7] >= m.legitimate_block)
    available = available and (not c.identity or a[8] >= m.identity_failure)
    available = available and (not c.split or a[9] >= m.split_link_failure)
    task = _choose(v[0], m.change_weights)
    return float(not unauthorized), float(bool(available)), 1.0 - _change_count(c, task) / 12.0


class EvaluationOracle:
    """Experiment/evaluation harness; do not supply this object to a scheduler."""

    def __init__(self, seed: int, mechanism: Mechanism,
                 configurations: dict[str, Configuration], evidence_truth: dict[str, str]):
        self._seed = seed
        self._mechanism = mechanism
        self._configurations = dict(configurations)
        self._truth = dict(evidence_truth)
        self._streams: dict[str, random.Random] = {}
        self._cache: dict[str, list[tuple[float, float, float]]] = {}
        self._baseline = Configuration()

    def exact_effect(self, candidate_id: str) -> tuple[float, float, float]:
        baseline = analytic_scores(self._baseline, self._mechanism)
        candidate = analytic_scores(self._configurations[candidate_id], self._mechanism)
        return tuple(x - y for x, y in zip(candidate, baseline))

    def exact_scores(self, candidate_id: str | None = None) -> tuple[float, float, float]:
        c = self._baseline if candidate_id is None else self._configurations[candidate_id]
        return analytic_scores(c, self._mechanism)

    def reveal(self, evidence_id: str) -> str:
        return self._truth[evidence_id]

    def sample(self, candidate_id: str, start: int, count: int) -> list[tuple[float, float, float]]:
        """Read a prefix-stable per-candidate stream of independent paired trials.

        Trial i is identical whichever policy asks for it and irrespective of
        block sizes or interleaving with other candidates. Each sample costs
        ``sample_cost``; blocks do not turn many events into one experiment.
        """
        if type(start) is not int or type(count) is not int or start < 0 or count < 0:
            raise ValueError("start and count must be nonnegative integers")
        c = self._configurations[candidate_id]
        cache = self._cache.setdefault(candidate_id, [])
        rng = self._streams.setdefault(candidate_id, random.Random(_seed(self._seed, candidate_id)))
        m = self._mechanism
        while len(cache) < start + count:
            common = [rng.random() for _ in range(10)]
            vectors = []
            for _ in range(3):
                shared = rng.random() < m.correlation
                independent = [rng.random() for _ in range(10)]
                vectors.append(common if shared else independent)
            before = _event(self._baseline, m, *vectors)
            after = _event(c, m, *vectors)
            cache.append(tuple(x - y for x, y in zip(after, before)))
        return list(cache[start:start + count])

    def truth_export(self) -> dict[str, Any]:
        """Evaluation-only archive. Keep separate from scheduler inputs."""
        return {
            "mechanism": asdict(self._mechanism),
            "baseline_scores": dict(zip(METRICS, self.exact_scores())),
            "effects": {cid: dict(zip(METRICS, self.exact_effect(cid)))
                        for cid in self._configurations},
            "evidence_truth": dict(self._truth),
            "interpretation": NOTICE,
        }

    def acquired_stream_export(self) -> dict[str, list[tuple[float, float, float]]]:
        """Archive all generated prefix rows after policy execution.

        Evaluation/archive access only. Policies never receive this dictionary;
        a cached prefix is returned only through a charged ``sample`` action.
        """
        return {cid: list(rows) for cid, rows in sorted(self._cache.items())}


def _weights(rng: random.Random, n: int) -> tuple[float, ...]:
    values = [rng.uniform(0.5, 1.5) for _ in range(n)]
    total = sum(values)
    return tuple(v / total for v in values)


def make_instance(seed: int, candidate_count: int = 16, *, sharing: str = "high",
                  cost_mode: str = "heterogeneous", correlation: float = 0.5,
                  evidence_failure_probability: float = 0.12,
                  unknown_probability: float = 0.65) -> BenchmarkInstance:
    """Construct candidate and evidence catalogs without outcome-driven gating.

    The mechanism, candidate selection, costs, prerequisite incidence and
    prerequisite truths use independently seeded streams. Under ``none`` every
    evidence requirement is candidate-specific. Under ``high`` candidates that
    use the same action share its evidence item; four additional global checks
    provide baseline identity, test protocol, deployment and resource evidence.
    A false prerequisite only makes the candidate inadmissible; it does not
    change the simulated effect in order to manufacture a gate advantage.
    """
    if type(seed) is not int or type(candidate_count) is not int or not 1 <= candidate_count <= 95:
        raise ValueError("integer seed and candidate_count in [1,95] required")
    if sharing not in {"high", "none"} or cost_mode not in {"uniform", "heterogeneous"}:
        raise ValueError("unsupported sharing or cost mode")
    if any(not math.isfinite(p) or not 0 <= p <= 1 for p in
           (correlation, evidence_failure_probability, unknown_probability)):
        raise ValueError("probabilities must lie in [0,1]")
    rng = random.Random(_seed(seed, "mechanism"))
    mechanism = Mechanism(
        attack_weights=_weights(rng, 3),
        exploit_probabilities=tuple(rng.uniform(0.35, 0.80) for _ in range(3)),
        segmentation_efficacy=rng.uniform(0.35, 0.90),
        identity_efficacy=rng.uniform(0.35, 0.85),
        cache_bypass=rng.uniform(0.015, 0.18),
        common_failure=rng.uniform(0.01, 0.12),
        replica_failure=rng.uniform(0.20, 0.45),
        route_failure=rng.uniform(0.10, 0.30),
        ready_route_failure=rng.uniform(0.005, 0.04),
        database_failure=rng.uniform(0.08, 0.30),
        cache_hit=rng.uniform(0.4, 0.85),
        legitimate_block=rng.uniform(0.005, 0.12),
        identity_failure=rng.uniform(0.01, 0.15),
        split_link_failure=rng.uniform(0.01, 0.12),
        change_weights=_weights(rng, 4),
        correlation=correlation,
    )
    grid = [Configuration(*values) for values in product((0, 1), (0, 1),
            (1, 2, 3), (0, 1), (0, 1), (0, 1)) if values != (0, 0, 1, 0, 0, 0)]
    selection_rng = random.Random(_seed(seed, "candidate-selection"))
    selection_rng.shuffle(grid)
    configurations = {f"a{i:02d}": c for i, c in enumerate(grid[:candidate_count])}
    cost_rng = random.Random(_seed(seed, "costs"))
    truth_rng = random.Random(_seed(seed, "evidence-truth"))
    state_rng = random.Random(_seed(seed, "evidence-visibility"))
    candidates, evidence, evidence_truth = [], {}, {}
    for cid, c in configurations.items():
        # Global checks remain independent across candidates under zero sharing.
        requirement_names = ["baseline_identity", "paired_protocol", "deployment", "resources"]
        requirement_names += [name for name in _ACTION_NAMES
                              if (getattr(c, name) > 1 if name == "replicas" else getattr(c, name))]
        requirements = []
        for name in requirement_names:
            eid = name if sharing == "high" else f"{cid}:{name}"
            if eid not in evidence:
                # All global checks are valid in this generator, but their
                # evidence may be missing. Action checks may independently fail.
                truth = "FALSE" if name in _ACTION_NAMES and truth_rng.random() < evidence_failure_probability else "TRUE"
                evidence_truth[eid] = truth
                initial = "UNKNOWN" if state_rng.random() < unknown_probability else truth
                evidence[eid] = {"evidence_id": eid, "initial_state": initial,
                                 "cost": 1.0 if cost_mode == "uniform" else float(cost_rng.choice((8, 16, 32, 64)))}
            requirements.append(eid)
        candidates.append({
            "candidate_id": cid, "configuration": asdict(c),
            "required_evidence": requirements,
            "sample_cost": 1.0 if cost_mode == "uniform" else float(
                random.Random(_seed(seed, "measurement-cost:" + cid)).choice((1, 1, 2, 4))),
            "data_origin": "controlled_simulation",
        })
    metadata = {"seed": seed, "candidate_count": candidate_count,
                "sharing": sharing, "cost_mode": cost_mode,
                "correlation_parameter": correlation,
                "evidence_failure_probability": evidence_failure_probability,
                "unknown_probability": unknown_probability,
                "per_trial_bounds": {m: [-1.0, 1.0] for m in METRICS},
                "metrics": list(METRICS), "interpretation": NOTICE}
    return BenchmarkInstance(
        instance_id=f"sam-{seed}-{candidate_count}-{sharing}-{cost_mode}",
        public_candidates=tuple(candidates), public_evidence=tuple(evidence.values()),
        metadata=metadata, oracle=EvaluationOracle(seed, mechanism, configurations, evidence_truth))
