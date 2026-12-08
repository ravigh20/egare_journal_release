"""Evidence-graph scheduling for anytime, partial Pareto certification.

This module implements a research algorithm, not an execution-safety controller.
Every listed experiment must be authorized and its reset/measurement protocol
verified before a session starts.  The Boolean atoms below are prerequisites for
the *recommendation claim*. An experiment with an unknown claim prerequisite
can therefore be sampled; a known-false claim prerequisite removes it.

The confidence boundary is the established normal-mixture Hoeffding boundary.
Each fixed stream must satisfy the bounded conditional-mean assumption in
its own history, and acquisitions must reveal prefixes of these streams.
The simultaneous all-prefix coverage event permits cross-stream dependence.
The allocation score is a dependency-pressure heuristic, not a value-of-
information estimator or a sample-complexity-optimal algorithm.
"""
from __future__ import annotations

from copy import deepcopy
import math
from typing import Mapping, Sequence

from .models import content_hash, finite_number, require_sha256, required_string


STRATEGIES = {"egare_cert", "uniform", "widest", "widest_fair", "gates_first",
              "no_blocker", "no_blocker_fair"}
FAIR_STRATEGIES = {"egare_cert", "widest_fair", "no_blocker_fair"}


def predicate_binding_hash(context_hash: str, definition: Mapping) -> str:
    """Identity of one explicitly defined predicate within a frozen context.

    Evidence producers must archive this binding with their attestation. The
    consumer compares that supplied identity with the declared predicate; it
    must not manufacture a new binding for an old, unbound observation.
    """
    context_hash = require_sha256(context_hash, "context_hash")
    if not isinstance(definition, Mapping) or not definition:
        raise ValueError("an explicit frozen atom definition is required")
    return content_hash({"context_hash": context_hash, "definition": definition})


def normal_mixture_radius(n: int, lower: float, upper: float,
                          error: float, n0: float = 100.0) -> float:
    """Two-sided Gaussian-mixture Hoeffding CS radius at stream sample n.

    For range R, sigma=R/2 and rho=sigma^2*n0.  Mixing the Hoeffding
    exponential supermartingale over a centered normal distribution yields
    radius sigma*sqrt((n+n0)*log((n+n0)/(n0*error^2)))/n.
    ``error`` is the per-stream, per-coordinate error allocation.
    """
    if type(n) is not int or n < 0:
        raise ValueError("n must be a nonnegative integer")
    a, b = finite_number(lower, "lower"), finite_number(upper, "upper")
    e, tuning = finite_number(error, "error"), finite_number(n0, "n0")
    if b <= a or not 0 < e < 1 or tuning <= 0:
        raise ValueError("valid bounds, error probability and positive n0 required")
    if not n:
        return b - a
    log_term = math.log1p(n / tuning) - 2.0 * math.log(e)
    return (b - a) / 2 * math.sqrt((n + tuning) * log_term) / n


def _positive(value, name):
    result = finite_number(value, name)
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def _unique_strings(items, name):
    if not isinstance(items, list):
        raise ValueError(f"{name} must be a list")
    result = [required_string(x, name) for x in items]
    if len(set(result)) != len(result):
        raise ValueError(f"{name} contains duplicates")
    return result


