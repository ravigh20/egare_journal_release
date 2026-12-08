"""Independent action-by-action certificate and archived-stream audit.

This is a post-experiment audit, not another algorithm comparison. It replays
the archived action order, reconstructs the same prefix-stable observations,
checks their recorded hashes and validates every certificate against the
separate analytic truth. It does not select actions or tune a policy.

Current generated studies carry explicit predicate bindings. Historical
unbound studies must use replay_legacy_study with their archived code.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
import time

from egare_empirical.certification import CertificationState
from .sam_simulator import METRICS, make_instance


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


def _dominates(a, b):
    return all(x >= y for x, y in zip(a, b)) and any(x > y for x, y in zip(a, b))


def semantic_errors(snapshot, intervals, design, truth):
    """Check semantic conclusions, including their individual witnesses.

    No confidence-box classification code is reused here. The oracle exposes
    actual means and Boolean predicate truth only to this evaluator.
    """
    effects = {cid: [values[m] for m in METRICS] for cid, values in truth["effects"].items()}
    definitions = {x["atom_id"]: x["definition"]["predicate"] for x in design["atoms"]}
    gates = {c["candidate_id"]: all(truth["evidence_truth"][definitions[q]] == "TRUE"
                                    for q in c["required_atoms"])
             for c in design["candidates"]}
    acceptable = {i for i, mu in effects.items() if gates[i]
                  and all(x >= -d for x, d in zip(mu, design["noninferiority"]))
                  and any(x > g for x, g in zip(mu, design["gain"]))}
    front = {i for i in acceptable if not any(j != i and _dominates(effects[j], effects[i])
                                             for j in acceptable)}
    errors = []
    def require(condition, label):
        if not condition:
            errors.append(label)
    require(set(snapshot["certified_acceptable"]) <= acceptable, "false_acceptability")
    require(acceptable <= set(snapshot["possible_acceptable"]), "lost_acceptable")
    require(set(snapshot["certified_front"]) <= front, "false_front")
    require(front <= set(snapshot["possible_front"]), "lost_front")
    require(not set(snapshot["excluded"]) & acceptable, "false_exclusion")
    for i in snapshot["dominated"]:
        witness = snapshot["witnesses"].get(i, {})
        j = witness.get("dominator")
        if witness.get("kind") == "conditional_dominance":
            require(i not in acceptable or j in acceptable, "false_acceptability_implication")
        else:
            require(j in acceptable, "inadmissible_dominator")
        require(j in effects and _dominates(effects[j], effects[i]), "false_dominance_witness")
        chain = snapshot["dominance_chains"].get(i, [])
        require(bool(chain) and chain[0] == i and len(chain) == len(set(chain)), "invalid_chain")
        if chain:
            require(chain[-1] in snapshot["possible_front"] and
                    (i not in acceptable or chain[-1] in acceptable),
                    "invalid_chain_terminal")
            for predecessor, successor in zip(chain, chain[1:]):
                require(_dominates(effects[successor], effects[predecessor]), "false_chain_edge")
    for i in snapshot["certified_front"]:
        witness = snapshot["witnesses"].get(i, {})
        coordinates = witness.get("separating_coordinates", {})
        require(set(coordinates) == set(snapshot["possible_front"]) - {i}, "missing_front_witness")
        for j, m in coordinates.items():
            require(effects[i][m] > effects[j][m], "false_separating_coordinate")
    for i in snapshot["excluded"]:
        witness = snapshot["witnesses"].get(i, {})
        kind = witness.get("kind")
        if kind == "false_prerequisite":
            require(bool(witness.get("atoms")), "missing_false_predicate")
            for q in witness.get("atoms", []):
                require(truth["evidence_truth"][definitions[q]] == "FALSE", "false_predicate_witness")
        elif kind == "noninferiority_failure":
            require(bool(witness.get("coordinates")), "missing_noninferiority_witness")
            for m in witness.get("coordinates", []):
                require(effects[i][m] < -design["noninferiority"][m], "false_noninferiority_witness")
        elif kind == "no_useful_gain":
            require(all(x <= g for x, g in zip(effects[i], design["gain"])), "false_gain_witness")
        else:
            errors.append("unrecognized_exclusion")
    for i, box in intervals.items():
        for m, (lo, hi) in enumerate(box):
            require(lo <= effects[i][m] <= hi, "confidence_coverage_failure")
    return sorted(set(errors))


def audit_instance(path_string):
    path = Path(path_string)
    payload = json.loads(path.read_text())
    task = payload["task"]
    instance = make_instance(task["seed"], task["candidate_count"], sharing=task["sharing"],
                             cost_mode=task["cost_mode"], correlation=task["correlation"])
    if digest(payload["truth"]) != digest(instance.oracle.truth_export()):
        raise ValueError(f"analytic truth regeneration mismatch: {path.name}")
    checked = paired_vectors = snapshots_replayed = 0
    failures = []
    per_method = {}
    for run in payload["results"]:
        state = CertificationState(run["design"])
        checkpoint_at = {}
        for snapshot in run["snapshots"]:
            checkpoint_at.setdefault(snapshot["report"]["actions"], []).append(snapshot["report"])
        # Initial intervals and supplied predicate knowledge are also audited.
        errors = semantic_errors(state._snapshot(), state.intervals, run["design"], payload["truth"])
        if errors:
            failures.append({"method": run["method"], "action": 0, "errors": errors})
        for saved in checkpoint_at.get(0, []):
            if saved != state.report():
                raise ValueError("initial report replay mismatch")
            snapshots_replayed += 1
        for step, event in enumerate(run["events"], 1):
            if event["kind"] == "probe":
                aid = event["atom_id"]
                old = state.atoms[aid]["definition"]["predicate"]
                value = instance.oracle.reveal(old) == "TRUE"
                raw = {"origin": "controlled_simulation", "instance": payload["instance_id"],
                       "atom_id": aid, "underlying_atom": old, "value": value,
                       "binding_hash": state.atoms[aid]["binding_hash"]}
                if digest(raw) != event["evidence_hash"] or value != event["value"]:
                    raise ValueError("probe reconstruction/digest mismatch")
                state.observe_probe(aid, value, event["evidence_hash"], state.context_hash,
                                    binding_hash=event["binding_hash"])
            else:
                cid = event["candidate_id"]
                if state.counts[cid] != event["sample_start"]:
                    raise ValueError("non-prefix observation order")
                rows = instance.oracle.sample(cid, event["sample_start"], event["count"])
                raw = {"origin": "controlled_simulation", "instance": payload["instance_id"],
                       "candidate_id": cid, "sample_start": event["sample_start"], "samples": rows}
                if digest(raw) != event["raw_hash"] or digest(rows) != event["rows_hash"]:
                    raise ValueError("paired observations/digest mismatch")
                state.observe(cid, rows, event["raw_hash"], state.context_hash, event["graph_hash"])
                paired_vectors += len(rows)
            if state.events[-1] != event:
                raise ValueError("event replay mismatch")
            errors = semantic_errors(state._snapshot(), state.intervals, run["design"], payload["truth"])
            checked += 1
            if errors:
                failures.append({"method": run["method"], "action": step, "errors": errors})
            for saved in checkpoint_at.get(step, []):
                if saved != state.report():
                    raise ValueError("checkpoint report replay mismatch")
                snapshots_replayed += 1
        per_method[run["method"]] = {"action_states": len(run["events"]),
                                     "paired_vectors": sum(state.counts.values())}
    return {"instance": payload["instance_id"], "input_sha256": sha256(path.read_bytes()).hexdigest(),
            "runs": len(payload["results"]), "initial_states": len(payload["results"]),
            "action_states": checked, "paired_vectors": paired_vectors,
            "checkpoint_reports_replayed": snapshots_replayed, "failures": failures,
            "methods": per_method}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    paths = sorted((args.study / "instances").glob("*.json"))
    if args.limit is not None:
        paths = paths[:args.limit]
    if not paths:
        raise ValueError("no archived instances found")
    started = time.perf_counter()
    results = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(audit_instance, str(path)) for path in paths]
        for future in as_completed(futures):
            results.append(future.result())
            if len(results) % 30 == 0:
                print(json.dumps({"audited_instances": len(results), "of": len(paths)}), flush=True)
    results.sort(key=lambda x: x["instance"])
    summary = {"audit": "action-by-action semantic and evidence replay",
               "data_origin": "synthetic", "instances": len(results),
               "runs": sum(x["runs"] for x in results),
               "initial_states_checked": sum(x["initial_states"] for x in results),
               "action_states_checked": sum(x["action_states"] for x in results),
               "paired_vectors_reconstructed": sum(x["paired_vectors"] for x in results),
               "checkpoint_reports_replayed": sum(x["checkpoint_reports_replayed"] for x in results),
               "failed_states": sum(len(x["failures"]) for x in results),
               "elapsed_seconds": time.perf_counter()-started,
               "study_design_sha256": sha256((args.study / "study_design.json").read_bytes()).hexdigest(),
               "audit_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
               "interpretation": "Post-experiment software/semantic audit of archived simulation streams; not a new independent empirical trial."}
    args.output.mkdir(parents=True, exist_ok=True)
    snapshot_dir = args.output / "code_snapshot"
    snapshot_dir.mkdir(exist_ok=True)
    (snapshot_dir / "audit_certificates.py").write_bytes(Path(__file__).read_bytes())
    (args.output / "audit_summary.json").write_text(json.dumps(summary, indent=2)+"\n")
    (args.output / "audit_instances.json").write_text(json.dumps(results, indent=2)+"\n")
    print(json.dumps(summary, indent=2), flush=True)
    if summary["failed_states"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
