"""Scientific comparability and cost-accounting checks for the benchmark."""
from .run_study import build_design, run_policy
from .sam_simulator import make_instance


def test_no_share_ablation_only_duplicates_shared_unknown_requirements():
    shared = make_instance(51, 8, sharing="high")
    regular, regular_map = build_design(shared, 2000)
    ablated, ablated_map = build_design(shared, 2000, no_share=True)
    assert len(ablated["atoms"]) > len(regular["atoms"])
    assert set(ablated_map.values()) == set(regular_map.values())
    assert [x["measurement_cost"] for x in regular["candidates"]] == [x["measurement_cost"] for x in ablated["candidates"]]
    separate = make_instance(51, 8, sharing="none")
    assert build_design(separate, 2000) == build_design(separate, 2000, no_share=True)


def test_checkpoint_costs_and_streams_are_accounted():
    instance = make_instance(52, 8)
    run = run_policy(instance, "egare_cert", [100., 500., 2000.], keep_trace=True)
    expected_start = {}
    for event in run["events"]:
        if event["kind"] == "sample":
            cid = event["candidate_id"]
            assert event["sample_start"] == expected_start.get(cid, 0)
            expected_start[cid] = event["sample_start"] + event["count"]
    for snap in run["snapshots"]:
        metrics = snap["metrics"]
        assert metrics["spent"] <= snap["requested_budget"]
        assert metrics["spent"] == metrics["sample_cost"] + metrics["evidence_cost"]
        assert metrics["false_acceptable"] == 0
        assert metrics["false_front"] == 0


def test_no_share_is_identity_when_no_evidence_is_shared():
    instance = make_instance(53, 8, sharing="none")
    regular = run_policy(instance, "egare_cert", [2000.])
    ablated = run_policy(instance, "no_share", [2000.])
    assert regular["events"] == ablated["events"]
    assert regular["snapshots"] == ablated["snapshots"]
