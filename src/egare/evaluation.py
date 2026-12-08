from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean
from typing import Any, Callable

import networkx as nx

from .models import (
    ArchitectureGraph, EvaluationResult, QualityResult, RuleResult, RuleStatus,
)

RULE_SET_VERSION = "egare-static-1.0.0"


def nx_graph(architecture: ArchitectureGraph) -> nx.DiGraph:
    graph = nx.DiGraph()
    for node in architecture.nodes:
        graph.add_node(node.id, **node.model_dump(mode="python"))
    for edge in architecture.edges:
        graph.add_edge(edge.source, edge.target, edge_id=edge.id, type=edge.type)
    return graph


def service_nodes(architecture: ArchitectureGraph) -> list[Any]:
    return [n for n in architecture.nodes if n.type not in {"actor", "test-client"}]


def workload_nodes(architecture: ArchitectureGraph) -> list[Any]:
    return [n for n in architecture.nodes if n.kind in {"Deployment", "StatefulSet", "DaemonSet"}]


def graph_analytics(architecture: ArchitectureGraph) -> dict[str, Any]:
    graph = nx_graph(architecture)
    service_ids = [n.id for n in service_nodes(architecture)]
    sub = graph.subgraph(service_ids).copy()
    sccs = [sorted(c) for c in nx.strongly_connected_components(sub) if len(c) > 1]
    self_loops = list(nx.selfloop_edges(sub))
    cycle_component_count = len(sccs) + len(self_loops)
    in_degrees = dict(sub.in_degree())
    out_degrees = dict(sub.out_degree())
    n = len(sub)
    density = nx.density(sub) if n > 1 else 0.0
    impact = {node: len(nx.descendants(sub, node)) / max(1, n - 1) for node in sub.nodes}

    shared_stores: dict[str, list[str]] = {}
    node_by_id = {n.id: n for n in architecture.nodes}
    for node in architecture.nodes:
        if node.type not in {"database", "cache"}:
            continue
        users = sorted({src for src, _ in graph.in_edges(node.id) if node_by_id.get(src) and node_by_id[src].type not in {"actor", "test-client"}})
        if len(users) > 1:
            shared_stores[node.id] = users

    undirected = sub.to_undirected()
    articulations = sorted(nx.articulation_points(undirected)) if len(undirected) > 1 else []
    bridges = sorted([sorted(edge) for edge in nx.bridges(undirected)]) if len(undirected) > 1 else []
    technologies = sorted({n.technology for n in service_nodes(architecture) if n.technology})
    return {
        "node_count": len(architecture.nodes),
        "edge_count": len(architecture.edges),
        "workload_count": len(workload_nodes(architecture)),
        "service_graph_node_count": n,
        "dependency_density": round(density, 6),
        "cycle_component_count": cycle_component_count,
        "cycle_components": sccs,
        "max_fan_out": max(out_degrees.values(), default=0),
        "max_fan_in": max(in_degrees.values(), default=0),
        "mean_fan_out": round(mean(out_degrees.values()), 4) if out_degrees else 0.0,
        "mean_fan_in": round(mean(in_degrees.values()), 4) if in_degrees else 0.0,
        "high_fan_out_nodes": sorted([node for node, degree in out_degrees.items() if degree > 5]),
        "high_fan_in_nodes": sorted([node for node, degree in in_degrees.items() if degree > 5]),
        "shared_datastore_count": len(shared_stores),
        "shared_datastores": shared_stores,
        "mean_change_impact": round(mean(impact.values()), 4) if impact else 0.0,
        "max_change_impact": round(max(impact.values()), 4) if impact else 0.0,
        "max_change_impact_nodes": sorted([node for node, value in impact.items() if value == max(impact.values(), default=-1)]),
        "articulation_point_count": len(articulations),
        "articulation_points": articulations,
        "bridge_edge_count": len(bridges),
        "bridge_edges": bridges,
        "technology_family_count": len(technologies),
        "technologies": technologies,
        "mean_metadata_completeness": round(mean(n.metadata_completeness for n in workload_nodes(architecture)), 4) if workload_nodes(architecture) else 0.0,
    }


