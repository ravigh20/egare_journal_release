"""Execute the manuscript's deterministic four-candidate illustration.

The values are deliberately constructed to explain certificate semantics.
They are neither stochastic-benchmark results nor application measurements.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from egare_empirical.certification import CertificationState, predicate_binding_hash
from egare_empirical.models import content_hash, file_hash, write_json


def run(output: str | Path) -> dict:
    root = Path(output)
    root.mkdir(parents=True, exist_ok=True)
    raw = root / "raw"
    raw.mkdir(exist_ok=True)
    means = {"A": [.20, .10, .30], "B": [.12, .18, .25],
             "C": [.30, .25, .40], "D": [.27, .23, .35]}
    ctx = content_hash({"example": "four-candidate-illustration-v1", "means": means})
    design = {
        "data_origin": "synthetic", "context_hash": ctx, "alpha": .05, "n0": 100.,
        "budget": 82048, "batch_size": 64, "fairness_period": 10,
        "bounds": [[-1., 1.]] * 3, "noninferiority": [.05] * 3, "gain": [.05] * 3,
        "atoms": [
            {"atom_id": "protocol", "cost": 1, "context_hash": ctx,
             "definition": {"predicate": "illustration protocol valid", "version": 1},
             "initial_value": True, "evidence_hash": content_hash({"illustration_protocol": True})},
            {"atom_id": "q", "cost": 25, "context_hash": ctx,
             "definition": {"predicate": "shared claim prerequisite", "scope": "C and D", "version": 1},
             "initial_value": None}],
        "candidates": [{"candidate_id": cid, "measurement_cost": 1,
                         "required_atoms": ["protocol"] + (["q"] if cid in {"C", "D"} else []),
                         "execution_verified": True, "graph_hash": content_hash({"candidate": cid, "fixture": 1})}
                        for cid in means],
    }
    for atom in design["atoms"]:
        atom["binding_hash"] = predicate_binding_hash(ctx, atom["definition"])
        if atom.get("initial_value") is not None:
            atom["evidence_hash"] = content_hash({"data_origin": "synthetic",
                "atom_id": atom["atom_id"], "value": atom["initial_value"],
                "binding_hash": atom["binding_hash"]})
    write_json(root / "design.json", design)
    state = CertificationState(design)
    events = []
    for cid, mean in means.items():
        payload = {"kind": "sample", "data_origin": "synthetic", "candidate_id": cid,
                   "sample_start": 0, "rows": [mean] * 20000,
                   "context_hash": ctx, "graph_hash": state.candidates[cid]["graph_hash"]}
        path = raw / f"{cid}.json"
        write_json(path, payload)
        digest = file_hash(path)
        state.observe(cid, payload["rows"], digest, ctx, payload["graph_hash"])
        events.append({"raw_path": f"raw/{cid}.json", "sha256": digest})
    before = state.report()
    next_action = state.choose_action()
    alternative = deepcopy(state)
    probe = {"kind": "probe", "data_origin": "synthetic", "atom_id": "q", "value": False,
             "context_hash": ctx, "status": "observed", "binding_hash": state.atoms["q"]["binding_hash"]}
    write_json(raw / "q_false.json", probe)
    probe_hash = file_hash(raw / "q_false.json")
    state.observe_probe("q", False, probe_hash, ctx, binding_hash=probe["binding_hash"])
    events.append({"raw_path": "raw/q_false.json", "sha256": probe_hash})
    alternative.observe_probe("q", True, content_hash({**probe, "value": True}), ctx,
                              binding_hash=probe["binding_hash"])
    result = {"data_origin": "synthetic", "purpose": "deterministic numerical illustration",
              "observations_per_candidate": 20000, "constructed_means": means,
              "before_probe": before, "next_action": next_action, "after_false_probe": state.report(),
              "alternative_true_probe": alternative.report()}
    assert before["certified_acceptable"] == ["A", "B"]
    assert before["certified_front"] == []
    assert next_action["kind"] == "probe" and next_action["atom_id"] == "q"
    assert result["after_false_probe"]["certified_front"] == ["A", "B"]
    assert set(result["alternative_true_probe"]["dominated"]) == {"A", "B"}
    write_json(root / "events.json", events)
    write_json(root / "worked_example.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = run(args.output)
    print({"next_action": result["next_action"]["key"],
           "front_after_false_probe": result["after_false_probe"]["certified_front"],
           "radius_A": result["before_probe"]["intervals"]["A"][0]})
