"""Held-out descriptive metrics with explicit finite-interval denominators.

No confidence interval is fabricated from repeated observations. The caller
supplies one record per aggregated experimental unit, with the independent
architecture family retained as group_id. Performance summaries here are
unit-weighted descriptive summaries, not architecture-population estimates.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .calibration import _mean, _number, _text, validate_metrics


def _direction(value: float, tolerance: float) -> int:
    return 1 if value > tolerance else (-1 if value < -tolerance else 0)


def evaluate_predictions(records: Iterable[Mapping[str, Any]], metrics: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Compare frozen predictions against observed normalized oriented effects.

    ``marginal_coverage`` and ``joint_coverage`` are explicitly conditional on
    finite intervals. Unbounded intervals are excluded from those denominators
    and their prevalence is reported. A recommendation fails when any observed
    metric is below minus its optional predeclared noninferiority margin and
    practical equivalence tolerance. This is a harm rate, not the probability
    of satisfying every useful-gain condition in the recommendation policy.
    This risk is different from prediction-direction error and is named in the
    result. With no recommendations, selective risk is undefined (JSON null).
    """
    specs = validate_metrics(metrics)
    names = {m["name"] for m in specs}
    tolerances = {m["name"]: m["equivalence"] for m in specs}
    measurements = {n: {"errors": [], "direction": [], "covered": [], "widths": []} for n in names}
    unit_ids, groups = set(), set()
    n_recommended = n_failures = finite_joint = joint_covered = 0
    n_records = 0
    for row in records:
        if not isinstance(row, Mapping):
            raise ValueError("prediction record must be a mapping")
        uid = _text(row.get("unit_id"), "unit_id")
        if uid in unit_ids:
            raise ValueError(f"duplicate evaluation unit_id {uid}")
        unit_ids.add(uid)
        groups.add(_text(row.get("group_id"), "group_id"))
        if type(row.get("recommended")) is not bool:
            raise ValueError("recommended must be boolean")
        for key in ("observed", "predicted"):
            if not isinstance(row.get(key), Mapping) or set(row[key]) != names:
                raise ValueError(f"{key} must have exactly the declared metric set")
        all_finite = True
        all_covered = True
        failure = False
        margins = row.get("noninferiority", {n: 0.0 for n in names})
        if not isinstance(margins, Mapping) or set(margins) != names:
            raise ValueError("noninferiority margins must match all metrics")
        margins = {n: _number(margins[n], "noninferiority." + n) for n in names}
        if any(v < 0 for v in margins.values()):
            raise ValueError("noninferiority margins must be nonnegative")
        for n in names:
            observed = _number(row["observed"][n], f"observed {n}")
            pred = row["predicted"][n]
            if not isinstance(pred, Mapping) or not {"point", "lower", "upper"} <= set(pred):
                raise ValueError(f"predicted {n} requires point, lower, and upper")
            point = _number(pred["point"], f"predicted {n}.point")
            lo, hi = pred["lower"], pred["upper"]
            if (lo is None) != (hi is None):
                raise ValueError("both interval bounds must be null or finite")
            if lo is None:
                all_finite = False
            else:
                lo = _number(lo, f"{n}.lower")
                hi = _number(hi, f"{n}.upper")
                if lo > hi or not lo <= point <= hi:
                    raise ValueError("interval must be ordered and contain its point")
                covered = lo <= observed <= hi
                measurements[n]["covered"].append(covered)
                measurements[n]["widths"].append(_number(hi - lo, "interval width"))
                all_covered = all_covered and covered
            measurements[n]["errors"].append(_number(abs(observed - point), "absolute error"))
            measurements[n]["direction"].append(_direction(observed, tolerances[n]) == _direction(point, tolerances[n]))
            failure = failure or observed < -(margins[n] + tolerances[n])
        n_records += 1
        if all_finite:
            finite_joint += 1
            joint_covered += int(all_covered)
        if row["recommended"]:
            n_recommended += 1
            n_failures += int(failure)
    result_metrics = {}
    for n in sorted(names):
        v = measurements[n]
        finite_n = len(v["covered"])
        result_metrics[n] = {
            "mae": _mean(v["errors"], "mae") if n_records else None,
            "directional_agreement": sum(v["direction"]) / n_records if n_records else None,
            "marginal_coverage": sum(v["covered"]) / finite_n if finite_n else None,
            "mean_width": _mean(v["widths"], "width") if finite_n else None,
            "n_finite_intervals": finite_n,
            "finite_interval_fraction": finite_n / n_records if n_records else None,
        }
    return {
        "n_units": n_records, "n_groups": len(groups), "metrics": result_metrics,
        "joint_coverage": joint_covered / finite_joint if finite_joint else None,
        "n_joint_finite_intervals": finite_joint,
        "finite_interval_fraction": finite_joint / n_records if n_records else None,
        "n_recommended": n_recommended,
        "recommendation_coverage": n_recommended / n_records if n_records else None,
        "n_recommendation_failures": n_failures,
        "selective_risk": n_failures / n_recommended if n_recommended else None,
        "selective_risk_definition": "fraction of recommended units with any observed normalized effect below minus its predeclared noninferiority margin plus practical equivalence tolerance; a harm rate, not full recommendation correctness",
        "interval_coverage_denominator": "finite intervals only; not unconditional nominal coverage",
        "weighting": "experimental units, descriptive; group IDs retained for independent analysis",
    }
