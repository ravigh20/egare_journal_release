"""Compare two classifiers at identical evidence states and replay the measured ledger.

Run from the release directory with PYTHONPATH=src:. and
python -m experiments.implication_audit --output results/implication_certification
"""
import argparse
from collections import Counter
from copy import deepcopy
from itertools import product
import json
from pathlib import Path

from egare_empirical.certification import CertificationState, predicate_binding_hash
from egare_empirical.certification_io import replay_certification
from egare_empirical.models import content_hash, file_hash, write_json
from experiments.archived_certification import historical_state
from experiments.revision.audit_certificates import semantic_errors


def digest_report(saved):
    payload = dict(saved)
    archived = payload.pop("report_hash")
    if content_hash(payload) != archived:
        raise AssertionError("archived report digest mismatch")


def fixed_evidence(archive):
    totals, by_budget, changes, inputs = Counter(), {}, [], {}
    for path in sorted((archive / "instances").glob("*.json")):
        inputs[path.name] = file_hash(path)
        record = json.loads(path.read_bytes())
        for run in record["results"]:
            state = CertificationState(run["design"])
            for snap in run["snapshots"]:
                old = snap["report"]
                digest_report(old)
                # Reclassify the exact same already-audited bounds and facts.
                # We do not replay a different scheduler on these checkpoints.
                state.intervals = deepcopy(old["intervals"])
                state.atoms = deepcopy(old["evidence"])
                state.inconsistent = old["inconsistent"]
                new = state._snapshot()
                errors = semantic_errors(new, state.intervals, run["design"], record["truth"])
                if errors:
                    raise AssertionError(f"{path.name}: {errors}")
                old_possible, new_possible = set(old["possible_front"]), set(new["possible_front"])
                old_front, new_front = set(old["certified_front"]), set(new["certified_front"])
                if not new_possible <= old_possible or not old_front <= new_front:
                    raise AssertionError("new classifier weakened a certificate")
                reduced, certified = sorted(old_possible-new_possible), sorted(new_front-old_front)
                local = dict(checkpoints=1, narrower_outer_bound=int(bool(reduced)),
                             candidates_removed=len(reduced), certified_front_additions=len(certified))
                totals.update(local)
                by_budget.setdefault(str(snap["requested_budget"]), Counter()).update(local)
                if reduced or certified:
                    changes.append(dict(instance=path.name, policy=run["method"],
                                        requested_budget=snap["requested_budget"],
                                        removed=reduced, additional_certified=certified))
    assert totals["checkpoints"] == 30 * 3 * 7 * 4
    return {"comparison": "fixed evidence at historical interruption checkpoints; dependent states",
            "archive_states": dict(totals), "by_budget": by_budget,
            "matched_changes": changes, "instance_sha256": inputs}


def constructed_cases():
    results = []
    for relation, separated in product(("same", "nested", "unrelated", "verified"), (False, True)):
        labels = {"same": (["q"], ["q"]), "nested": (["q"], ["q", "r"]),
                  "unrelated": (["q"], ["r"]), "verified": (["q"], ["r"])}[relation]
        ctx = content_hash({"relation": relation, "separated": separated})
        atoms = []
        for q in sorted(set(labels[0]+labels[1])):
            definition = {"predicate": q, "scope": "constructed implication assay"}
            binding = predicate_binding_hash(ctx, definition)
            known = q == "q" and relation == "verified"
            atoms.append(dict(atom_id=q, definition=definition, context_hash=ctx,
                              binding_hash=binding, cost=25., initial_value=True if known else None,
                              evidence_hash=content_hash({"attested": binding}) if known else None))
        design = dict(data_origin="synthetic", context_hash=ctx, alpha=.05, n0=100.,
                      bounds=[[-1., 1.]]*3, budget=4096, atoms=atoms,
                      candidates=[dict(candidate_id=i, measurement_cost=1., required_atoms=list(qs),
                                       execution_verified=True, graph_hash=content_hash({"node":i}))
                                  for i, qs in zip(("A", "B"),labels)])
        reports = []
        for state_factory in (historical_state(), CertificationState):
            s = state_factory(design)
            for i, mean in (("A", .76 if separated else .22), ("B", .19)):
                rows = [[mean]*3]*512
                s.observe(i, rows, content_hash({"row":mean,"id":i}),ctx,s.candidates[i]["graph_hash"])
            reports.append(s.report())
        before, after = reports
        differences = sorted(set(before["possible_front"])-set(after["possible_front"]))
        expected = ["B"] if separated and relation in ("same","nested") else []
        if differences != expected:
            raise AssertionError("unexpected constructed result")
        results.append(dict(relation=relation, separated=separated, vectors_per_candidate=512,
                            lower_upper=after["intervals"], old_outer=before["possible_front"],
                            new_outer=after["possible_front"], newly_pruned=differences,
                            witnesses=after["witnesses"]))
    return results


def measured_reports(base, output):
    design = json.loads((base/"design.json").read_bytes())
    results = {}
    output.mkdir(parents=True,exist_ok=True)
    for folder in sorted((base/"replays").iterdir()):
        events = json.loads((folder/"events.json").read_bytes())
        saved = json.loads((folder/"verified_report.json").read_bytes())["report"]
        digest_report(saved)
        historical = replay_certification(design, events, base, folder.name,
                                           state_factory=historical_state())["report"]
        if historical != saved:
            raise AssertionError("historical ledger replay differs")
        updated = replay_certification(design, events, base, folder.name)["report"]
        for key in ("spent", "trace_hash", "possible_front", "certified_front", "unresolved", "excluded"):
            if historical[key] != updated[key]:
                raise AssertionError(f"measured fixed-evidence comparison differs in {key}")
        write_json(output/(folder.name+".json"), updated)
        results[folder.name] = dict(events=len(events), exact_historical_replay=True,
                                    trace_hash=updated["trace_hash"], reason=updated["stopping_reason"],
                                    unresolved=updated["unresolved"])
    return results


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--output", type=Path, required=True)
    args = arg.parse_args()
    root = Path(__file__).resolve().parents[1]
    args.output.mkdir(parents=True, exist_ok=True)
    outcomes = fixed_evidence(root/"results/certification_revision_v2_20261201")
    cases = constructed_cases()
    outputs = measured_reports(root/"results/application_case",args.output/"ledger_reports")
    write_json(args.output/"ablation.json", {"code_sha256":file_hash(__file__),
        "classifier_sha256":file_hash(root/"src/egare_empirical/certification.py"),
        "numerical_fixture":"512 equal constructed vectors per candidate, three coordinates;"
        " no stochastic, cost-saving, or population claim", "constructed": cases,
        "historical_follow_up": outcomes, "historical_ledger_fixed_evidence": outputs})
    print(outcomes["archive_states"], "constructed cases",len(cases),"ledger replays",len(outputs))


if __name__ == "__main__":
    main()
