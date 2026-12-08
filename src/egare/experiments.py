from __future__ import annotations

import copy
import hashlib
import itertools
import json
import random
import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any, Callable, Iterable

import networkx as nx

from .evaluation import evaluate, nx_graph, workload_nodes
from .models import ArchitectureEdge, ArchitectureGraph, ArchitectureNode, RuleStatus


def clone(graph: ArchitectureGraph) -> ArchitectureGraph:
    return graph.model_copy(deep=True)


def _non_test(graph: ArchitectureGraph) -> list[ArchitectureNode]:
    return [n for n in workload_nodes(graph) if n.type != "test-client"]


def _services(graph: ArchitectureGraph) -> list[ArchitectureNode]:
    return [n for n in _non_test(graph) if n.type in {"service", "identity-provider"}]


def _stateful(graph: ArchitectureGraph) -> list[ArchitectureNode]:
    return [n for n in _non_test(graph) if n.kind == "StatefulSet"]


def _ensure_stateful(graph: ArchitectureGraph) -> ArchitectureNode:
    stateful = _stateful(graph)
    if stateful:
        return stateful[0]
    node = ArchitectureNode(
        id="controlled/stateful-db", name="controlled-stateful-db", type="database", kind="StatefulSet",
        provider=graph.provider, criticality="high", data_classification="internal", public_exposure="none",
        replicas=2, owner="controlled-test", service_account="controlled-sa", workload_identity=True,
        readiness_probe=True, liveness_probe=True, startup_probe=False, health_check=True,
        run_as_non_root=True, allow_privilege_escalation=False, read_only_root_fs=True,
        drops_all_capabilities=True, resource_requests=True, resource_limits=True,
        topology_spread=True, pod_disruption_budget=True, autoscaling=False, network_policy=True,
        durable_storage=True, image_immutable=True, image_mutable=False,
        logging=True, metrics=True, tracing=True, metadata_completeness=1.0,
        source_provenance={"controlled_test_fixture": True},
    )
    graph.nodes.append(node)
    return node


def _ensure_services(graph: ArchitectureGraph, count: int = 2) -> list[ArchitectureNode]:
    services = _services(graph)
    while len(services) < count:
        index = len(services) + 1
        node = ArchitectureNode(
            id=f"controlled/service-{index}", name=f"controlled-service-{index}", type="service", kind="Deployment",
            provider=graph.provider, criticality="high", data_classification="internal", public_exposure="none",
            replicas=2, owner="controlled-test", service_account="controlled-sa", workload_identity=True,
            readiness_probe=True, liveness_probe=True, startup_probe=False, health_check=True,
            run_as_non_root=True, allow_privilege_escalation=False, read_only_root_fs=True,
            drops_all_capabilities=True, resource_requests=True, resource_limits=True,
            topology_spread=True, pod_disruption_budget=True, autoscaling=True, network_policy=True,
            image_immutable=True, image_mutable=False, logging=True, metrics=True, tracing=True,
            metadata_completeness=1.0, source_provenance={"controlled_test_fixture": True},
        )
        graph.nodes.append(node)
        services.append(node)
    return services


def _rule_status(graph: ArchitectureGraph, rule_id: str) -> RuleStatus:
    return next(r.status for r in evaluate(graph).results if r.rule_id == rule_id)


@dataclass(frozen=True)
class MutationSpec:
    mutation_id: str
    rule_id: str
    name: str
    prepare: Callable[[ArchitectureGraph], ArchitectureGraph]
    mutate: Callable[[ArchitectureGraph], ArchitectureGraph]
    repair: Callable[[ArchitectureGraph], ArchitectureGraph]
    expected_mutated_status: RuleStatus


def _transform(graph: ArchitectureGraph, fn: Callable[[ArchitectureGraph], None], history: str) -> ArchitectureGraph:
    result = clone(graph)
    fn(result)
    result.transformation_history.append(history)
    return result


