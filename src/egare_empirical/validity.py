"""Deterministic applicability predicates with explicit unknown evidence."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from .models import canonical_json, content_hash, finite_number, validate_context, validate_contract

_MISSING = object()


def resolve_field(record: Mapping, path: str) -> Any:
    value: Any = record
    for key in path.split("."):
        if not isinstance(value, Mapping) or key not in value:
            return _MISSING
        value = value[key]
    return value


def _time(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp must be a string")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("evidence timestamp must include timezone")
    return dt.astimezone(timezone.utc)


def _same(a: Any, b: Any) -> bool:
    # Python's True == 1 must not turn a malformed numeric value into a fact.
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return canonical_json(a) == canonical_json(b)


def assess_context(contract: Mapping, context: Mapping, *, now: str | None = None) -> dict:
    validate_contract(contract)
    validate_context(context)
    records = []
    if context["intervention"] != contract["intervention"]:
        records.append({"id": "intervention_identity", "field": "intervention", "mandatory": True,
                        "state": "MISMATCH", "reason": "intervention differs from contract"})
    for c in contract["conditions"]:
        value = resolve_field(context, c["field"])
        evidence = context["evidence"].get(c["field"])
        state, reason = "MATCH", "condition satisfied"
        if value is _MISSING or value is None:
            state, reason = "MISSING", "field absent or null"
        elif evidence and evidence.get("status") in {"unknown", "conflicting"}:
            state, reason = "MISSING", "evidence unknown or conflicting"
        elif c["require_observed"] and (not evidence or evidence.get("status") != "observed"):
            state, reason = "MISSING", "observed evidence required"
        elif evidence and evidence.get("status") == "observed" and not _same(value, evidence["value"]):
            state, reason = "MISSING", "evidence and context values conflict"
        elif "max_age_seconds" in c:
            if not evidence or not evidence.get("observed_at") or now is None:
                state, reason = "MISSING", "freshness requires observation time and explicit evaluation time"
            else:
                try:
                    age = (_time(now) - _time(evidence["observed_at"])).total_seconds()
                    if age < 0 or age > c["max_age_seconds"]:
                        state, reason = "MISSING", "evidence timestamp is future or stale"
                except (ValueError, TypeError):
                    state, reason = "MISSING", "invalid evidence timestamp"
        if state == "MATCH":
            op = c["op"]
            match = True
            if op == "eq":
                match = _same(value, c["expected"])
            elif op == "in":
                match = any(_same(value, v) for v in c["expected"])
            elif op == "range":
                try:
                    value = finite_number(value, c["field"])
                    match = c["expected"][0] <= value <= c["expected"][1]
                except ValueError:
                    state, reason = "MISSING", "numeric evidence is malformed"
            if not match:
                state, reason = "MISMATCH", "observed value outside declared applicability condition"
        records.append({"id": c["id"], "field": c["field"], "mandatory": c["mandatory"], "state": state, "reason": reason})
    mandatory_mismatch = [x for x in records if x["mandatory"] and x["state"] == "MISMATCH"]
    mandatory_missing = [x for x in records if x["mandatory"] and x["state"] == "MISSING"]
    advisory = [x for x in records if not x["mandatory"] and x["state"] != "MATCH"]
    support = "SUPPORTED"
    if mandatory_mismatch:
        support = "OUT_OF_SCOPE"
    elif mandatory_missing:
        support = "INSUFFICIENT_EVIDENCE"
    elif advisory:
        support = "PARTIALLY_SUPPORTED"
    return {"support": support, "conditions": records,
            "evaluated_at": now,
            "contract_hash": content_hash(contract), "context_hash": content_hash(context),
            "evidence_requests": [{"field": x["field"], "reason": x["reason"], "action": "acquire and verify the referenced context fact"} for x in mandatory_missing]}
