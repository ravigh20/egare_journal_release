"""Additive bridge from the archived EGARE graph engine to empirical decisions.

The legacy evaluator remains the source of static SAM scores and rule findings.
These scores are reported separately from measured normalized effects; this
bridge does not reinterpret static score improvements as empirical benefits.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from .evaluation import evaluate
from .models import ArchitectureGraph
from egare_empirical.decisions import decide
from egare_empirical.models import canonical_json, content_hash, read_json, required_string, validate_candidate, validate_context

_QUALITY_NAMES = ("security", "availability", "maintainability")
_UNRESOLVED = {"UNKNOWN", "WARNING", "INDETERMINATE", "NOT_APPLICABLE"}


def load_graph(path: str | Path) -> ArchitectureGraph:
    """Load an actual EGARE ArchitectureGraph with strict JSON decoding.

    Duplicate JSON keys and nonfinite JSON literals are rejected before the
    existing Pydantic graph validator checks node IDs and edge endpoints.
    """
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise ValueError("graph JSON must be an object")
    return ArchitectureGraph.model_validate(payload)


def _constraints(values: Mapping[str, str], static_statuses: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    if not isinstance(values, Mapping) or not values:
        raise ValueError("explicit nonempty hard_constraints are required")
    normalized, supplied = {}, {}
    for name, raw in values.items():
        required_string(name, "hard constraint name")
        # Legacy RuleStatus values inherit str; preserving .value removes Enum
        # representation differences from the JSON envelope without guessing.
        value = raw.value if hasattr(raw, "value") else raw
        if not isinstance(value, str) or value not in {"PASS", "FAIL"} | _UNRESOLVED:
            raise ValueError(f"unsupported hard constraint status for {name}")
        supplied[name] = value
        status = "UNKNOWN" if value in _UNRESOLVED else value
        actual = static_statuses.get(name)
        if actual == "FAIL":
            status = "FAIL"
        elif actual in _UNRESOLVED and status == "PASS":
            status = "UNKNOWN"
        normalized[name] = status
    return normalized, supplied


def candidate_from_graphs(source: ArchitectureGraph, candidate: ArchitectureGraph, *,
                          candidate_id: str, baseline_id: str, hard_constraints: Mapping[str, str],
                          transformation_verified: bool | None = None) -> dict[str, Any]:
    """Evaluate both existing graphs and build a validated empirical envelope.

    ``hard_constraints`` is explicit and is not inferred from an aggregate SAM
    score. For a constraint whose name matches a legacy rule ID, its actual
    candidate rule result also applies. A FAIL cannot be overridden by a PASS
    assertion; unresolved results are never promoted to PASS. Other constraint
    names remain caller-supplied external checks and must be independently
    verified by the experiment runner. A semantic graph difference alone does
    not establish that a transformation was deployed correctly.
    """
    if not isinstance(source, ArchitectureGraph) or not isinstance(candidate, ArchitectureGraph):
        raise ValueError("source and candidate must be EGARE ArchitectureGraph instances")
    required_string(candidate_id, "candidate_id")
    required_string(baseline_id, "baseline_id")
    if candidate_id == baseline_id:
        raise ValueError("candidate_id and baseline_id must differ")
    if source.architecture_id != candidate.architecture_id:
        raise ValueError("source and candidate must describe the same architecture")
    if transformation_verified is not None and type(transformation_verified) is not bool:
        raise ValueError("transformation_verified must be boolean or null")
    source_snapshot = canonical_json(source.model_dump(mode="json"))
    candidate_snapshot = canonical_json(candidate.model_dump(mode="json"))
    # Evaluate copies as an additional guard against future evaluator side effects.
    before = evaluate(source.model_copy(deep=True))
    after = evaluate(candidate.model_copy(deep=True))
    statuses = {r.rule_id: r.status.value for r in after.results}
    constraints, supplied = _constraints(hard_constraints, statuses)
    envelope = {
        "schema_version": "1.0",
        "architecture_id": source.architecture_id,
        "candidate_id": candidate_id,
        "baseline_id": baseline_id,
        "source_graph_hash": source.semantic_hash(),
        "candidate_graph_hash": candidate.semantic_hash(),
        "static_sam_delta": {name: after.qualities[name].score - before.qualities[name].score for name in _QUALITY_NAMES},
        "static_sam_before": {name: before.qualities[name].score for name in _QUALITY_NAMES},
        "static_sam_after": {name: after.qualities[name].score for name in _QUALITY_NAMES},
        "static_evidence_coverage_before": {name: before.qualities[name].evidence_coverage for name in _QUALITY_NAMES},
        "static_evidence_coverage_after": {name: after.qualities[name].evidence_coverage for name in _QUALITY_NAMES},
        "rule_set_version": after.rule_set_version,
        "static_rule_statuses": statuses,
        "residual_findings": [r.model_dump(mode="json") for r in after.results if r.status.value not in {"PASS", "NOT_APPLICABLE"}],
        "hard_constraints": constraints,
        "hard_constraint_inputs": supplied,
        "transformation_verified": transformation_verified,
        "transformation_history": list(candidate.transformation_history),
        "evidence_kind": "static_graph_evaluation",
    }
    if before.architecture_hash != envelope["source_graph_hash"] or after.architecture_hash != envelope["candidate_graph_hash"]:
        raise ValueError("legacy evaluation and semantic graph hashes disagree")
    if canonical_json(source.model_dump(mode="json")) != source_snapshot or canonical_json(candidate.model_dump(mode="json")) != candidate_snapshot:
        raise RuntimeError("graph input mutated during bridge evaluation")
    validate_candidate(envelope)
    return envelope


def assess_graph_candidate(source: ArchitectureGraph, candidate: ArchitectureGraph, *,
                           candidate_id: str, baseline_id: str, hard_constraints: Mapping[str, str],
                           transformation_verified: bool | None,
                           contract: Mapping[str, Any], context: Mapping[str, Any],
                           profile: Mapping[str, Any] | None = None,
                           policy: Mapping[str, Any] | None = None,
                           now: str | None = None, demonstration: bool = False) -> dict[str, Any]:
    """Run the existing graph evaluator followed by the new empirical policy.

    The supplied context hash and intervention are bound here as adapter metadata.
    Their binding records the caller's attestation; it does not prove that a live
    deployment has those properties. ``transformation_verified`` must come from
    independent round-trip verification, not merely a differing graph hash.
    """
    envelope = candidate_from_graphs(
        source, candidate, candidate_id=candidate_id, baseline_id=baseline_id,
        hard_constraints=hard_constraints, transformation_verified=transformation_verified,
    )
    if not isinstance(context, Mapping) or context.get("architecture_id") != source.architecture_id:
        raise ValueError("context architecture_id differs from source/candidate architecture")
    validate_context(context)
    envelope["context_hash"] = content_hash(context)
    envelope["intervention"] = context["intervention"]
    envelope["context_binding"] = "adapter_bound_caller_attestation"
    return decide(envelope, contract, context, profile, policy=policy, now=now, demonstration=demonstration)
