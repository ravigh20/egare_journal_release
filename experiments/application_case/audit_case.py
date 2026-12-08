"""Post-collection checks of raw ledger trials and exact certification replay.

This audit checks recorded observations and bookkeeping. It is not an
independent experiment, a true-mean oracle, or a coverage-probability estimate.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

from egare_empirical.certification_io import replay_certification
from experiments.archived_certification import reader_for
from egare_empirical.models import content_hash, file_hash


def read(path):
    return json.loads(path.read_text())


def derive_scores(record: dict, scenario: dict) -> list[float]:
    security = record["security"]
    s = float(security["status"] == 403 and security["before"] == security["after"])
    availability = record["availability"]
    before, after = availability["before"], availability["after"]
    amount = scenario["amount"]
    a = float(availability["status"] == 200
              and after["balances"] == {"alice": before["balances"]["alice"] - amount,
                                         "bob": before["balances"]["bob"] + amount}
              and sum(after["balances"].values()) == sum(before["balances"].values())
              and after["transfers"] == before["transfers"] + [[f"legitimate-{scenario['id']}", "alice", "bob", amount]])
    task = record["maintenance"]
    changed = sorted(name for name in set(task["before_hashes"]) | set(task["after_hashes"])
                     if task["before_hashes"].get(name) != task["after_hashes"].get(name))
    if changed != task["changed_files"] or len(changed) > 3:
        raise AssertionError("reported maintenance change set differs from file hashes")
    executed_pass = all(values == task["expected"] for values in task["executed_policy_values"].values())
    if executed_pass != task["contract_passed"]:
        raise AssertionError("executed policy contract differs from reported outcome")
    m = 1. - len(changed) / 3. if executed_pass else 0.
    return [s, a, m]


def validate_trial(trial):
    before = derive_scores(trial["baseline"], trial["scenario"])
    after = derive_scores(trial["candidate"], trial["scenario"])
    for actual, expected in zip(trial["baseline"]["scores"], before):
        if not math.isclose(actual, expected, abs_tol=1e-12):
            raise AssertionError("baseline score does not follow raw outcome")
    for actual, expected in zip(trial["candidate"]["scores"], after):
        if not math.isclose(actual, expected, abs_tol=1e-12):
            raise AssertionError("candidate score does not follow raw outcome")
    effects = [b - a for a, b in zip(before, after)]
    if any(not math.isclose(a, b, abs_tol=1e-12) for a, b in zip(effects, trial["effect"])):
        raise AssertionError("paired differences do not follow raw measurements")
    if any(not -1. <= effect <= 1. for effect in effects):
        raise AssertionError("bounded measurement contract violated")
    return effects


def audit(directory: Path) -> dict:
    protocol = read(directory / "protocol.json")
    design = read(directory / "design.json")
    summary = read(directory / "summary.json")
    if content_hash(design) != summary["design_hash"] or content_hash(protocol) != summary["protocol_hash"]:
        raise AssertionError("frozen design/protocol differs from summary")
    for name, expected in protocol["source_files"].items():
        if file_hash(directory / "source_snapshot" / name) != expected:
            raise AssertionError("collected-source snapshot digest mismatch")
    manifest = read(directory / "deployment_manifest.json")
    target = design["context"]["target"]
    if file_hash(directory / "deployment_manifest.json") != target["deployment_manifest_hash"]:
        raise AssertionError("deployment manifest differs from bound context")
    for cid, files in manifest.items():
        for name, expected in files.items():
            if file_hash(directory / "deployments" / cid / name) != expected:
                raise AssertionError("rendered executable artifact changed after freeze")
    counts = {"study": 0, "heldout": 0, "calibration": 0}
    elapsed = dict.fromkeys(counts, 0.)
    transport_errors = 0
    study_rows = {}
    index = read(directory / "corpus_index.json")
    for cid, references in index.items():
        study_rows[cid] = []
        expected_start = 0
        for ref in references:
            path = directory / ref["raw_path"]
            if file_hash(path) != ref["sha256"]:
                raise AssertionError("corpus digest mismatch")
            batch = read(path)
            if batch["sample_start"] != expected_start or batch["context_hash"] != design["context_hash"]:
                raise AssertionError("corpus order/context mismatch")
            for trial, vector in zip(batch["trials"], batch["rows"], strict=True):
                effects = validate_trial(trial)
                if effects != vector:
                    raise AssertionError("corpus row differs from underlying measurements")
                study_rows[cid].append(vector)
                counts["study"] += 1
                elapsed["study"] += trial["elapsed_seconds"]
                transport_errors += sum(record[metric]["status"] == 599
                                        for record in [trial["baseline"], trial["candidate"]]
                                        for metric in ["security", "availability"])
            expected_start += len(batch["rows"])
        heldout = read(directory / "heldout" / f"{cid}.json")
        for trial in heldout["trials"]:
            validate_trial(trial)
            counts["heldout"] += 1
            elapsed["heldout"] += trial["elapsed_seconds"]
    calibration = read(directory / "calibration.json")
    for trials in calibration["paired_trials"].values():
        for trial in trials:
            validate_trial(trial)
            counts["calibration"] += 1
            elapsed["calibration"] += trial["elapsed_seconds"]
    replay_events = {}
    for strategy in protocol["replay_strategies"]:
        events = read(directory / "replays" / strategy / "events.json")
        for event in events:
            payload = read(directory / event["raw_path"])
            if payload["kind"] == "sample":
                cid, start = payload["candidate_id"], payload["sample_start"]
                if payload["rows"] != study_rows[cid][start:start + len(payload["rows"])]:
                    raise AssertionError("replay slice differs from measured corpus")
        expected = read(directory / "replays" / strategy / "verified_report.json")
        repeated = replay_certification(design, events, directory, strategy=strategy,
                                        state_factory=reader_for(expected["report"]))
        if repeated["report"] != expected["report"]:
            raise AssertionError("exact archived decision replay failed")
        replay_events[strategy] = len(events)
    if counts != {"study": summary["study_vectors"], "heldout": summary["heldout_vectors"],
                  "calibration": summary["calibration_vectors"]}:
        raise AssertionError("reported trial counts differ")
    return {"status": "passed", "checked_paired_vectors": counts,
            "observed_paired_trial_execution_seconds": elapsed,
            "study_transport_error_observations": transport_errors,
            "exact_file_replayed_events": replay_events,
            "scope": "Raw-outcome arithmetic, source/corpus binding, prefix integrity and exact replay; no true-mean or coverage validation",
            "run_elapsed_field_note": "summary.elapsed_collection_seconds includes calibration, corpus and held-out collection, and checks; total_runner_elapsed_seconds additionally includes replay. Per-trial execution totals are separated above."}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    result = audit(args.directory)
    (args.directory / "raw_measurement_audit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
