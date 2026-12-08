"""Independent expectations and mutation checks for maintenance outcomes."""
from dataclasses import asdict
from itertools import product

import pytest

from .maintainability_reference import reference_change_counts
from . import sam_simulator as simulator


@pytest.mark.parametrize("split,expected", [(0, (7, 7, 7, 7)), (1, (3, 2, 2, 2))])
def test_hand_derived_base_task_counts(split, expected):
    configuration = simulator.Configuration(split=split)
    assert reference_change_counts(**asdict(configuration)) == expected
    assert tuple(simulator._change_count(configuration, task) for task in range(4)) == expected


def test_hand_derived_all_control_counts():
    # Segmentation+cache touch schema; four controls touch config; cache touches
    # ledger and identity touches frontend. Replica counts 2 and 3 each add one edit.
    for replicas in (2, 3):
        c = simulator.Configuration(1, 1, replicas, 1, 1, 1)
        assert reference_change_counts(**asdict(c)) == (5, 6, 3, 3)
        assert tuple(simulator._change_count(c, t) for t in range(4)) == (5, 6, 3, 3)


def test_reference_matches_traversal_for_all_96_configurations_and_four_tasks():
    for values in product((0, 1), (0, 1), (1, 2, 3), (0, 1), (0, 1), (0, 1)):
        c = simulator.Configuration(*values)
        expected = reference_change_counts(**asdict(c))
        actual = tuple(simulator._change_count(c, task) for task in range(4))
        assert actual == expected


def test_traversal_mutation_cannot_change_analytic_reference(monkeypatch):
    instance = simulator.make_instance(2701, 8)
    mechanism = instance.oracle._mechanism
    c = simulator.Configuration(split=1)
    expected = simulator.analytic_scores(c, mechanism)
    original = simulator._change_count
    # Inject a realistic off-by-one affected-artifact defect only for split cases.
    monkeypatch.setattr(simulator, "_change_count", lambda candidate, task:
                        original(candidate, task) + int(candidate.split))
    assert simulator.analytic_scores(c, mechanism) == expected
    assert any(simulator._change_count(c, task) != count
               for task, count in enumerate(reference_change_counts(**asdict(c))))
    uniforms = [0.0] * 10
    sampled = simulator._event(c, mechanism, uniforms, uniforms, uniforms)[2]
    assert sampled == 1.0 - 4 / 12.0
    assert sampled != 1.0 - reference_change_counts(**asdict(c))[0] / 12.0


def test_reference_mutation_is_detectable_by_unchanged_event_traversal(monkeypatch):
    original = simulator.reference_change_counts
    monkeypatch.setattr(simulator, "reference_change_counts", lambda **configuration:
                        tuple(count + 1 for count in original(**configuration)))
    instance = simulator.make_instance(2702, 8)
    c = simulator.Configuration(split=1)
    expected_counts = tuple(simulator._change_count(c, task) for task in range(4))
    independently_expected = sum(w * (1.0 - count / 12.0)
                                 for w, count in zip(instance.oracle._mechanism.change_weights,
                                                     expected_counts))
    assert simulator.analytic_scores(c, instance.oracle._mechanism)[2] != independently_expected