def rr(rule_id: str, title: str, quality: str, severity: str, status: RuleStatus, summary: str,
       *, nodes: list[str] | None = None, edges: list[str] | None = None,
       evidence: list[str] | None = None, missing: list[str] | None = None,
       confidence: float = 1.0) -> RuleResult:
    return RuleResult(
        rule_id=rule_id, title=title, quality=quality, severity=severity, status=status,
        summary=summary, affected_nodes=nodes or [], affected_edges=edges or [],
        evidence=evidence or [], missing_evidence=missing or [], confidence=confidence,
    )


def _status_all(values: list[bool | None], *, missing_status: RuleStatus = RuleStatus.WARNING) -> tuple[RuleStatus, list[int], list[int]]:
    false_idx = [i for i, value in enumerate(values) if value is False]
    missing_idx = [i for i, value in enumerate(values) if value is None]
    if false_idx:
        return RuleStatus.FAIL, false_idx, missing_idx
    if missing_idx:
        return missing_status, false_idx, missing_idx
    return RuleStatus.PASS, false_idx, missing_idx


def evaluate_rules(architecture: ArchitectureGraph) -> list[RuleResult]:
    nodes = architecture.nodes
    workloads = workload_nodes(architecture)
    non_test = [n for n in workloads if n.type != "test-client"]
    stateless = [n for n in non_test if n.kind == "Deployment"]
    stateful = [n for n in non_test if n.kind == "StatefulSet"]
    analytics = graph_analytics(architecture)
    results: list[RuleResult] = []

    # SECURITY
    datastores = [n for n in nodes if n.type == "database"]
    sensitive_public = [n for n in datastores if n.data_classification in {"confidential", "restricted", "regulated"} and n.public_exposure in {"observed", "potential"}]
    unknown_class = [n for n in datastores if n.data_classification == "unknown"]
    if not datastores:
        results.append(rr("S01", "No public sensitive datastore", "security", "critical", RuleStatus.NOT_APPLICABLE, "No datastore was represented in the retrieved artifact."))
    elif sensitive_public:
        results.append(rr("S01", "No public sensitive datastore", "security", "critical", RuleStatus.FAIL,
                          f"{len(sensitive_public)} sensitive datastore(s) are potentially or explicitly public.", nodes=[n.id for n in sensitive_public]))
    elif unknown_class:
        results.append(rr("S01", "No public sensitive datastore", "security", "critical", RuleStatus.INDETERMINATE,
                          "Datastore classification is not present in the source artifacts.", nodes=[n.id for n in unknown_class],
                          missing=["data classification"], confidence=0.4))
    else:
        results.append(rr("S01", "No public sensitive datastore", "security", "critical", RuleStatus.PASS, "All classified sensitive datastores lack public exposure evidence."))

    public_targets = [n for n in nodes if n.public_exposure in {"observed", "potential"} and n.type not in {"actor"}]
    wafs = [n for n in nodes if n.type == "waf"]
    gateways = [n for n in nodes if n.type in {"api-gateway", "gateway"}]
    if not public_targets:
        results.append(rr("S02", "Public paths have edge protection", "security", "high", RuleStatus.NOT_APPLICABLE, "No potentially public workload is represented."))
        results.append(rr("S03", "Public APIs have a policy enforcement point", "security", "high", RuleStatus.NOT_APPLICABLE, "No potentially public workload is represented."))
    else:
        results.append(rr("S02", "Public paths have edge protection", "security", "high",
                          RuleStatus.PASS if wafs else RuleStatus.INDETERMINATE,
                          "A WAF component is present." if wafs else "The manifests expose a public service but do not represent external WAF configuration.",
                          nodes=[n.id for n in public_targets], missing=[] if wafs else ["external edge/WAF configuration"], confidence=1.0 if wafs else 0.45))
        results.append(rr("S03", "Public APIs have a policy enforcement point", "security", "high",
                          RuleStatus.PASS if gateways else RuleStatus.INDETERMINATE,
                          "An API gateway component is present." if gateways else "The retrieved manifests do not establish whether an external gateway or policy point exists.",
                          nodes=[n.id for n in public_targets], missing=[] if gateways else ["external API gateway configuration"], confidence=1.0 if gateways else 0.45))

    plaintext = [n for n in non_test if n.plaintext_secret]
    results.append(rr("S04", "No plaintext secret in ConfigMap or literal environment", "security", "critical",
                      RuleStatus.FAIL if plaintext else RuleStatus.PASS,
                      f"Plaintext-sensitive values are referenced by {len(plaintext)} workload(s)." if plaintext else "No plaintext-sensitive value was detected in retrieved ConfigMaps or literal environment values.",
                      nodes=[n.id for n in plaintext], evidence=[f"{n.id}: {', '.join(n.config_refs)}" for n in plaintext]))

    static_creds = [n for n in non_test if n.static_credential]
    results.append(rr("S05", "No static credential material in application configuration", "security", "critical",
                      RuleStatus.FAIL if static_creds else RuleStatus.PASS,
                      f"Static credential evidence affects {len(static_creds)} workload(s)." if static_creds else "No static credential evidence was detected in retrieved configuration.",
                      nodes=[n.id for n in static_creds]))

    default_sa = [n for n in non_test if not n.service_account or n.service_account == "default"]
    results.append(rr("S06", "Dedicated workload service account", "security", "medium",
                      RuleStatus.WARNING if default_sa else RuleStatus.PASS,
                      f"{len(default_sa)} workload(s) use or fall back to the default service account." if default_sa else "All represented workloads declare a non-default service account.",
                      nodes=[n.id for n in default_sa]))

    wi_true = [n for n in non_test if n.workload_identity is True]
    wi_false = [n for n in non_test if n.workload_identity is False]
    if wi_true and not wi_false:
        wi_status = RuleStatus.PASS
        wi_summary = "All represented workloads use a service account with cloud workload-identity evidence."
    elif wi_true:
        wi_status = RuleStatus.WARNING
        wi_summary = f"Workload-identity evidence covers {len(wi_true)}/{len(non_test)} workloads."
    else:
        wi_status = RuleStatus.INDETERMINATE
        wi_summary = "No cloud workload-identity annotation is represented; the workloads may not require cloud API access."
    results.append(rr("S07", "Workload identity is explicit where required", "security", "medium", wi_status, wi_summary,
                      nodes=[n.id for n in wi_false], missing=[] if wi_true else ["cloud identity requirement and binding"], confidence=0.6 if not wi_true else 0.9))

    explicit_insecure = [n for n in non_test if n.run_as_non_root is False or n.allow_privilege_escalation is True or n.read_only_root_fs is False or n.drops_all_capabilities is False]
    missing_hardening = [n for n in non_test if any(v is None for v in (n.run_as_non_root, n.allow_privilege_escalation, n.read_only_root_fs, n.drops_all_capabilities))]
    if explicit_insecure:
        sc_status = RuleStatus.FAIL
    elif missing_hardening:
        sc_status = RuleStatus.WARNING
    else:
        sc_status = RuleStatus.PASS
    results.append(rr("S08", "Pod and container hardening is explicit", "security", "high", sc_status,
                      f"Explicitly insecure: {len(explicit_insecure)}; incomplete hardening evidence: {len(missing_hardening)}.",
                      nodes=sorted({n.id for n in explicit_insecure + missing_hardening}),
                      missing=["one or more securityContext properties"] if missing_hardening else []))

    mutable = [n for n in non_test if n.image_mutable is True]
    not_digest = [n for n in non_test if n.image_immutable is False and n.image_mutable is not True]
    if mutable:
        img_status = RuleStatus.FAIL
    elif not_digest:
        img_status = RuleStatus.WARNING
    else:
        img_status = RuleStatus.PASS
    results.append(rr("S09", "Container images are immutably pinned", "security", "medium", img_status,
                      f"Mutable images: {len(mutable)}; version-tagged but not digest-pinned: {len(not_digest)}.",
                      nodes=[n.id for n in mutable + not_digest]))

    np_true = [n for n in non_test if n.network_policy is True]
    if not non_test:
        np_status = RuleStatus.NOT_APPLICABLE
    elif len(np_true) == len(non_test):
        np_status = RuleStatus.PASS
    elif np_true:
        np_status = RuleStatus.WARNING
    else:
        np_status = RuleStatus.INDETERMINATE
    results.append(rr("S10", "Network policy coverage is represented", "security", "medium", np_status,
                      f"Manifest-visible NetworkPolicy coverage: {len(np_true)}/{len(non_test)} workloads.",
                      nodes=[n.id for n in non_test if not n.network_policy],
                      missing=["network controls configured outside the retrieved manifests"] if not np_true else [], confidence=0.55 if not np_true else 0.9))

    # AVAILABILITY
    single_replica = [n for n in stateless if (n.replicas or 0) < 2 and n.type != "test-client"]
    results.append(rr("A01", "Stateless workload replica coverage", "availability", "high",
                      RuleStatus.FAIL if single_replica else RuleStatus.PASS,
                      f"{len(single_replica)} stateless workload(s) have fewer than two replicas.", nodes=[n.id for n in single_replica]))

    no_readiness = [n for n in non_test if n.readiness_probe is not True]
    results.append(rr("A02", "Readiness probes are defined", "availability", "high",
                      RuleStatus.FAIL if no_readiness else RuleStatus.PASS,
                      f"{len(no_readiness)} workload(s) lack readiness-probe evidence.", nodes=[n.id for n in no_readiness]))

    no_liveness = [n for n in non_test if not (n.liveness_probe or n.startup_probe)]
    results.append(rr("A03", "Liveness or startup probes are defined", "availability", "medium",
                      RuleStatus.FAIL if no_liveness else RuleStatus.PASS,
                      f"{len(no_liveness)} workload(s) lack liveness/startup-probe evidence.", nodes=[n.id for n in no_liveness]))

    spread = [n for n in non_test if n.topology_spread is True]
    spread_status = RuleStatus.PASS if len(spread) == len(non_test) and non_test else (RuleStatus.WARNING if spread else RuleStatus.INDETERMINATE)
    results.append(rr("A04", "Failure-domain distribution is explicit", "availability", "high", spread_status,
                      f"Explicit zone-spread evidence: {len(spread)}/{len(non_test)} workloads.",
                      nodes=[n.id for n in non_test if not n.topology_spread], missing=["cluster scheduling/failure-domain policy"] if not spread else [], confidence=0.5 if not spread else 0.9))

    pdb = [n for n in non_test if n.pod_disruption_budget is True]
    results.append(rr("A05", "Pod disruption budgets are represented", "availability", "medium",
                      RuleStatus.PASS if len(pdb) == len(non_test) and non_test else RuleStatus.WARNING,
                      f"Manifest-visible PDB coverage: {len(pdb)}/{len(non_test)} workloads.", nodes=[n.id for n in non_test if not n.pod_disruption_budget]))

    hpa = [n for n in stateless if n.autoscaling is True]
    results.append(rr("A06", "Autoscaling controls are represented", "availability", "medium",
                      RuleStatus.PASS if len(hpa) == len(stateless) and stateless else RuleStatus.WARNING,
                      f"Manifest-visible HPA coverage: {len(hpa)}/{len(stateless)} stateless workloads.", nodes=[n.id for n in stateless if not n.autoscaling]))

    state_single = [n for n in stateful if (n.replicas or 0) < 2]
    if not stateful:
        state_status = RuleStatus.NOT_APPLICABLE
    else:
        state_status = RuleStatus.FAIL if state_single else RuleStatus.PASS
    results.append(rr("A07", "Stateful components are replicated", "availability", "high", state_status,
                      f"{len(state_single)} of {len(stateful)} StatefulSet(s) have fewer than two replicas.", nodes=[n.id for n in state_single]))

    nondurable = [n for n in stateful if n.durable_storage is False]
    unknown_durable = [n for n in stateful if n.durable_storage is None]
    if not stateful:
        durable_status = RuleStatus.NOT_APPLICABLE
    elif nondurable:
        durable_status = RuleStatus.FAIL
    elif unknown_durable:
        durable_status = RuleStatus.WARNING
    else:
        durable_status = RuleStatus.PASS
    results.append(rr("A08", "Stateful data uses durable storage", "availability", "critical", durable_status,
                      f"Non-durable StatefulSets: {len(nondurable)}; unknown: {len(unknown_durable)}.", nodes=[n.id for n in nondurable + unknown_durable]))

    missing_resources = [n for n in non_test if n.resource_requests is not True or n.resource_limits is not True]
    results.append(rr("A09", "Resource requests and limits are defined", "availability", "medium",
                      RuleStatus.FAIL if missing_resources else RuleStatus.PASS,
                      f"{len(missing_resources)} workload(s) lack complete resource request/limit evidence.", nodes=[n.id for n in missing_resources]))

    public_single = [n for n in public_targets if n.replicas is not None and n.replicas < 2]
    results.append(rr("A10", "Public entry workloads avoid a single replica", "availability", "high",
                      RuleStatus.NOT_APPLICABLE if not public_targets else (RuleStatus.FAIL if public_single else RuleStatus.PASS),
                      f"{len(public_single)} potentially public workload(s) have a single replica.", nodes=[n.id for n in public_single]))

    # MAINTAINABILITY
    results.append(rr("M01", "Service dependency graph is acyclic", "maintainability", "high",
                      RuleStatus.FAIL if analytics["cycle_component_count"] else RuleStatus.PASS,
                      f"Detected {analytics['cycle_component_count']} cyclic strongly connected component(s).",
                      nodes=sorted({n for c in analytics["cycle_components"] for n in c})))

    results.append(rr("M02", "Fan-out remains below threshold", "maintainability", "medium",
                      RuleStatus.WARNING if analytics["high_fan_out_nodes"] else RuleStatus.PASS,
                      f"Maximum fan-out is {analytics['max_fan_out']}; threshold is 5.", nodes=analytics["high_fan_out_nodes"]))

    results.append(rr("M03", "Fan-in remains below threshold", "maintainability", "medium",
                      RuleStatus.WARNING if analytics["high_fan_in_nodes"] else RuleStatus.PASS,
                      f"Maximum fan-in is {analytics['max_fan_in']}; threshold is 5.", nodes=analytics["high_fan_in_nodes"]))

    results.append(rr("M04", "Mutable datastore ownership is not shared implicitly", "maintainability", "high",
                      RuleStatus.FAIL if analytics["shared_datastore_count"] else RuleStatus.PASS,
                      f"Detected {analytics['shared_datastore_count']} datastore(s) referenced by multiple services.",
                      nodes=sorted(analytics["shared_datastores"].keys())))

    no_owner = [n for n in non_test if not n.owner]
    results.append(rr("M05", "Workload ownership metadata is present", "maintainability", "medium",
                      RuleStatus.WARNING if no_owner else RuleStatus.PASS,
                      f"{len(no_owner)} workload(s) lack owner/team metadata.", nodes=[n.id for n in no_owner]))

    no_observability = [n for n in non_test if n.metrics is not True or n.tracing is not True]
    results.append(rr("M06", "Metrics and tracing metadata are present", "maintainability", "medium",
                      RuleStatus.WARNING if no_observability else RuleStatus.PASS,
                      f"{len(no_observability)} workload(s) lack explicit metrics and/or tracing evidence.", nodes=[n.id for n in no_observability]))

    implicit_sa = [n for n in non_test if not n.service_account or n.service_account == "default"]
    results.append(rr("M07", "Runtime identity is explicitly assigned", "maintainability", "low",
                      RuleStatus.WARNING if implicit_sa else RuleStatus.PASS,
                      f"{len(implicit_sa)} workload(s) rely on the default or implicit service account.", nodes=[n.id for n in implicit_sa]))

    service_count = int(architecture.artifact_inventory.get("service_count", 0))
    bound_count = int(architecture.artifact_inventory.get("bound_service_count", 0))
    if service_count == 0:
        binding_status = RuleStatus.NOT_APPLICABLE
    elif bound_count == service_count:
        binding_status = RuleStatus.PASS
    else:
        binding_status = RuleStatus.WARNING
    results.append(rr("M08", "Kubernetes Services bind unambiguously to workloads", "maintainability", "medium", binding_status,
                      f"Bound Services: {bound_count}/{service_count}."))

    impact_status = RuleStatus.WARNING if analytics["max_change_impact"] > 0.70 or analytics["mean_change_impact"] > 0.40 else RuleStatus.PASS
    results.append(rr("M09", "Transitive change-impact radius is bounded", "maintainability", "medium", impact_status,
                      f"Mean normalized impact is {analytics['mean_change_impact']:.3f}; maximum is {analytics['max_change_impact']:.3f}.",
                      nodes=analytics["max_change_impact_nodes"] if impact_status == RuleStatus.WARNING else []))

    completeness = analytics["mean_metadata_completeness"]
    complete_status = RuleStatus.PASS if completeness >= 0.80 else (RuleStatus.WARNING if completeness >= 0.50 else RuleStatus.INDETERMINATE)
    results.append(rr("M10", "Architecture metadata supports confident reasoning", "maintainability", "medium", complete_status,
                      f"Mean workload metadata completeness is {completeness:.1%}.",
                      missing=["data classification, external controls, or failure-domain metadata"] if completeness < 0.80 else [], confidence=completeness))

    assert len(results) == 30, len(results)
    return results


