"""Reproduce the controlled EGARE-CERT benchmark and paired comparisons.

Run from the project root with PYTHONPATH=src:
  python -m experiments.revision.run_study --output results/certification_pilot --pilot
  python -m experiments.revision.run_study --output results/certification_study --workers 4

The main design is written before any main outcome is generated. Pilot seeds
are disjoint from main seeds. Every policy receives the same public inputs and
prefix-stable observation streams. Ground truth is passed only to evaluation.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import random
import statistics
import time
from typing import Any

from egare_empirical.certification import CertificationState, predicate_binding_hash
from .sam_simulator import BenchmarkInstance, METRICS, NOTICE, make_instance

METHODS = ("egare_cert", "uniform", "widest", "gates_first", "no_share")
METHOD_LABELS = {
    "egare_cert": "EGARE-CERT",
    "uniform": "Uniform certified allocation",
    "widest": "Width per cost",
    "gates_first": "Gates first, then width per cost",
    "no_share": "EGARE-CERT without shared evidence",
    "no_blocker": "EGARE-CERT without dependency pressure (same fairness)",
}


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    return sha256(canonical(value)).hexdigest()


def build_design(instance: BenchmarkInstance, budget: float, *, no_share: bool = False,
                 alpha: float = .05, batch_size: int = 64,
                 noninferiority: float = .05, gain: float = .05,
                 fairness_period: int = 10) -> tuple[dict[str, Any], dict[str, str]]:
    public = instance.public_specification()
    context_hash = digest({"instance": instance.instance_id, "protocol": "sam-finite-mechanism-v1"})
    lookup = {a["evidence_id"]: a for a in public["evidence"]}
    incidence = {a: sum(a in c["required_evidence"] for c in public["candidates"]) for a in lookup}
    atom_rows, candidate_rows, reveal_map = {}, [], {}
    for c in public["candidates"]:
        atom_ids = []
        for old in c["required_evidence"]:
            new = f"{c['candidate_id']}::{old}" if no_share and incidence[old] > 1 else old
            source = lookup[old]
            value = None if source["initial_state"] == "UNKNOWN" else source["initial_state"] == "TRUE"
            definition = {"predicate": old, "scope": instance.instance_id,
                          "protocol": "finite-mechanism-admissibility-v1"}
            if new != old:
                # The no-share control deliberately requires a separate
                # candidate-scoped attestation of the same simulated truth.
                definition["attestation_for_candidate"] = c["candidate_id"]
            binding = predicate_binding_hash(context_hash, definition)
            atom_rows[new] = {
                "atom_id": new, "cost": source["cost"], "context_hash": context_hash,
                "definition": definition, "binding_hash": binding,
                "initial_value": value,
                "evidence_hash": digest({"origin": "simulation", "atom": old, "value": value,
                                         "binding_hash": binding}) if value is not None else None,
            }
            reveal_map[new] = old
            atom_ids.append(new)
        candidate_rows.append({
            "candidate_id": c["candidate_id"], "required_atoms": atom_ids,
            "measurement_cost": c["sample_cost"],
            "graph_hash": digest({"origin": "configuration_simulation", "configuration": c["configuration"]}),
            "execution_verified": True,
        })
    return {
        "data_origin": "synthetic",
        "alpha": alpha, "n0": 100.0, "batch_size": batch_size,
        "fairness_period": fairness_period, "budget": budget,
        "bounds": [[-1., 1.]] * 3,
        "noninferiority": [noninferiority] * 3, "gain": [gain] * 3,
        "context_hash": context_hash, "candidates": candidate_rows,
        "atoms": list(atom_rows.values()),
    }, reveal_map


def truth_sets(instance: BenchmarkInstance, noninferiority: float, gain: float) -> dict[str, Any]:
    effects = {c["candidate_id"]: instance.oracle.exact_effect(c["candidate_id"])
               for c in instance.public_candidates}
    admissible = {c["candidate_id"] for c in instance.public_candidates
                  if all(instance.oracle.reveal(a) == "TRUE" for a in c["required_evidence"])}
    acceptable = {cid for cid in admissible if min(effects[cid]) >= -noninferiority
                  and max(effects[cid]) > gain}
    def dominates(a, b):
        return all(x >= y for x, y in zip(effects[a], effects[b])) and any(
            x > y for x, y in zip(effects[a], effects[b]))
    front = {cid for cid in acceptable if not any(dominates(other, cid)
             for other in acceptable if other != cid)}
    return {"effects": effects, "admissible": admissible,
            "acceptable": acceptable, "front": front}


def evaluate_report(report: dict[str, Any], truth: dict[str, Any],
                    *, cost_breakdown: dict[str, float]) -> dict[str, Any]:
    k = len(truth["effects"])
    accepted = set(report["certified_acceptable"])
    front = set(report["certified_front"])
    excluded = set(report["excluded"])
    dominated = set(report["dominated"])
    incorrect_accepted = accepted - truth["acceptable"]
    incorrect_front = front - truth["front"]
    incorrect_exclusion = excluded & truth["acceptable"]
    incorrect_dominance = dominated & truth["front"]
    confidence_failure = any(not lower <= truth["effects"][cid][m] <= upper
                             for cid, box in report["intervals"].items()
                             for m, (lower, upper) in enumerate(box))
    result = {
        "candidate_count": k,
        "true_admissible": len(truth["admissible"]),
        "true_acceptable": len(truth["acceptable"]), "true_front": len(truth["front"]),
        "certified_acceptable": len(accepted), "certified_front": len(front),
        "excluded": len(excluded), "dominated": len(dominated),
        "unresolved": len(report["unresolved"]), "possible_front": len(report["possible_front"]),
        "acceptable_recall": len(accepted & truth["acceptable"]) / len(truth["acceptable"]) if truth["acceptable"] else None,
        "front_recall": len(front & truth["front"]) / len(truth["front"]) if truth["front"] else None,
        "acceptable_precision": len(accepted & truth["acceptable"]) / len(accepted) if accepted else None,
        "front_precision": len(front & truth["front"]) / len(front) if front else None,
        "resolution_fraction": len(front | excluded | dominated) / k,
        "recommendation_fraction": len(accepted) / k,
        "candidate_reduction": 1.0 - len(report["possible_front"]) / k,
        "false_acceptable": len(incorrect_accepted), "false_front": len(incorrect_front),
        "false_exclusion": len(incorrect_exclusion), "false_dominance": len(incorrect_dominance),
        "any_false_certificate": bool(incorrect_accepted or incorrect_front or incorrect_exclusion or incorrect_dominance),
        "confidence_failure_at_checkpoint": confidence_failure,
        "mean_interval_width": sum(upper-lower for box in report["intervals"].values()
                                   for lower, upper in box) / (k * 3),
        "paired_samples": sum(report["counts"].values()), "spent": report["spent"],
        "actions": report["actions"], **cost_breakdown,
    }
    return result


def run_policy(instance: BenchmarkInstance, method: str, budgets: list[float], *,
               alpha: float = .05, batch_size: int = 64,
               noninferiority: float = .05, gain: float = .05,
               fairness_period: int = 10, keep_trace: bool = False,
               audit_all_actions: bool = False) -> dict[str, Any]:
    if method not in METHODS and method != "no_blocker":
        raise ValueError("unsupported method")
    thresholds = sorted(set(budgets))
    design, reveal_map = build_design(instance, thresholds[-1], no_share=method == "no_share",
                                     alpha=alpha, batch_size=batch_size,
                                     noninferiority=noninferiority, gain=gain,
                                     fairness_period=fairness_period)
    state = CertificationState(design)
    # Truth is used after action selection, exclusively to score public reports.
    truth = truth_sets(instance, noninferiority, gain)
    strategy = "egare_cert" if method == "no_share" else method
    snapshots, trace, cost_breakdown = [], [], {"sample_cost": 0., "evidence_cost": 0., "probes": 0}
    audit = {"audited_actions": 0, "false_certificate_actions": 0,
             "confidence_failure_actions": 0, "any_false_certificate": False,
             "any_confidence_failure": False}
    next_checkpoint = 0
    started = time.perf_counter()

    def capture(budget):
        report = state.report()
        snapshots.append({"requested_budget": budget, "report": report,
                          "metrics": evaluate_report(report, truth, cost_breakdown=dict(cost_breakdown)),
                          "action_audit": dict(audit) if audit_all_actions else None})

    while True:
        # This ablation changes dependency pressure only. Retain the proposed
        # method's fairness policy, which the generic no_blocker strategy does
        # not itself impose.
        fairness_override = (method == "no_blocker" and
                             (len(state.events) + 1) % fairness_period == 0)
        action = state.choose_action("uniform" if fairness_override else strategy)
        if action is not None and fairness_override:
            action["fairness_override"] = True
        if action is None:
            break
        while next_checkpoint < len(thresholds) and state.spent + action["cost"] > thresholds[next_checkpoint] + 1e-8:
            capture(thresholds[next_checkpoint])
            next_checkpoint += 1
        if action["kind"] == "probe":
            aid = action["atom_id"]
            value = instance.oracle.reveal(reveal_map[aid]) == "TRUE"
            raw = {"origin": "controlled_simulation", "instance": instance.instance_id,
                   "atom_id": aid, "underlying_atom": reveal_map[aid], "value": value,
                   "binding_hash": state.atoms[aid]["binding_hash"]}
            state.observe_probe(aid, value, digest(raw), state.context_hash,
                                binding_hash=state.atoms[aid]["binding_hash"])
            cost_breakdown["evidence_cost"] += action["cost"]
            cost_breakdown["probes"] += 1
            summary = {"value": value, "raw_hash": digest(raw)}
        else:
            cid, start, count = action["candidate_id"], action["sample_start"], action["count"]
            rows = instance.oracle.sample(cid, start, count)
            raw = {"origin": "controlled_simulation", "instance": instance.instance_id,
                   "candidate_id": cid, "sample_start": start, "samples": rows}
            state.observe(cid, rows, digest(raw), state.context_hash, state.candidates[cid]["graph_hash"])
            cost_breakdown["sample_cost"] += action["cost"]
            summary = {"raw_hash": digest(raw), "sum": [sum(x[m] for x in rows) for m in range(3)]}
        if audit_all_actions:
            snap = state._snapshot()
            snap.update(intervals=state.intervals, counts=state.counts,
                        spent=state.spent, actions=len(state.events))
            checked = evaluate_report(snap, truth, cost_breakdown=cost_breakdown)
            audit["audited_actions"] += 1
            audit["false_certificate_actions"] += int(checked["any_false_certificate"])
            audit["confidence_failure_actions"] += int(checked["confidence_failure_at_checkpoint"])
            audit["any_false_certificate"] |= checked["any_false_certificate"]
            audit["any_confidence_failure"] |= checked["confidence_failure_at_checkpoint"]
        if keep_trace:
            snap = state._snapshot()
            trace.append({"step": len(state.events), "spent": state.spent,
                          "action": action, "observation": summary,
                          "certified_acceptable": snap["certified_acceptable"],
                          "certified_front": snap["certified_front"],
                          "excluded": snap["excluded"], "possible_front": snap["possible_front"]})
    while next_checkpoint < len(thresholds):
        capture(thresholds[next_checkpoint])
        next_checkpoint += 1
    return {"method": method, "label": METHOD_LABELS.get(method, method),
            "design": design, "snapshots": snapshots, "trace": trace,
            "events": state.events, "action_audit": audit if audit_all_actions else None,
            "elapsed_seconds": time.perf_counter() - started}


def run_instance(task: dict[str, Any]) -> dict[str, Any]:
    instance = make_instance(task["seed"], task["candidate_count"],
                             sharing=task["sharing"], cost_mode=task["cost_mode"],
                             correlation=task["correlation"])
    results = [run_policy(instance, method, task["budgets"],
                          alpha=task["alpha"], batch_size=task["batch_size"],
                          noninferiority=task["noninferiority"], gain=task["gain"],
                          keep_trace=task.get("keep_trace", False)) for method in task["methods"]]
    return {"instance_id": instance.instance_id, "task": task,
            "public_specification": instance.public_specification(),
            "truth": instance.oracle.truth_export(), "results": results}


def _quantile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    q = (len(ordered)-1) * p
    low = int(q)
    high = min(low+1, len(ordered)-1)
    return ordered[low] + (q-low)*(ordered[high]-ordered[low])


def _bootstrap(values: list[float], seed: int, repetitions: int = 2000) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "ci_lower": None, "ci_upper": None}
    rng = random.Random(seed)
    means = [sum(rng.choice(values) for _ in values)/len(values) for _ in range(repetitions)]
    return {"n": len(values), "mean": statistics.fmean(values),
            "ci_lower": _quantile(means, .025), "ci_upper": _quantile(means, .975)}


def summarize(rows: list[dict[str, Any]], output: Path) -> dict[str, Any]:
    group_fields = ("candidate_count", "sharing", "cost_mode", "correlation", "requested_budget")
    if rows and "probe_cost_multiplier" in rows[0]:
        group_fields += ("probe_cost_multiplier",)
    metrics = ("acceptable_recall", "front_recall", "resolution_fraction", "recommendation_fraction",
               "candidate_reduction", "paired_samples", "evidence_cost", "spent")
    groups: dict[tuple, dict[str, dict[int, dict]]] = {}
    for row in rows:
        key = tuple(row[x] for x in group_fields)
        groups.setdefault(key, {}).setdefault(row["method"], {})[row["seed"]] = row
    aggregates, comparisons = [], []
    for key, method_rows in sorted(groups.items()):
        for method, seed_rows in sorted(method_rows.items()):
            item = dict(zip(group_fields, key)) | {"method": method, "instances": len(seed_rows)}
            for metric in metrics:
                values = [r[metric] for r in seed_rows.values() if r[metric] is not None]
                item[metric] = _bootstrap(values, 20261201)
            item["any_false_certificate_runs"] = sum(r["any_false_certificate"] for r in seed_rows.values())
            item["confidence_failure_runs"] = sum(r["confidence_failure_at_checkpoint"] for r in seed_rows.values())
            aggregates.append(item)
        proposed = method_rows.get("egare_cert", {})
        for method, seed_rows in sorted(method_rows.items()):
            if method == "egare_cert":
                continue
            item = dict(zip(group_fields, key)) | {"comparison": f"egare_cert-minus-{method}"}
            common = sorted(set(proposed) & set(seed_rows))
            for metric in ("acceptable_recall", "resolution_fraction", "recommendation_fraction", "evidence_cost"):
                differences = [proposed[s][metric]-seed_rows[s][metric] for s in common
                               if proposed[s][metric] is not None and seed_rows[s][metric] is not None]
                item[metric] = _bootstrap(differences, 20261202)
            comparisons.append(item)
    summary = {"aggregation_unit": "independently parameterized simulation instance (seed)",
               "uncertainty": "2000 paired instance-level bootstrap resamples; percentile 95% intervals",
               "multiple_comparisons": "descriptive intervals; no familywise significance or optimality claim",
               "recall_denominator": "instances with a nonempty analytic acceptable/front set; empty sets excluded and n retained",
               "budget_curve": "last completed action at or below each requested budget",
               "aggregates": aggregates, "paired_comparisons": comparisons, "interpretation": NOTICE}
    (output / "summary.json").write_bytes(canonical(summary) + b"\n")
    return summary


def study_design(pilot: bool, workers: int, batch_size: int, budget_override: float | None = None) -> dict[str, Any]:
    return {
        "study_id": "egare-cert-controlled-simulation-v1" + ("-pilot" if pilot else ""),
        "pilot": pilot, "seeds": list(range(5)) if pilot else list(range(1000, 1030)),
        "candidate_counts": [8, 16] if pilot else [8, 16, 32],
        "sharing": ["none", "high"], "cost_modes": ["heterogeneous"],
        "correlations": [.5], "budgets": [2000., 8000., 32000.] if budget_override is None else [budget_override],
        "methods": list(METHODS), "alpha": .05, "n0": 100.,
        "noninferiority": .05, "gain": .05, "batch_size": batch_size,
        "fairness_period": 10, "workers": workers,
        "metrics": list(METRICS), "interpretation": NOTICE,
        "primary_endpoints": ["acceptable_recall", "resolution_fraction"],
        "secondary_endpoints": ["front_recall", "candidate_reduction", "paired_samples", "evidence_cost"],
        "integrity_endpoints": ["any_false_certificate", "confidence_failure_at_checkpoint"],
        "safety_prerequisite": "The simulator is bounded and resettable; all executions are independently authorized before selection.",
        "scope_prerequisite": "Claim gates are independent of the outcome mechanism; false gates make a claim inadmissible without changing its simulated effect.",
        "code_sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in
                        (Path(__file__), Path(__file__).with_name("sam_simulator.py"),
                         Path(__file__).parents[2] / "src/egare_empirical/certification.py")},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--budget", type=float)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("positive workers required")
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "instances").mkdir()
    design = study_design(args.pilot, args.workers, args.batch_size, args.budget)
    # The design is persisted before the first task is executed.
    (args.output / "study_design.json").write_bytes(canonical(design) + b"\n")
    tasks = []
    for seed, k, sharing, cost_mode, correlation in product(design["seeds"], design["candidate_counts"],
                design["sharing"], design["cost_modes"], design["correlations"]):
        tasks.append({"seed": seed, "candidate_count": k, "sharing": sharing,
                      "cost_mode": cost_mode, "correlation": correlation,
                      **{key: design[key] for key in ("budgets", "methods", "alpha", "batch_size", "noninferiority", "gain")},
                      "keep_trace": seed == design["seeds"][0] and k == design["candidate_counts"][0] and sharing == "high"})
    rows = []
    completed = 0
    started = time.perf_counter()

    def consume(result):
        nonlocal completed
        name = f"seed_{result['task']['seed']}_k{result['task']['candidate_count']}_{result['task']['sharing']}_{result['task']['cost_mode']}_r{result['task']['correlation']}.json"
        (args.output / "instances" / name).write_bytes(canonical(result) + b"\n")
        for run in result["results"]:
            for snap in run["snapshots"]:
                row = {k: result["task"][k] for k in ("seed", "candidate_count", "sharing", "cost_mode", "correlation")}
                row.update(method=run["method"], requested_budget=snap["requested_budget"],
                           elapsed_seconds=run["elapsed_seconds"], **snap["metrics"])
                rows.append(row)
        completed += 1
        if completed % 5 == 0 or completed == len(tasks):
            print(f"Completed {completed}/{len(tasks)} simulation instances in {time.perf_counter()-started:.1f}s", flush=True)

    if args.workers == 1:
        for task in tasks:
            consume(run_instance(task))
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            futures = [executor.submit(run_instance, task) for task in tasks]
            for future in as_completed(futures):
                consume(future.result())
    rows.sort(key=lambda r: (r["candidate_count"], r["sharing"], r["cost_mode"], r["correlation"], r["seed"], r["method"], r["requested_budget"]))
    with (args.output / "metrics.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "metrics.json").write_bytes(canonical(rows) + b"\n")
    summary = summarize(rows, args.output)
    print(json.dumps({"output": str(args.output), "instances": len(tasks), "method_runs": len(tasks)*len(design["methods"]),
                      "budget_reports": len(rows), "elapsed_seconds": time.perf_counter()-started,
                      "false_certificate_reports": sum(r["any_false_certificate"] for r in rows)}, indent=2), flush=True)


if __name__ == "__main__":
    main()
