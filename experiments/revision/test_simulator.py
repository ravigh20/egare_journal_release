"""Checks of the declared stochastic model and information boundary."""
from __future__ import annotations

import math

from .sam_simulator import make_instance


def test_prefix_stability_and_blocking():
    a = make_instance(41, 8)
    b = make_instance(41, 8)
    cid = a.public_candidates[0]["candidate_id"]
    whole = a.oracle.sample(cid, 0, 33)
    parts = b.oracle.sample(cid, 0, 3) + b.oracle.sample(cid, 3, 30)
    assert whole == parts
    assert a.oracle.sample(cid, 2, 7) == whole[2:9]
    assert all(-1 <= x <= 1 for row in whole for x in row)


def test_truth_and_public_inputs_separated():
    instance = make_instance(42, 16)
    public = instance.public_specification()
    assert "effects" not in public and "mechanism" not in public
    assert "evidence_truth" not in public
    assert all(e["initial_state"] in {"TRUE", "FALSE", "UNKNOWN"} for e in public["evidence"])
    assert all(c["required_evidence"] for c in public["candidates"])
    public["candidates"][0]["configuration"]["replicas"] = 99
    assert instance.public_candidates[0]["configuration"]["replicas"] != 99


def test_sharing_does_not_change_outcome_model():
    shared = make_instance(43, 16, sharing="high")
    separate = make_instance(43, 16, sharing="none")
    assert len(shared.public_evidence) < len(separate.public_evidence)
    assert shared.oracle.truth_export()["effects"] == separate.oracle.truth_export()["effects"]
    assert shared.oracle.sample("a00", 0, 20) == separate.oracle.sample("a00", 0, 20)
    assert [c["sample_cost"] for c in shared.public_candidates] == [c["sample_cost"] for c in separate.public_candidates]


def test_analytic_means_match_independent_event_simulator():
    # A single declared seed, no rerunning until the test happens to pass.
    # The 0.025 tolerance is conservative relative to n=30,000 bounded trials.
    instance = make_instance(44, 8)
    for cid in ("a00", "a03", "a07"):
        samples = instance.oracle.sample(cid, 0, 30000)
        observed = [sum(row[m] for row in samples) / len(samples) for m in range(3)]
        truth = instance.oracle.exact_effect(cid)
        assert all(abs(a-b) < 0.025 for a, b in zip(observed, truth))


def test_gates_do_not_manufacture_effects():
    all_valid = make_instance(45, 16, evidence_failure_probability=0.0)
    all_action_invalid = make_instance(45, 16, evidence_failure_probability=1.0)
    assert all_valid.oracle.truth_export()["effects"] == all_action_invalid.oracle.truth_export()["effects"]
    assert all_valid.oracle.truth_export()["evidence_truth"] != all_action_invalid.oracle.truth_export()["evidence_truth"]


def test_outcome_direction_is_not_uniform():
    instance = make_instance(46, 64)
    effects = list(instance.oracle.truth_export()["effects"].values())
    assert any(x["security"] < 0 for x in effects)
    assert any(x["availability"] < 0 for x in effects)
    assert any(x["maintainability"] < 0 for x in effects)
    assert any(x["security"] > 0.2 for x in effects)
    assert any(x["availability"] > 0.1 for x in effects)
    assert any(x["maintainability"] > 0.2 for x in effects)
