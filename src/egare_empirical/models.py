"""Canonical JSON records, content hashing and fail-closed schema validation."""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

SCHEMA_VERSION = "1.0"
EPISTEMIC_STATES = {"observed", "inferred", "assumed", "unknown", "conflicting"}


def finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, not {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return float(value)


def required_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def require_sha256(value: Any, name: str = "sha256") -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError(f"{name} must be a lowercase SHA-256 digest")
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def file_hash(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _reject_constant(value: str) -> None:
    raise ValueError(f"nonstandard JSON constant: {value}")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def loads_json(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_keys)


def read_json(path: str | Path) -> Any:
    return loads_json(Path(path).read_text(encoding="utf-8"))


def write_json(path: str | Path, value: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    p.write_text(text, encoding="utf-8")


def read_jsonl(path: str | Path) -> list[dict]:
    result = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                value = loads_json(line)
                if not isinstance(value, dict):
                    raise ValueError("row must be an object")
                result.append(value)
            except ValueError as exc:
                raise ValueError(f"{path}:{line_no}: {exc}") from exc
    return result


def validate_metrics(metrics: Any) -> list[dict]:
    if not isinstance(metrics, list) or not metrics:
        raise ValueError("metrics must be a nonempty list")
    names = set()
    for m in metrics:
        if not isinstance(m, Mapping):
            raise ValueError("metric must be an object")
        name = required_string(m.get("name"), "metric.name")
        if name in names:
            raise ValueError(f"duplicate metric: {name}")
        names.add(name)
        required_string(m.get("unit"), "metric.unit")
        if type(m.get("higher_is_better")) is not bool:
            raise ValueError("higher_is_better must be a boolean")
        if finite_number(m.get("scale"), "metric.scale") <= 0:
            raise ValueError("metric.scale must be positive")
        if finite_number(m.get("equivalence"), "metric.equivalence") < 0:
            raise ValueError("equivalence must be nonnegative")
    return metrics


def validate_contract(contract: Mapping) -> None:
    if contract.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported contract schema version")
    for name in ("contract_id", "version", "intervention", "mechanism"):
        required_string(contract.get(name), name)
    validate_metrics(contract.get("metrics"))
    constraints = contract.get("required_constraints")
    if not isinstance(constraints, list) or not constraints or len(set(constraints)) != len(constraints):
        raise ValueError("required_constraints must declare unique nonempty constraint names")
    for value in constraints:
        required_string(value, "required constraint")
    conditions = contract.get("conditions")
    if not isinstance(conditions, list):
        raise ValueError("conditions must be a list")
    seen = set()
    for c in conditions:
        if not isinstance(c, Mapping):
            raise ValueError("condition must be an object")
        name = required_string(c.get("id"), "condition.id")
        if name in seen:
            raise ValueError(f"duplicate condition: {name}")
        seen.add(name)
        required_string(c.get("field"), "condition.field")
        op = c.get("op")
        if op not in {"eq", "in", "range", "exists"}:
            raise ValueError(f"unsupported condition operator: {op}")
        for key in ("mandatory", "require_observed"):
            if type(c.get(key)) is not bool:
                raise ValueError(f"condition.{key} must be a boolean")
        if op != "exists" and "expected" not in c:
            raise ValueError("condition.expected missing")
        if op == "exists" and "expected" in c and c["expected"] is not True:
            raise ValueError("exists is presence-only; expected may only be true or omitted")
        if op == "in" and (not isinstance(c["expected"], list) or not c["expected"]):
            raise ValueError("in requires a nonempty list")
        if op == "range":
            v = c["expected"]
            if not isinstance(v, list) or len(v) != 2:
                raise ValueError("range requires [lower, upper]")
            a, b = [finite_number(x, "range bound") for x in v]
            if a > b:
                raise ValueError("reversed range")
        if "max_age_seconds" in c:
            if finite_number(c["max_age_seconds"], "max_age_seconds") < 0:
                raise ValueError("max_age_seconds must be nonnegative")
    for key in ("source_scope", "provenance"):
        if not isinstance(contract.get(key), list) or not contract[key]:
            raise ValueError(f"{key} must be a nonempty list")
        for value in contract[key]:
            required_string(value, key)
    canonical_json(contract)


def validate_context(context: Mapping) -> None:
    for key in ("architecture_id", "architecture_family", "revision", "platform", "scenario", "intervention"):
        required_string(context.get(key), key)
    for key in ("workload", "facts", "evidence"):
        if not isinstance(context.get(key), dict):
            raise ValueError(f"context.{key} must be an object")
    for name, e in context["evidence"].items():
        if not isinstance(e, Mapping) or e.get("status") not in EPISTEMIC_STATES:
            raise ValueError(f"invalid evidence record: {name}")
        if e["status"] == "observed":
            required_string(e.get("source"), f"{name}.source")
            require_sha256(e.get("sha256"), f"{name}.sha256")
            stamp = required_string(e.get("observed_at"), f"{name}.observed_at")
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("observed_at must include a timezone")
            if "value" not in e:
                raise ValueError(f"{name}.value missing")
    canonical_json(context)


def validate_candidate(candidate: Mapping) -> None:
    for key in ("candidate_id", "baseline_id"):
        required_string(candidate.get(key), key)
    for key in ("source_graph_hash", "candidate_graph_hash"):
        require_sha256(candidate.get(key), key)
    constraints = candidate.get("hard_constraints")
    if not isinstance(constraints, dict) or not constraints:
        raise ValueError("explicit nonempty hard_constraints required")
    if any(v not in {"PASS", "FAIL", "UNKNOWN"} for v in constraints.values()):
        raise ValueError("hard constraints must be PASS, FAIL or UNKNOWN")
    if candidate.get("transformation_verified") is not None and type(candidate["transformation_verified"]) is not bool:
        raise ValueError("transformation_verified must be boolean or null")
    for value in candidate.get("static_sam_delta", {}).values():
        finite_number(value, "static SAM delta")
    canonical_json(candidate)
