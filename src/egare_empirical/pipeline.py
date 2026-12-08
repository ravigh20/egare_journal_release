"""Integrity gates joining contracts, contexts, observations and frozen profiles."""
from __future__ import annotations

from pathlib import Path
from typing import Mapping, Sequence

from .calibration import aggregate_units, fit_profile, predict
from .models import content_hash, file_hash, require_sha256, validate_context, validate_contract
from .partitions import validate_partitions
from .validity import assess_context


def validate_observation_evidence(rows: Sequence[Mapping], contract: Mapping, study: Mapping,
                                  contexts: Sequence[Mapping], *, raw_root: str | Path | None = None,
                                  now: str | None = None, required_partition: str | None = None) -> None:
    validate_contract(contract)
    validate_partitions(study["partitions"])
    if study.get("grouping") != "architecture_family":
        raise ValueError("this implementation requires architecture_family grouping")
    context_by_hash = {}
    for context in contexts:
        validate_context(context)
        context_by_hash[content_hash(context)] = context
    owners = {g: p for p, groups in study["partitions"].items() for g in groups}
    for row in rows:
        if row.get("group_id") not in owners or owners[row["group_id"]] != row.get("partition"):
            raise ValueError("observation family/partition differs from frozen study allocation")
        if required_partition is not None and row.get("partition") != required_partition:
            raise ValueError(f"only {required_partition} rows allowed here")
        if row.get("contract_id") != contract["contract_id"] or row.get("intervention") != contract["intervention"]:
            raise ValueError("observation intervention differs from contract")
        context = context_by_hash.get(row.get("context_hash"))
        if context is None:
            raise ValueError("observation context hash has no exact context record")
        for field in ("architecture_id", "architecture_family", "intervention", "scenario"):
            if context[field] != row[field]:
                raise ValueError(f"context and observation differ: {field}")
        if row["partition"] in {"fit", "calibration"} and row.get("valid"):
            if assess_context(contract, context, now=now)["support"] != "SUPPORTED":
                raise ValueError("source fit/calibration unit is outside its applicability contract")
        require_sha256(row.get("raw_sha256"), "raw_sha256")
        if row.get("data_origin") == "measured" and raw_root is None:
            raise ValueError("measured observations require verifiable raw artifact bytes")
        if raw_root is not None:
            root = Path(raw_root).resolve(strict=True)
            artifact = root / row["raw_sha256"]
            if artifact.is_symlink() or not artifact.is_file() or file_hash(artifact) != row["raw_sha256"]:
                raise ValueError("raw observation artifact missing or modified")


def calibrate(rows: Sequence[Mapping], contract: Mapping, study: Mapping, contexts: Sequence[Mapping],
              *, raw_root: str | Path | None = None, now: str | None = None) -> dict:
    if any(r.get("partition") not in {"fit", "calibration"} for r in rows):
        raise ValueError("calibrate accepts only source fit/calibration rows; never provide final-test outcomes")
    validate_observation_evidence(rows, contract, study, contexts, raw_root=raw_root, now=now)
    units = aggregate_units(rows, contract["metrics"])
    profile = fit_profile(units, contract["metrics"], contract_id=contract["contract_id"], alpha=study.get("alpha", 0.1))
    profile.update(contract_hash=content_hash(contract), study_hash=content_hash(study),
                   source_data_hash=content_hash(list(rows)), contexts_hash=content_hash(list(contexts)))
    profile["profile_id"] = "profile-" + content_hash(profile)[:16]
    return profile


def ensure_unseen_target(profile: Mapping, context: Mapping) -> None:
    target = context["architecture_family"]
    source = set(profile["fit_group_ids"]) | set(profile["calibration_group_ids"])
    if target in source:
        raise ValueError("held-out target architecture family occurred in fitting or calibration")
