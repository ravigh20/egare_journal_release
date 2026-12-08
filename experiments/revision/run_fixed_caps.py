"""Re-evaluate the original seven policies with each budget known at initialization.

Run this as a script. The paired design, oracle, and policy are loaded from the
verified historical snapshot, including when the installed package is newer.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import statistics
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "results/certification_revision_v2_20261201"
SNAPSHOT = HISTORY / "code_snapshot"


def read(path):
    return json.loads(path.read_bytes())


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def frozen_modules():
    """Import exactly the simulation and classifier audited in the initial study."""
    sys.path[:0] = [str(SNAPSHOT), str(SNAPSHOT / "src")]
    from experiments.revision import run_revision_v2
    from egare_empirical import certification

    for module in (run_revision_v2, certification):
        if not Path(module.__file__).resolve().is_relative_to(SNAPSHOT):
            raise RuntimeError("Run this script in a fresh Python process for isolated imports.")
    return run_revision_v2


def rerun(block):
    seed, settings, raw_record, output_name = block
    output = Path(output_name)
    original = frozen_modules()
    spec = read(HISTORY / "study_design.json")
    base = original.make_instance(seed, spec["candidate_count"], sharing=spec["sharing"],
                                  cost_mode=spec["cost_mode"], correlation=spec["correlation"])
    raw_file = HISTORY / raw_record["path"]
    if file_hash(raw_file) != raw_record["sha256"]:
        raise ValueError(f"Archived vector hash mismatch in seed {seed}.")
    raw = json.loads(gzip.decompress(raw_file.read_bytes()))["rows"]
    records, sessions = [], []
    for price in spec["probe_cost_multipliers"]:
        instance = replace(base, instance_id=base.instance_id + f"-revision-v2-probe{price}",
            public_evidence=tuple(dict(e, cost=e["cost"] * price) for e in base.public_evidence),
            metadata=dict(base.metadata, probe_cost_multiplier=price, study="revision-v2-frozen-fairness-factor"))
        for cap in settings:
            for method in spec["methods"]:
                run = original.run_policy_v2(instance, method, [cap], alpha=spec["alpha"],
                    batch_size=spec["batch_size"], noninferiority=spec["noninferiority"],
                    gain=spec["gain"], fairness_period=spec["fairness_period"])
                final = run["snapshots"][0]
                assert run["design"]["budget"] == cap and final["requested_budget"] == cap
                assert final["metrics"]["spent"] <= cap and not run["audit"]["failed_states"]
                assert run["initial_report"]["spent"] == 0
                study_key = {"seed": seed, "probe_cost_multiplier": price, "requested_budget": cap, "method": method}
                records.append({**study_key, "sharing": spec["sharing"], **final["metrics"]})
                sessions.append({**study_key, "design": run["design"], "events": run["events"],
                    "selection_log": run["selection_log"], "probe_payloads": run["probe_payloads"],
                    "initial_report_hash": run["initial_report"]["report_hash"],
                    "report": final["report"], "audit": run["audit"]})
    extra = {}
    acquired = base.oracle.acquired_stream_export()
    compared = 0
    for cid, rows in acquired.items():
        reference = raw.get(cid, [])
        common_length = min(len(rows), len(reference))
        if [list(r) for r in rows[:common_length]] != reference[:common_length]:
            raise ValueError(f"Stream differs from archived observations: seed {seed}, {cid}")
        if len(rows) > common_length:
            extra[cid] = {"sample_start": common_length, "rows": rows[common_length:]}
        compared += common_length
    bundle = {"seed": seed, "historical_raw": raw_record, "extra_stream_suffixes": extra, "sessions": sessions}
    destination = output / "traces" / f"seed_{seed}.json.gz"
    destination.write_bytes(gzip.compress(encode(bundle), mtime=0))
    audit = {"seed": seed, "policy_sessions": len(sessions),
             "initial_states": len(sessions), "after_action_states": sum(s["audit"]["action_states"] for s in sessions),
             "shared_archived_rows_verified": compared, "additional_stream_rows_archived": sum(len(v["rows"]) for v in extra.values()),
             "failed_states": sum(s["audit"]["failed_states"] for s in sessions),
             "trace_file": str(destination.relative_to(output)), "trace_sha256": file_hash(destination)}
    return records, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", default=4, type=int)
    args = parser.parse_args()
    if args.output.exists() or args.workers < 1:
        parser.error("Specify an unused output path and at least one worker.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    spec = read(HISTORY / "study_design.json")
    for name, expected in spec["source_sha256"].items():
        if file_hash(SNAPSHOT / name) != expected:
            raise ValueError(f"Frozen study source does not match original digest: {name}")
    historical_raw = {r["seed"]: r for r in read(HISTORY / "raw_manifest.json")}
    historical = read(HISTORY / "metrics.json")
    published = {(r["seed"],r["probe_cost_multiplier"],r["requested_budget"],r["method"]): r for r in historical}
    caps = [2000,8000]
    terminal = 32000
    with tempfile.TemporaryDirectory(prefix="fixed-caps-", dir=args.output.parent) as temp:
        staging = Path(temp) / "result"
        (staging / "traces").mkdir(parents=True)
        design = {"seeds": spec["seeds"], "methods": spec["methods"], "prices": spec["probe_cost_multipliers"],
                  "new_terminal_caps": caps, "existing_terminal_cap": terminal,
                  "purpose": "Correction of fixed-budget estimand using the historical policy and mechanism seeds. No retuning.",
                  "historical_source": str(HISTORY.relative_to(ROOT)),
                  "historical_design_sha256": file_hash(HISTORY / "study_design.json"),
                  "historical_metrics_sha256": file_hash(HISTORY / "metrics.json"),
                  "frozen_code_sha256": spec["source_sha256"], "runner_sha256": file_hash(Path(__file__))}
        (staging / "design.json").write_bytes(encode(design) + b"\n")
        tasks = [(s, caps, historical_raw[s], str(staging)) for s in spec["seeds"]]
        rows, audits = [], []
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            for block_rows, audit in pool.map(rerun, tasks):
                audits.append(audit)
                rows.extend(block_rows)
                print(f"Completed {len(audits)}/{len(tasks)} seed blocks", flush=True)
        for r in historical:
            if r["requested_budget"] == terminal:
                rows.append(dict(r))
        rows.sort(key=lambda r: (r["probe_cost_multiplier"],r["requested_budget"],r["method"],r["seed"]))
        groups = defaultdict(list)
        for r in rows:
            groups[(r["probe_cost_multiplier"],r["requested_budget"],r["method"])].append(r)
        assert len(groups) == 63 and len(rows) == 1890
        metrics = ("front_recall","incremental_resolution_fraction","spent","first_front_restricted_cost",
                   "complete_nonempty_front_identified","empty_front_identified","any_true_front_certified")
        aggregates = []
        for (price,budget,method), group in groups.items():
            assert len({r["seed"] for r in group}) == len(spec["seeds"])
            cell = {"probe_cost_multiplier": price, "requested_budget": budget, "method": method}
            for metric in metrics:
                observed = [r for r in group if r[metric] is not None]
                fixed = [r[metric] for r in observed]
                interrupted = [published[(r["seed"],price,budget,method)][metric] for r in observed]
                cell[metric] = {"n": len(fixed), "mean": statistics.fmean(fixed),
                                "historical_prefix_mean": statistics.fmean(interrupted),
                                "paired_difference": statistics.fmean(b-a for a,b in zip(interrupted,fixed))}
            aggregates.append(cell)
        keys = list(rows[0])
        assert all(set(r)==set(keys) for r in rows)
        with (staging / "metrics.csv").open("w",newline="") as f:
            w = csv.DictWriter(f,keys); w.writeheader(); w.writerows(rows)
        summary = {"aggregation": "Seed mean within policy, price and a known budget; front recall excludes empty fronts.",
                   "terminal_32000_origin": "Unmodified original 32000-session results",
                   "historical_prefix": "Last completed action before threshold in a 32000 session",
                   "aggregates": aggregates, "new_sessions": sum(a["policy_sessions"] for a in audits),
                   "existing_terminal_sessions": len(rows)-sum(a["policy_sessions"] for a in audits),
                   "seed_audits": audits}
        (staging / "summary.json").write_text(json.dumps(summary,allow_nan=False,indent=2)+"\n")
        staging.rename(args.output)


if __name__ == "__main__":
    main()
