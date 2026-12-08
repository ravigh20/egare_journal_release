"""Measure scheduler latency on frozen unresolved states, without simulator I/O.

This measures choose_action only. It is not a comparison of deployment latency,
algorithm sample efficiency, or end-to-end application experiment duration.
"""
from __future__ import annotations

import argparse
import platform
import statistics
import time
from pathlib import Path

from egare_empirical.certification import CertificationState
from egare_empirical.models import content_hash, write_json


def run(output):
    rows = []
    for k in (8, 16, 32, 64):
        ctx = content_hash({"timing": k})
        atoms = [{"atom_id": f"q{j}", "cost": 16., "context_hash": ctx,
                  "definition": {"predicate": f"timing check {j}"}, "initial_value": None}
                 for j in range(8)]
        candidates = [{"candidate_id": f"c{i:03d}", "required_atoms": [f"q{j}" for j in range(4)] + [f"q{4+i%4}"],
                       "measurement_cost": 1., "graph_hash": content_hash({"timing_candidate": i}),
                       "execution_verified": True} for i in range(k)]
        design = {"data_origin": "synthetic", "alpha": .05, "n0": 100., "batch_size": 64,
                  "budget": 32000, "bounds": [[-1, 1]] * 3, "context_hash": ctx,
                  "candidates": candidates, "atoms": atoms}
        state = CertificationState(design)
        state.choose_action()  # warm interpreter/cache, no observation or mutation
        timings = []
        for _ in range(30):
            start = time.perf_counter()
            for _ in range(10):
                state.choose_action()
            timings.append((time.perf_counter()-start) / 10 * 1000)
        quartiles = statistics.quantiles(timings, n=4, method="inclusive")
        rows.append({"candidate_count": k, "repetitions": 30, "calls_per_repetition": 10,
                     "median_ms": statistics.median(timings), "q1_ms": quartiles[0],
                     "q3_ms": quartiles[2], "raw_ms": timings, "design_hash": content_hash(design)})
    cpu = "unspecified"
    if Path('/proc/cpuinfo').is_file():
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('model name'):
                cpu = line.split(':', 1)[1].strip()
                break
    result = {"measure": "choose_action latency for a fixed initial unresolved state",
              "excludes": ["simulation", "data loading", "candidate construction", "deployment", "experiment execution"],
              "python": platform.python_version(), "platform": platform.platform(), "cpu": cpu,
              "units": "milliseconds", "uncertainty": "IQR of 30 timing repetitions; not an inferential confidence interval",
              "rows": rows}
    write_json(output, result)
    print([(r["candidate_count"], round(r["median_ms"], 3)) for r in rows])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    run(parser.parse_args().output)
