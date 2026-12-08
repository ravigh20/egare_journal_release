"""EGE-SR from Kone, Kaufmann, and Richert, AISTATS 2024.

Independent implementation of the published mathematics; no author source is
vendored. See README.md for the precise reference, index convention, empirical
ties, and fixed-stream validation against the pinned author implementation.
"""
from __future__ import annotations

import numpy as np


def successive_rejects_targets(candidate_count: int, budget: int) -> list[int]:
    """Cumulative samples per active arm, Section 3.2 of the paper."""
    if candidate_count < 2 or budget <= candidate_count:
        raise ValueError("EGE-SR comparison requires K >= 2 and T > K")
    harmonic = .5 + np.sum(1. / np.arange(2, candidate_count + 1))
    normalized_budget = (1. / harmonic) * (budget - candidate_count)
    return [0] + [int(np.ceil(normalized_budget / active))
                  for active in range(candidate_count, 1, -1)]


def empirical_gaps(means: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return rejection gaps g_i and acceptance gaps f_i for active arms.

    M_ij = max_d(mean_i,d - mean_j,d), g_i = max_{j != i} -M_ij.
    f_i = min_{j != i} min(M_ij, positive(M_ji) + positive(g_j)).
    The comparator index g_j follows Lemma 1 and the author implementation.
    """
    means = np.asarray(means, dtype=float)
    if means.ndim != 2 or len(means) < 2 or not np.isfinite(means).all():
        raise ValueError("finite means of at least two active arms required")
    pairwise = np.max(means[:, None, :] - means[None, :, :], axis=2)
    diagonal = np.eye(len(means), dtype=bool)
    rejection = np.max(np.where(diagonal, -np.inf, -pairwise), axis=1)
    alternative = np.maximum(pairwise.T, 0.) + np.maximum(rejection, 0.)[None, :]
    acceptance = np.min(np.where(diagonal, np.inf, np.minimum(pairwise, alternative)), axis=1)
    return rejection, acceptance


def ege_sr(candidate_count: int, objectives: int, budget: int, acquire) -> dict:
    """Return a fixed-budget terminal estimate, not a confidence certificate.

    acquire(arm, count) reveals the next count vectors in that arm's fixed
    stream. All samples accumulate across rounds. Any diagnostic observer must
    leave these allocation and elimination decisions unchanged.
    """
    targets = successive_rejects_targets(candidate_count, budget)
    active = list(range(candidate_count))
    totals = np.zeros((candidate_count, objectives), dtype=float)
    counts = np.zeros(candidate_count, dtype=int)
    accepted, rejected, stages = [], [], []
    for stage, target in enumerate(targets[1:], 1):
        increment = target - targets[stage - 1]
        for arm in active:
            if not increment:
                continue
            rows = np.asarray(acquire(arm, increment), dtype=float)
            if rows.shape != (increment, objectives):
                raise ValueError("sampler returned the wrong shape")
            totals[arm] += rows.sum(axis=0)
            counts[arm] += increment
        current_means = totals[active] / counts[active, None]
        rejection, acceptance = empirical_gaps(current_means)
        reject_position = int(np.argmax(rejection))
        accept_position = int(np.argmax(acceptance))
        # Equal largest gaps reject, retaining an empirically optimal arm when
        # the accept/reject choice is tied. Within each argmax use active order.
        is_rejected = rejection[reject_position] >= acceptance[accept_position]
        position = reject_position if is_rejected else accept_position
        selected = active[position]
        (rejected if is_rejected else accepted).append(selected)
        stages.append({"round": stage, "active": active[:], "increment": increment,
                       "cumulative_target": target, "removed": selected,
                       "classification": "reject" if is_rejected else "accept",
                       "g": rejection.tolist(), "f": acceptance.tolist(),
                       "counts": counts.tolist()})
        active.remove(selected)
    accepted.extend(active)
    return {"estimated_front": sorted(accepted), "accepted_order": accepted,
            "rejected_order": rejected, "counts": counts.tolist(),
            "spent": int(counts.sum()), "targets": targets, "stages": stages}


def pareto_front(means: np.ndarray) -> list[int]:
    """Ordinary Pareto dominance: >= everywhere and > somewhere."""
    means = np.asarray(means, dtype=float)
    return [i for i, row in enumerate(means) if not any(
        j != i and np.all(other >= row) and np.any(other > row)
        for j, other in enumerate(means))]