SEVERITY_WEIGHT = {"critical": 3.0, "high": 2.0, "medium": 1.0, "low": 0.5}
STATUS_VALUE = {RuleStatus.PASS: 1.0, RuleStatus.WARNING: 0.5, RuleStatus.FAIL: 0.0}


def summarize_quality(results: list[RuleResult], quality: str) -> QualityResult:
    relevant = [r for r in results if r.quality == quality]
    applicable = [r for r in relevant if r.status != RuleStatus.NOT_APPLICABLE]
    determinate = [r for r in applicable if r.status in STATUS_VALUE]
    denom = sum(SEVERITY_WEIGHT[r.severity] for r in determinate)
    numerator = sum(SEVERITY_WEIGHT[r.severity] * STATUS_VALUE[r.status] for r in determinate)
    score = 100.0 * numerator / denom if denom else 0.0
    coverage = len(determinate) / len(applicable) if applicable else 1.0
    counts = Counter(r.status for r in relevant)
    return QualityResult(
        score=round(score, 2), evidence_coverage=round(coverage, 4),
        pass_count=counts[RuleStatus.PASS], fail_count=counts[RuleStatus.FAIL],
        warning_count=counts[RuleStatus.WARNING], indeterminate_count=counts[RuleStatus.INDETERMINATE],
        not_applicable_count=counts[RuleStatus.NOT_APPLICABLE],
    )


