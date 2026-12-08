"""Frozen secondary cost and dependence analysis, undertaken after main study.

This analysis was motivated by a main-study limitation: inexpensive predicate
probes made width-per-cost and gates-first almost identical. It preserves the
algorithm and varies declared evidence costs rather than retuning its score.
New seeds 2000--2029 are disjoint from the main study. Every allocation action
is checked against the analytic oracle, including confidence intersections.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from dataclasses import replace
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import time

from .run_study import METHODS, canonical, run_policy, summarize
from .sam_simulator import NOTICE, make_instance


def run_secondary_instance(task):
    instance = make_instance(task["seed"], task["candidate_count"], sharing=task["sharing"],
                             cost_mode=task["cost_mode"], correlation=task["correlation"])
    multiplier = task["probe_cost_multiplier"]
    # This change affects the public price, not the hidden truth or outcomes.
    instance = replace(instance,
        instance_id=instance.instance_id + f"-probe{multiplier}-mix{task['correlation']}",
        public_evidence=tuple(dict(e, cost=e["cost"] * multiplier) for e in instance.public_evidence),
        metadata=dict(instance.metadata, probe_cost_multiplier=multiplier,
                      analysis_status="secondary_after_main; no algorithm retuning"))
    results = [run_policy(instance, method, task["budgets"],
                          alpha=task["alpha"], batch_size=task["batch_size"],
                          noninferiority=task["noninferiority"], gain=task["gain"],
                          keep_trace=task.get("keep_trace", False), audit_all_actions=True)
               for method in task["methods"]]
    return {"instance_id": instance.instance_id, "task": task,
            "public_specification": instance.public_specification(),
            "truth": instance.oracle.truth_export(), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "instances").mkdir()
    design = {
        "study_id": "egare-cert-secondary-cost-and-dependence-v1",
        "analysis_status": "Secondary analysis motivated by main-study cost equivalence; fixed before secondary execution",
        "algorithm_retuned": False, "main_seeds": list(range(1000, 1030)),
        "secondary_seeds": list(range(2000, 2030)), "candidate_count": 16,
        "primary_secondary_factors": {"sharing": ["high", "none"], "probe_cost_multiplier": [1, 16, 64],
                                     "cost_mode": "heterogeneous", "correlation": .5},
        "additional_sensitivities": [{"sharing": "high", "probe_cost_multiplier": 1,
                                      "cost_mode": "uniform", "correlation": .5},
                                     {"sharing": "high", "probe_cost_multiplier": 1,
                                      "cost_mode": "heterogeneous", "correlation": 0.},
                                     {"sharing": "high", "probe_cost_multiplier": 1,
                                      "cost_mode": "heterogeneous", "correlation": 1.}],
        "methods": list(METHODS) + ["no_blocker"], "budgets": [2000., 8000., 32000.],
        "alpha": .05, "batch_size": 64, "noninferiority": .05, "gain": .05,
        "fairness_period": 10, "no_blocker_fairness": "same every-tenth-action rule as EGARE-CERT",
        "audit": "Every completed allocation action checked for false certificates and interval noncoverage",
        "workers": args.workers, "interpretation": NOTICE,
        "code_sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in
                        (Path(__file__), Path(__file__).with_name("run_study.py"),
                         Path(__file__).with_name("sam_simulator.py"),
                         Path(__file__).parents[2] / "src/egare_empirical/certification.py")},
    }
    (args.output / "study_design.json").write_bytes(canonical(design) + b"\n")
    factors = [{"sharing": sharing, "probe_cost_multiplier": multiplier,
                "cost_mode": "heterogeneous", "correlation": .5}
               for sharing, multiplier in product(("high", "none"), (1, 16, 64))]
    factors.extend(design["additional_sensitivities"])
    tasks = [{"seed": seed, "candidate_count": 16, **factor,
              **{k: design[k] for k in ("methods", "budgets", "alpha", "batch_size", "noninferiority", "gain")},
              "keep_trace": seed == 2000 and factor["sharing"] == "high" and factor["probe_cost_multiplier"] == 64}
             for seed, factor in product(design["secondary_seeds"], factors)]
    rows, audits = [], []
    completed = 0
    started = time.perf_counter()

    def consume(result):
        nonlocal completed
        t = result["task"]
        name = f"seed_{t['seed']}_k16_{t['sharing']}_{t['cost_mode']}_r{t['correlation']}_probe{t['probe_cost_multiplier']}.json"
        (args.output / "instances" / name).write_bytes(canonical(result) + b"\n")
        for run in result["results"]:
            audits.append({"seed": t["seed"], "instance_id": result["instance_id"],
                           "method": run["method"], **run["action_audit"]})
            for snap in run["snapshots"]:
                row = {k: t[k] for k in ("seed", "candidate_count", "sharing", "cost_mode", "correlation", "probe_cost_multiplier")}
                row.update(method=run["method"], requested_budget=snap["requested_budget"],
                           elapsed_seconds=run["elapsed_seconds"], **snap["metrics"])
                rows.append(row)
        completed += 1
        if completed % 10 == 0 or completed == len(tasks):
            print(f"Completed {completed}/{len(tasks)} secondary instances in {time.perf_counter()-started:.1f}s", flush=True)

    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(run_secondary_instance, task) for task in tasks]
        for future in as_completed(futures):
            consume(future.result())
    rows.sort(key=lambda r: (r["candidate_count"], r["sharing"], r["cost_mode"], r["correlation"],
                            r["probe_cost_multiplier"], r["seed"], r["method"], r["requested_budget"]))
    with (args.output / "metrics.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    (args.output / "metrics.json").write_bytes(canonical(rows) + b"\n")
    (args.output / "action_audits.json").write_bytes(canonical(audits) + b"\n")
    summarize(rows, args.output)
    report = {"instances": len(tasks), "method_runs": len(audits), "budget_reports": len(rows),
              "audited_actions": sum(x["audited_actions"] for x in audits),
              "false_certificate_actions": sum(x["false_certificate_actions"] for x in audits),
              "confidence_failure_actions": sum(x["confidence_failure_actions"] for x in audits),
              "elapsed_seconds": time.perf_counter()-started}
    (args.output / "execution_summary.json").write_bytes(canonical(report) + b"\n")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
