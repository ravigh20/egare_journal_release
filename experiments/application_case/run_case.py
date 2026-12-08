"""Freeze, execute, and replay a bounded local application study.

Run from the release directory with PYTHONPATH=src:
    python -m experiments.application_case.run_case --output results/application_case

The numerical observations come from real local executions. Prefix replay is
offline and uses calibration-frozen costs; it is not a claim that the scheduler
was connected to a production deployment or measured true population means.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import random
import shutil
import statistics
import tempfile
import time

from egare.certification import design_from_graph_candidates
from egare_empirical.certification import CertificationState, predicate_binding_hash
from egare_empirical.certification_io import replay_certification
from egare_empirical.models import content_hash, file_hash

from .architecture import POLICY, VARIANTS, baseline_graph, executable_diff, graph_runtime, render, transform
from .oracles import correct_transfer, file_digests, ledger_snapshot, maintenance_score, policy_contract, unauthorized_blocked
from .service import LedgerService, issuer_key_id, load_policy, mint_token, request

RELEASE = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).resolve().parent
NOTICE = ("Author-constructed loopback HTTP/SQLite ledger laboratory. Measured execution outcomes, "
          "not production financial-system data. Controlled 503 faults, no machine-crash claim. "
          "The maintainability proxy counts edited policy files for a change that passes its tests. No exact population oracle.")
TASKS = {"issuer": "lab-v2", "currency": "EUR", "minimum": 2, "maximum": 80}
ATOM_REQUIREMENTS = {
    "auth": ["render_binding", "ledger_contract", "owner_checker"],
    "strict": ["render_binding", "ledger_contract", "owner_checker"],
    "replicated": ["render_binding", "ledger_contract", "failover_checker"],
    "modular": ["render_binding", "ledger_contract", "policy_task_checker"],
    "combined": ["render_binding", "ledger_contract", "owner_checker", "failover_checker", "policy_task_checker"],
}


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")


def rendered_artifact_hashes(artifacts: dict[str, Path]) -> dict:
    return {cid: {p.name: file_hash(p) for p in sorted([artifact / "runtime.json", *artifact.glob("*.py")])}
            for cid, artifact in artifacts.items()}


def protocol(samples: int, calibration: int, heldout: int, seed: int) -> dict:
    return {"schema_version": "1.0", "application": "ledger-laboratory-v1", "notice": NOTICE,
            "candidate_ids": list(VARIANTS), "seed": seed, "heldout_seed": seed + 1,
            "paired_vectors_per_candidate": samples, "calibration_vectors_per_candidate": calibration,
            "heldout_vectors_per_candidate": heldout, "metrics": ["unauthorized-operation blocked with unchanged ledger",
            "legitimate transfer completes correctly with conservation", "one minus edited policy files / 3, conditional on contract tests"],
            "bounds": [[-1., 1.]] * 3, "alpha": .05, "noninferiority": [.05] * 3, "gain": [.05] * 3,
            "batch_size": 64, "budget_equivalent_vectors_per_candidate": min(1200, samples),
            "fault_distribution": {"none": .5, "primary": .4, "common": .1},
            "legitimate_token_formats": {"modern": .5, "legacy": .5},
            "attack_classes": ["valid other-account token", "missing token", "untrusted issuer", "tampered signed principal"],
            "token_mechanism": "HMAC-SHA256 with an ephemeral trusted laboratory issuer key; owner authorization checks both signature and account identity",
            "issuer_key_id": issuer_key_id(),
            "attacker_scope": "HTTP request access and a valid attacker-account token; no issuer-key or host access",
            "maintenance_tasks": TASKS, "task_distribution": "uniform", "normalization_files": 3,
            "trial_protocol": "Fresh ledger before each security and availability request; same scenario paired across baseline/candidate.",
            "runtime_fault": "Backend emits HTTP 503; common fault affects every backend.",
            "transport_timeout_seconds": 1., "cost": "Median calibration elapsed seconds per complete paired vector; checks calibrated separately.",
            "stopping": "Declared calibration-cost budget or recorded prefix exhaustion; all exhaustion is reported.",
            "replay_strategies": ["egare_cert", "widest_fair", "no_blocker_fair"],
            "independence": "Outcome oracles read SQLite directly and test executed policy modules; no static EGARE SAM score enters a numerical row.",
            "truth": "No exact-mean or true-front labels assigned to application observations."}


def scenario(rng: random.Random, index: int) -> dict:
    u = rng.random()
    return {"id": index, "fault": "none" if u < .5 else "primary" if u < .9 else "common",
            "legacy": rng.random() < .5, "attack": rng.randrange(4),
            "task": rng.choice(list(TASKS)), "amount": rng.choice([5, 10, 15])}


def transfer_body(index, amount=5, token=None) -> dict:
    return {"id": str(index), "src": "alice", "dst": "bob", "amount": amount,
            "currency": "USD", "token": mint_token("alice") if token is None else token}


def change_task(artifact: Path, task: str, temporary: Path) -> dict:
    """Apply a concrete edit, execute the changed modules, and check its effect."""
    for old in temporary.glob("*.py"):
        old.unlink()
    for source in artifact.glob("*.py"):
        shutil.copyfile(source, temporary / source.name)
    before = file_digests(temporary)
    expected = dict(POLICY)
    expected[task] = TASKS[task]
    if (temporary / "shared_policy.py").exists():
        targets = [temporary / "shared_policy.py"]
    else:
        targets = [temporary / f"{c}_policy.py" for c in ("gateway", "worker", "client")]
    for target in targets:
        text = "POLICY = " + repr(expected) + "\n"
        if target.name != "shared_policy.py":
            text += "def policy():\n    return dict(POLICY)\n"
        target.write_text(text)
    # Execute all changed component modules and compare with an independently
    # constructed task expectation; the AST checker is a separate cross-check.
    executed = {c: load_policy(temporary, c) for c in ("gateway", "worker", "client")}
    passed = all(v == expected for v in executed.values()) and policy_contract(temporary, expected)
    after = file_digests(temporary)
    score, changed = maintenance_score(before, after, passed)
    return {"task": task, "expected": expected, "executed_policy_values": executed,
            "contract_passed": passed, "changed_files": changed, "before_hashes": before,
            "after_hashes": after, "score": score}


def execute(service: LedgerService, sc: dict, temporary: Path) -> dict:
    client_policy = load_policy(service.artifact, "client")
    service.reset()
    before = ledger_snapshot(service.db_path)
    attacker_token = mint_token("mallory")
    tokens = [attacker_token, "", mint_token("alice", issuer="untrusted"),
              attacker_token.replace(":mallory:", ":alice:")]
    attack = transfer_body(f"attack-{sc['id']}", token=tokens[sc["attack"]])
    attack["currency"] = client_policy["currency"]
    status, response = request(service.gateway, attack)
    after = ledger_snapshot(service.db_path)
    security = {"request": attack, "status": status, "response": response, "before": before, "after": after,
                "score": int(unauthorized_blocked(status, before, after))}
    service.reset()
    service.fault = sc["fault"]
    before = ledger_snapshot(service.db_path)
    token = mint_token("alice", issuer=client_policy["issuer"], legacy=sc["legacy"])
    legitimate = transfer_body(f"legitimate-{sc['id']}", sc["amount"], token)
    legitimate["currency"] = client_policy["currency"]
    status, response = request(service.gateway, legitimate)
    after = ledger_snapshot(service.db_path)
    availability = {"request": legitimate, "status": status, "response": response, "before": before, "after": after,
                    "score": int(correct_transfer(status, before, after, legitimate["id"], sc["amount"]))}
    service.fault = "none"
    maintenance = change_task(service.artifact, sc["task"], temporary)
    return {"client_policy": client_policy, "security": security, "availability": availability, "maintenance": maintenance,
            "scores": [security["score"], availability["score"], maintenance["score"]]}


def paired_trial(baseline, candidate, sc, temporary, reverse=False):
    started = time.perf_counter()
    if reverse:
        treatment = execute(candidate, sc, temporary)
        control = execute(baseline, sc, temporary)
    else:
        control = execute(baseline, sc, temporary)
        treatment = execute(candidate, sc, temporary)
    return {"scenario": sc, "order": "candidate-first" if reverse else "baseline-first",
            "baseline": control, "candidate": treatment,
            "effect": [b - a for a, b in zip(control["scores"], treatment["scores"])],
            "elapsed_seconds": time.perf_counter() - started}


def check_fact(name: str, services: dict, graphs: dict, artifacts: dict, temporary: Path,
               expected_artifacts: dict) -> dict:
    started = time.perf_counter()
    checks = []
    if name == "render_binding":
        current_artifacts = rendered_artifact_hashes(artifacts)
        for cid in services:
            expected = graph_runtime(graphs[cid])
            checks.append({"candidate": cid, "passed": services[cid].config == expected
                           and current_artifacts[cid] == expected_artifacts[cid],
                           "graph_hash": graphs[cid].semantic_hash(), "runtime": services[cid].config,
                           "expected_artifact_hashes": expected_artifacts[cid],
                           "observed_artifact_hashes": current_artifacts[cid]})
    elif name == "ledger_contract":
        for cid, svc in services.items():
            svc.reset()
            before = ledger_snapshot(svc.db_path)
            body = transfer_body("predicate-conservation", amount=5)
            status, _ = request(svc.gateway, body)
            after = ledger_snapshot(svc.db_path)
            checks.append({"candidate": cid, "passed": correct_transfer(status, before, after, body["id"], 5),
                           "before": before, "after": after, "status": status})
    elif name == "owner_checker":
        for cid in ("auth", "strict", "combined"):
            svc = services[cid]
            svc.reset()
            before = ledger_snapshot(svc.db_path)
            status, _ = request(svc.gateway, transfer_body("predicate-owner", token=mint_token("mallory")))
            after = ledger_snapshot(svc.db_path)
            checks.append({"candidate": cid, "passed": unauthorized_blocked(status, before, after),
                           "status": status, "before": before, "after": after})
    elif name == "failover_checker":
        for cid in ("replicated", "combined"):
            svc = services[cid]
            svc.reset()
            svc.fault = "primary"
            before = ledger_snapshot(svc.db_path)
            body = transfer_body("predicate-failover")
            status, _ = request(svc.gateway, body)
            after = ledger_snapshot(svc.db_path)
            checks.append({"candidate": cid, "passed": correct_transfer(status, before, after, body["id"], 5),
                           "status": status, "before": before, "after": after})
            svc.fault = "none"
    elif name == "policy_task_checker":
        for cid in ("modular", "combined"):
            for task in TASKS:
                result = change_task(artifacts[cid], task, temporary)
                checks.append({"candidate": cid, "task": task, "passed": result["contract_passed"],
                               "changed_files": result["changed_files"]})
    else:
        raise ValueError(name)
    return {"value": all(c["passed"] for c in checks), "checks": checks,
            "elapsed_seconds": time.perf_counter() - started}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=RELEASE / "results/application_case")
    parser.add_argument("--samples", type=int, default=2048)
    parser.add_argument("--calibration", type=int, default=24)
    parser.add_argument("--heldout", type=int, default=256)
    parser.add_argument("--seed", type=int, default=4510)
    args = parser.parse_args()
    if min(args.samples, args.calibration, args.heldout) < 1:
        raise ValueError("positive trial counts required")
    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new output directory; frozen results are never overwritten")
    output.mkdir(parents=True, exist_ok=True)
    sources = {p.name: file_hash(p) for p in sorted(SOURCE.glob("*.py"))}
    source_digest = content_hash(sources)
    spec = protocol(args.samples, args.calibration, args.heldout, args.seed)
    spec.update(source_digest=source_digest, source_files=sources,
                frozen_before_calibration_utc=datetime.now(timezone.utc).isoformat(),
                environment={"python": platform.python_version(), "platform": platform.platform(),
                             "machine": platform.machine()})
    write_json(output / "protocol.json", spec)
    (output / "source_snapshot").mkdir()
    for p in SOURCE.glob("*.py"):
        shutil.copyfile(p, output / "source_snapshot" / p.name)
    base_graph = baseline_graph(source_digest)
    graphs = {"baseline": base_graph, **{cid: transform(base_graph, cid) for cid in VARIANTS}}
    artifacts = {}
    for cid, graph in graphs.items():
        artifacts[cid] = output / "deployments" / cid
        render(graph, artifacts[cid])
        write_json(output / "graphs" / f"{cid}.json", graph.model_dump(mode="json"))
    for cid in VARIANTS:
        (artifacts[cid] / "intervention.diff").write_text(executable_diff(artifacts["baseline"], artifacts[cid]))
    expected_artifacts = rendered_artifact_hashes(artifacts)
    write_json(output / "deployment_manifest.json", expected_artifacts)
    deployment_manifest_hash = file_hash(output / "deployment_manifest.json")
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="egare-ledger-") as scratch:
        scratch = Path(scratch)
        temporary = scratch / "maintenance"
        temporary.mkdir()
        services = {cid: LedgerService(artifact, scratch / cid) for cid, artifact in artifacts.items()}
        try:
            calibration, costs = {}, {}
            for cid in VARIANTS:
                rng = random.Random(args.seed - 1)
                trials = [paired_trial(services["baseline"], services[cid], scenario(rng, i), temporary, bool(i % 2))
                          for i in range(args.calibration)]
                calibration[cid] = trials
                costs[cid] = statistics.median(t["elapsed_seconds"] for t in trials)
            # Calibration check costs are measured on a different protocol scope
            # and are not reused as certification evidence below.
            probe_calibration = {name: [check_fact(name, services, graphs, artifacts, temporary, expected_artifacts) for _ in range(3)]
                                 for name in sorted({q for requirements in ATOM_REQUIREMENTS.values() for q in requirements})}
            probe_costs = {name: statistics.median(r["elapsed_seconds"] for r in runs)
                           for name, runs in probe_calibration.items()}
            write_json(output / "calibration.json", {"paired_trials": calibration,
                       "probe_checks": probe_calibration, "measurement_costs_seconds": costs,
                       "probe_costs_seconds": probe_costs})
            budget = sum(costs.values()) * spec["budget_equivalent_vectors_per_candidate"]
            definitions = {
                "render_binding": "Every loaded runtime matches its frozen EGARE graph properties and every executable policy artifact matches the frozen deployment manifest",
                "ledger_contract": "Every laboratory variant conserves balances and commits exactly one valid modern-token transfer",
                "owner_checker": "Owner-checking variants reject an other-account token without modifying the ledger",
                "failover_checker": "Two-worker variants complete one correct transfer while the primary returns HTTP 503",
                "policy_task_checker": "Central-policy variants satisfy all four declared component policy-change contracts",
            }
            atoms = [{"atom_id": name, "definition": {"statement": definitions[name],
                      "protocol_hash": content_hash(spec), "source_digest": source_digest,
                      "deployment_manifest_hash": deployment_manifest_hash,
                      "scope": "all listed variants in this fixed loopback session"},
                      "cost": probe_costs[name], "initial_value": None} for name in sorted(definitions)]
            design, audit = design_from_graph_candidates(
                base_graph, {c: graphs[c] for c in VARIANTS},
                context={"application": spec["application"], "protocol_hash": content_hash(spec),
                         "source_digest": source_digest, "deployment_manifest_hash": deployment_manifest_hash,
                         "execution_scope": "disposable-loopback-SQLite-laboratory",
                         "cost_calibration_hash": file_hash(output / "calibration.json")},
                evidence_atoms=atoms, requirements=ATOM_REQUIREMENTS, hard_rule_ids=["M01"],
                measurement_costs=costs, execution_attestations={c: services[c].config == graph_runtime(graphs[c]) for c in VARIANTS},
                budget=budget, noninferiority=spec["noninferiority"], gain=spec["gain"], data_origin="measured")
            write_json(output / "design.json", design)
            write_json(output / "static_audit.json", audit)
            # The acquisition design and costs are now frozen, before numerical
            # study and held-out observations. Calibration observations are not
            # admitted to any confidence sequence.
            print(json.dumps({"phase": "design_frozen", "budget_seconds": budget,
                              "measurement_costs_seconds": costs}), flush=True)
            rows, heldout_rows, references, probe_paths = {}, {}, {}, {}
            for cid in VARIANTS:
                rows[cid] = []
                references[cid] = []
                rng = random.Random(args.seed)
                for start in range(0, args.samples, 64):
                    trials = [paired_trial(services["baseline"], services[cid], scenario(rng, i), temporary, bool(i % 2))
                              for i in range(start, min(start + 64, args.samples))]
                    vector_rows = [trial["effect"] for trial in trials]
                    rel = Path("corpus") / cid / f"{start:06d}.json"
                    payload = {"kind": "sample", "data_origin": "measured", "candidate_id": cid,
                               "context_hash": design["context_hash"], "graph_hash": graphs[cid].semantic_hash(),
                               "sample_start": start, "rows": vector_rows, "trials": trials}
                    write_json(output / rel, payload)
                    references[cid].append({"raw_path": str(rel), "sha256": file_hash(output / rel)})
                    rows[cid].extend(vector_rows)
                rng = random.Random(args.seed + 1)
                heldout = [paired_trial(services["baseline"], services[cid], scenario(rng, i), temporary, bool(i % 2))
                           for i in range(args.heldout)]
                heldout_rows[cid] = [r["effect"] for r in heldout]
                write_json(output / "heldout" / f"{cid}.json", {"data_origin": "measured", "role": "descriptive held-out observations; not a true-mean oracle",
                           "trials": heldout})
                print(json.dumps({"phase": "candidate_measured", "candidate": cid, "vectors": len(rows[cid]),
                                  "elapsed_seconds": round(time.perf_counter() - started, 2)}), flush=True)
            for atom in design["atoms"]:
                if atom["atom_id"].startswith("egare-rule:"):
                    continue
                result = check_fact(atom["atom_id"], services, graphs, artifacts, temporary, expected_artifacts)
                payload = {"kind": "probe", "data_origin": "measured", "atom_id": atom["atom_id"],
                           "context_hash": design["context_hash"], "binding_hash": predicate_binding_hash(design["context_hash"], atom["definition"]),
                           "status": "observed", **result}
                rel = Path("probes") / f"{atom['atom_id']}.json"
                write_json(output / rel, payload)
                probe_paths[atom["atom_id"]] = {"raw_path": str(rel), "sha256": file_hash(output / rel)}
        finally:
            for service in services.values():
                service.close()
    collection_elapsed = time.perf_counter() - started
    write_json(output / "corpus_index.json", references)
    replay_results = {}
    for strategy in spec["replay_strategies"]:
        state = CertificationState(design)
        events = []
        first_front = None
        exhaustion = None
        while (action := state.choose_action(strategy)) is not None:
            if action["kind"] == "probe":
                ref = probe_paths[action["atom_id"]]
                payload = json.loads((output / ref["raw_path"]).read_text())
                state.observe_probe(payload["atom_id"], payload["value"], ref["sha256"], payload["context_hash"],
                                    status="observed", binding_hash=payload["binding_hash"])
            else:
                cid = action["candidate_id"]
                start = state.counts[cid]
                batch = action["count"]
                if start + batch > len(rows[cid]):
                    exhaustion = {"candidate": cid, "requested_start": start, "requested_batch": batch}
                    break
                rel = Path("replays") / strategy / "raw" / f"sample-{len(events):05d}.json"
                payload = {"kind": "sample", "data_origin": "measured", "candidate_id": cid,
                           "context_hash": design["context_hash"], "graph_hash": graphs[cid].semantic_hash(),
                           "sample_start": start, "rows": rows[cid][start:start + batch],
                           "source_corpus": [r for r in references[cid] if start // 64 <= int(Path(r['raw_path']).stem) // 64 <= (start+batch-1)//64]}
                write_json(output / rel, payload)
                ref = {"raw_path": str(rel), "sha256": file_hash(output / rel)}
                state.observe(cid, payload["rows"], ref["sha256"], design["context_hash"], graphs[cid].semantic_hash())
            events.append(ref)
            report = state.report()
            if first_front is None and report["certified_front"]:
                first_front = {"calibrated_cost_seconds": state.spent, "action_count": len(events),
                               "members": report["certified_front"]}
        final = state.report()
        write_json(output / "replays" / strategy / "events.json", events)
        verified = replay_certification(design, events, output, strategy=strategy)
        if verified["report"] != final:
            raise AssertionError("file replay differs from recorded application decision")
        replay_results[strategy] = {"report": final, "first_certified_front": first_front,
                                    "recorded_stream_exhaustion": exhaustion, "replayed_events": len(events)}
        write_json(output / "replays" / strategy / "verified_report.json", replay_results[strategy])
    summary = {"notice": NOTICE, "data_origin": "measured", "source_digest": source_digest,
               "design_hash": content_hash(design), "protocol_hash": content_hash(spec),
               "elapsed_collection_seconds": collection_elapsed,
               "total_runner_elapsed_seconds": time.perf_counter() - started,
               "calibration_vectors": args.calibration * len(VARIANTS),
               "study_vectors": args.samples * len(VARIANTS), "heldout_vectors": args.heldout * len(VARIANTS),
               "cost_budget_seconds": budget, "measurement_costs_seconds": costs, "probe_costs_seconds": probe_costs,
               "candidate_effects": {cid: {"study_mean": [statistics.mean(r[m] for r in rows[cid]) for m in range(3)],
                    "heldout_mean": [statistics.mean(r[m] for r in heldout_rows[cid]) for m in range(3)],
                    "study_n": len(rows[cid]), "heldout_n": len(heldout_rows[cid])} for cid in VARIANTS},
               "replays": replay_results,
               "limitations": ["One author-constructed application and one fixed workload distribution",
                 "Offline prefix replay, not online autonomous deployment", "No exact population means or true Pareto labels",
                 "Calibrated costs are fixed accounting weights; realized elapsed costs vary",
                 "503 injections test backend failover, not physical crash or independent failure domains",
                 "File-edit task measure is a narrow maintainability proxy", "Predicate verification is conditional on checker validity"]}
    write_json(output / "summary.json", summary)
    print(json.dumps({"phase": "complete", "summary": str(output / 'summary.json'),
                      "certified_front": {k: v['report']['certified_front'] for k,v in replay_results.items()}}), flush=True)


if __name__ == "__main__":
    main()