def raw_metrics(architecture: ArchitectureGraph, results: list[RuleResult], analytics: dict[str, Any]) -> dict[str, Any]:
    workloads = workload_nodes(architecture)
    non_test = [n for n in workloads if n.type != "test-client"]
    stateful = [n for n in non_test if n.kind == "StatefulSet"]
    public = [n for n in non_test if n.public_exposure in {"potential", "observed"}]

    def cov(predicate: Callable[[Any], bool], items: list[Any] = non_test) -> float:
        return round(sum(1 for item in items if predicate(item)) / len(items), 4) if items else 1.0

    status_counts = Counter(r.status.value for r in results)
    return {
        "artifact": {
            **architecture.artifact_inventory,
            "normalized_node_count": len(architecture.nodes),
            "normalized_edge_count": len(architecture.edges),
            "semantic_hash": architecture.semantic_hash(),
        },
        "security": {
            "plaintext_secret_workload_count": sum(n.plaintext_secret for n in non_test),
            "static_credential_workload_count": sum(n.static_credential for n in non_test),
            "default_service_account_count": sum(not n.service_account or n.service_account == "default" for n in non_test),
            "workload_identity_coverage": cov(lambda n: n.workload_identity is True),
            "secure_context_coverage": cov(lambda n: n.run_as_non_root is True and n.allow_privilege_escalation is False and n.read_only_root_fs is True and n.drops_all_capabilities is True),
            "digest_pinned_image_coverage": cov(lambda n: n.image_immutable is True),
            "mutable_image_count": sum(n.image_mutable is True for n in non_test),
            "network_policy_coverage": cov(lambda n: n.network_policy is True),
            "potential_public_workload_count": len(public),
        },
        "availability": {
            "replica_coverage": cov(lambda n: n.replicas is None or n.replicas >= 2),
            "readiness_probe_coverage": cov(lambda n: n.readiness_probe is True),
            "liveness_or_startup_coverage": cov(lambda n: bool(n.liveness_probe or n.startup_probe)),
            "explicit_zone_spread_coverage": cov(lambda n: n.topology_spread is True),
            "pdb_coverage": cov(lambda n: n.pod_disruption_budget is True),
            "hpa_coverage": cov(lambda n: n.autoscaling is True, [n for n in non_test if n.kind == "Deployment"]),
            "stateful_replication_coverage": cov(lambda n: (n.replicas or 0) >= 2, stateful),
            "durable_storage_coverage": cov(lambda n: n.durable_storage is True, stateful),
            "resource_request_limit_coverage": cov(lambda n: n.resource_requests is True and n.resource_limits is True),
        },
        "maintainability": {
            "owner_coverage": cov(lambda n: bool(n.owner)),
            "metrics_and_tracing_coverage": cov(lambda n: n.metrics is True and n.tracing is True),
            "explicit_identity_coverage": cov(lambda n: bool(n.service_account) and n.service_account != "default"),
            "dependency_cycle_component_count": analytics["cycle_component_count"],
            "shared_datastore_count": analytics["shared_datastore_count"],
            "max_fan_out": analytics["max_fan_out"],
            "max_fan_in": analytics["max_fan_in"],
            "mean_change_impact": analytics["mean_change_impact"],
            "max_change_impact": analytics["max_change_impact"],
            "mean_metadata_completeness": analytics["mean_metadata_completeness"],
        },
        "rule_status_counts": dict(status_counts),
    }


def evaluate(architecture: ArchitectureGraph) -> EvaluationResult:
    analytics = graph_analytics(architecture)
    results = evaluate_rules(architecture)
    qualities = {quality: summarize_quality(results, quality) for quality in ("security", "availability", "maintainability")}
    return EvaluationResult(
        architecture_id=architecture.architecture_id,
        architecture_hash=architecture.semantic_hash(),
        rule_set_version=RULE_SET_VERSION,
        results=results,
        qualities=qualities,
        raw_metrics=raw_metrics(architecture, results, analytics),
        graph_analytics=analytics,
    )
