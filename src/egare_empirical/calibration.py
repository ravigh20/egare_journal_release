"""Paired observations and grouped split-conformal effect prediction.

The estimator is deliberately transparent: mean effects within an experimental
unit, mean units within each fitting group, then equal weights over groups.
Calibration uses the maximum absolute residual within each calibration group
and across all metrics. A coverage statement requires exchangeable *groups*,
including the group size/measurement protocol, conditional on the fitting data.
It is neither a guarantee under domain shift nor a causal identification result.

Metric ``equivalence`` is expressed in normalized, oriented-effect units.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from copy import deepcopy
from decimal import Decimal, ROUND_CEILING
import math
import re
from typing import Any

_PARTITIONS = {"development", "fit", "calibration", "test"}
_ORIGINS = {"synthetic", "measured"}
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_METADATA = (
    "unit_id", "group_id", "partition", "architecture_id", "architecture_family",
    "contract_id", "intervention", "scenario", "candidate_id", "baseline_id",
    "context_hash", "data_origin",
)


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number, not {type(value).__name__}")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} must be finite") from exc
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def _mean(values: Iterable[float], label: str) -> float:
    values = list(values)
    if not values:
        raise ValueError(f"{label} cannot be empty")
    # Divide first to avoid overflowing an otherwise representable mean.
    try:
        result = math.fsum(v / len(values) for v in values)
    except OverflowError as exc:
        raise ValueError(f"{label} overflow") from exc
    return _number(result, label)


def validate_metrics(metrics: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return a defensive validated copy; require unique nonempty metric names."""
    if isinstance(metrics, (str, bytes, Mapping)):
        raise ValueError("metrics must be an iterable of metric specifications")
    result, seen = [], set()
    for source in metrics:
        if not isinstance(source, Mapping):
            raise ValueError("each metric must be a mapping")
        m = deepcopy(dict(source))
        name = _text(m.get("name"), "metric name")
        _text(m.get("unit"), f"{name}.unit")
        if name in seen:
            raise ValueError(f"duplicate metric {name}")
        seen.add(name)
        if type(m.get("higher_is_better")) is not bool:
            raise ValueError(f"{name}.higher_is_better must be boolean")
        m["scale"] = _number(m.get("scale"), f"{name}.scale")
        m["equivalence"] = _number(m.get("equivalence"), f"{name}.equivalence")
        if m["scale"] <= 0 or m["equivalence"] < 0:
            raise ValueError(f"{name} requires positive scale and nonnegative equivalence")
        if "quality" in m and m["quality"] not in {"S", "A", "M"}:
            raise ValueError(f"{name}.quality must be S, A, or M")
        result.append(m)
    if not result:
        raise ValueError("at least one metric is required")
    return result


def _validate_unit_identity(row: Mapping[str, Any]) -> None:
    for key in _METADATA:
        _text(row.get(key), key)
    if row["partition"] not in _PARTITIONS:
        raise ValueError("unknown observation partition")
    if row["data_origin"] not in _ORIGINS:
        raise ValueError("data_origin must be synthetic or measured")
    if row["group_id"] != row["architecture_family"]:
        raise ValueError("architecture-level protocol requires group_id = architecture_family")
    if not _HASH.fullmatch(row["context_hash"]):
        raise ValueError("context_hash must be lowercase SHA-256")
    if row["candidate_id"] == row["baseline_id"]:
        raise ValueError("candidate_id and baseline_id must differ")


