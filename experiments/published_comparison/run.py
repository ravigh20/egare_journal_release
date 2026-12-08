"""Frozen, restricted EGE-SR / EGARE-CERT / uniform-allocation comparison."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import time

import numpy as np

from egare_empirical.certification import CertificationState
from egare_empirical.models import content_hash, file_hash
from .ege_sr import ege_sr, pareto_front

ROOT = Path(__file__).resolve().parents[2]
SOURCE_FILES = [
    "experiments/published_comparison/ege_sr.py",
    "experiments/published_comparison/run.py",
    "experiments/published_comparison/validate_reference.py",
    "experiments/published_comparison/design.json",
    "src/egare_empirical/certification.py",
    "src/egare_empirical/models.py",
]


def write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n")


def make_design(seed, budget, config):
    context = {"study": config["study"], "seed": seed, "protocol": config["streams"],
               "candidate_count": config["candidate_count"], "objectives": config["objectives"]}
    ids = [f"A{i:02}" for i in range(config["candidate_count"])]
    return {"data_origin": "synthetic", "context_hash": content_hash(context),
            "context": context, "alpha": config["confidence_alpha"],
            "n0": config["confidence_n0"], "budget": budget,
            "batch_size": config["cert_batch_size"], "fairness_period": 10,
            "bounds": config["bounds"], "noninferiority": config["noninferiority"],
            "gain": config["gain"], "atoms": [],
            "candidates": [{"candidate_id": cid, "required_atoms": [],
                            "measurement_cost": 1., "execution_verified": True,
                            "graph_hash": content_hash({"study": config["study"], "seed": seed, "arm": cid})}
                           for cid in ids]}


def make_streams(seed, config, output):
    k, m = config["candidate_count"], config["objectives"]
    means = np.random.default_rng(seed).uniform(.25, .85, size=(k, m))
    samples = max(config["budgets"])
    bits = np.empty((k, samples, m), dtype=bool)
    for arm in range(k):
        generator = np.random.default_rng(np.random.SeedSequence([seed, arm, 991]))
        bits[arm] = generator.random((samples, m)) < (means[arm] - .1) / .9
    path = output / "raw" / f"seed_{seed}.npz"
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, means=means, bits=bits)
    return means, bits, {"path": str(path.relative_to(output)), "sha256": file_hash(path),
                         "rows_per_candidate": samples, "encoding": "X = 0.1 + 0.9 * bits"}


class MonitoredStreams:
    """Passive identical CS reader; EGE and uniform never consult its decisions."""
    def __init__(self, design, means, bits, raw):
        self.state = CertificationState(design)
        self.means, self.bits, self.raw = means, bits, raw
        self.counts = np.zeros(len(bits), dtype=int)
        self.true_front = {self.state.ids[i] for i in pareto_front(means)}
        self.checkpoints = []
        self.first_certificate_cost = None
        self.first_completion_cost = None
        self.failed_states = []
        self.check()

    def check(self):
        snapshot = self.state._snapshot()
        certified, possible = set(snapshot["certified_front"]), set(snapshot["possible_front"])
        complete = not snapshot["unresolved"] and not snapshot["inconsistent"]
        cost = int(self.state.spent)
        if certified and self.first_certificate_cost is None:
            self.first_certificate_cost = cost
        if complete and self.first_completion_cost is None:
            self.first_completion_cost = cost
        errors = []
        if not certified <= self.true_front:
            errors.append("false_front_certificate")
        if not self.true_front <= possible:
            errors.append("lost_true_front")
        if any(not lo <= self.means[arm, objective] <= hi
               for arm, cid in enumerate(self.state.ids)
               for objective, (lo, hi) in enumerate(self.state.intervals[cid])):
            errors.append("confidence_coverage_failure")
        if errors:
            self.failed_states.append({"cost": cost, "errors": errors})
        self.checkpoints.append({"cost": cost, "certified_front": sorted(certified),
                                 "possible_front": sorted(possible), "complete": complete})

    def acquire(self, arm, count):
        start = int(self.counts[arm])
        rows = .1 + .9 * self.bits[arm, start:start + count].astype(float)
        if len(rows) != count:
            raise ValueError("predeclared stream exhausted")
        cid = self.state.ids[arm]
        for offset in range(0, count, 64):
            block = rows[offset:offset + 64].tolist()
            identity = {"stream_sha256": self.raw["sha256"], "arm": arm,
                        "start": start + offset, "count": len(block)}
            self.state.observe(cid, block, content_hash(identity), self.state.context_hash,
                               self.state.candidates[cid]["graph_hash"])
            self.check()
        self.counts[arm] += count
        return rows

    def empirical_front(self):
        if np.any(self.counts == 0):
            return None
        means = np.stack([(.1 + .9 * self.bits[arm, :count].astype(float)).mean(axis=0)
                          for arm, count in enumerate(self.counts)])
        return pareto_front(means)


def run_one(seed, budget, method, config, means, bits, raw):
    design = make_design(seed, budget, config)
    stream = MonitoredStreams(design, means, bits, raw)
    algorithm_result = None
    if method == "ege_sr":
        algorithm_result = ege_sr(config["candidate_count"], config["objectives"], budget, stream.acquire)
        estimate = algorithm_result["estimated_front"]
        estimator = "published EGE-SR accept/reject decisions plus final survivor"
    elif method == "uniform_allocation":
        targets = [budget // config["candidate_count"] + (arm < budget % config["candidate_count"])
                   for arm in range(config["candidate_count"])]
        while any(stream.counts[arm] < target for arm, target in enumerate(targets)):
            for arm, target in enumerate(targets):
                count = min(64, target - int(stream.counts[arm]))
                if count:
                    stream.acquire(arm, count)
        estimate = stream.empirical_front()
        estimator = "ordinary empirical Pareto set after uniform allocation"
    elif method == "egare_cert":
        while (action := stream.state.choose_action("egare_cert")) is not None:
            if action["kind"] != "sample":
                raise AssertionError("restricted study has no predicate probes")
            stream.acquire(stream.state.ids.index(action["candidate_id"]), action["count"])
        estimate = stream.empirical_front()
        estimator = "secondary plug-in empirical Pareto set; not EGARE-CERT's certificate output"
    else:
        raise ValueError("unknown policy")
    report = stream.state.report()
    truth = sorted(pareto_front(means))
    certified = set(report["certified_front"])
    metrics = {
        "estimate_exact_set_accuracy": int(estimate == truth) if estimate is not None else None,
        "certified_front_recall": len(certified & stream.true_front) / len(stream.true_front),
        "any_certificate": int(bool(certified)), "complete_front_identification": int(report["identified"]),
        "first_certificate_cost": stream.first_certificate_cost,
        "first_completion_cost": stream.first_completion_cost,
        "spent": int(report["spent"]), "cost_fraction": report["spent"] / budget,
        "failed_common_CS_states": len(stream.failed_states),
    }
    return {"seed": seed, "budget": budget, "method": method,
            "data_origin": "synthetic", "design": design, "raw_stream": raw,
            "true_means": means.tolist(), "true_front": truth, "estimated_front": estimate,
            "terminal_estimator": estimator, "estimate_is_certificate": False,
            "metrics": metrics, "report": report, "acquisition_trace": stream.state.events,
            "CS_checkpoints": stream.checkpoints, "CS_failed_states": stream.failed_states,
            "algorithm_result": algorithm_result}


def describe(values, draws):
    data = np.asarray(values, dtype=float)
    means = data[draws].mean(axis=1)
    return {"mean": float(data.mean()), "median": float(np.median(data)),
            "ci95": np.quantile(means, [.025, .975]).tolist(), "n": len(data)}


def summarize(rows, config):
    metrics = ["estimate_exact_set_accuracy", "certified_front_recall", "any_certificate",
               "complete_front_identification", "spent", "cost_fraction"]
    tables, paired = [], []
    for budget in config["budgets"]:
        rng = np.random.default_rng(7300 + budget)
        draws = rng.integers(0, len(config["seeds"]), size=(10000, len(config["seeds"])))
        by_method = {}
        for method in config["methods"]:
            selected = sorted((r for r in rows if r["budget"] == budget and r["method"] == method),
                              key=lambda r: r["seed"])
            by_method[method] = selected
            table = {"budget": budget, "method": method, "n_seeds": len(selected),
                     "metrics": {name: describe([r["metrics"][name] for r in selected], draws)
                                 for name in metrics}}
            first = [r["metrics"]["first_certificate_cost"] for r in selected
                     if r["metrics"]["first_certificate_cost"] is not None]
            table["first_certificate_cost_conditional"] = {
                "successful_sessions": len(first), "censored_sessions": len(selected) - len(first),
                "median": float(np.median(first)) if first else None,
                "mean": float(np.mean(first)) if first else None,
                "interpretation": "Conditional on a certificate being observed; no cost assigned to censored failures."}
            table["sessions_with_CS_failure"] = sum(bool(r["CS_failed_states"]) for r in selected)
            tables.append(table)
        for comparator in ("ege_sr", "uniform_allocation"):
            for metric in metrics:
                differences = [left["metrics"][metric] - right["metrics"][metric]
                               for left, right in zip(by_method["egare_cert"], by_method[comparator])]
                paired.append({"budget": budget, "contrast": f"egare_cert minus {comparator}",
                               "metric": metric, **describe(differences, draws)})
    return {"study": config["study"], "sessions": len(rows), "independent_seed_blocks": len(config["seeds"]),
            "tables": tables, "paired_differences": paired,
            "interpretation": config["interpretation"],
            "statistical_unit": "30 seed blocks; policies and budget sessions share fixed candidate prefixes. Checkpoints and vectors are not independent trials."}


def run(output):
    output = Path(output)
    config_path = Path(__file__).with_name("design.json")
    config = json.loads(config_path.read_text())
    validation_path = output / "reference_validation.json"
    validation = json.loads(validation_path.read_text())
    if not validation.get("all_matched") or validation["provenance"]["commit"] != config["author_reference"]["commit"]:
        raise ValueError("successful pinned-reference validation required before study")
    freeze_path = output / "frozen_design.json"
    if freeze_path.exists() or (output / "summary.json").exists():
        raise ValueError("refusing to overwrite a frozen/executed study; choose a new output directory")
    source_hashes = {name: file_hash(ROOT / name) for name in SOURCE_FILES}
    freeze = {"frozen_at_utc": datetime.now(timezone.utc).isoformat(), "design": config,
              "design_sha256": file_hash(config_path), "source_hashes": source_hashes,
              "reference_validation_sha256": file_hash(validation_path),
              "numpy_version": np.__version__,
              "freeze_order": "Written before generating any study-seed streams or running any study policy."}
    write(freeze_path, freeze)
    for name in SOURCE_FILES:
        dest = output / "code_snapshot" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, dest)
    started = time.perf_counter()
    rows = []
    for seed in config["seeds"]:
        means, bits, raw = make_streams(seed, config, output)
        for budget in config["budgets"]:
            for method in config["methods"]:
                result = run_one(seed, budget, method, config, means, bits, raw)
                write(output / "runs" / f"seed_{seed}_budget_{budget}_{method}.json", result)
                rows.append(result)
        print(json.dumps({"completed_seed": seed, "sessions": len(rows)}), flush=True)
    if source_hashes != {name: file_hash(ROOT / name) for name in SOURCE_FILES}:
        raise RuntimeError("source changed during frozen study")
    summary = summarize(rows, config)
    summary.update(elapsed_seconds=time.perf_counter() - started,
                   frozen_design_sha256=file_hash(freeze_path),
                   reference_validation_sha256=file_hash(validation_path),
                   total_acquired_vectors=sum(r["metrics"]["spent"] for r in rows),
                   common_CS_states_checked=sum(len(r["CS_checkpoints"]) for r in rows))
    write(output / "summary.json", summary)
    print(json.dumps({"sessions": len(rows), "elapsed_seconds": summary["elapsed_seconds"]}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.output)
