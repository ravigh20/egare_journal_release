"""Bind actual EGARE graphs to a finite, target-context certification design.

The bridge plans inputs. It does not attest that a candidate has been deployed,
authenticate external evidence, or reinterpret structural SAM scores as data.
An unverified execution attestation remains false and the numerical scheduler
will refuse that design until the adapter verifies the corresponding protocol.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from .empirical import candidate_from_graphs
from .evaluation import evaluate
from .models import ArchitectureGraph
from egare_empirical.certification import predicate_binding_hash
from egare_empirical.models import content_hash, finite_number, require_sha256, required_string


def design_from_graph_candidates(
    source: ArchitectureGraph, candidates: Mapping[str, ArchitectureGraph], *,
    context: Mapping[str, Any], evidence_atoms: list[dict],
    requirements: Mapping[str, list[str]], hard_rule_ids: list[str],
    measurement_costs: Mapping[str, float], execution_attestations: Mapping[str, bool],
    budget: float, alpha: float = .05, batch_size: int = 64,
    bounds: list[list[float]] | None = None,
    noninferiority: list[float] | None = None, gain: list[float] | None = None,
    data_origin: str = "unspecified",
) -> tuple[dict, dict]:
    """Create a bound design and a separate static audit from actual graphs.

    External atoms require explicit definitions. Known values require an
    attestation already bound to this exact context and definition. Only
    unverified templates can receive a newly computed context identity.
    Hard graph-rule atoms are generated from the actual evaluator. Known FAIL
    results are false, PASS results true, and all other statuses unresolved.
    They cannot be overridden by an external atom with the same identifier.
    """
    if not isinstance(source, ArchitectureGraph) or not candidates:
        raise ValueError("a baseline graph and nonempty candidate catalog are required")
    if not isinstance(context, Mapping) or not context:
        raise ValueError("an explicit target context is required")
    if not isinstance(hard_rule_ids, list) or not hard_rule_ids or len(set(hard_rule_ids)) != len(hard_rule_ids):
        raise ValueError("declare unique required hard rule identifiers")
    ids = sorted(candidates)
    for mapping, name in ((requirements, "requirements"), (measurement_costs, "measurement_costs"),
                          (execution_attestations, "execution_attestations")):
        if set(mapping) != set(ids):
            raise ValueError(f"{name} must cover the exact candidate catalog")
    frozen_context = {"target": deepcopy(dict(context)), "baseline_graph_hash": source.semantic_hash(),
                      "candidate_graph_hashes": {cid: candidates[cid].semantic_hash() for cid in ids}}
    context_hash = content_hash(frozen_context)
    atoms, atom_ids, rows, audit = [], set(), [], {}
    for raw in evidence_atoms:
        atom = deepcopy(raw)
        aid = required_string(atom.get("atom_id"), "atom_id")
        if aid in atom_ids or aid.startswith("egare-rule:"):
            raise ValueError("duplicate or reserved external atom identity")
        atom_ids.add(aid)
        value = atom.get("initial_value")
        if value is not None and type(value) is not bool:
            raise ValueError("atom value must be Boolean or unknown")
        expected_binding = predicate_binding_hash(context_hash, atom.get("definition"))
        if value is not None or atom.get("evidence_hash") is not None:
            if require_sha256(atom.get("context_hash"), "atom.context_hash") != context_hash:
                raise ValueError("external evidence belongs to another context")
            require_sha256(atom.get("evidence_hash"), "initial evidence_hash")
            if require_sha256(atom.get("binding_hash"), "initial binding_hash") != expected_binding:
                raise ValueError("external evidence predicate definition or context changed")
        else:
            # A template has no verified fact to carry across scopes. Reject
            # stale supplied bindings instead of silently repurposing them.
            supplied_binding = atom.get("binding_hash")
            if supplied_binding is not None and require_sha256(
                    supplied_binding, "atom.binding_hash") != expected_binding:
                raise ValueError("external predicate template binding changed")
            atom["context_hash"] = context_hash
        atoms.append(atom)
    for cid in ids:
        required_string(cid, "candidate_id")
        graph = candidates[cid]
        if not isinstance(graph, ArchitectureGraph):
            raise ValueError("every candidate must be an actual EGARE ArchitectureGraph")
        statuses = {r.rule_id: r.status.value for r in evaluate(graph.model_copy(deep=True)).results}
        if not set(hard_rule_ids) <= set(statuses):
            raise ValueError("hard rule identifier is absent from the evaluator")
        envelope = candidate_from_graphs(source, graph, candidate_id=cid, baseline_id="baseline",
                                        hard_constraints={rid: statuses[rid] for rid in hard_rule_ids},
                                        transformation_verified=None)
        if not isinstance(requirements[cid], list) or not set(requirements[cid]) <= atom_ids:
            raise ValueError("candidate requires an undefined external atom")
        required_atoms = list(requirements[cid])
        for rid in hard_rule_ids:
            aid = f"egare-rule:{cid}:{rid}"
            value = True if statuses[rid] == "PASS" else False if statuses[rid] == "FAIL" else None
            definition = {"kind": "EGARE structural hard rule", "candidate_id": cid,
                          "rule_id": rid, "graph_hash": graph.semantic_hash(),
                          "rule_set_version": envelope["rule_set_version"]}
            atoms.append({"atom_id": aid, "definition": definition, "context_hash": context_hash,
                          "cost": 1., "initial_value": value,
                          "binding_hash": predicate_binding_hash(context_hash, definition),
                          "evidence_hash": content_hash({"definition": definition, "status": statuses[rid]})
                          if value is not None else None})
            required_atoms.append(aid)
        attestation = execution_attestations[cid]
        if type(attestation) is not bool:
            raise ValueError("execution attestations must be explicit Booleans")
        cost = finite_number(measurement_costs[cid], "measurement_cost")
        if cost <= 0:
            raise ValueError("measurement costs must be positive")
        rows.append({"candidate_id": cid, "required_atoms": required_atoms,
                     "measurement_cost": cost, "graph_hash": graph.semantic_hash(),
                     "execution_verified": attestation})
        audit[cid] = envelope
    design = {"schema_version": "1.0", "context_hash": context_hash, "context": frozen_context,
              "data_origin": data_origin, "alpha": alpha, "n0": 100., "batch_size": batch_size,
              "fairness_period": 10, "budget": budget, "bounds": bounds or [[-1., 1.]] * 3,
              "noninferiority": noninferiority or [.05] * 3, "gain": gain or [.05] * 3,
              "candidates": rows, "atoms": atoms}
    return design, {"context_hash": context_hash, "source_graph_hash": source.semantic_hash(),
                    "static_candidates": audit, "interpretation": "Structural graph evaluation only; no empirical observations."}