def aggregate_units(rows: Iterable[Mapping[str, Any]], metrics: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Validate paired rows and average repetitions within experimental units.

    Every (unit, replicate) must include exactly the declared metric set and one
    consistent run status. Invalid runs need a reason and are omitted from the
    mean, but are counted in the returned metadata. Valid measured runs require
    deployment verification. Reusing a run ID across replicates or units is an
    error. Invalid-only units are absent from the return value; callers retain
    the original observation registry as their complete exclusion audit.
    """
    specs = validate_metrics(metrics)
    by_name = {m["name"]: m for m in specs}
    units: dict[str, dict[str, Any]] = {}
    replicas: dict[tuple[str, int], dict[str, Mapping[str, Any]]] = defaultdict(dict)
    seen_observation_ids, seen_runs = set(), {}
    group_partitions: dict[str, str] = {}
    architecture_groups: dict[str, str] = {}
    for source in rows:
        if not isinstance(source, Mapping):
            raise ValueError("observation must be a mapping")
        row = dict(source)
        if row.get("schema_version") != "1.0":
            raise ValueError("unsupported observation schema_version")
        _validate_unit_identity(row)
        oid = _text(row.get("observation_id"), "observation_id")
        if oid in seen_observation_ids:
            raise ValueError(f"duplicate observation_id {oid}")
        seen_observation_ids.add(oid)
        metric = _text(row.get("metric"), "metric")
        if metric not in by_name:
            raise ValueError(f"undeclared metric {metric}")
        if row.get("metric_unit") != by_name[metric]["unit"]:
            raise ValueError(f"measurement unit mismatch for {metric}")
        _number(row.get("baseline"), "baseline")
        _number(row.get("candidate"), "candidate")
        replicate = row.get("replicate")
        if type(replicate) is not int or replicate < 0:
            raise ValueError("replicate must be a nonnegative integer")
        run_id = _text(row.get("run_id"), "run_id")
        for key in ("valid", "deployment_verified"):
            if type(row.get(key)) is not bool:
                raise ValueError(f"{key} must be boolean")
        if row["valid"] and row.get("exclusion_reason") is not None:
            raise ValueError("valid runs cannot have an exclusion_reason")
        if not row["valid"]:
            _text(row.get("exclusion_reason"), "exclusion_reason for invalid run")
        if row["valid"] and row["data_origin"] == "measured" and not row["deployment_verified"]:
            raise ValueError("valid measured observation requires deployment verification")
        if not isinstance(row.get("raw_sha256"), str) or not _HASH.fullmatch(row["raw_sha256"]):
            raise ValueError("raw_sha256 must be lowercase SHA-256")
        uid, gid = row["unit_id"], row["group_id"]
        if gid in group_partitions and group_partitions[gid] != row["partition"]:
            raise ValueError(f"group {gid} leaks across partitions")
        group_partitions[gid] = row["partition"]
        aid = row["architecture_id"]
        if aid in architecture_groups and architecture_groups[aid] != gid:
            raise ValueError(f"architecture {aid} assigned inconsistent families")
        architecture_groups[aid] = gid
        identity = {k: row[k] for k in _METADATA}
        if uid in units and units[uid] != identity:
            raise ValueError(f"inconsistent metadata for unit {uid}")
        units[uid] = identity
        key = (uid, replicate)
        if run_id in seen_runs and seen_runs[run_id] != key:
            raise ValueError(f"run_id {run_id} reused across units or repetitions")
        seen_runs[run_id] = key
        if metric in replicas[key]:
            raise ValueError(f"duplicate unit/replicate/metric {key}/{metric}")
        replicas[key][metric] = row

    valid_replicates: dict[str, list[dict[str, float]]] = defaultdict(list)
    run_ids: dict[str, list[str]] = defaultdict(list)
    observation_ids: dict[str, list[str]] = defaultdict(list)
    raw_hashes: dict[str, set[str]] = defaultdict(set)
    excluded: dict[str, int] = defaultdict(int)
    for (uid, rep), metric_rows in sorted(replicas.items()):
        if set(metric_rows) != set(by_name):
            raise ValueError(f"incomplete metric set for unit {uid} replicate {rep}")
        # All measurements are one jointly observed paired run.
        for key in ("run_id", "valid", "exclusion_reason", "deployment_verified", "raw_sha256"):
            if len({row.get(key) for row in metric_rows.values()}) != 1:
                raise ValueError(f"inconsistent {key} for unit {uid} replicate {rep}")
        first = next(iter(metric_rows.values()))
        if not first["valid"]:
            excluded[uid] += 1
            continue
        effects = {}
        for name, row in metric_rows.items():
            spec = by_name[name]
            # Subtract first to preserve a small paired difference on a large
            # baseline. Only use separate normalization if that difference
            # overflows but the normalized result can still be represented.
            baseline = _number(row["baseline"], "baseline")
            candidate = _number(row["candidate"], "candidate")
            difference = candidate - baseline
            effect = (difference / spec["scale"] if math.isfinite(difference)
                      else candidate / spec["scale"] - baseline / spec["scale"])
            if not spec["higher_is_better"]:
                effect = -effect
            effects[name] = _number(effect, f"normalized effect for {name}")
            observation_ids[uid].append(row["observation_id"])
            raw_hashes[uid].add(row["raw_sha256"])
        valid_replicates[uid].append(effects)
        run_ids[uid].append(first["run_id"])
    result = []
    for uid in sorted(valid_replicates):
        values = valid_replicates[uid]
        result.append({
            **units[uid],
            "effects": {m: _mean((r[m] for r in values), f"unit {uid}/{m}") for m in by_name},
            "replicates": len(values),
            "excluded_replicates": excluded[uid],
            "source_run_ids": sorted(run_ids[uid]),
            "source_observation_ids": sorted(observation_ids[uid]),
            "raw_sha256": sorted(raw_hashes[uid]),
        })
    return result


def _groups(units: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for u in units:
        grouped[u["group_id"]].append(u)
    return dict(grouped)


def fit_profile(units: Iterable[Mapping[str, Any]], metrics: Iterable[Mapping[str, Any]], *,
                contract_id: str, alpha: float = 0.1, profile_id: str = "profile") -> dict[str, Any]:
    """Fit a source effect mean and a joint grouped split-conformal radius.

    ``alpha`` is a total miscoverage level across metrics. A group score takes
    the maximum over every unit and metric in that calibration group. Scores
    and group weights do not depend on repetition count. Target groups must be
    measured with the same protocol to invoke the exchangeability statement.
    """
    specs = validate_metrics(metrics)
    names = {m["name"] for m in specs}
    _text(contract_id, "contract_id")
    _text(profile_id, "profile_id")
    alpha = _number(alpha, "alpha")
    if not 0 < alpha < 1:
        raise ValueError("alpha must be strictly between zero and one")
    fit, cal = [], []
    ids, group_partition, architecture_group = set(), {}, {}
    common = None
    for source in units:
        if not isinstance(source, Mapping):
            raise ValueError("unit must be a mapping")
        u = deepcopy(dict(source))
        _validate_unit_identity(u)
        if u["unit_id"] in ids:
            raise ValueError(f"duplicate unit_id {u['unit_id']}")
        ids.add(u["unit_id"])
        if u["partition"] not in {"fit", "calibration"}:
            raise ValueError("fit_profile accepts only fit and calibration units")
        if u["contract_id"] != contract_id:
            raise ValueError("contract_id does not match requested profile")
        scope = tuple(u[k] for k in ("contract_id", "intervention", "scenario", "data_origin"))
        if common is None:
            common = scope
        elif scope != common:
            raise ValueError("cannot mix contract, intervention, scenario, or data origin in a profile")
        gid, aid = u["group_id"], u["architecture_id"]
        if gid in group_partition and group_partition[gid] != u["partition"]:
            raise ValueError(f"group {gid} leaks between fit and calibration")
        group_partition[gid] = u["partition"]
        if aid in architecture_group and architecture_group[aid] != gid:
            raise ValueError(f"architecture {aid} assigned inconsistent families")
        architecture_group[aid] = gid
        if not isinstance(u.get("effects"), Mapping) or set(u["effects"]) != names:
            raise ValueError("unit effects must have exactly the declared metric set")
        u["effects"] = {n: _number(v, f"effect {n}") for n, v in u["effects"].items()}
        if type(u.get("replicates")) is not int or u["replicates"] < 1:
            raise ValueError("unit replicates must be a positive integer")
        (fit if u["partition"] == "fit" else cal).append(u)
    if not fit or not cal:
        raise ValueError("at least one fit group and one calibration group are required")
    fit_groups, cal_groups = _groups(fit), _groups(cal)
    point = {n: _mean((_mean((u["effects"][n] for u in group), f"group mean {n}")
                       for group in fit_groups.values()), f"fit mean {n}") for n in sorted(names)}
    scores = {}
    for gid, group in cal_groups.items():
        residuals = [abs(u["effects"][n] - point[n]) for u in group for n in names]
        scores[gid] = _number(max(residuals), "group nonconformity score")
    # Decimal prevents floating-point ceil(10 * (1 - .1)) boundary surprises.
    k = int((Decimal(len(scores) + 1) * (Decimal(1) - Decimal(str(alpha)))).to_integral_value(rounding=ROUND_CEILING))
    finite = k <= len(scores)
    radius = sorted(scores.values())[k - 1] if finite else None
    return {
        "schema_version": "1.0", "profile_id": profile_id, "contract_id": contract_id,
        "intervention": common[1], "scenario": common[2], "data_origin": common[3],
        "metrics": specs, "point": point, "radius": radius, "finite_interval": finite,
        "alpha": alpha, "n_fit_groups": len(fit_groups), "n_calibration_groups": len(cal_groups),
        "fit_group_ids": sorted(fit_groups), "calibration_group_ids": sorted(cal_groups),
        "fit_unit_ids": sorted(u["unit_id"] for u in fit),
        "calibration_unit_ids": sorted(u["unit_id"] for u in cal),
        "calibration_group_scores": dict(sorted(scores.items())), "quantile_rank": k,
        "estimator": "equal_group_mean", "nonconformity": "group_max_absolute_joint",
        "guarantee_scope": (
            "Marginal joint prediction coverage for all declared metrics and units in one new "
            "exchangeable group under the same measurement and group-size protocol, conditional "
            "on fixed fitting data and metric scales. No guarantee under cross-system distribution "
            "shift, on a selectively recommended subset, or of causal transportability."
        ),
    }


def validate_profile(profile: Mapping[str, Any]) -> None:
    """Verify the complete statistical profile before a loaded record is used.

    This detects schema/rank/partition corruption; it is not a signature proving
    that declared observations were actually collected. The frozen observation
    and source-artifact hashes provide that separate auditable link.
    """
    if not isinstance(profile, Mapping) or profile.get("schema_version") != "1.0":
        raise ValueError("unsupported profile schema")
    for key in ("profile_id", "contract_id", "intervention", "scenario", "guarantee_scope"):
        _text(profile.get(key), key)
    if profile.get("data_origin") not in _ORIGINS:
        raise ValueError("invalid profile data_origin")
    if profile.get("estimator") != "equal_group_mean":
        raise ValueError("unsupported profile estimator")
    if profile.get("nonconformity") != "group_max_absolute_joint":
        raise ValueError("unsupported nonconformity definition")
    specs = validate_metrics(profile.get("metrics", []))
    names = {m["name"] for m in specs}
    if not isinstance(profile.get("point"), Mapping) or set(profile["point"]) != names:
        raise ValueError("profile point metric set mismatch")
    for name, point in profile["point"].items():
        _number(point, f"profile point {name}")
    alpha = _number(profile.get("alpha"), "profile alpha")
    if not 0 < alpha < 1:
        raise ValueError("profile alpha must be strictly between zero and one")
    ids = {}
    for key in ("fit_group_ids", "calibration_group_ids", "fit_unit_ids", "calibration_unit_ids"):
        values = profile.get(key)
        if not isinstance(values, list) or not values:
            raise ValueError(f"{key} must be a nonempty list")
        for value in values:
            _text(value, key)
        if len(set(values)) != len(values):
            raise ValueError(f"duplicate identity in {key}")
        ids[key] = set(values)
    if ids["fit_group_ids"] & ids["calibration_group_ids"]:
        raise ValueError("profile fit/calibration group IDs overlap")
    if ids["fit_unit_ids"] & ids["calibration_unit_ids"]:
        raise ValueError("profile fit/calibration unit IDs overlap")
    for prefix in ("fit", "calibration"):
        count = profile.get(f"n_{prefix}_groups")
        if type(count) is not int or count < 1 or count != len(ids[f"{prefix}_group_ids"]):
            raise ValueError(f"n_{prefix}_groups inconsistent with unique group IDs")
        if count > len(ids[f"{prefix}_unit_ids"]):
            raise ValueError(f"{prefix} profile has fewer units than declared groups")
    scores = profile.get("calibration_group_scores")
    if not isinstance(scores, Mapping) or set(scores) != ids["calibration_group_ids"]:
        raise ValueError("calibration_group_scores must match calibration group IDs")
    for value in scores.values():
        if _number(value, "calibration score") < 0:
            raise ValueError("calibration scores must be nonnegative")
    k = int((Decimal(len(scores) + 1) * (Decimal(1) - Decimal(str(alpha)))).to_integral_value(rounding=ROUND_CEILING))
    if type(profile.get("quantile_rank")) is not int or profile["quantile_rank"] != k:
        raise ValueError("profile quantile_rank inconsistent with alpha and group count")
    finite = k <= len(scores)
    if type(profile.get("finite_interval")) is not bool or profile["finite_interval"] != finite:
        raise ValueError("finite_interval inconsistent with finite-sample support")
    if finite:
        radius = _number(profile.get("radius"), "profile radius")
        if radius < 0 or radius != sorted(scores.values())[k - 1]:
            raise ValueError("profile radius differs from calibration order statistic")
        for point in profile["point"].values():
            _number(point - radius, "profile lower bound")
            _number(point + radius, "profile upper bound")
    elif profile.get("radius") is not None:
        raise ValueError("insufficient calibration support requires a null radius")


def predict(profile: Mapping[str, Any]) -> dict[str, dict[str, float | None]]:
    """Produce JSON-safe normalized effect intervals from a validated profile."""
    validate_profile(profile)
    if not isinstance(profile, Mapping) or profile.get("schema_version") != "1.0":
        raise ValueError("unsupported profile schema")
    specs = validate_metrics(profile.get("metrics", []))
    names = {m["name"] for m in specs}
    if not isinstance(profile.get("point"), Mapping) or set(profile["point"]) != names:
        raise ValueError("profile point metric set mismatch")
    if type(profile.get("finite_interval")) is not bool:
        raise ValueError("finite_interval must be boolean")
    finite = profile["finite_interval"]
    if finite:
        radius = _number(profile.get("radius"), "profile radius")
        if radius < 0:
            raise ValueError("profile radius must be nonnegative")
    else:
        if profile.get("radius") is not None:
            raise ValueError("unbounded profile must have null radius")
        radius = None
    result = {}
    for n in sorted(names):
        point = _number(profile["point"][n], f"point {n}")
        result[n] = {
            "point": point,
            "lower": _number(point - radius, "lower bound") if finite else None,
            "upper": _number(point + radius, "upper bound") if finite else None,
        }
    return result