def prep_s01(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        db = _ensure_stateful(g)
        for n in [x for x in g.nodes if x.type == "database"]:
            n.data_classification = "internal"
            n.public_exposure = "none"
        db.data_classification = "regulated"
        db.public_exposure = "none"
    return _transform(graph, op, "PREP-S01")


def mut_s01(graph: ArchitectureGraph) -> ArchitectureGraph:
    return _transform(graph, lambda g: setattr(next(n for n in g.nodes if n.type == "database" and n.data_classification == "regulated"), "public_exposure", "potential"), "MUT-S01")


def rep_s01(graph: ArchitectureGraph) -> ArchitectureGraph:
    return _transform(graph, lambda g: setattr(next(n for n in g.nodes if n.type == "database" and n.data_classification == "regulated"), "public_exposure", "none"), "REP-S01")


def prep_bool(graph: ArchitectureGraph, field: str, value: Any) -> ArchitectureGraph:
    return _transform(graph, lambda g: [setattr(n, field, value) for n in _non_test(g)], f"PREP-{field}")


def mutate_first(graph: ArchitectureGraph, field: str, value: Any, history: str) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = _ensure_services(g, 1)[0]
        setattr(target, field, value)
    return _transform(graph, op, history)


def prep_security_context(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        for n in _non_test(g):
            n.run_as_non_root = True
            n.allow_privilege_escalation = False
            n.read_only_root_fs = True
            n.drops_all_capabilities = True
    return _transform(graph, op, "PREP-S08")


def mut_s08(graph: ArchitectureGraph) -> ArchitectureGraph:
    return mutate_first(graph, "allow_privilege_escalation", True, "MUT-S08")


def rep_s08(graph: ArchitectureGraph) -> ArchitectureGraph:
    return mutate_first(graph, "allow_privilege_escalation", False, "REP-S08")


def prep_images(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        for n in _non_test(g):
            n.image_immutable = True
            n.image_mutable = False
    return _transform(graph, op, "PREP-S09")


def mut_s09(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = _ensure_services(g, 1)[0]
        target.image_immutable = False
        target.image_mutable = True
    return _transform(graph, op, "MUT-S09")


def rep_s09(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = _ensure_services(g, 1)[0]
        target.image_immutable = True
        target.image_mutable = False
    return _transform(graph, op, "REP-S09")


def prep_replicas(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        for n in _non_test(g):
            if n.kind == "Deployment":
                n.replicas = max(2, n.replicas or 0)
    return _transform(graph, op, "PREP-A01")


def mut_a01(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = next((n for n in _services(g) if n.kind == "Deployment"), _ensure_services(g, 1)[0])
        target.replicas = 1
    return _transform(graph, op, "MUT-A01")


def rep_a01(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = next((n for n in _services(g) if n.kind == "Deployment"), _ensure_services(g, 1)[0])
        target.replicas = 2
    return _transform(graph, op, "REP-A01")


def prep_probes(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        for n in _non_test(g):
            n.readiness_probe = True
            n.liveness_probe = True
            n.health_check = True
    return _transform(graph, op, "PREP-PROBES")


def mut_a02(graph: ArchitectureGraph) -> ArchitectureGraph:
    return mutate_first(graph, "readiness_probe", False, "MUT-A02")


def rep_a02(graph: ArchitectureGraph) -> ArchitectureGraph:
    return mutate_first(graph, "readiness_probe", True, "REP-A02")


def mut_a03(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = _ensure_services(g, 1)[0]
        target.liveness_probe = False
        target.startup_probe = False
    return _transform(graph, op, "MUT-A03")


def rep_a03(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = _ensure_services(g, 1)[0]
        target.liveness_probe = True
    return _transform(graph, op, "REP-A03")


def prep_stateful_replication(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        _ensure_stateful(g)
        for n in _stateful(g):
            n.replicas = 2
    return _transform(graph, op, "PREP-A07")


def mut_a07(graph: ArchitectureGraph) -> ArchitectureGraph:
    return _transform(graph, lambda g: setattr(_ensure_stateful(g), "replicas", 1), "MUT-A07")


def rep_a07(graph: ArchitectureGraph) -> ArchitectureGraph:
    return _transform(graph, lambda g: setattr(_ensure_stateful(g), "replicas", 2), "REP-A07")


def prep_durable(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        _ensure_stateful(g)
        for n in _stateful(g):
            n.durable_storage = True
    return _transform(graph, op, "PREP-A08")


def mut_a08(graph: ArchitectureGraph) -> ArchitectureGraph:
    return _transform(graph, lambda g: setattr(_ensure_stateful(g), "durable_storage", False), "MUT-A08")


def rep_a08(graph: ArchitectureGraph) -> ArchitectureGraph:
    return _transform(graph, lambda g: setattr(_ensure_stateful(g), "durable_storage", True), "REP-A08")


def prep_cycle(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        # Remove one edge from each cyclic SCC until the service graph is acyclic.
        while True:
            dg = nx_graph(g)
            ids = {n.id for n in _non_test(g)}
            sg = dg.subgraph(ids).copy()
            try:
                cycle = nx.find_cycle(sg, orientation="original")
            except nx.NetworkXNoCycle:
                break
            source, target, _ = cycle[-1]
            g.edges = [e for e in g.edges if not (e.source == source and e.target == target)]
    return _transform(graph, op, "PREP-M01")


def mut_m01(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        services = _ensure_services(g, 2)
        a, b = services[0], services[1]
        existing = {(e.source, e.target) for e in g.edges}
        if (a.id, b.id) not in existing:
            g.edges.append(ArchitectureEdge(id=f"controlled/cycle-a-{len(g.edges)}", source=a.id, target=b.id, type="calls"))
        if (b.id, a.id) not in existing:
            g.edges.append(ArchitectureEdge(id=f"controlled/cycle-b-{len(g.edges)}", source=b.id, target=a.id, type="calls"))
    return _transform(graph, op, "MUT-M01")


def rep_m01(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        g.edges = [e for e in g.edges if not e.id.startswith("controlled/cycle-")]
    return _transform(graph, op, "REP-M01")


def prep_shared_store(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target_db = _ensure_stateful(g)
        services = _ensure_services(g, 2)
        service_ids = {n.id for n in _non_test(g)}
        stores = [n for n in g.nodes if n.type in {"database", "cache"}]
        rebuilt: list[ArchitectureEdge] = []
        for edge in g.edges:
            if edge.target in {store.id for store in stores} and edge.source in service_ids:
                continue
            rebuilt.append(edge)
        g.edges = rebuilt
        # Give each store exactly one service owner so that the baseline is unshared.
        for index, store in enumerate(stores):
            owner = services[index % len(services)]
            g.edges.append(ArchitectureEdge(id=f"controlled/db-owner-{index}-{len(g.edges)}", source=owner.id, target=store.id, type="writes"))
        # Ensure the mutation target is the first stateful database.
        if target_db.id not in {store.id for store in stores}:
            g.edges.append(ArchitectureEdge(id=f"controlled/db-owner-target-{len(g.edges)}", source=services[0].id, target=target_db.id, type="writes"))
    return _transform(graph, op, "PREP-M04")


def mut_m04(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        db = _ensure_stateful(g)
        services = _ensure_services(g, 2)
        existing_sources = {e.source for e in g.edges if e.target == db.id}
        second = next((service for service in services if service.id not in existing_sources), None)
        if second is None:
            second = _ensure_services(g, len(services) + 1)[-1]
        g.edges.append(ArchitectureEdge(id=f"controlled/shared-db-{len(g.edges)}", source=second.id, target=db.id, type="writes"))
    return _transform(graph, op, "MUT-M04")


def rep_m04(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        g.edges = [e for e in g.edges if not e.id.startswith("controlled/shared-db-")]
    return _transform(graph, op, "REP-M04")


def prep_owner(graph: ArchitectureGraph) -> ArchitectureGraph:
    return prep_bool(graph, "owner", "controlled-owner")


def mut_m05(graph: ArchitectureGraph) -> ArchitectureGraph:
    return mutate_first(graph, "owner", None, "MUT-M05")


def rep_m05(graph: ArchitectureGraph) -> ArchitectureGraph:
    return mutate_first(graph, "owner", "controlled-owner", "REP-M05")


def prep_observability(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        for n in _non_test(g):
            n.metrics = True
            n.tracing = True
    return _transform(graph, op, "PREP-M06")


def mut_m06(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = _ensure_services(g, 1)[0]
        target.metrics = False
        target.tracing = False
    return _transform(graph, op, "MUT-M06")


def rep_m06(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        target = _ensure_services(g, 1)[0]
        target.metrics = True
        target.tracing = True
    return _transform(graph, op, "REP-M06")


MUTATIONS: list[MutationSpec] = [
    MutationSpec("MU-S01", "S01", "Expose a regulated datastore", prep_s01, mut_s01, rep_s01, RuleStatus.FAIL),
    MutationSpec("MU-S04", "S04", "Insert plaintext secret evidence", lambda g: prep_bool(g, "plaintext_secret", False), lambda g: mutate_first(g, "plaintext_secret", True, "MUT-S04"), lambda g: mutate_first(g, "plaintext_secret", False, "REP-S04"), RuleStatus.FAIL),
    MutationSpec("MU-S05", "S05", "Insert static credential evidence", lambda g: prep_bool(g, "static_credential", False), lambda g: mutate_first(g, "static_credential", True, "MUT-S05"), lambda g: mutate_first(g, "static_credential", False, "REP-S05"), RuleStatus.FAIL),
    MutationSpec("MU-S06", "S06", "Revert to the default service account", lambda g: prep_bool(g, "service_account", "controlled-sa"), lambda g: mutate_first(g, "service_account", "default", "MUT-S06"), lambda g: mutate_first(g, "service_account", "controlled-sa", "REP-S06"), RuleStatus.WARNING),
    MutationSpec("MU-S08", "S08", "Enable privilege escalation", prep_security_context, mut_s08, rep_s08, RuleStatus.FAIL),
    MutationSpec("MU-S09", "S09", "Use a mutable image", prep_images, mut_s09, rep_s09, RuleStatus.FAIL),
    MutationSpec("MU-A01", "A01", "Reduce a stateless workload to one replica", prep_replicas, mut_a01, rep_a01, RuleStatus.FAIL),
    MutationSpec("MU-A02", "A02", "Remove a readiness probe", prep_probes, mut_a02, rep_a02, RuleStatus.FAIL),
    MutationSpec("MU-A03", "A03", "Remove liveness and startup probes", prep_probes, mut_a03, rep_a03, RuleStatus.FAIL),
    MutationSpec("MU-A07", "A07", "Remove stateful replication", prep_stateful_replication, mut_a07, rep_a07, RuleStatus.FAIL),
    MutationSpec("MU-A08", "A08", "Replace durable storage with ephemeral storage", prep_durable, mut_a08, rep_a08, RuleStatus.FAIL),
    MutationSpec("MU-M01", "M01", "Introduce a dependency cycle", prep_cycle, mut_m01, rep_m01, RuleStatus.FAIL),
    MutationSpec("MU-M04", "M04", "Introduce a shared mutable datastore", prep_shared_store, mut_m04, rep_m04, RuleStatus.FAIL),
    MutationSpec("MU-M05", "M05", "Remove ownership metadata", prep_owner, mut_m05, rep_m05, RuleStatus.WARNING),
    MutationSpec("MU-M06", "M06", "Remove metrics and tracing metadata", prep_observability, mut_m06, rep_m06, RuleStatus.WARNING),
]


def run_mutation_trials(graphs: Iterable[ArchitectureGraph]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for source_graph in graphs:
        source_hash = source_graph.semantic_hash()
        for spec in MUTATIONS:
            baseline = spec.prepare(source_graph)
            baseline_status = _rule_status(baseline, spec.rule_id)
            mutated = spec.mutate(baseline)
            mutated_status = _rule_status(mutated, spec.rule_id)
            repaired = spec.repair(mutated)
            repaired_status = _rule_status(repaired, spec.rule_id)
            rows.append({
                "architecture_id": source_graph.architecture_id,
                "mutation_id": spec.mutation_id,
                "rule_id": spec.rule_id,
                "mutation": spec.name,
                "baseline_status": baseline_status.value,
                "mutated_status": mutated_status.value,
                "expected_mutated_status": spec.expected_mutated_status.value,
                "repaired_status": repaired_status.value,
                "detected": mutated_status == spec.expected_mutated_status,
                "repaired": repaired_status == RuleStatus.PASS,
                "source_immutable": source_graph.semantic_hash() == source_hash,
                "baseline_hash": baseline.semantic_hash(),
                "mutated_hash": mutated.semantic_hash(),
                "repaired_hash": repaired.semantic_hash(),
            })
    return rows


# Eight bounded transformations used for the public-topology counterfactual search.
def t_secrets(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        for n in _non_test(g):
            n.plaintext_secret = False
            n.static_credential = False
            n.uses_secret_reference = True
    return _transform(graph, op, "T-SECRETS")


def t_security_context(graph: ArchitectureGraph) -> ArchitectureGraph:
    return prep_security_context(graph)


def t_replicas(graph: ArchitectureGraph) -> ArchitectureGraph:
    return prep_replicas(graph)


def t_probes(graph: ArchitectureGraph) -> ArchitectureGraph:
    return prep_probes(graph)


def t_stateful(graph: ArchitectureGraph) -> ArchitectureGraph:
    def op(g: ArchitectureGraph) -> None:
        for n in _stateful(g):
            n.replicas = max(2, n.replicas or 0)
            n.durable_storage = True
    return _transform(graph, op, "T-STATEFUL-RESILIENCE")


def t_owners(graph: ArchitectureGraph) -> ArchitectureGraph:
    return prep_owner(graph)


def t_observability(graph: ArchitectureGraph) -> ArchitectureGraph:
    return prep_observability(graph)


def t_service_accounts(graph: ArchitectureGraph) -> ArchitectureGraph:
    return prep_bool(graph, "service_account", "egare-dedicated-sa")


SEARCH_TRANSFORMATIONS: list[tuple[str, Callable[[ArchitectureGraph], ArchitectureGraph], float]] = [
    ("Externalize sensitive configuration", t_secrets, 2.0),
    ("Harden pod security contexts", t_security_context, 2.0),
    ("Increase stateless replicas", t_replicas, 3.0),
    ("Add readiness and liveness probes", t_probes, 1.5),
    ("Replicate stateful services and use durable storage", t_stateful, 4.0),
    ("Add ownership metadata", t_owners, 0.5),
    ("Add metrics and tracing metadata", t_observability, 1.0),
    ("Assign dedicated service accounts", t_service_accounts, 1.0),
]


def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    av = [a["security"], a["availability"], a["maintainability"], -a["change_cost"]]
    bv = [b["security"], b["availability"], b["maintainability"], -b["change_cost"]]
    return all(x >= y for x, y in zip(av, bv)) and any(x > y for x, y in zip(av, bv))


def enumerate_candidates(graph: ArchitectureGraph) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for bits in itertools.product([0, 1], repeat=len(SEARCH_TRANSFORMATIONS)):
        candidate = clone(graph)
        selected: list[str] = []
        cost = 0.0
        for bit, (name, fn, change_cost) in zip(bits, SEARCH_TRANSFORMATIONS):
            if bit:
                candidate = fn(candidate)
                selected.append(name)
                cost += change_cost
        h = candidate.semantic_hash()
        if h in seen:
            continue
        seen.add(h)
        evaluation = evaluate(candidate)
        critical_failures = [r.rule_id for r in evaluation.results if r.severity == "critical" and r.status == RuleStatus.FAIL]
        row = {
            "candidate_id": f"C{len(candidates):03d}",
            "transformations": selected,
            "transformation_count": len(selected),
            "change_cost": cost,
            "security": evaluation.qualities["security"].score,
            "availability": evaluation.qualities["availability"].score,
            "maintainability": evaluation.qualities["maintainability"].score,
            "security_coverage": evaluation.qualities["security"].evidence_coverage,
            "availability_coverage": evaluation.qualities["availability"].evidence_coverage,
            "maintainability_coverage": evaluation.qualities["maintainability"].evidence_coverage,
            "critical_failures": critical_failures,
            "constraint_valid": not critical_failures,
            "architecture_hash": h,
        }
        candidates.append(row)
    valid = [c for c in candidates if c["constraint_valid"]]
    for candidate in candidates:
        candidate["pareto"] = candidate["constraint_valid"] and not any(
            other is not candidate and _dominates(other, candidate) for other in valid
        )
    return candidates


def shuffle_invariance(graph: ArchitectureGraph, trials: int = 25, seed: int = 42) -> dict[str, Any]:
    rng = random.Random(seed)
    expected = graph.semantic_hash()
    hashes = []
    for _ in range(trials):
        candidate = clone(graph)
        rng.shuffle(candidate.nodes)
        rng.shuffle(candidate.edges)
        hashes.append(candidate.semantic_hash())
    return {
        "architecture_id": graph.architecture_id,
        "trials": trials,
        "invariant_count": sum(h == expected for h in hashes),
        "invariance_rate": sum(h == expected for h in hashes) / trials,
        "expected_hash": expected,
    }


def scaled_graph(base: ArchitectureGraph, target_nodes: int) -> ArchitectureGraph:
    base_nodes = [n for n in base.nodes if n.type != "actor"]
    copies = max(1, (target_nodes - 1 + len(base_nodes) - 1) // len(base_nodes))
    nodes: list[ArchitectureNode] = [
        ArchitectureNode(id="scale/internet", name="scale-internet", type="actor", provider="external", public_exposure="observed", metadata_completeness=0.5)
    ]
    edges: list[ArchitectureEdge] = []
    node_limit = target_nodes - 1
    for copy_idx in range(copies):
        mapping: dict[str, str] = {}
        for node in base_nodes:
            if len(nodes) - 1 >= node_limit:
                break
            cloned = node.model_copy(deep=True)
            cloned.id = f"scale{copy_idx}/{node.id}"
            cloned.name = f"{node.name}-{copy_idx}"
            mapping[node.id] = cloned.id
            nodes.append(cloned)
        for edge in base.edges:
            if edge.source in mapping and edge.target in mapping:
                cloned_edge = edge.model_copy(deep=True)
                cloned_edge.id = f"scale{copy_idx}/{edge.id}"
                cloned_edge.source = mapping[edge.source]
                cloned_edge.target = mapping[edge.target]
                edges.append(cloned_edge)
        if mapping:
            target = next(iter(mapping.values()))
            edges.append(ArchitectureEdge(id=f"scale{copy_idx}/ingress", source="scale/internet", target=target, type="routes"))
    return ArchitectureGraph(
        architecture_id=f"scale-{target_nodes}", name=f"Scaled graph {target_nodes}", provider="synthetic",
        source_type="scaled", source_provenance={"base": base.architecture_id, "base_hash": base.semantic_hash()},
        nodes=nodes[:target_nodes], edges=[e for e in edges if e.source in {n.id for n in nodes[:target_nodes]} and e.target in {n.id for n in nodes[:target_nodes]}],
        artifact_inventory={"workload_count": target_nodes - 1, "service_count": 0, "bound_service_count": 0},
    )


def run_scalability(base: ArchitectureGraph, sizes: list[int] | None = None, repeats: int = 7) -> list[dict[str, Any]]:
    sizes = sizes or [100, 250, 500, 1000, 2000, 5000]
    rows: list[dict[str, Any]] = []
    for size in sizes:
        graph = scaled_graph(base, size)
        # Warm-up
        evaluate(graph)
        times: list[float] = []
        peaks: list[float] = []
        for _ in range(repeats):
            tracemalloc.start()
            start = time.perf_counter()
            evaluate(graph)
            elapsed = (time.perf_counter() - start) * 1000.0
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            times.append(elapsed)
            peaks.append(peak / (1024 * 1024))
        ordered = sorted(times)
        p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
        rows.append({
            "node_count": len(graph.nodes), "edge_count": len(graph.edges), "repeats": repeats,
            "median_ms": round(median(times), 3), "p95_ms": round(p95, 3),
            "median_peak_mb": round(median(peaks), 3), "semantic_hash": graph.semantic_hash(),
        })
    return rows
