"""Five dispositions; empirical support is separate from static EGARE scores."""
from __future__ import annotations

from typing import Mapping

from .models import content_hash, finite_number, validate_candidate, validate_metrics
from .calibration import validate_profile
from .validity import assess_context


def _policy(metrics: list[dict], provided: Mapping | None) -> dict:
    names = {m["name"] for m in metrics}
    p = dict(provided or {})
    unknown = set(p) - {"max_interval_width", "noninferiority", "minimum_gain"}
    if unknown:
        raise ValueError(f"unrecognized policy fields: {sorted(unknown)}")
    for key, default in (("max_interval_width", 1.0), ("noninferiority", 0.0), ("minimum_gain", 0.0)):
        values = p.setdefault(key, {n: default for n in sorted(names)})
        if not isinstance(values, dict) or set(values) != names:
            raise ValueError(f"{key} must specify exactly the contract metrics")
        for name, value in values.items():
            if finite_number(value, key + "." + name) < 0:
                raise ValueError(f"{key} must be nonnegative")
    return p


def decide(candidate: Mapping, contract: Mapping, context: Mapping, profile: Mapping | None,
           *, policy: Mapping | None = None, now: str | None = None, demonstration: bool = False) -> dict:
    validate_candidate(candidate)
    support = assess_context(contract, context, now=now)
    policy = _policy(contract["metrics"], policy)
    result = {"schema_version": "1.0", "candidate_id": candidate["candidate_id"],
              "baseline_id": candidate["baseline_id"], "source_graph_hash": candidate["source_graph_hash"],
              "candidate_graph_hash": candidate["candidate_graph_hash"], "static_sam_delta": candidate.get("static_sam_delta", {}),
              "comparison_context_hash": content_hash({k: v for k, v in context.items() if k != "intervention"}),
              "objective_spec_hash": content_hash(contract["metrics"]),
              "objective_spec": contract["metrics"], "policy": policy,
              "data_origin": profile.get("data_origin") if profile is not None else None,
              "residual_findings": candidate.get("residual_findings", []), "support": support,
              "policy_hash": content_hash(policy), "profile_hash": content_hash(profile) if profile is not None else None,
              "effect_intervals": {}, "evidence_requests": list(support["evidence_requests"]),
              "usage": "SYNTHETIC_DEMONSTRATION" if demonstration else "RESEARCH_DECISION_SUPPORT"}

    def finish(disposition: str, code: str, reason: str) -> dict:
        result.update(disposition=disposition, reason_code=code, reason=reason)
        result["record_hash"] = content_hash(result)
        return result

    fails = [k for k, v in candidate["hard_constraints"].items() if v == "FAIL"]
    if fails or candidate.get("transformation_verified") is False:
        return finish("REJECT", "CONSTRAINT_OR_TRANSFORMATION_FAILURE", ", ".join(fails) or "applied transformation differs from intended candidate")
    if support["support"] == "OUT_OF_SCOPE":
        return finish("ABSTAIN", "OUT_OF_SCOPE", "a mandatory applicability condition is false")
    unknown = [k for k, v in candidate["hard_constraints"].items() if v == "UNKNOWN"]
    unknown.extend(k for k in contract["required_constraints"] if k not in candidate["hard_constraints"])
    for key, expected in (("context_hash", content_hash(context)), ("intervention", context["intervention"])):
        if candidate.get(key) is None:
            unknown.append("candidate." + key)
        elif candidate[key] != expected:
            return finish("REJECT", "CANDIDATE_CONTEXT_MISMATCH", "candidate identity is bound to a different context or intervention")
    if candidate.get("transformation_verified") is None:
        unknown.append("transformation_verification")
    result["evidence_requests"].extend({"field": k, "reason": "mandatory verification missing", "action": "verify before recommendation"} for k in unknown)
    if result["evidence_requests"]:
        return finish("REQUEST_EVIDENCE", "MANDATORY_EVIDENCE_MISSING", "mandatory evidence or hard-constraint status is unresolved")
    if support["support"] != "SUPPORTED":
        return finish("ABSTAIN", "PARTIAL_APPLICABILITY", "advisory applicability conditions remain unresolved")
    if profile is None:
        result["evidence_requests"].append({"field": "calibration_profile", "reason": "no empirical profile", "action": "collect independent paired outcomes and freeze a compatible source profile"})
        return finish("REQUEST_EVIDENCE", "PROFILE_MISSING", "static SAM changes do not establish measured operational effects")
    validate_metrics(profile.get("metrics"))
    validate_profile(profile)
    if (profile.get("contract_id") != contract["contract_id"] or
            profile.get("contract_hash") != content_hash(contract) or
            profile.get("intervention") != context["intervention"] or
            profile.get("scenario") != context["scenario"] or
            profile.get("metrics") != contract["metrics"]):
        return finish("ABSTAIN", "PROFILE_MISMATCH", "profile identity, metric specification or scope differs from the current contract")
    if profile.get("data_origin") not in {"measured", "synthetic"}:
        return finish("ABSTAIN", "INVALID_DATA_ORIGIN", "profile does not identify the origin of its observations")
    if profile["data_origin"] == "synthetic" and not demonstration:
        return finish("ABSTAIN", "SYNTHETIC_PROFILE", "synthetic measurements cannot support an operational recommendation")
    if profile.get("finite_interval") is not True:
        return finish("ABSTAIN", "INSUFFICIENT_CALIBRATION_GROUPS", "finite prediction bounds are unavailable at the requested nominal level")
    radius = finite_number(profile.get("radius"), "profile.radius")
    if radius < 0:
        raise ValueError("profile.radius must be nonnegative")
    names = {m["name"] for m in contract["metrics"]}
    if not isinstance(profile.get("point"), dict) or set(profile["point"]) != names:
        raise ValueError("profile point estimates must match all contract metrics")
    for name in sorted(names):
        p = finite_number(profile["point"][name], "profile.point." + name)
        result["effect_intervals"][name] = {"point": p, "lower": p - radius, "upper": p + radius}
    if any(2 * radius > policy["max_interval_width"][name] for name in names):
        return finish("ABSTAIN", "INTERVAL_TOO_WIDE", "prediction uncertainty exceeds the predeclared metric tolerances")
    no_material_loss = all(result["effect_intervals"][n]["lower"] >= -policy["noninferiority"][n] for n in names)
    useful_gain = any(result["effect_intervals"][n]["lower"] > policy["minimum_gain"][n] for n in names)
    if not no_material_loss or not useful_gain:
        return finish("PRESENT_TRADEOFF", "UNRESOLVED_EFFECTS", "supported intervals do not establish the stated gain and noninferiority conditions")
    return finish("RECOMMEND", "SUPPORTED_EFFECT", "contract conditions and predeclared effect bounds are satisfied; empirical transfer remains subject to the stated sampling assumptions")
