"""Validation-only comparison with the unmodified, separately fetched author code.

No author source is copied into the release. Python tracing observes the local
round decision and return values; it does not rewrite the reference algorithm.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys

import numpy as np

from .ege_sr import ege_sr, pareto_front

PINNED_COMMIT = "4acbd464ba114ced47ddf4df48fcbb29424cab8a"


class FixedStreams:
    def __init__(self, rows):
        self.rows = np.asarray(rows)
        self.counts = np.zeros(len(rows), dtype=int)
        self.calls = []

    def acquire(self, arm, count):
        start = int(self.counts[arm])
        result = self.rows[arm, start:start + count].copy()
        if len(result) != count:
            raise ValueError("fixed stream exhausted")
        self.counts[arm] += count
        self.calls.append({"arm": int(arm), "start": start, "count": int(count)})
        return result

    def sample(self, arms):
        arms = np.asarray(arms, dtype=int)
        if not len(arms) or not np.all(arms == arms[0]):
            raise ValueError("reference requested an unexpected batch")
        return self.acquire(int(arms[0]), len(arms))


def reference_function(repo):
    repo = Path(repo).resolve()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    if commit != PINNED_COMMIT:
        raise ValueError("reference repository is not at the pinned commit")
    notebook = json.loads((repo / "main.ipynb").read_text())
    source = "".join(notebook["cells"][4]["source"])
    if not source.startswith("def ege_sr("):
        raise ValueError("reference notebook cell changed")
    # Execute the downloaded utility module in its own namespace. Its finite
    # infinity sentinel is verified instead of accidentally supplying np.inf.
    namespace = runpy.run_path(str(repo / "utils.py"))
    if namespace["inf"] != float(1 << 31):
        raise ValueError("unexpected reference infinity sentinel")
    filename = str(repo / "main.ipynb") + "#cell4"
    exec(compile(source, filename, "exec"), namespace)
    elimination_line = next(i for i, line in enumerate(source.splitlines(), 1)
                            if line.strip() == "active[rk] = False")
    provenance = {"commit": commit, "entry": "main.ipynb cell 4: ege_sr",
                  "global_inf": namespace["inf"],
                  "source_hashes": {name: hashlib.sha256((repo / name).read_bytes()).hexdigest()
                                    for name in ("main.ipynb", "utils.py")},
                  "instrumentation": "Unmodified function execution; sys.settrace observes the elimination line and return locals only. No author source is vendored."}
    return namespace, filename, elimination_line, provenance


def compare_case(namespace, filename, elimination_line, rows, means, budget, label):
    k, _, dimensions = rows.shape
    reference = FixedStreams(rows)
    namespace.update(K=k, D=dimensions, arms=np.arange(k), bandit=reference,
                     S_star=pareto_front(means))
    captured = {"stages": []}

    def observe(frame, event, arg):
        if frame.f_code.co_filename == filename and frame.f_code.co_name == "ege_sr":
            values = frame.f_locals
            if event == "line" and frame.f_lineno == elimination_line:
                removed = int(values["rk"])
                captured["stages"].append({"round": int(values["r"]),
                    "active": np.flatnonzero(values["active"]).tolist(),
                    "removed": removed, "classification": "accept" if removed in values["accepts"] else "reject",
                    "counts": values["Nc"].tolist()})
            elif event == "return":
                captured.update(estimated_front=sorted(map(int, values["accepts"])),
                                accepted_order=list(map(int, values["accepts"])),
                                rejected_order=list(map(int, values["rejects"])),
                                counts=values["Nc"].tolist(), targets=values["n_ks"].tolist())
        return observe

    prior = sys.gettrace()
    try:
        sys.settrace(observe)
        reference_correct = bool(namespace["ege_sr"](0, budget))
    finally:
        sys.settrace(prior)
    independent = FixedStreams(rows)
    actual = ege_sr(k, dimensions, budget, independent.acquire)
    for field in ("estimated_front", "accepted_order", "rejected_order", "counts", "targets"):
        if actual[field] != captured[field]:
            raise AssertionError(f"{label}: reference mismatch in {field}")
    for our_stage, their_stage in zip(actual["stages"], captured["stages"]):
        if any(our_stage[field] != value for field, value in their_stage.items()):
            raise AssertionError(f"{label}: elimination-stage mismatch")
    if independent.calls != reference.calls:
        raise AssertionError(f"{label}: sample-allocation mismatch")
    if reference_correct != (actual["estimated_front"] == pareto_front(means)):
        raise AssertionError(f"{label}: terminal decision mismatch")
    return {"case": label, "K": k, "M": dimensions, "budget": budget,
            "sample_calls": len(independent.calls), "vectors": actual["spent"],
            "rounds": len(actual["stages"]), "match": True}


def validate(repo):
    namespace, filename, line, provenance = reference_function(repo)
    cases = []
    # Validation seeds are separate from the 4000--4029 study instances.
    for seed in range(5100, 5110):
        rng = np.random.default_rng(seed)
        means = rng.uniform(.25, .85, size=(8, 3))
        rows = .1 + .9 * (rng.random((8, 32000, 3)) < ((means - .1) / .9)[:, None, :])
        for budget in (2000, 8000, 32000):
            cases.append(compare_case(namespace, filename, line, rows, means, budget,
                                      f"Bernoulli-{seed}-{budget}"))
    for label, means, budget in (
        ("equal-vector-tie", np.full((4, 3), .5), 2000),
        ("one-objective-order", np.array([[.2], [.4], [.6], [.8]]), 2000),
        ("all-tradeoff", np.array([[.2, .8], [.4, .6], [.6, .4], [.8, .2]]), 2000),
        ("small-budget-zero-increments", np.full((8, 3), .5), 12),
    ):
        rows = np.repeat(means[:, None, :], budget, axis=1)
        cases.append(compare_case(namespace, filename, line, rows, means, budget, label))
    return {"validation": "fixed-stream equivalence to pinned published author implementation",
            "provenance": provenance, "cases": cases, "all_matched": all(x["match"] for x in cases),
            "matched_cases": len(cases), "matched_rounds": sum(x["rounds"] for x in cases),
            "matched_sample_calls": sum(x["sample_calls"] for x in cases),
            "limitations": "Finite test suite, not a proof of universal equivalence. Empirical equal-vector tie behavior is deliberately matched; true study means have no coordinate ties almost surely."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = validate(args.reference)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ("all_matched", "matched_cases", "matched_rounds", "matched_sample_calls")}))
