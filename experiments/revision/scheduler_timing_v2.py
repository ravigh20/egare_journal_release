"""Measure current scheduling and certificate-chain construction separately.

These are frozen synthetic computational states, not measured application
effects. Ordered boxes exercise the full chain-output path omitted from the
original unresolved-state timing. No acquisition algorithm is tuned here.
"""
from __future__ import annotations

import json
from pathlib import Path
import platform
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from egare_empirical.certification import CertificationState
from egare_empirical.models import content_hash, file_hash


def state_for(k: int, kind: str) -> CertificationState:
    context = content_hash({"benchmark": "scheduler-v2", "k": k, "kind": kind})
    ids = [f"c{i:04d}" for i in range(k)]
    atoms = [{"atom_id": f"q{j}", "definition": {"predicate": f"q{j}", "scope": kind},
              "context_hash": context, "cost": 8., "initial_value": None}
             for j in range(8)] if kind == "unresolved" else []
    design = {"data_origin": "synthetic", "context_hash": context,
              "budget": 32000., "bounds": [[0., 1.]] * 3,
              "noninferiority": [.05] * 3, "gain": [.05] * 3,
              "atoms": atoms,
              "candidates": [{"candidate_id": cid, "graph_hash": content_hash(cid),
                              "required_atoms": [f"q{(i+j)%8}" for j in range(5)]
                              if atoms else [], "measurement_cost": 1.,
                              "execution_verified": True}
                             for i, cid in enumerate(ids)]}
    state = CertificationState(design)
    if kind == "ordered_chain":
        for i, cid in enumerate(ids):
            center = .1 + .8 * i / k
            state.intervals[cid] = [[center - .1/k, center + .1/k] for _ in range(3)]
    return state


def main() -> None:
    records = []
    for kind in ("unresolved", "ordered_chain"):
        for k in (16, 32, 64, 128):
            state = state_for(k, kind)
            snapshot = state._snapshot()
            if kind == "ordered_chain":
                assert len(snapshot["dominated"]) == k-1
                assert snapshot["certified_front"] == [state.ids[-1]]
            for operation in ("snapshot", "choose_action"):
                fn = state._snapshot if operation == "snapshot" else state.choose_action
                fn()
                repetitions = []
                for _ in range(30):
                    start = time.perf_counter_ns()
                    for _ in range(5):
                        fn()
                    repetitions.append((time.perf_counter_ns()-start)/5/1e6)
                quartiles = statistics.quantiles(repetitions, n=4)
                records.append({"state": kind, "K": k, "M": 3, "operation": operation,
                                "median_ms": statistics.median(repetitions),
                                "q1_ms": quartiles[0], "q3_ms": quartiles[2],
                                "raw_repetition_ms": repetitions,
                                "emitted_chain_entries": sum(map(len, snapshot["dominance_chains"].values()))})
    out = ROOT / "results" / "scheduler_timing_v2.json"
    out.write_text(json.dumps({"protocol": "30 repetitions of five calls after one warmup",
                              "hardware": platform.platform(), "python": sys.version,
                              "source_sha256": file_hash(__file__),
                              "core_sha256": file_hash(ROOT / "src/egare_empirical/certification.py"),
                              "interpretation": "Computational microbenchmark; constructed valid boxes; no execution-time efficacy claim.",
                              "records": records}, indent=2)+"\n")
    print(json.dumps([{k: r[k] for k in ("state", "K", "operation", "median_ms", "emitted_chain_entries")}
                      for r in records], indent=2))


if __name__ == "__main__":
    main()
