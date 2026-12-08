"""Conservative interval dominance on genuinely comparable candidates."""
from __future__ import annotations

from typing import Mapping, Sequence
from .models import finite_number, require_sha256, content_hash, validate_metrics


def _intervals(record: Mapping) -> dict:
    specs = validate_metrics(record.get("objective_spec"))
    if content_hash(specs) != record.get("objective_spec_hash"):
        raise ValueError("objective specification digest mismatch")
    d = record.get("effect_intervals", {})
    if not isinstance(d, dict) or not d:
        raise ValueError("finite nonempty effect intervals required")
    if set(d) != {m["name"] for m in specs}:
        raise ValueError("intervals differ from objective specification")
    for name, v in d.items():
        a = finite_number(v.get("lower"), name + ".lower")
        b = finite_number(v.get("upper"), name + ".upper")
        if a > b:
            raise ValueError("reversed interval")
    return d


def robustly_dominates(a: Mapping, b: Mapping) -> bool:
    # Equal context hashes require one common baseline, environment and workload.
    for field in ("baseline_id", "source_graph_hash"):
        if a.get(field) is None or a.get(field) != b.get(field):
            raise ValueError(f"candidates have different or missing {field}")
    for field in ("comparison_context_hash", "objective_spec_hash", "usage", "data_origin"):
        if a.get(field) is None or a[field] != b.get(field):
            raise ValueError(f"candidates have different or missing {field}")
    ai, bi = _intervals(a), _intervals(b)
    if set(ai) != set(bi):
        raise ValueError("objective sets differ")
    return all(ai[n]["lower"] >= bi[n]["upper"] for n in ai) and any(ai[n]["lower"] > bi[n]["upper"] for n in ai)


def robust_front(records: Sequence[Mapping]) -> dict:
    ids = [x["candidate_id"] for x in records]
    if len(ids) != len(set(ids)):
        raise ValueError("candidate IDs must be unique")
    eligible, unsupported, invalid = [], [], []
    for r in records:
        if r.get("disposition") == "REJECT":
            invalid.append(r["candidate_id"])
        elif r.get("disposition") in {"RECOMMEND", "PRESENT_TRADEOFF"}:
            _intervals(r)
            for key in ("source_graph_hash", "comparison_context_hash", "objective_spec_hash"):
                require_sha256(r.get(key), key)
            if not r.get("baseline_id") or not r.get("usage") or r.get("data_origin") not in {"synthetic", "measured"}:
                raise ValueError("complete comparison provenance required")
            eligible.append(r)
        else:
            unsupported.append(r["candidate_id"])
    front, dominated = [], []
    for b in eligible:
        if any(robustly_dominates(a, b) for a in eligible if a is not b):
            dominated.append(b["candidate_id"])
        else:
            front.append(b["candidate_id"])
    return {"robustly_non_dominated": sorted(front), "robustly_dominated": sorted(dominated),
            "unsupported": sorted(unsupported), "invalid": sorted(invalid),
            "interpretation": "Relative dominance is not a safety judgment; overlap leaves alternatives unresolved."}
