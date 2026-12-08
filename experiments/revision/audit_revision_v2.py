"""Replay revision-v2 decisions from archived raw rows, without a simulator.

Unlike the original seed-regeneration audit, this verifier reads the actual
compressed acquired rows, checks every payload hash and binding, reproduces
the chosen actions and all checkpoint reports, and checks certificate semantics.
It does not call make_instance, an outcome generator, or an acquisition oracle.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import gzip
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
import time

from experiments.archived_certification import reader_for


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


_SEMANTIC_REFERENCES = {}


def frozen_semantic_reference(study):
    """Use the exact archived semantic checker even after maintenance changes."""
    key = str(study.resolve())
    if key not in _SEMANTIC_REFERENCES:
        source = study / "code_snapshot/experiments/revision/audit_certificates.py"
        name = "experiments.revision._frozen_v2_semantics_" + sha256(key.encode()).hexdigest()[:12]
        spec = importlib.util.spec_from_file_location(name, source)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _SEMANTIC_REFERENCES[key] = module.semantic_errors
    return _SEMANTIC_REFERENCES[key]


def audit_seed(task):
    study, manifest = task
    study = Path(study)
    semantic_errors = frozen_semantic_reference(study)
    expected_reader_hash = json.loads((study / "study_design.json").read_bytes())[
        "source_sha256"]["src/egare_empirical/certification.py"]
    verified_readers = set()
    compressed = (study / manifest["path"]).read_bytes()
    if sha256(compressed).hexdigest() != manifest["sha256"]:
        raise ValueError("raw archive hash mismatch")
    raw = json.loads(gzip.decompress(compressed))
    if raw["seed"] != manifest["seed"] or raw["data_origin"] != "controlled_simulation":
        raise ValueError("raw archive identity/origin mismatch")
    if sum(map(len, raw["rows"].values())) != manifest["unique_paired_vectors"]:
        raise ValueError("raw vector count mismatch")
    counts = {"runs": 0, "initial_states": 0, "action_states": 0,
              "checkpoints_replayed": 0, "vector_uses": 0, "probe_payloads": 0,
              "failed_states": 0, "failure_examples": []}
    for path in sorted((study / "instances").glob(f"seed_{manifest['seed']}_probe*.json")):
        record = json.loads(path.read_bytes())
        if record["raw_archive"] != manifest:
            raise ValueError("instance/raw manifest mismatch")
        for run in record["results"]:
            counts["runs"] += 1
            reader = reader_for(run["initial_report"])
            if reader not in verified_readers:
                source = Path(reader.__init__.__code__.co_filename)
                if sha256(source.read_bytes()).hexdigest() != expected_reader_hash:
                    raise ValueError("selected certification reader differs from frozen study")
                verified_readers.add(reader)
            state = reader(run["design"])
            if state.report() != run["initial_report"]:
                raise ValueError("initial report mismatch")
            counts["initial_states"] += 1
            checkpoints = {}
            for snapshot in run["snapshots"]:
                checkpoints.setdefault(snapshot["report"]["actions"], []).append(snapshot["report"])
            for saved in checkpoints.get(0, []):
                if saved != state.report():
                    raise ValueError("budget-zero report mismatch")
                counts["checkpoints_replayed"] += 1
            probes = {payload["atom_id"]: payload for payload in run["probe_payloads"]}
            if len(probes) != len(run["probe_payloads"]):
                raise ValueError("duplicate one-shot probe payload")
            if len(run["events"]) != len(run["selection_log"]):
                raise ValueError("action/event length mismatch")
            for step, (event, selection) in enumerate(zip(run["events"], run["selection_log"]), 1):
                action = state.choose_action(run["method"])
                if action is None or selection != {"step": step, "key": action["key"],
                        "fairness_override": action["fairness_override"]}:
                    raise ValueError("acquisition decision replay mismatch")
                if action["kind"] != event["kind"] or action["cost"] != event["cost"]:
                    raise ValueError("action type/cost mismatch")
                if event["kind"] == "probe":
                    payload = probes[event["atom_id"]]
                    if action["atom_id"] != event["atom_id"] or digest(payload) != event["evidence_hash"]:
                        raise ValueError("probe payload/selection mismatch")
                    if payload["instance"] != record["instance_id"]:
                        raise ValueError("probe instance mismatch")
                    state.observe_probe(event["atom_id"], payload["value"], event["evidence_hash"],
                                        state.context_hash, binding_hash=payload["binding_hash"])
                    counts["probe_payloads"] += 1
                else:
                    cid, start, count = event["candidate_id"], event["sample_start"], event["count"]
                    if any(action[key] != event[key] for key in ("candidate_id", "sample_start", "count")):
                        raise ValueError("sample choice/range mismatch")
                    rows = raw["rows"][cid][start:start+count]
                    if len(rows) != count or digest(rows) != event["rows_hash"]:
                        raise ValueError("raw sample count/hash mismatch")
                    payload = {"origin": "controlled_simulation", "instance": record["instance_id"],
                               "candidate_id": cid, "sample_start": start, "samples": rows}
                    if digest(payload) != event["raw_hash"]:
                        raise ValueError("indexed sample payload mismatch")
                    state.observe(cid, rows, event["raw_hash"], state.context_hash, event["graph_hash"])
                    counts["vector_uses"] += count
                if state.events[-1] != event:
                    raise ValueError("replayed event mismatch")
                errors = semantic_errors(state._snapshot(), state.intervals, run["design"], record["truth"])
                counts["action_states"] += 1
                counts["failed_states"] += bool(errors)
                if errors and len(counts["failure_examples"]) < 10:
                    counts["failure_examples"].append({"instance": record["instance_id"],
                        "method": run["method"], "step": step, "errors": errors})
                for saved in checkpoints.get(step, []):
                    if state.report() != saved:
                        raise ValueError("checkpoint report mismatch")
                    counts["checkpoints_replayed"] += 1
    return {"seed": manifest["seed"], **counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    design = json.loads((args.study / "study_design.json").read_bytes())
    project = Path(__file__).resolve().parents[2]
    for name in ("src/egare_empirical/certification.py", "src/egare_empirical/models.py",
                 "experiments/revision/run_study.py"):
        if sha256((args.study / "code_snapshot" / name).read_bytes()).hexdigest() != design["source_sha256"][name]:
            raise ValueError(f"frozen study source changed: {name}")
    model_source = "src/egare_empirical/models.py"
    if sha256((project / model_source).read_bytes()).hexdigest() != design["source_sha256"][model_source]:
        raise ValueError("installed record model differs from archive")
    semantic_source = "experiments/revision/audit_certificates.py"
    if sha256((args.study / "code_snapshot" / semantic_source).read_bytes()).hexdigest() != design["source_sha256"][semantic_source]:
        raise ValueError("frozen semantic-auditor hash mismatch")
    manifest = json.loads((args.study / "raw_manifest.json").read_bytes())
    started = time.perf_counter()
    results = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(audit_seed, (str(args.study.resolve()), item)) for item in manifest]
        for future in as_completed(futures):
            results.append(future.result())
            print(json.dumps({"audited_seed_blocks": len(results), "of": len(manifest),
                              "elapsed_seconds": round(time.perf_counter()-started, 2)}), flush=True)
    results.sort(key=lambda r: r["seed"])
    summary = {"audit": "raw-row and bound-probe replay with action and semantic verification",
        "data_origin": "synthetic", "seed_blocks": len(results),
        **{key: sum(result[key] for result in results) for key in
           ("runs", "initial_states", "action_states", "checkpoints_replayed", "vector_uses", "probe_payloads", "failed_states")},
        "study_design_sha256": sha256((args.study / "study_design.json").read_bytes()).hexdigest(),
        "audit_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "elapsed_seconds": time.perf_counter()-started,
        "interpretation": "Reuses recorded exact model truth and frozen certifier; independently verifies raw file/decision/report consistency. Not independent application validation or independent statistical replications."}
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "audit_summary.json").write_bytes(canonical(summary) + b"\n")
    (args.output / "audit_seed_blocks.json").write_bytes(canonical(results) + b"\n")
    (args.output / "audit_revision_v2.py").write_bytes(Path(__file__).read_bytes())
    print(json.dumps(summary, indent=2), flush=True)
    if summary["failed_states"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
