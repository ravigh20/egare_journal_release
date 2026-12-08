"""Explicitly replay an old study under its archived legacy evidence contract.

This adapter never manufactures missing bindings and never rewrites an old
design, attestation, or report. It loads the archived certifier and sampler
after checking their recorded hashes, then uses the supplied archived audit.
Success validates historical consistency only, not the new strict contract.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
import time


def load_source(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their defining module here
    spec.loader.exec_module(module)
    return module


_AUDIT_CACHE = {}


def audit_path(task):
    study, audit_source, instance_path = map(Path, task)
    cache_key = (str(study), str(audit_source))
    if cache_key not in _AUDIT_CACHE:
        frozen = study / "code_snapshot"
        suffix = sha256(str(study).encode()).hexdigest()[:12]
        certifier = load_source(f"egare_empirical._legacy_certifier_{suffix}", frozen / "certification.py")
        simulator = load_source(f"experiments.revision._legacy_simulator_{suffix}", frozen / "sam_simulator.py")
        auditor = load_source(f"experiments.revision._legacy_auditor_{suffix}", audit_source)
        # Explicit historical-contract selection. No archived evidence is
        # relabeled or passed off as satisfying the current strict contract.
        auditor.CertificationState = certifier.CertificationState
        auditor.make_instance = simulator.make_instance
        _AUDIT_CACHE[cache_key] = auditor
    return _AUDIT_CACHE[cache_key].audit_instance(str(instance_path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--audit-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    design = json.loads((args.study / "study_design.json").read_bytes())
    source_hashes = {}
    for name in ("certification.py", "sam_simulator.py"):
        path = args.study / "code_snapshot" / name
        actual = sha256(path.read_bytes()).hexdigest()
        if actual != design["code_sha256"][name]:
            raise ValueError(f"archived source hash mismatch: {name}")
        source_hashes[name] = actual
    source_hashes["audit_certificates.py"] = sha256(args.audit_source.read_bytes()).hexdigest()
    archived_audit_summary = args.audit_source.parent.parent / "audit_summary.json"
    if archived_audit_summary.exists():
        expected = json.loads(archived_audit_summary.read_bytes())["audit_source_sha256"]
        if source_hashes["audit_certificates.py"] != expected:
            raise ValueError("archived audit source hash mismatch")
    paths = sorted((args.study / "instances").glob("*.json"))
    if args.limit is not None:
        paths = paths[:args.limit]
    if not paths:
        raise ValueError("no historical instances selected")
    results = []
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(audit_path, (str(args.study.resolve()), str(args.audit_source.resolve()), str(p.resolve())))
                   for p in paths]
        for future in as_completed(futures):
            results.append(future.result())
    results.sort(key=lambda row: row["instance"])
    summary = {"contract": "explicit historical legacy evidence contract; does not validate the current strict binding contract",
        "archive_mutated": False, "new_bindings_manufactured": False,
        "instances": len(results), "runs": sum(x["runs"] for x in results),
        "initial_states_checked": sum(x["initial_states"] for x in results),
        "action_states_checked": sum(x["action_states"] for x in results),
        "checkpoint_reports_replayed": sum(x["checkpoint_reports_replayed"] for x in results),
        "failed_states": sum(len(x["failures"]) for x in results),
        "archived_sources_sha256": source_hashes,
        "adapter_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "elapsed_seconds": time.perf_counter() - started}
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "audit_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (args.output / "audit_instances.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(summary, indent=2), flush=True)
    if summary["failed_states"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
