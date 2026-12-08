"""Fresh, frozen fairness-factor study with frontier-aligned endpoints.

This reviewer-response experiment leaves the earlier studies untouched. It
does not retune the acquisition score. Source snapshots and the full design
are written before acquiring any new study outcomes. All policies see the
same candidate prefixes. Complete acquired rows are archived once per seed.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from dataclasses import replace
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import statistics
import time

from egare_empirical.certification import CertificationState
from .audit_certificates import semantic_errors
from .run_study import build_design, canonical, digest, evaluate_report, truth_sets, _bootstrap
from .sam_simulator import NOTICE, make_instance


METHODS = ("egare_cert", "uniform", "widest", "widest_fair", "gates_first",
           "no_blocker", "no_blocker_fair")
LABELS = {"egare_cert": "Pressure × contraction / cost + fairness",
          "uniform": "Least-recent uniform allocation",
          "widest": "Width / cost, no fairness",
          "widest_fair": "Width / cost + same fairness",
          "gates_first": "Gates first, then width / cost",
          "no_blocker": "Contraction / cost, no fairness",
          "no_blocker_fair": "Contraction / cost + same fairness"}
PAIRED_CONTRASTS = (("egare_cert", "no_blocker_fair", "pressure_with_fairness"),
                    ("widest_fair", "widest", "fairness_with_width"),
                    ("no_blocker_fair", "no_blocker", "fairness_with_contraction"),
                    ("egare_cert", "widest_fair", "priority_rule_with_matched_fairness"),
                    ("egare_cert", "gates_first", "complete_policy_vs_staged_verification"))
PRIMARY = ("front_recall", "incremental_resolution_fraction")
BINARY = ("any_true_front_certified", "complete_front_identified",
          "complete_nonempty_front_identified", "empty_front_identified")
CONTINUOUS = (*PRIMARY, "resolution_fraction", "initial_resolution_fraction",
              "unresolved_frontier_fraction", "incremental_possible_front_reduction",
              "acceptable_recall", "first_front_cost", "complete_front_cost",
              "first_front_restricted_cost", "complete_front_restricted_cost",
              "evidence_cost", "sample_cost", "spent", "paired_samples",
              "certified_front", "dominated", "excluded", "probes",
              "false_predicate_exclusions", "noninferiority_exclusions", "no_gain_exclusions")


def resolved_ids(report):
    return set(report["excluded"]) | set(report["dominated"]) | set(report["certified_front"])


def frontier_metrics(report, truth, *, costs, initial_report, requested_budget,
                     first_front_cost=None, complete_front_cost=None):
    """Score frontier decisions without rewarding known initial exclusions again.

    Acceptability remains secondary: a frontier policy may correctly decline
    to verify an already dominated candidate's unknown claim prerequisite.
    Empty-front instances are separate from missed nonempty frontiers.
    """
    result = evaluate_report(report, truth, cost_breakdown=dict(costs))
    k = len(truth["effects"])
    actual = set(truth["front"])
    certified = set(report["certified_front"])
    possible = set(report["possible_front"])
    closed = not report.get("inconsistent", False) and certified == possible
    complete = closed and certified == actual
    initial_resolved = resolved_ids(initial_report)
    new_resolved = resolved_ids(report) - initial_resolved
    first = first_front_cost if first_front_cost is not None and first_front_cost <= requested_budget else None
    completion = complete_front_cost if complete_front_cost is not None and complete_front_cost <= requested_budget else None
    witness_kinds = [report["witnesses"].get(cid, {}).get("kind") for cid in report["excluded"]]
    result.update(
        initial_resolution_fraction=len(initial_resolved) / k,
        incremental_resolution_fraction=len(new_resolved) / k,
        initial_possible_front=len(initial_report["possible_front"]),
        incremental_possible_front_reduction=(len(initial_report["possible_front"]) - len(possible)) / k,
        unresolved_frontier_fraction=len(possible - certified) / k,
        any_true_front_certified=int(bool(certified & actual)) if actual else None,
        complete_front_identified=int(complete),
        complete_nonempty_front_identified=int(complete) if actual else None,
        empty_front_identified=int(complete) if not actual else None,
        first_front_cost=first if actual else None,
        complete_front_cost=completion,
        # Budget-censoring includes failures to achieve the event, avoiding a
        # misleading average based only on the easiest successful instances.
        first_front_restricted_cost=(first if first is not None else requested_budget) if actual else None,
        complete_front_restricted_cost=completion if completion is not None else requested_budget,
        false_predicate_exclusions=witness_kinds.count("false_prerequisite"),
        noninferiority_exclusions=witness_kinds.count("noninferiority_failure"),
        no_gain_exclusions=witness_kinds.count("no_useful_gain"),
    )
    return result


def run_policy_v2(instance, method, budgets, *, alpha=.05, batch_size=64,
                  noninferiority=.05, gain=.05, fairness_period=10):
    if method not in METHODS:
        raise ValueError("unsupported revision-v2 method")
    thresholds = sorted(set(float(x) for x in budgets))
    if not thresholds or thresholds[0] < 0 or thresholds[-1] <= 0:
        raise ValueError("nonnegative checkpoints and a positive final budget required")
    design, reveal_map = build_design(instance, thresholds[-1], alpha=alpha,
        batch_size=batch_size, noninferiority=noninferiority, gain=gain,
        fairness_period=fairness_period)
    state = CertificationState(design)
    truth = truth_sets(instance, noninferiority, gain)
    archived_truth = instance.oracle.truth_export()
    initial_report = state.report()
    snapshots, selections, raw_probes = [], [], []
    costs = {"sample_cost": 0., "evidence_cost": 0., "probes": 0}
    first_front_cost = None
    complete_front_cost = 0. if not initial_report["unresolved"] else None
    audit = {"initial_states": 1, "action_states": 0, "failed_states": 0,
             "coverage_failed_states": 0, "semantic_failed_states": 0,
             "failure_examples": [], "fairness_actions": 0}
    initial_errors = semantic_errors(state._snapshot(), state.intervals, design, archived_truth)
    if initial_errors:
        raise AssertionError(f"invalid initial state: {initial_errors}")
    next_checkpoint = 0
    started = time.perf_counter()

    def capture(budget):
        report = state.report()
        metrics = frontier_metrics(report, truth, costs=costs, initial_report=initial_report,
            requested_budget=budget, first_front_cost=first_front_cost,
            complete_front_cost=complete_front_cost)
        snapshots.append({"requested_budget": budget, "report": report, "metrics": metrics})

    while True:
        # Each named core strategy fully specifies its fairness behavior. No
        # runner-side fairness wrapper is applied in this revision study.
        action = state.choose_action(method)
        if action is None:
            break
        while next_checkpoint < len(thresholds) and state.spent + action["cost"] > thresholds[next_checkpoint] + 1e-8:
            capture(thresholds[next_checkpoint])
            next_checkpoint += 1
        selections.append({"step": len(state.events) + 1, "key": action["key"],
                           "fairness_override": action["fairness_override"]})
        audit["fairness_actions"] += int(action["fairness_override"])
        if action["kind"] == "probe":
            aid = action["atom_id"]
            value = instance.oracle.reveal(reveal_map[aid]) == "TRUE"
            payload = {"origin": "controlled_simulation", "instance": instance.instance_id,
                "atom_id": aid, "underlying_atom": reveal_map[aid], "value": value,
                "binding_hash": state.atoms[aid]["binding_hash"]}
            state.observe_probe(aid, value, digest(payload), state.context_hash,
                                binding_hash=payload["binding_hash"])
            raw_probes.append(payload)
            costs["evidence_cost"] += action["cost"]
            costs["probes"] += 1
        else:
            cid, start, count = action["candidate_id"], action["sample_start"], action["count"]
            rows = instance.oracle.sample(cid, start, count)
            payload = {"origin": "controlled_simulation", "instance": instance.instance_id,
                       "candidate_id": cid, "sample_start": start, "samples": rows}
            state.observe(cid, rows, digest(payload), state.context_hash, state.candidates[cid]["graph_hash"])
            costs["sample_cost"] += action["cost"]
        snapshot = state._snapshot()
        if first_front_cost is None and snapshot["certified_front"]:
            first_front_cost = state.spent
        if complete_front_cost is None and not snapshot["unresolved"] and not snapshot.get("inconsistent", False):
            complete_front_cost = state.spent
        errors = semantic_errors(snapshot, state.intervals, design, archived_truth)
        audit["action_states"] += 1
        audit["failed_states"] += bool(errors)
        audit["coverage_failed_states"] += "confidence_coverage_failure" in errors
        audit["semantic_failed_states"] += bool(set(errors) - {"confidence_coverage_failure"})
        if errors and len(audit["failure_examples"]) < 10:
            audit["failure_examples"].append({"action": len(state.events), "errors": errors})
    while next_checkpoint < len(thresholds):
        capture(thresholds[next_checkpoint])
        next_checkpoint += 1
    return {"method": method, "label": LABELS[method], "design": design,
        "initial_report": initial_report, "snapshots": snapshots, "events": state.events,
        "selection_log": selections, "probe_payloads": raw_probes, "audit": audit,
        "elapsed_seconds_including_shared_cache": time.perf_counter() - started,
        "first_front_cost": first_front_cost, "complete_front_cost": complete_front_cost}


def run_seed(task):
    """One seed block; cached rows may be reused, never uncharged policy input."""
    base = make_instance(task["seed"], task["candidate_count"], sharing="high",
                         cost_mode="heterogeneous", correlation=.5)
    records = []
    for multiplier in task["probe_cost_multipliers"]:
        instance = replace(base,
            instance_id=base.instance_id + f"-revision-v2-probe{multiplier}",
            public_evidence=tuple(dict(e, cost=e["cost"] * multiplier) for e in base.public_evidence),
            metadata=dict(base.metadata, probe_cost_multiplier=multiplier,
                          study="revision-v2-frozen-fairness-factor"))
        runs = [run_policy_v2(instance, method, task["budgets"], alpha=task["alpha"],
                    batch_size=task["batch_size"], noninferiority=task["noninferiority"],
                    gain=task["gain"], fairness_period=task["fairness_period"])
                for method in task["methods"]]
        records.append({"instance_id": instance.instance_id,
            "task": dict(task, probe_cost_multiplier=multiplier),
            "public_specification": instance.public_specification(),
            "truth": instance.oracle.truth_export(), "results": runs})
    raw = {"data_origin": "controlled_simulation", "seed": task["seed"],
           "encoding": "candidate ID -> complete zero-based paired-vector prefix",
           "rows": base.oracle.acquired_stream_export()}
    raw_bytes = gzip.compress(canonical(raw), mtime=0)
    return records, raw_bytes, sum(len(rows) for rows in raw["rows"].values())


def wilson(values):
    if not values:
        return {"n": 0, "events": 0, "mean": None, "ci_lower": None, "ci_upper": None,
                "interval_method": "95% Wilson interval over independent seed blocks"}
    n, events = len(values), sum(values)
    p = events / n
    z = statistics.NormalDist().inv_cdf(.975)
    denominator = 1 + z*z/n
    centre = (p + z*z/(2*n))/denominator
    half = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))/denominator
    return {"n": n, "events": events, "mean": p,
            "ci_lower": max(0., centre-half), "ci_upper": min(1., centre+half),
            "interval_method": "95% Wilson interval over independent seed blocks"}


def summarize_v2(rows, output):
    groups = {}
    for row in rows:
        groups.setdefault((row["probe_cost_multiplier"], row["requested_budget"]), {}).setdefault(row["method"], {})[row["seed"]] = row
    aggregates, contrasts = [], []
    for (multiplier, budget), methods in sorted(groups.items()):
        for method, by_seed in sorted(methods.items()):
            item = {"probe_cost_multiplier": multiplier, "requested_budget": budget,
                    "method": method, "instances": len(by_seed)}
            for metric in CONTINUOUS:
                values = [by_seed[s][metric] for s in sorted(by_seed) if by_seed[s][metric] is not None]
                item[metric] = _bootstrap(values, 202612013)
            for metric in BINARY:
                item[metric] = wilson([by_seed[s][metric] for s in sorted(by_seed) if by_seed[s][metric] is not None])
            item["any_false_certificate_runs"] = sum(r["any_false_certificate"] for r in by_seed.values())
            aggregates.append(item)
        for left, right, label in PAIRED_CONTRASTS:
            common = sorted(set(methods[left]) & set(methods[right]))
            item = {"probe_cost_multiplier": multiplier, "requested_budget": budget,
                    "left": left, "right": right, "contrast": label}
            for metric in (*PRIMARY, *BINARY, "acceptable_recall", "first_front_restricted_cost",
                           "complete_front_restricted_cost", "evidence_cost"):
                differences = [methods[left][seed][metric] - methods[right][seed][metric]
                    for seed in common if methods[left][seed][metric] is not None and methods[right][seed][metric] is not None]
                item[metric] = _bootstrap(differences, 202612014)
            contrasts.append(item)
    summary = {"primary_endpoints": list(PRIMARY), "acceptable_recall_status": "secondary",
        "aggregation_unit": "independent mechanism seed within a price condition; prices and methods are paired",
        "continuous_intervals": "2000 seed-level percentile bootstrap resamples; descriptive, no multiplicity-adjusted significance claim",
        "binary_intervals": "Wilson 95% intervals; zero observed successes do not imply zero population probability",
        "first_event_costs": "conditional observed costs plus budget-restricted costs including unreached events; empty-front cases separate",
        "aggregates": aggregates, "paired_contrasts": contrasts, "interpretation": NOTICE}
    (output / "summary.json").write_bytes(canonical(summary) + b"\n")
    return summary


def frozen_design(pilot=False, workers=4):
    root = Path(__file__).resolve().parents[2]
    sources = ["experiments/__init__.py", "experiments/revision/__init__.py",
        "experiments/revision/run_revision_v2.py", "experiments/revision/run_study.py",
        "experiments/revision/sam_simulator.py", "experiments/revision/maintainability_reference.py",
        "experiments/revision/audit_certificates.py", "src/egare_empirical/__init__.py",
        "src/egare_empirical/certification.py", "src/egare_empirical/models.py"]
    return {"study_id": "egare-cert-reviewer-response-v2-20261201" + ("-timing-pilot" if pilot else ""),
        "analysis_status": "design and source snapshots frozen before fresh-seed outcomes; not publicly preregistered",
        "algorithm_retuned": False, "pilot": pilot,
        "seeds": [2700] if pilot else list(range(3000, 3030)),
        "candidate_count": 16, "sharing": "high", "cost_mode": "heterogeneous",
        "correlation": .5, "probe_cost_multipliers": [64] if pilot else [1, 16, 64],
        "budgets": [0., 2000., 8000.] if pilot else [0., 2000., 8000., 32000.],
        "methods": list(METHODS), "method_labels": LABELS, "paired_contrasts": PAIRED_CONTRASTS,
        "alpha": .05, "n0": 100., "batch_size": 64, "noninferiority": .05, "gain": .05,
        "fairness_period": 10, "primary_endpoints": list(PRIMARY),
        "secondary_endpoints": [*BINARY, "acceptable_recall", "first_front_cost", "complete_front_cost",
            "first_front_restricted_cost", "complete_front_restricted_cost", "evidence_cost", "paired_samples"],
        "initial_information": "Budget zero reported; incremental resolution subtracts the common initial resolved set",
        "raw_observations": "All acquired vector prefixes archived once per seed as deterministic gzip JSON, with hash",
        "audit": "Every initial/action state checked against the separate reference oracle; no independent-trial interpretation",
        "workers": workers, "python": platform.python_version(), "platform": platform.platform(),
        "frozen_at_utc": datetime.now(timezone.utc).isoformat(), "interpretation": NOTICE,
        "source_sha256": {name: sha256((root / name).read_bytes()).hexdigest() for name in sources}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("workers must be positive")
    args.output.mkdir(parents=True, exist_ok=False)
    for folder in ("instances", "raw", "code_snapshot"):
        (args.output / folder).mkdir()
    design = frozen_design(args.pilot, args.workers)
    project = Path(__file__).resolve().parents[2]
    for name, expected in design["source_sha256"].items():
        data = (project / name).read_bytes()
        if sha256(data).hexdigest() != expected:
            raise RuntimeError("source changed while freezing the study")
        target = args.output / "code_snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (args.output / "study_design.json").write_bytes(canonical(design) + b"\n")
    tasks = [{"seed": seed, **{key: design[key] for key in ("candidate_count", "probe_cost_multipliers",
        "budgets", "methods", "alpha", "batch_size", "noninferiority", "gain", "fairness_period")}}
        for seed in design["seeds"]]
    rows, audits, raw_manifest = [], [], []
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_seed, task) for task in tasks]
        for future in as_completed(futures):
            records, raw_bytes, raw_count = future.result()
            seed = records[0]["task"]["seed"]
            raw_path = f"raw/seed_{seed}.json.gz"
            (args.output / raw_path).write_bytes(raw_bytes)
            raw_record = {"seed": seed, "path": raw_path, "sha256": sha256(raw_bytes).hexdigest(),
                          "unique_paired_vectors": raw_count, "bytes": len(raw_bytes)}
            raw_manifest.append(raw_record)
            for record in records:
                multiplier = record["task"]["probe_cost_multiplier"]
                record["raw_archive"] = raw_record
                (args.output / "instances" / f"seed_{seed}_probe{multiplier}.json").write_bytes(canonical(record) + b"\n")
                for run in record["results"]:
                    audits.append({"seed": seed, "probe_cost_multiplier": multiplier,
                                   "method": run["method"], **run["audit"]})
                    for snapshot in run["snapshots"]:
                        rows.append({"seed": seed, "candidate_count": 16, "sharing": "high",
                            "probe_cost_multiplier": multiplier, "method": run["method"],
                            "requested_budget": snapshot["requested_budget"], **snapshot["metrics"]})
            print(json.dumps({"completed_seed_blocks": len(raw_manifest), "of": len(tasks),
                "elapsed_seconds": round(time.perf_counter() - started, 2)}), flush=True)
    rows.sort(key=lambda r: (r["probe_cost_multiplier"], r["method"], r["seed"], r["requested_budget"]))
    (args.output / "metrics.json").write_bytes(canonical(rows) + b"\n")
    with (args.output / "metrics.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summarize_v2(rows, args.output)
    raw_manifest.sort(key=lambda r: r["seed"])
    (args.output / "raw_manifest.json").write_bytes(canonical(raw_manifest) + b"\n")
    (args.output / "action_audits.json").write_bytes(canonical(audits) + b"\n")
    source_unchanged = {name: sha256((project / name).read_bytes()).hexdigest() == expected
                        for name, expected in design["source_sha256"].items()}
    result = {"study_id": design["study_id"], "independent_seed_blocks": len(tasks),
        "constructed_instances": len(tasks) * len(design["probe_cost_multipliers"]),
        "policy_runs": len(audits), "budget_reports": len(rows),
        "initial_states_checked": sum(x["initial_states"] for x in audits),
        "action_states_checked": sum(x["action_states"] for x in audits),
        "failed_states": sum(x["failed_states"] for x in audits),
        "unique_paired_vectors_archived": sum(x["unique_paired_vectors"] for x in raw_manifest),
        "compressed_raw_bytes": sum(x["bytes"] for x in raw_manifest),
        "elapsed_seconds": time.perf_counter() - started,
        "source_unchanged_after_execution": source_unchanged,
        "method_runtime_comparison": "not valid: stream generation cache shared; elapsed fields are diagnostic only",
        "interpretation": NOTICE}
    (args.output / "execution_summary.json").write_bytes(canonical(result) + b"\n")
    print(json.dumps(result, indent=2), flush=True)
    if result["failed_states"] or not all(source_unchanged.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
