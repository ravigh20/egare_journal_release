import json
from pathlib import Path

import numpy as np

from .ege_sr import ege_sr, pareto_front
from .run import run_one
from .validate_reference import FixedStreams


def test_single_objective_reduces_to_successive_rejects_and_respects_budget():
    means = np.array([[.2], [.4], [.6], [.8]])
    streams = FixedStreams(np.repeat(means[:, None, :], 2000, axis=1))
    result = ege_sr(4, 1, 2000, streams.acquire)
    assert result["estimated_front"] == [3]
    assert result["rejected_order"] == [0, 1, 2]
    assert result["accepted_order"] == [3]
    assert result["counts"] == streams.counts.tolist()
    assert sum(result["counts"]) <= 2000


def test_tradeoffs_are_accepted_and_empirical_equal_vector_ties_match_declared_rule():
    means = np.array([[.2, .8], [.4, .6], [.6, .4], [.8, .2]])
    streams = FixedStreams(np.repeat(means[:, None, :], 2000, axis=1))
    assert ege_sr(4, 2, 2000, streams.acquire)["estimated_front"] == [0, 1, 2, 3]
    tied = np.full((4, 2000, 3), .5)
    result = ege_sr(4, 3, 2000, FixedStreams(tied).acquire)
    assert result["estimated_front"] == [3]
    assert pareto_front(tied[:, 0]) == [0, 1, 2, 3]
    # EGE's forced decision on empirical ties is not an uncertainty certificate.


def test_passive_common_confidence_reader_does_not_change_ege_allocations():
    config = json.loads(Path(__file__).with_name("design.json").read_text())
    rng = np.random.default_rng(5200)
    means = rng.uniform(.25, .85, (8, 3))
    bits = rng.random((8, 2000, 3)) < ((means - .1) / .9)[:, None, :]
    direct = ege_sr(8, 3, 2000, FixedStreams(.1 + .9 * bits).acquire)
    observed = run_one(5200, 2000, "ege_sr", config, means, bits,
                       {"path": "test.npz", "sha256": "a" * 64})
    assert observed["algorithm_result"] == direct
    assert sum(observed["report"]["counts"].values()) == direct["spent"]
    assert observed["estimate_is_certificate"] is False
    assert observed["report"]["data_origin"] == "synthetic"


def test_uniform_allocation_uses_all_arms_equally_without_certificate_pruning():
    config = json.loads(Path(__file__).with_name("design.json").read_text())
    rng = np.random.default_rng(5201)
    means = rng.uniform(.25, .85, (8, 3))
    bits = rng.random((8, 2000, 3)) < ((means - .1) / .9)[:, None, :]
    result = run_one(5201, 2000, "uniform_allocation", config, means, bits,
                     {"path": "test.npz", "sha256": "b" * 64})
    assert set(result["report"]["counts"].values()) == {250}
    assert result["metrics"]["spent"] == 2000
