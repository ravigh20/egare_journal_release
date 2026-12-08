"""Independent finite-task reference for the declared maintenance model.

This module does not import the simulator or traverse its graph. The affected
artifact sets below were derived by hand from the four named task roots and
are a separate reference for the model, not evidence of real developer effort.
The event simulator retains its graph traversal so a traversal/count mutation
cannot silently alter both sampled observations and their expected values.
"""
from __future__ import annotations


# Task order: schema, shared configuration, ledger API, frontend.
# Node IDs: frontend=0, account=1, ledger=2, schema=3, config=4,
# reporting=5, observability=6. These are explicit reference outcomes, not
# an adjacency list or a call to the event simulator's reachability routine.
REFERENCE_AFFECTED_ARTIFACTS = {
    0: (frozenset(range(7)),) * 4,
    1: (frozenset((3, 2, 5)), frozenset((4, 6)),
        frozenset((2, 5)), frozenset((0, 1))),
}

# Each enabled intervention adds the listed task-specific configuration edits.
REFERENCE_EDIT_INCIDENCE = {
    "segmentation": (1, 1, 0, 0),
    "identity": (0, 1, 0, 1),
    "replicas": (0, 1, 0, 0),
    "readiness": (0, 1, 0, 0),
    "cache": (1, 0, 1, 0),
}


def reference_change_counts(*, segmentation: int, identity: int, replicas: int,
                            readiness: int, cache: int, split: int) -> tuple[int, ...]:
    """Return independently enumerated affected-artifact counts for four tasks."""
    controls = {"segmentation": segmentation, "identity": identity,
                "replicas": int(replicas > 1), "readiness": readiness,
                "cache": cache}
    if split not in (0, 1) or replicas not in (1, 2, 3):
        raise ValueError("invalid maintenance-reference configuration")
    if any(value not in (0, 1) for name, value in controls.items() if name != "replicas"):
        raise ValueError("maintenance controls must be binary")
    return tuple(len(artifacts) + sum(controls[name] * mask[task]
                                     for name, mask in REFERENCE_EDIT_INCIDENCE.items())
                 for task, artifacts in enumerate(REFERENCE_AFFECTED_ARTIFACTS[split]))
