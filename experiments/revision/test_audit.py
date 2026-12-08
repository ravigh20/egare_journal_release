"""The independent audit must catch a wrong witness even if its target is not Pareto."""
from .audit_certificates import semantic_errors


def test_nonfront_candidate_with_false_dominator_is_detected():
    effects = {"a": {"security": .5, "availability": .5, "maintainability": .5},
               "b": {"security": .4, "availability": .4, "maintainability": .4},
               "c": {"security": .1, "availability": .1, "maintainability": .1}}
    design = {"atoms": [], "candidates": [{"candidate_id": x, "required_atoms": []}
                                          for x in effects],
              "noninferiority": [.05]*3, "gain": [.05]*3}
    truth = {"effects": effects, "evidence_truth": {}}
    snapshot = {"certified_acceptable": list(effects), "possible_acceptable": list(effects),
                "certified_front": ["a"], "possible_front": ["a"],
                "excluded": [], "dominated": ["b", "c"],
                "witnesses": {"a": {"kind": "front", "separating_coordinates": {}},
                              "b": {"kind": "dominance", "dominator": "c"},
                              "c": {"kind": "dominance", "dominator": "a"}},
                "dominance_chains": {"b": ["b", "c", "a"], "c": ["c", "a"]}}
    intervals = {i: [[x, x] for x in mu.values()] for i, mu in effects.items()}
    errors = semantic_errors(snapshot, intervals, design, truth)
    assert "false_dominance_witness" in errors
    assert "false_chain_edge" in errors
    assert "false_front" not in errors


def test_current_bound_study_replays_without_legacy_rebinding(tmp_path):
    from .audit_certificates import audit_instance
    from .run_study import canonical, run_instance
    task = {"seed": 2704, "candidate_count": 8, "sharing": "high",
            "cost_mode": "heterogeneous", "correlation": .5,
            "methods": ["egare_cert"], "budgets": [200., 1000.],
            "alpha": .05, "batch_size": 64, "noninferiority": .05,
            "gain": .05, "keep_trace": False}
    result = run_instance(task)
    path = tmp_path / "current_bound_instance.json"
    path.write_bytes(canonical(result))
    audit = audit_instance(str(path))
    assert not audit["failures"]
    assert audit["checkpoint_reports_replayed"] == 2
