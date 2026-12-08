"""Convert archived paired runner outputs to independently traceable observations."""
from __future__ import annotations

from pathlib import Path
from typing import Mapping

from .models import canonical_json, content_hash, finite_number, loads_json, require_sha256, required_string


def import_experiment(spec: Mapping, summary: Mapping, metadata: Mapping, raw_root: str | Path) -> dict:
    """Admit valid paired runs; archive exclusions without inventing outcome values.

    Metadata supplies unit/group/partition/architecture/family/contract/intervention/
    scenario/candidate/baseline/context identities. Raw stdout is decoded again and
    compared with the runner's parsed metrics. A correct hash is integrity evidence,
    not authentication of the measurement tool or proof that an experiment happened.
    """
    keys = ("unit_id", "group_id", "partition", "architecture_id", "architecture_family", "contract_id",
            "intervention", "scenario", "candidate_id", "baseline_id", "context_hash")
    for key in keys:
        required_string(metadata.get(key), key)
    require_sha256(metadata["context_hash"], "context_hash")
    if metadata["group_id"] != metadata["architecture_family"]:
        raise ValueError("architecture-family grouping required")
    if metadata["partition"] not in {"development", "fit", "calibration", "test"}:
        raise ValueError("unknown partition")
    if spec.get("deployment_verified") is not True or summary.get("executed") is not True:
        raise ValueError("executed independently verified experimental protocol required")
    if summary.get("spec_sha256") != content_hash(spec) or summary.get("experiment_id") != spec.get("experiment_id"):
        raise ValueError("summary and experiment specification do not match")
    if summary.get("data_origin") != spec.get("data_origin") or spec.get("data_origin") not in {"synthetic", "measured"}:
        raise ValueError("data-origin mismatch")
    metrics = {m["name"]: m["unit"] for m in spec["metrics"]}
    if len(metrics) != len(spec["metrics"]):
        raise ValueError("duplicate metric definition")
    root = Path(raw_root);root.mkdir(parents=True, exist_ok=True)
    rows, exclusions, seen = [], [], set()
    for pair in summary["pairs"]:
        rep = pair.get("replicate")
        if type(rep) is not int or rep < 0 or rep in seen:
            raise ValueError("invalid or duplicate replicate")
        seen.add(rep)
        paired_raw = {"experiment_id": spec["experiment_id"], "spec_sha256": summary["spec_sha256"],
                      "metadata": dict(metadata), "replicate": rep, "pair": pair}
        digest = content_hash(paired_raw)
        target = root / digest
        encoded = canonical_json(paired_raw)
        if target.exists() and target.read_text(encoding="utf-8") != encoded:
            raise ValueError("raw artifact collision")
        target.write_text(encoded, encoding="utf-8")
        if not pair.get("valid"):
            exclusions.append({"unit_id": metadata["unit_id"], "replicate": rep, "raw_sha256": digest,
                               "reason": "invalid paired protocol; consult raw arm or setup failure"})
            continue
        if set(pair.get("arms", {})) != {"baseline", "candidate"}:
            raise ValueError("valid pair requires both arms")
        for arm, result in pair["arms"].items():
            if result.get("valid") is not True or result.get("exclusion_reason") is not None:
                raise ValueError("valid pair contains an invalid arm")
            if content_hash(result.get("raw")) != result.get("raw_sha256"):
                raise ValueError("raw arm checksum mismatch")
            decoded = loads_json(result["raw"]["stdout"])
            if decoded.get("metrics") != result["metrics"] or set(result["metrics"]) != set(metrics):
                raise ValueError("parsed metrics differ from raw measured output")
            if result["raw"].get("returncode") != 0:
                raise ValueError("valid protocol requires successful metric emission")
            for name, unit in metrics.items():
                item = result["metrics"][name]
                if item.get("unit") != unit:
                    raise ValueError("metric unit mismatch")
                finite_number(item.get("value"), name)
        run_id = spec["experiment_id"] + f"-pair-{rep:04d}"
        for name, unit in sorted(metrics.items()):
            rows.append({"schema_version": "1.0", **{k:metadata[k] for k in keys},
                         "observation_id": run_id + ":" + name, "metric": name, "metric_unit": unit,
                         "baseline": pair["arms"]["baseline"]["metrics"][name]["value"],
                         "candidate": pair["arms"]["candidate"]["metrics"][name]["value"],
                         "replicate": rep, "run_id": run_id, "valid": True, "exclusion_reason": None,
                         "data_origin": spec["data_origin"], "deployment_verified": True, "raw_sha256": digest})
    return {"observations": rows, "exclusions": exclusions, "n_pairs": len(seen),
            "interpretation": "Paired metrics retain raw evidence; exclusions contain no invented measurements."}