class CertificationState:
    """One frozen context, finite candidate set and common oriented objectives.

    Costs are abstract, predeclared units: a sample costs measurement_cost for
    each paired vector; an evidence probe costs its declared one-off cost.
    A context/graph/atom-definition change requires a new session.  This class
    requires explicit context-and-definition bindings on known initial facts
    and on every probe result. It accepts evidence digests as attestations;
    it does not authenticate an oracle.
    """

    def __init__(self, design: Mapping):
        self.design = deepcopy(dict(design))
        d = self.design
        self.context_hash = require_sha256(d.get("context_hash"), "context_hash")
        self.data_origin = d.get("data_origin", "unspecified")
        if self.data_origin not in {"synthetic", "measured", "unspecified"}:
            raise ValueError("data_origin must be synthetic, measured or unspecified")
        self.alpha = finite_number(d.get("alpha", .05), "alpha")
        if not 0 < self.alpha < 1:
            raise ValueError("alpha must be in (0,1)")
        self.n0 = _positive(d.get("n0", 100), "n0")
        self.batch_size = d.get("batch_size", 64)
        self.fairness_period = d.get("fairness_period", 10)
        for x, name in ((self.batch_size, "batch_size"),
                        (self.fairness_period, "fairness_period")):
            if type(x) is not int or x < 1:
                raise ValueError(f"{name} must be a positive integer")
        self.budget = _positive(d.get("budget"), "budget")
        bounds = d.get("bounds")
        if not isinstance(bounds, list) or not bounds:
            raise ValueError("nonempty objective bounds required")
        self.bounds = []
        for pair in bounds:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("bounds must be pairs")
            a, b = [finite_number(x, "bound") for x in pair]
            if a >= b:
                raise ValueError("strictly ordered objective bounds required")
            self.bounds.append((a, b))
        self.m = len(self.bounds)
        self.delta = self._margins(d.get("noninferiority", [.05] * self.m), "noninferiority")
        self.gamma = self._margins(d.get("gain", [.05] * self.m), "gain")
        atom_rows = d.get("atoms")
        candidate_rows = d.get("candidates")
        if not isinstance(atom_rows, list) or not isinstance(candidate_rows, list) or not candidate_rows:
            raise ValueError("atom list and nonempty candidate list required")
        self.atoms = {}
        binding_ids = {}
        for row in atom_rows:
            if not isinstance(row, Mapping):
                raise ValueError("atom must be an object")
            aid = required_string(row.get("atom_id"), "atom_id")
            if aid in self.atoms:
                raise ValueError("duplicate atom_id")
            if require_sha256(row.get("context_hash"), "atom.context_hash") != self.context_hash:
                raise ValueError("atom belongs to another context")
            definition = row.get("definition")
            expected_binding = predicate_binding_hash(self.context_hash, definition)
            if expected_binding in binding_ids:
                raise ValueError(f"predicate {aid!r} aliases {binding_ids[expected_binding]!r}; "
                                 "reference one atom_id per definition and context")
            binding_ids[expected_binding] = aid
            value = row.get("initial_value")
            if value is not None and type(value) is not bool:
                raise ValueError("atom value must be Boolean or unknown")
            evidence_hash = row.get("evidence_hash")
            supplied_binding = row.get("binding_hash")
            if value is not None:
                require_sha256(evidence_hash, "initial evidence_hash")
                require_sha256(supplied_binding, "initial binding_hash")
            if supplied_binding is not None:
                require_sha256(supplied_binding, "atom.binding_hash")
                if supplied_binding != expected_binding:
                    raise ValueError("initial evidence predicate definition or context changed")
            self.atoms[aid] = {
                "cost": _positive(row.get("cost"), "atom.cost"),
                "definition": deepcopy(dict(definition)),
                "binding_hash": expected_binding,
                "value": value, "status": "observed" if value is not None else "unknown",
                "attempted": value is not None, "evidence_hash": evidence_hash,
            }
        self.candidates = {}
        for row in candidate_rows:
            if not isinstance(row, Mapping):
                raise ValueError("candidate must be an object")
            cid = required_string(row.get("candidate_id"), "candidate_id")
            if cid in self.candidates:
                raise ValueError("duplicate candidate_id")
            requirements = _unique_strings(row.get("required_atoms", []), "required_atoms")
            if not set(requirements) <= set(self.atoms):
                raise ValueError("candidate refers to an undefined evidence atom")
            if row.get("execution_verified") is not True:
                raise ValueError("experiment authorization/reset must be verified before this session")
            self.candidates[cid] = {
                "required_atoms": requirements,
                "measurement_cost": _positive(row.get("measurement_cost"), "measurement_cost"),
                "graph_hash": require_sha256(row.get("graph_hash"), "graph_hash"),
                "execution_verified": True,
            }
        self.ids = sorted(self.candidates)
        self.error_per_coordinate = self.alpha / (len(self.ids) * self.m)
        self.design_hash = content_hash(self.design)
        self.counts = dict.fromkeys(self.ids, 0)
        self.sums = {cid: [0.] * self.m for cid in self.ids}
        self.intervals = {cid: [list(pair) for pair in self.bounds] for cid in self.ids}
        self.spent = 0.
        self.events = []
        self.last_selected = {}
        self.used_raw_hashes = set()
        self.inconsistent = False
        self._radius_cache = {}

    def _margins(self, values, name):
        if not isinstance(values, list) or len(values) != self.m:
            raise ValueError(f"{name} must match objective count")
        result = [finite_number(x, name) for x in values]
        if any(x < 0 for x in result):
            raise ValueError(f"{name} must be nonnegative")
        return result

    def _radii(self, n):
        if n not in self._radius_cache:
            self._radius_cache[n] = [normal_mixture_radius(
                n, a, b, self.error_per_coordinate, self.n0) for a, b in self.bounds]
        return self._radius_cache[n]

    def _gates(self, cid):
        values = [self.atoms[q]["value"] for q in self.candidates[cid]["required_atoms"]]
        return False if any(v is False for v in values) else (True if all(v is True for v in values) else None)

    def _snapshot(self):
        if self.inconsistent:
            return {"certified_acceptable": [], "possible_acceptable": self.ids[:],
                    "certified_front": [], "possible_front": self.ids[:],
                    "dominated": [], "excluded": [], "unresolved": self.ids[:],
                    "witnesses": {}, "dominance_chains": {}, "inconsistent": True}
        lower = {i: [v[0] for v in self.intervals[i]] for i in self.ids}
        upper = {i: [v[1] for v in self.intervals[i]] for i in self.ids}
        fminus, fplus, excluded, witnesses = [], [], [], {}
        for i in self.ids:
            gate = self._gates(i)
            if gate is False:
                excluded.append(i)
                witnesses[i] = {"kind": "false_prerequisite", "atoms": [
                    q for q in self.candidates[i]["required_atoms"] if self.atoms[q]["value"] is False]}
            elif any(upper[i][m] < -self.delta[m] for m in range(self.m)):
                excluded.append(i)
                witnesses[i] = {"kind": "noninferiority_failure", "coordinates": [
                    m for m in range(self.m) if upper[i][m] < -self.delta[m]]}
            elif all(upper[i][m] <= self.gamma[m] for m in range(self.m)):
                excluded.append(i)
                witnesses[i] = {"kind": "no_useful_gain"}
            else:
                fplus.append(i)
                if gate is True and all(lower[i][m] >= -self.delta[m] for m in range(self.m)) and any(
                        lower[i][m] > self.gamma[m] for m in range(self.m)):
                    fminus.append(i)
        # If i is acceptable, its unresolved conjuncts must all be true.
        # Interval dominance transfers both monotone numerical requirements;
        # the remaining implication concerns j's unresolved conjuncts.
        unknown = {i: {q for q in self.candidates[i]["required_atoms"]
                       if self.atoms[q]["value"] is None} for i in fplus}
        fminus_set = set(fminus)
        witness_order = fminus + [j for j in fplus if j not in fminus_set]
        dominated = []
        for i in fplus:
            for j in witness_order:
                if j == i or not unknown[j].issubset(unknown[i]):
                    continue
                if all(lo >= hi for lo, hi in zip(lower[j], upper[i])) and any(
                        lo > hi for lo, hi in zip(lower[j], upper[i])):
                    dominated.append(i)
                    witnesses[i] = {
                        "kind": "dominance" if j in fminus_set else "conditional_dominance",
                        "dominator": j,
                        "dominator_required_if_candidate_acceptable": [
                            q for q in self.candidates[j]["required_atoms"] if q in unknown[j]],
                        "lower_dominator": lower[j][:], "upper_candidate": upper[i][:],
                    }
                    break
        dominated_set = set(dominated)
        pplus = [i for i in fplus if i not in dominated_set]
        pplus_set = set(pplus)
        # If a discarded competitor is truly acceptable, every successor in
        # its chain is truly acceptable, including its possible-front terminal.
        dominance_chains = {}
        for i in dominated:
            chain = [i]
            seen = {i}
            while chain[-1] in dominated_set:
                nxt = witnesses[chain[-1]]["dominator"]
                if nxt in seen:
                    raise RuntimeError("cyclic interval dominance is inconsistent")
                chain.append(nxt)
                seen.add(nxt)
            dominance_chains[i] = chain
        pminus = [i for i in fminus if i in pplus_set and all(
            any(lower[i][m] > upper[j][m] for m in range(self.m)) for j in pplus if j != i)]
        pminus_set = set(pminus)
        for i in pminus:
            witnesses[i] = {"kind": "front", "separating_coordinates": {
                j: next(m for m in range(self.m) if lower[i][m] > upper[j][m])
                for j in pplus if j != i}}
        return {"certified_acceptable": fminus, "possible_acceptable": fplus,
                "certified_front": pminus, "possible_front": pplus,
                "dominated": dominated, "excluded": excluded,
                "unresolved": [i for i in pplus if i not in pminus_set],
                "witnesses": witnesses, "dominance_chains": dominance_chains,
                "inconsistent": False}

    def _clauses(self, snapshot):
        """Proof-obstruction clauses, each with eligible dependency action keys.

        Probe dependencies are included through prerequisite closure.  Thus a
        shared atom is represented once while influencing several obligations.
        This is scheduling pressure, not a claim that a probe resolves every
        incident clause regardless of its outcome.
        """
        clauses = []
        for i in snapshot["unresolved"]:
            unknown = {"probe:" + q for q in self.candidates[i]["required_atoms"]
                       if self.atoms[q]["value"] is None and not self.atoms[q]["attempted"]}
            if unknown:
                clauses.append(("gate:" + i, unknown))
            for m, (lo, hi) in enumerate(self.intervals[i]):
                if lo < -self.delta[m] <= hi:
                    clauses.append((f"noninferiority:{i}:{m}", {"sample:" + i} | unknown))
            if not any(v[0] > self.gamma[m] for m, v in enumerate(self.intervals[i])):
                clauses.append(("gain:" + i, {"sample:" + i} | unknown))
            for j in snapshot["possible_front"]:
                if j == i or any(self.intervals[i][m][0] > self.intervals[j][m][1]
                                 for m in range(self.m)):
                    continue
                j_unknown = {"probe:" + q for q in self.candidates[j]["required_atoms"]
                             if self.atoms[q]["value"] is None and not self.atoms[q]["attempted"]}
                clauses.append((f"competitor:{i}:{j}", {"sample:" + i, "sample:" + j} | unknown | j_unknown))
        return clauses

    def choose_action(self, strategy="egare_cert"):
        if strategy not in STRATEGIES:
            raise ValueError("unknown allocation strategy")
        snap = self._snapshot()
        if self.inconsistent or not snap["unresolved"]:
            return None
        clauses = self._clauses(snap)
        pressure = {}
        for _, dependencies in clauses:
            for key in dependencies:
                pressure[key] = pressure.get(key, 0.) + 1. / len(dependencies)
        remaining = max(0., self.budget - self.spent)
        actions = []
        for key, weight in pressure.items():
            kind, name = key.split(":", 1)
            if kind == "probe":
                atom = self.atoms[name]
                if atom["attempted"] or atom["value"] is not None:
                    continue
                cost, contraction, width = atom["cost"], 1., 1.
                action = {"kind": kind, "atom_id": name}
            else:
                if self._gates(name) is False:
                    continue
                unit_cost = self.candidates[name]["measurement_cost"]
                count = min(self.batch_size, math.floor((remaining + 1e-10) / unit_cost))
                if count < 1:
                    continue
                cost = count * unit_cost
                n = self.counts[name]
                contraction = 1. if n == 0 else max(0., 1. - self._radii(n + count)[0] / self._radii(n)[0])
                width = max((v[1] - v[0]) / (self.bounds[m][1] - self.bounds[m][0])
                            for m, v in enumerate(self.intervals[name]))
                action = {"kind": kind, "candidate_id": name, "count": count,
                          "sample_start": n}
            if cost > remaining + 1e-10:
                continue
            action.update(key=key, cost=cost, pressure=weight,
                          contraction=contraction, width=width,
                          score=weight * contraction / cost)
            actions.append(action)
        if not actions:
            return None
        # Explicit matched controls isolate the scoring rule from fairness.
        # Legacy widest/no_blocker remain unchanged and have no override.
        fair = strategy in FAIR_STRATEGIES and (len(self.events) + 1) % self.fairness_period == 0
        if strategy == "uniform" or fair:
            selected = min(actions, key=lambda a: (self.last_selected.get(a["key"], -1), a["key"]))
        else:
            pool = actions
            if strategy == "gates_first" and any(a["kind"] == "probe" for a in actions):
                pool = [a for a in actions if a["kind"] == "probe"]
                selected = min(pool, key=lambda a: (a["cost"], a["key"]))
            else:
                if strategy in {"widest", "widest_fair", "gates_first"}:
                    for a in pool:
                        a["score"] = a["width"] / a["cost"]
                elif strategy in {"no_blocker", "no_blocker_fair"}:
                    for a in pool:
                        a["score"] = a["contraction"] / a["cost"]
                selected = min(pool, key=lambda a: (-a["score"], a["key"]))
        selected = dict(selected)
        selected["fairness_override"] = fair
        return selected

    def _binding(self, context_hash):
        if require_sha256(context_hash, "context_hash") != self.context_hash:
            raise ValueError("context changed; start a new certification session")

    def _charge(self, cost):
        if self.spent + cost > self.budget + 1e-8:
            raise ValueError("action exceeds remaining budget")
        self.spent += cost

    def observe_probe(self, atom_id: str, value: bool | None, evidence_hash: str,
                      context_hash: str, status="observed", binding_hash=None):
        self._binding(context_hash)
        require_sha256(evidence_hash, "evidence_hash")
        if atom_id not in self.atoms:
            raise ValueError("unknown atom")
        atom = self.atoms[atom_id]
        # Unknown/conflicting results also consume a one-shot probe, so their
        # scope must be checked just as strictly as a Boolean attestation.
        require_sha256(binding_hash, "probe binding_hash")
        if binding_hash != atom["binding_hash"]:
            raise ValueError("evidence predicate definition changed")
        if atom["attempted"]:
            raise ValueError("a frozen predicate may be queried only once; restart for new evidence")
        if status not in {"observed", "unknown", "conflicting"}:
            raise ValueError("unsupported probe evidence status")
        if value is not None and type(value) is not bool:
            raise ValueError("probe value must be Boolean or unknown")
        if status == "observed" and type(value) is not bool:
            raise ValueError("observed probe must have a Boolean value")
        if status != "observed" and value is not None:
            raise ValueError("unknown/conflicting evidence cannot assert a value")
        self._charge(atom["cost"])
        atom.update(value=value, status=status, attempted=True, evidence_hash=evidence_hash)
        event = {"kind": "probe", "atom_id": atom_id, "value": value,
                 "status": status, "evidence_hash": evidence_hash,
                 "binding_hash": atom["binding_hash"], "cost": atom["cost"]}
        self.last_selected["probe:" + atom_id] = len(self.events)
        self.events.append(event)

    def observe(self, candidate_id: str, rows: Sequence[Sequence[float]], raw_hash: str,
                context_hash: str, graph_hash: str):
        self._binding(context_hash)
        require_sha256(raw_hash, "raw_hash")
        if candidate_id not in self.candidates:
            raise ValueError("unknown candidate")
        candidate = self.candidates[candidate_id]
        if graph_hash != candidate["graph_hash"]:
            raise ValueError("candidate graph changed; start a new session")
        if self._gates(candidate_id) is False:
            raise ValueError("known-false claim prerequisite removes this candidate")
        if raw_hash in self.used_raw_hashes:
            raise ValueError("raw observation batch already counted")
        if not isinstance(rows, (list, tuple)) or not rows:
            raise ValueError("nonempty observation batch required")
        decoded = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != self.m:
                raise ValueError("complete objective vector required")
            vector = [finite_number(x, "observation") for x in row]
            if any(not self.bounds[m][0] <= x <= self.bounds[m][1] for m, x in enumerate(vector)):
                raise ValueError("observation outside predeclared bounds; clipping is prohibited")
            decoded.append(vector)
        cost = len(decoded) * candidate["measurement_cost"]
        self._charge(cost)
        start = self.counts[candidate_id]
        for row in decoded:
            self.counts[candidate_id] += 1
            n = self.counts[candidate_id]
            radii = self._radii(n)
            for m, value in enumerate(row):
                self.sums[candidate_id][m] += value
                mean = self.sums[candidate_id][m] / n
                previous = self.intervals[candidate_id][m]
                previous[0] = max(previous[0], mean - radii[m])
                previous[1] = min(previous[1], mean + radii[m])
                if previous[0] > previous[1]:
                    self.inconsistent = True
        self.used_raw_hashes.add(raw_hash)
        self.last_selected["sample:" + candidate_id] = len(self.events)
        self.events.append({"kind": "sample", "candidate_id": candidate_id,
                            "sample_start": start, "count": len(decoded),
                            "raw_hash": raw_hash, "rows_hash": content_hash(decoded),
                            "graph_hash": graph_hash, "cost": cost})

    def _unresolved_evidence(self, snapshot):
        """Describe numerical and Boolean obstacles without treating a tie as proven."""
        if self.inconsistent:
            return {}
        diagnostics = {}
        for i in snapshot["unresolved"]:
            box = self.intervals[i]
            gates = [{"atom_id": q, "status": self.atoms[q]["status"],
                      "probe_available": not self.atoms[q]["attempted"]}
                     for q in self.candidates[i]["required_atoms"] if self.atoms[q]["value"] is None]
            floors = [{"coordinate": m, "interval": [lo, hi], "floor": -self.delta[m]}
                      for m, (lo, hi) in enumerate(box) if lo < -self.delta[m] <= hi]
            gains = []
            if all(lo <= self.gamma[m] for m, (lo, _) in enumerate(box)):
                gains = [{"coordinate": m, "interval": [lo, hi], "threshold": self.gamma[m]}
                         for m, (lo, hi) in enumerate(box) if hi > self.gamma[m]]
            rivals = {}
            for j in snapshot["possible_front"]:
                if j == i or any(own[0] > rival[1] for own, rival in zip(box, self.intervals[j])):
                    continue
                coordinates = [{"coordinate": m, "candidate": list(own), "rival": list(rival)}
                               for m, (own, rival) in enumerate(zip(box, self.intervals[j]))]
                rivals[j] = {
                    "coordinate_intervals": coordinates,
                    "rival_dominance_blocked_on": [x["coordinate"] for x in coordinates
                        if x["rival"][0] < x["candidate"][1]],
                    "rival_has_strict_dominance_coordinate": any(
                        x["rival"][0] > x["candidate"][1] for x in coordinates),
                    "rival_open_prerequisites": [q for q in self.candidates[j]["required_atoms"]
                                                 if self.atoms[q]["value"] is None],
                }
            diagnostics[i] = {"predicates": gates, "noninferiority": floors,
                              "useful_gain": gains, "competitors": rivals}
        return diagnostics

    def report(self):
        result = self._snapshot()
        result.update({"algorithm": "EGARE-CERT", "schema_version": "1.1",
                       "unresolved_evidence": self._unresolved_evidence(result),
                       "data_origin": self.data_origin, "usage": "research",
                       "design_hash": self.design_hash, "context_hash": self.context_hash,
                       "alpha": self.alpha, "error_per_coordinate": self.error_per_coordinate,
                       "spent": self.spent, "budget": self.budget,
                       "actions": len(self.events), "counts": dict(self.counts),
                       "intervals": deepcopy(self.intervals),
                       "means": {i: ([x / self.counts[i] for x in self.sums[i]] if self.counts[i] else None)
                                 for i in self.ids},
                       "evidence": deepcopy(self.atoms), "trace_hash": content_hash(self.events),
                       "identified": not result["unresolved"] and not self.inconsistent})
        if self.inconsistent:
            result["stopping_reason"] = "empty_confidence_intersection"
        elif result["identified"]:
            result["stopping_reason"] = "front_identified"
        elif self.choose_action() is not None:
            result["stopping_reason"] = "ongoing"
        elif not self._clauses(result):
            result["stopping_reason"] = "prerequisite_evidence_unavailable"
        elif self.budget - self.spent <= 1e-10:
            result["stopping_reason"] = "budget_exhausted"
        else:
            result["stopping_reason"] = "no_affordable_action"
        result["report_hash"] = content_hash(result)
        return result
