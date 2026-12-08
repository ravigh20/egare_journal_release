"""Decision alignment, censoring, and strict evidence checks for revision v2."""
from egare_empirical.certification import CertificationState, predicate_binding_hash
from egare_empirical.models import content_hash

from .run_revision_v2 import frontier_metrics, run_policy_v2, wilson
from .sam_simulator import make_instance


def toy_state(initial_value=None):
    context = content_hash({"fixture": "frontier-endpoint-alignment"})
    definition = {"predicate": "B may be recommended", "scope": "fixture"}
    atom = {"atom_id": "q", "cost": 5, "context_hash": context,
            "definition": definition, "initial_value": initial_value,
            "binding_hash": predicate_binding_hash(context, definition)}
    if initial_value is not None:
        atom["evidence_hash"] = content_hash({"value": initial_value, "binding_hash": atom["binding_hash"]})
    return CertificationState({"data_origin": "synthetic", "context_hash": context,
        "budget": 1000, "bounds": [[-1., 1.]] * 3,
        "noninferiority": [.05]*3, "gain": [.05]*3, "atoms": [atom],
        "candidates": [{"candidate_id": cid, "required_atoms": [] if cid == "A" else ["q"],
            "measurement_cost": 1, "execution_verified": True,
            "graph_hash": content_hash({"fixture_candidate": cid})} for cid in ("A", "B")]})


def test_complete_front_can_coexist_with_incomplete_acceptable_recall():
    state = toy_state()
    initial = state.report()
    # Deliberate interval fixture: A robustly dominates B; B's hidden predicate
    # is true, but resolving it cannot change the complete frontier decision.
    state.intervals["A"] = [[.30, .40]] * 3
    state.intervals["B"] = [[.10, .20]] * 3
    report = state.report()
    truth = {"effects": {"A": [.35]*3, "B": [.15]*3},
             "admissible": {"A", "B"}, "acceptable": {"A", "B"}, "front": {"A"}}
    metrics = frontier_metrics(report, truth, costs={"sample_cost": 0., "evidence_cost": 0., "probes": 0},
        initial_report=initial, requested_budget=1000, first_front_cost=10, complete_front_cost=10)
    assert state.choose_action() is None
    assert report["certified_front"] == ["A"]
    assert report["dominated"] == ["B"]
    assert metrics["acceptable_recall"] == .5
    assert metrics["front_recall"] == 1.
    assert metrics["complete_nonempty_front_identified"] == 1
    assert metrics["incremental_resolution_fraction"] == 1.


def test_initial_resolution_and_empty_front_are_not_scored_as_recovered_nonempty_front():
    state = toy_state(initial_value=False)
    state.intervals["A"] = [[-.40, -.30]] * 3
    initial = state.report()
    truth = {"effects": {"A": [-.35]*3, "B": [.15]*3},
             "admissible": {"A"}, "acceptable": set(), "front": set()}
    metrics = frontier_metrics(initial, truth, costs={"sample_cost": 0., "evidence_cost": 0., "probes": 0},
        initial_report=initial, requested_budget=0, complete_front_cost=0)
    assert metrics["resolution_fraction"] == 1.
    assert metrics["incremental_resolution_fraction"] == 0.
    assert metrics["front_recall"] is None
    assert metrics["any_true_front_certified"] is None
    assert metrics["complete_nonempty_front_identified"] is None
    assert metrics["empty_front_identified"] == 1
    assert metrics["first_front_cost"] is None
    assert metrics["complete_front_cost"] == 0.


def test_short_revision_run_has_budget_zero_bound_probes_and_complete_accounting():
    instance = make_instance(2703, 8)
    run = run_policy_v2(instance, "widest_fair", [0, 200, 2000])
    assert run["snapshots"][0]["metrics"]["spent"] == 0
    assert run["snapshots"][0]["metrics"]["incremental_resolution_fraction"] == 0
    assert run["audit"]["failed_states"] == 0
    for payload in run["probe_payloads"]:
        atom = next(a for a in run["design"]["atoms"] if a["atom_id"] == payload["atom_id"])
        assert payload["binding_hash"] == predicate_binding_hash(run["design"]["context_hash"], atom["definition"])
    for snapshot in run["snapshots"]:
        m = snapshot["metrics"]
        assert m["spent"] <= snapshot["requested_budget"]
        assert m["spent"] == m["sample_cost"] + m["evidence_cost"]
        assert m["excluded"] == m["false_predicate_exclusions"] + m["noninferiority_exclusions"] + m["no_gain_exclusions"]
    for choice in run["selection_log"]:
        assert choice["fairness_override"] == (choice["step"] % 10 == 0)


def test_zero_success_probability_interval_is_not_zero_width():
    interval = wilson([0] * 30)
    assert interval["mean"] == 0.
    assert interval["ci_upper"] > .10
