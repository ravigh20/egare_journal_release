"""Deterministic synthetic integration demonstration, never domain evidence.

The generator intentionally associates a known applicability violation with
negative effects. Any resulting gate-versus-forced difference illustrates
program behavior under that construction; it is not an empirical finding about
EGARE, cloud-native systems, security, banking, or cross-system generalization.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import csv
from pathlib import Path
import random
import tempfile
from typing import Any

from .calibration import aggregate_units, fit_profile, predict
from .decisions import decide
from .evaluation import evaluate_predictions
from .models import canonical_json, content_hash, write_json
from .partitions import freeze_manifest, verify_freeze
from .pipeline import calibrate, ensure_unseen_target, validate_observation_evidence
from .registry import Registry

SEED = 20261130
EVALUATION_TIME = "2026-11-30T13:00:00Z"
OBSERVATION_TIME = "2026-11-30T12:00:00Z"
NOTICE = ("SYNTHETIC DEMONSTRATION ONLY. Effects and the association between an "
          "applicability violation and negative outcomes are deliberately programmed. "
          "These results establish executable artifact behavior, not operational "
          "effectiveness, statistical superiority, or real-system transfer.")


def _jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(canonical_json(row) + "\n" for row in rows), encoding="utf-8")


def _artifact(registry: Registry, value: dict[str, Any], temp_root: Path) -> str:
    # A real byte-level artifact is captured, rather than a fabricated hash.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=temp_root,
                                     suffix=".json", delete=False) as stream:
        stream.write(canonical_json(value))
        temp_path = Path(stream.name)
    try:
        return registry.add_artifact(temp_path, media_type="application/json")
    finally:
        temp_path.unlink()


def _contract(source_groups: list[str]) -> dict[str, Any]:
    return {
        "schema_version": "1.0", "contract_id": "synthetic-stateless-replicas-v1",
        "version": "1.0", "intervention": "scale_replicas", "data_origin": "synthetic",
        "mechanism": ("Synthetic effects exercise the interface for a stateless-replica "
                      "intervention. No physical SAM-effect mechanism is claimed."),
        "metrics": [
            {"name": "unauthorized_success", "unit": "fraction", "quality": "S",
             "higher_is_better": False, "scale": 1.0, "equivalence": 0.01},
            {"name": "correct_tx", "unit": "fraction", "quality": "A",
             "higher_is_better": True, "scale": 1.0, "equivalence": 0.01},
            {"name": "changed_modules", "unit": "count", "quality": "M",
             "higher_is_better": False, "scale": 10.0, "equivalence": 0.01},
        ],
        "required_constraints": ["synthetic_scope", "transaction_integrity", "bounded_resources"],
        "conditions": [
            {"id": "platform", "field": "platform", "op": "eq", "expected": "synthetic-kubernetes",
             "mandatory": True, "require_observed": True},
            {"id": "scenario", "field": "scenario", "op": "eq", "expected": "synthetic-pod-failure",
             "mandatory": True, "require_observed": True},
            {"id": "stateless", "field": "facts.stateless", "op": "eq", "expected": True,
             "mandatory": True, "require_observed": True, "max_age_seconds": 86400},
            {"id": "load", "field": "workload.rate", "op": "range", "expected": [10, 100],
             "mandatory": True, "require_observed": True},
        ],
        "source_scope": source_groups,
        "provenance": ["egare_empirical.demo deterministic generator seed 20261130"],
        "interpretation": NOTICE,
    }


def _context(group: str, unit_index: int, category: str, registry: Registry,
             temp_root: Path) -> dict[str, Any]:
    facts = {"platform": "synthetic-kubernetes", "scenario": "synthetic-pod-failure",
             "workload.rate": 30 + unit_index * 20}
    if category != "missing_evidence":
        facts["facts.stateless"] = category != "out_of_scope"
    evidence_digest = _artifact(registry, {
        "data_origin": "synthetic", "record_type": "generated_context_facts",
        "architecture_family": group, "unit_index": unit_index, "facts": facts,
        "observed_at": OBSERVATION_TIME, "interpretation": NOTICE,
    }, temp_root)
    evidence = {name: {"status": "observed", "value": value,
                       "source": f"synthetic-evidence://{group}/unit-{unit_index}",
                       "sha256": evidence_digest, "observed_at": OBSERVATION_TIME}
                for name, value in facts.items()}
    if category == "missing_evidence":
        evidence["facts.stateless"] = {"status": "assumed", "value": True}
    return {
        "architecture_id": f"architecture-{group}", "architecture_family": group,
        "revision": "synthetic-revision-1", "platform": "synthetic-kubernetes",
        "scenario": "synthetic-pod-failure", "intervention": "scale_replicas",
        "workload": {"rate": 30 + unit_index * 20},
        "facts": {"stateless": category != "out_of_scope"}, "evidence": evidence,
        "data_origin": "synthetic", "demo_category": category,
    }


def _group_records(group: str, partition: str, category: str, contract: dict[str, Any],
                   rng: random.Random, registry: Registry, temp_root: Path,
                   contexts_override: list[dict[str, Any]] | None = None
                   ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    contexts, rows = [], []
    shift_s, shift_a = rng.uniform(-0.025, 0.025), rng.uniform(-0.025, 0.025)
    for unit_index in range(2):
        context = (_context(group, unit_index, category, registry, temp_root)
                   if contexts_override is None else contexts_override[unit_index])
        contexts.append(context)
        unit_id = f"{group}-unit-{unit_index}"
        context_hash = content_hash(context)
        registry.append("context", context_hash, context)
        for replicate in range(3):
            if category == "out_of_scope":
                values = {
                    "unauthorized_success": (0.30, round(0.48 + rng.uniform(-0.01, 0.01), 8)),
                    "correct_tx": (0.70, round(0.49 + rng.uniform(-0.01, 0.01), 8)),
                    "changed_modules": (12, 16 + rng.randrange(3)),
                }
            else:
                values = {
                    "unauthorized_success": (0.30, round(0.15 - shift_s + rng.uniform(-0.012, 0.012), 8)),
                    "correct_tx": (0.70, round(0.90 + shift_a + rng.uniform(-0.012, 0.012), 8)),
                    "changed_modules": (12, 9 + rng.randrange(3)),
                }
            run_id = f"{unit_id}-replicate-{replicate}"
            raw = {"schema_version": "1.0", "data_origin": "synthetic", "run_id": run_id,
                   "context_hash": context_hash, "generator_seed": SEED,
                   "metrics": {metric["name"]: {
                       "baseline": values[metric["name"]][0],
                       "candidate": values[metric["name"]][1], "unit": metric["unit"]}
                       for metric in contract["metrics"]}, "interpretation": NOTICE}
            digest = _artifact(registry, raw, temp_root)
            for metric in contract["metrics"]:
                name = metric["name"]
                row = {
                    "schema_version": "1.0", "observation_id": f"{run_id}-{name}",
                    "unit_id": unit_id, "group_id": group, "partition": partition,
                    "architecture_id": context["architecture_id"], "architecture_family": group,
                    "contract_id": contract["contract_id"], "intervention": contract["intervention"],
                    "scenario": context["scenario"], "candidate_id": f"candidate-{unit_id}",
                    "baseline_id": f"baseline-{unit_id}", "context_hash": context_hash,
                    "metric": name, "metric_unit": metric["unit"],
                    "baseline": values[name][0], "candidate": values[name][1],
                    "replicate": replicate, "run_id": run_id, "valid": True,
                    "exclusion_reason": None, "data_origin": "synthetic",
                    "deployment_verified": True, "raw_sha256": digest,
                }
                rows.append(row)
                registry.append("observation", row["observation_id"], row)
    return contexts, rows


def _candidate(unit: dict[str, Any], context: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    return {
        "candidate_id": unit["candidate_id"], "baseline_id": unit["baseline_id"],
        "source_graph_hash": content_hash({"synthetic_graph": unit["baseline_id"], "replicas": 1}),
        "candidate_graph_hash": content_hash({"synthetic_graph": unit["candidate_id"], "replicas": 3}),
        "context_hash": content_hash(context), "intervention": contract["intervention"],
        "hard_constraints": {name: "PASS" for name in contract["required_constraints"]},
        "transformation_verified": True, "static_sam_delta": {"S": 0, "A": 10, "M": 0},
        "residual_findings": ["Synthetic graph hashes and verification flags exercise data flow only"],
        "data_origin": "synthetic",
    }


def run_demo(output_dir: str | Path) -> dict[str, Any]:
    """Create a reproducible synthetic integration artifact in a new directory."""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=False)
    rng = random.Random(SEED)
    groups = {"development": [],
              "fit": [f"synthetic-fit-{i:02d}" for i in range(1, 13)],
              "calibration": [f"synthetic-cal-{i:02d}" for i in range(1, 20)],
              "test": [f"synthetic-target-{i:02d}" for i in range(1, 21)]}
    contract = _contract(groups["fit"] + groups["calibration"])
    study = {"schema_version": "1.0", "study_id": "synthetic-integration-20261130",
             "data_origin": "synthetic", "grouping": "architecture_family", "partitions": groups,
             "alpha": 0.1, "seed": SEED, "units_per_group": 2, "repetitions_per_unit": 3,
             "evaluation_time": EVALUATION_TIME, "interpretation": NOTICE}
    policy = {"max_interval_width": {m["name"]: 0.5 for m in contract["metrics"]},
              "noninferiority": {m["name"]: 0.0 for m in contract["metrics"]},
              "minimum_gain": {m["name"]: 0.02 for m in contract["metrics"]}}
    write_json(output / "contract.json", contract)
    write_json(output / "study.json", study)
    write_json(output / "policy.json", policy)
    source_rows, source_contexts = [], []
    target_rows, target_contexts = [], []
    with Registry(output / "registry.sqlite") as registry:
        registry.append("contract", contract["contract_id"], contract)
        registry.append("study", study["study_id"], study)
        for partition in ("fit", "calibration"):
            for group in groups[partition]:
                contexts, rows = _group_records(group, partition, "supported", contract, rng, registry, output)
                source_contexts.extend(contexts)
                source_rows.extend(rows)
        write_json(output / "source_contexts.json", source_contexts)
        _jsonl(output / "source_observations.jsonl", source_rows)
        profile = calibrate(source_rows, contract, study, source_contexts,
                            raw_root=registry.raw_root, now=EVALUATION_TIME)
        write_json(output / "profile.json", profile)
        registry.append("profile", profile["profile_id"], profile)
        # The source model and its inputs are sealed before target outcomes are
        # generated or consulted. The generator is still synthetic, not blinded
        # experimentation; the sequence demonstrates the intended API boundary.
        freeze_paths = ["contract.json", "study.json", "policy.json", "source_contexts.json",
                        "source_observations.jsonl", "profile.json"]
        source_raw_hashes = {row["raw_sha256"] for row in source_rows}
        source_raw_hashes.update(e["sha256"] for c in source_contexts for e in c["evidence"].values()
                                 if e.get("status") == "observed")
        freeze_paths.extend(f"registry.raw/{digest}" for digest in sorted(source_raw_hashes))
        frozen = freeze_manifest(freeze_paths, groups, output)
        write_json(output / "source_freeze.json", frozen)
        # Context facts may be inspected before predicting; target outcomes may
        # not. Freeze both the conditional decision and forced prediction before
        # calling the generator that creates any target metric observations.
        intervals = predict(profile)
        decision_records, prospective_records, candidates = [], [], []
        contexts_by_group = {}
        for index, group in enumerate(groups["test"]):
            category = "supported" if index < 10 else ("out_of_scope" if index < 15 else "missing_evidence")
            contexts_by_group[group] = []
            for unit_index in range(2):
                context = _context(group, unit_index, category, registry, output)
                if context["architecture_family"] not in study["partitions"]["test"]:
                    raise ValueError("target context is not allocated to the test partition")
                ensure_unseen_target(profile, context)
                contexts_by_group[group].append(context)
                target_contexts.append(context)
                registry.append("context", content_hash(context), context)
                unit_id = f"{group}-unit-{unit_index}"
                unit = {"unit_id": unit_id, "group_id": group,
                        "candidate_id": f"candidate-{unit_id}", "baseline_id": f"baseline-{unit_id}"}
                candidate = _candidate(unit, context, contract)
                candidates.append(candidate)
                registry.append("candidate", candidate["candidate_id"], candidate)
                decision = decide(candidate, contract, context, profile, policy=policy,
                                  now=EVALUATION_TIME, demonstration=True)
                record = {"unit_id": unit_id, "group_id": group,
                          "data_origin": "synthetic", "demo_category": category, "decision": decision}
                decision_records.append(record)
                registry.append("decision", unit_id, record)
                prospective_records.append({"unit_id": unit_id, "group_id": group,
                    "context_hash": content_hash(context), "data_origin": "synthetic", "demo_category": category,
                    "noninferiority": deepcopy(decision["policy"]["noninferiority"]),
                    "policy_hash": decision["policy_hash"],
                    "predicted": deepcopy(intervals), "recommended": decision["disposition"] == "RECOMMEND"})
        write_json(output / "target_contexts.json", target_contexts)
        _jsonl(output / "candidates.jsonl", candidates)
        _jsonl(output / "decisions.jsonl", decision_records)
        _jsonl(output / "prospective_predictions.jsonl", prospective_records)
        _jsonl(output / "prospective_forced_predictions.jsonl", [{**row, "recommended": True} for row in prospective_records])
        prediction_paths = freeze_paths + ["source_freeze.json", "target_contexts.json", "candidates.jsonl",
            "decisions.jsonl", "prospective_predictions.jsonl", "prospective_forced_predictions.jsonl"]
        target_evidence_hashes = {e["sha256"] for c in target_contexts for e in c["evidence"].values()
                                  if e.get("status") == "observed"}
        prediction_paths.extend(f"registry.raw/{digest}" for digest in sorted(target_evidence_hashes))
        predictions_frozen = freeze_manifest(prediction_paths, groups, output)
        write_json(output / "prediction_freeze.json", predictions_frozen)
        for group in groups["test"]:
            contexts = contexts_by_group[group]
            _, rows = _group_records(group, "test", contexts[0]["demo_category"], contract,
                                    rng, registry, output, contexts_override=contexts)
            target_rows.extend(rows)
        _jsonl(output / "target_observations.jsonl", target_rows)
        validate_observation_evidence(target_rows, contract, study, target_contexts,
            raw_root=registry.raw_root, now=EVALUATION_TIME, required_partition="test")
        target_units = aggregate_units(target_rows, contract["metrics"])
        prospective_by_unit = {r["unit_id"]: r for r in prospective_records}
        evaluation_records = [{**prospective_by_unit[unit["unit_id"]], "observed": unit["effects"]}
                              for unit in target_units]
        _jsonl(output / "target_predictions.jsonl", evaluation_records)
        forced_records = [{**row, "recommended": True} for row in evaluation_records]
        _jsonl(output / "forced_predictions.jsonl", forced_records)
        descriptive = {
            "data_origin": "synthetic", "interpretation": NOTICE,
            "full_gate": evaluate_predictions(evaluation_records, contract["metrics"]),
            "forced_all_units": evaluate_predictions(forced_records, contract["metrics"]),
            "supported_targets_only": evaluate_predictions(
                [r for r in evaluation_records if r["demo_category"] == "supported"], contract["metrics"]),
        }
        write_json(output / "descriptive_metrics.json", descriptive)
        # Operational use of the same synthetic profile must remain blocked.
        first_context = target_contexts[0]
        non_demo = decide(candidates[0], contract, first_context, profile,
                          policy=policy, now=EVALUATION_TIME, demonstration=False)
        write_json(output / "non_demo_guard.json", non_demo)
        source_units = aggregate_units(source_rows, contract["metrics"])
        fitting = [u for u in source_units if u["partition"] == "fit"]
        calibration = [u for u in source_units if u["partition"] == "calibration"]
        # Main profile uses 19 calibration families. A separate deterministic
        # sensitivity fixture extends a copied synthetic unit family to 20; it
        # is only a finite-sample rank test and never enters the main profile.
        extra = []
        for source in calibration[:2]:
            unit = deepcopy(source)
            unit.update(group_id="synthetic-boundary-20", architecture_family="synthetic-boundary-20",
                        architecture_id="architecture-synthetic-boundary-20",
                        unit_id=f"synthetic-boundary-20-unit-{len(extra)}")
            extra.append(unit)
        boundary_units = fitting + calibration + extra
        write_json(output / "support_boundary_units.json", {
            "data_origin": "synthetic", "interpretation": "Rank sensitivity fixture; extra family duplicates generated effects and is not new independent evidence.",
            "units": boundary_units})
        boundary_groups = groups["calibration"] + ["synthetic-boundary-20"]
        boundary = []
        for count in range(1, 21):
            selected = set(boundary_groups[:count])
            fitted = fit_profile(fitting + [u for u in calibration + extra if u["group_id"] in selected],
                                 contract["metrics"], contract_id=contract["contract_id"], alpha=0.1,
                                 profile_id=f"synthetic-boundary-{count:02d}")
            boundary.append({"data_origin": "synthetic", "calibration_groups": count,
                             "nominal_joint_level": 0.9, "quantile_rank": fitted["quantile_rank"],
                             "finite_interval": fitted["finite_interval"], "radius": fitted["radius"]})
        write_json(output / "support_boundary.json", boundary)
        with (output / "support_boundary.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(boundary[0]))
            writer.writeheader()
            writer.writerows(boundary)
        verify_freeze(frozen, output)
        verify_freeze(predictions_frozen, output)
        registry.export_jsonl(output / "registry_export.jsonl")
        registry_counts = registry.verify()
        dispositions = dict(sorted(Counter(r["decision"]["disposition"] for r in decision_records).items()))
        summary = {
            "schema_version": "1.0", "data_origin": "synthetic", "seed": SEED,
            "interpretation": NOTICE, "counts": {
                "fit_groups": 12, "calibration_groups": 19, "target_groups": 20,
                "source_units": len(source_units), "target_units": len(target_units),
                "source_observation_rows": len(source_rows), "target_observation_rows": len(target_rows),
                "paired_runs": (len(source_rows) + len(target_rows)) // len(contract["metrics"]),
                "context_records": len(source_contexts) + len(target_contexts),
                **registry_counts}, "dispositions": dispositions,
            "profile_id": profile["profile_id"], "profile_hash": content_hash(profile),
            "source_freeze_hash": frozen["manifest_sha256"], "profile_radius": profile["radius"],
            "prediction_freeze_hash": predictions_frozen["manifest_sha256"],
            "source_point_effects": profile["point"],
            "full_gate_recommendation_coverage": descriptive["full_gate"]["recommendation_coverage"],
            "full_gate_selective_risk": descriptive["full_gate"]["selective_risk"],
            "forced_recommendation_coverage": descriptive["forced_all_units"]["recommendation_coverage"],
            "forced_selective_risk": descriptive["forced_all_units"]["selective_risk"],
            "non_demo_disposition": non_demo["disposition"], "non_demo_reason": non_demo["reason_code"],
            "source_freeze_verified": True, "prediction_freeze_verified": True,
            "artifacts": ["contract.json", "study.json", "policy.json", "source_contexts.json",
                "source_observations.jsonl", "target_contexts.json", "target_observations.jsonl",
                "profile.json", "source_freeze.json", "prediction_freeze.json", "candidates.jsonl", "decisions.jsonl",
                "prospective_predictions.jsonl", "prospective_forced_predictions.jsonl",
                "target_predictions.jsonl", "forced_predictions.jsonl", "descriptive_metrics.json",
                "non_demo_guard.json", "support_boundary.json", "support_boundary.csv",
                "support_boundary_units.json", "registry.sqlite", "registry.raw", "registry_export.jsonl"],
        }
        write_json(output / "summary.json", summary)
        (output / "README.txt").write_text(NOTICE + "\n\n"
            "Reproduce with the package demo command. The main profile is frozen before target generation.\n"
            "Raw artifacts include 306 paired-run JSON records and 102 generated context-evidence records.\n"
            "The support-boundary fixture contains a duplicated synthetic effect family for the 20-group rank case.\n"
            "No operational recommendations or statistical superiority claims may be inferred from this demonstration.\n",
            encoding="utf-8")
    return summary
