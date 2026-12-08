"""Replay the fixed-cap comparison from bound probes, charged actions, and archived raw rows."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import gzip
import json
from pathlib import Path

from run_fixed_caps import HISTORY, SNAPSHOT, file_hash, frozen_modules, read


def replay_seed(task):
    directory, audit = task
    seed = audit["seed"]
    fn = directory / audit["trace_file"]
    if file_hash(fn) != audit["trace_sha256"]:
        raise ValueError(f"Incorrect trace digest for seed {seed}")
    trace = json.loads(gzip.decompress(fn.read_bytes()))
    vector_archive = HISTORY / trace["historical_raw"]["path"]
    if file_hash(vector_archive) != trace["historical_raw"]["sha256"]:
        raise ValueError("Incorrect historical vector archive")
    raw = json.loads(gzip.decompress(vector_archive.read_bytes()))["rows"]
    for cid, addition in trace["extra_stream_suffixes"].items():
        assert len(raw.get(cid, [])) == addition["sample_start"]
        raw.setdefault(cid, []).extend(addition["rows"])
    historical = {price: read(HISTORY/"instances"/f"seed_{seed}_probe{price}.json")
                  for price in (1, 16, 64)}
    runner = frozen_modules()
    initial_states = action_states = vectors = probes = 0
    for run in trace["sessions"]:
        instance = historical[run["probe_cost_multiplier"]]
        state = runner.CertificationState(run["design"])
        first = state.report()
        assert run["requested_budget"] == state.budget
        assert first["report_hash"] == run["initial_report_hash"]
        assert not runner.semantic_errors(state._snapshot(), state.intervals, run["design"], instance["truth"])
        initial_states += 1
        facts = {p["atom_id"]: p for p in run["probe_payloads"]}
        for selection, event in zip(run["selection_log"], run["events"], strict=True):
            action = state.choose_action(run["method"])
            assert selection["key"] == action["key"] and selection["fairness_override"] == action["fairness_override"]
            assert event["kind"] == action["kind"] and event["cost"] == action["cost"]
            if event["kind"] == "sample":
                cid, n, count = action["candidate_id"], action["sample_start"], action["count"]
                assert cid == event["candidate_id"] and count == event["count"] and n == event["sample_start"]
                rows = raw[cid][n:n+count]
                assert len(rows) == count
                payload = {"origin": "controlled_simulation", "instance": instance["instance_id"],
                           "candidate_id": cid, "sample_start": n, "samples": rows}
                state.observe(cid, rows, runner.digest(payload), state.context_hash, state.candidates[cid]["graph_hash"])
                vectors += count
            else:
                aid = action["atom_id"]
                fact = facts[aid]
                assert fact["underlying_atom"] in instance["truth"]["evidence_truth"]
                assert fact["value"] == (instance["truth"]["evidence_truth"][fact["underlying_atom"]] == "TRUE")
                state.observe_probe(aid, fact["value"], runner.digest(fact), state.context_hash, binding_hash=fact["binding_hash"])
                probes += 1
            if state.events[-1] != event or runner.semantic_errors(state._snapshot(), state.intervals, run["design"], instance["truth"]):
                raise ValueError(f"Decision or certificate diverged in seed {seed}")
            action_states += 1
        assert state.choose_action(run["method"]) is None
        assert state.report() == run["report"]
    return {"seed": seed, "initial_states": initial_states, "action_states": action_states,
            "vector_uses": vectors, "probe_uses": probes, "reproduced_terminal_reports": len(trace["sessions"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    design = read(args.study/"design.json")
    for n, digest in design["frozen_code_sha256"].items():
        assert file_hash(SNAPSHOT / n) == digest
    summary = read(args.study/"summary.json")
    with ProcessPoolExecutor(max_workers=args.workers) as p:
        audits = list(p.map(replay_seed, [(args.study,a) for a in summary["seed_audits"]]))
    with (args.study/"metrics.csv").open() as f:
        metrics = list(csv.DictReader(f))
    unique = {(r["seed"],r["method"],r["probe_cost_multiplier"],r["requested_budget"]) for r in metrics}
    assert len(unique) == len(metrics) == 1890
    for a in summary["aggregates"]:
        group = [r for r in metrics if float(r["requested_budget"]) == a["requested_budget"]
                 and int(r["probe_cost_multiplier"]) == a["probe_cost_multiplier"] and r["method"] == a["method"]]
        assert len(group) == 30
        for k in ("front_recall","incremental_resolution_fraction","spent","first_front_restricted_cost",
                  "complete_nonempty_front_identified","empty_front_identified","any_true_front_certified"):
            vals = [float(r[k]) for r in group if r[k] != ""]
            assert a[k]["n"] == len(vals) and abs(sum(vals)/len(vals)-a[k]["mean"]) < 1e-8
    totals = {k: sum(v[k] for v in audits) for k in audits[0] if k!="seed"}
    result = {"audit": "Frozen-policy action choices and certificate semantics replayed from acquired raw data.",
              "design_sha256": file_hash(args.study/"design.json"), "auditor_sha256": file_hash(Path(__file__)),
              "aggregates_recomputed_from_per_seed_rows": len(summary["aggregates"]),
              "seed_audits": audits, **totals}
    with args.output.open("x") as f:
        json.dump(result,f,indent=2);f.write("\n")
    print(totals)


if __name__ == "__main__":
    main()
