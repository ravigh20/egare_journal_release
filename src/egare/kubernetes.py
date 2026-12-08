from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

import yaml

from .models import ArchitectureEdge, ArchitectureGraph, ArchitectureNode, EpistemicState, EvidenceFact

WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet"}
SENSITIVE_KEY = re.compile(r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential)")
ADDRESS_KEY = re.compile(r"(?i)(addr|address|host|hostname|url|uri|endpoint|service)")
PLACEHOLDER = re.compile(r"(?i)^(changeme|replace[-_ ]?me|example|dummy|none|null|<.*>|\$\{.*\})$")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _labels(obj: dict[str, Any]) -> dict[str, str]:
    return {str(k): str(v) for k, v in ((obj.get("metadata") or {}).get("labels") or {}).items()}


def _namespace(obj: dict[str, Any]) -> str:
    return str((obj.get("metadata") or {}).get("namespace") or "default")


def _name(obj: dict[str, Any]) -> str:
    return str((obj.get("metadata") or {}).get("name") or "unnamed")


def _match_labels(selector: dict[str, Any] | None, labels: dict[str, str]) -> bool:
    if not selector:
        return False
    match = selector.get("matchLabels", selector)
    if not isinstance(match, dict) or not match:
        return False
    return all(str(labels.get(str(k))) == str(v) for k, v in match.items())


def _owner(labels: dict[str, str]) -> str | None:
    for key in (
        "team", "owner", "app.kubernetes.io/owner", "app.kuberneres.io/owner",
        "backstage.io/owner", "app.kubernetes.io/part-of",
    ):
        value = labels.get(key)
        if value:
            return value
    return None


def _bool_env(env: dict[str, str], contains: tuple[str, ...]) -> bool | None:
    matches = [(k, v) for k, v in env.items() if any(token in k.upper() for token in contains)]
    if not matches:
        return None
    return any(str(v).lower() in {"1", "true", "yes", "enabled", "on"} for _, v in matches)


def _classify_node(name: str, kind: str, labels: dict[str, str], images: list[str]) -> str:
    text = " ".join([name, kind, " ".join(labels.values()), " ".join(images)]).lower()
    if any(k in text for k in ("rabbitmq", "kafka", "queue", "activemq", "nats")):
        return "queue"
    if any(k in text for k in ("redis", "memcached", "cache")):
        return "cache"
    if kind == "StatefulSet" or any(k in text for k in ("postgres", "mysql", "mongo", "documentdb", "database", "-db", " db")):
        return "database"
    if any(k in text for k in ("identity", "authservice", "userservice", "user-service")):
        return "identity-provider"
    if any(k in text for k in ("loadgenerator", "load-generator", "virtual-customer", "virtual-worker")):
        return "test-client"
    return "service"


def _container_list(template_spec: dict[str, Any]) -> list[dict[str, Any]]:
    return list(template_spec.get("initContainers") or []) + list(template_spec.get("containers") or [])


def _extract_env(containers: list[dict[str, Any]], configmaps: dict[tuple[str, str], dict[str, str]]) -> tuple[dict[str, str], list[str], list[str]]:
    env: dict[str, str] = {}
    config_refs: list[str] = []
    secret_refs: list[str] = []
    for container in containers:
        for item in container.get("env") or []:
            key = str(item.get("name") or "")
            if "value" in item:
                env[key] = str(item.get("value") or "")
            value_from = item.get("valueFrom") or {}
            cm_ref = value_from.get("configMapKeyRef") or {}
            if cm_ref.get("name"):
                name = str(cm_ref["name"])
                config_refs.append(name)
                cm = configmaps.get(("default", name)) or next((v for (ns, n), v in configmaps.items() if n == name), {})
                if cm_ref.get("key") in cm:
                    env[key] = str(cm[cm_ref["key"]])
            sec_ref = value_from.get("secretKeyRef") or {}
            if sec_ref.get("name"):
                secret_refs.append(str(sec_ref["name"]))
        for ref in container.get("envFrom") or []:
            cm = ref.get("configMapRef") or {}
            if cm.get("name"):
                name = str(cm["name"])
                config_refs.append(name)
                data = next((v for (ns, n), v in configmaps.items() if n == name), {})
                for key, value in data.items():
                    env.setdefault(str(key), str(value))
            sec = ref.get("secretRef") or {}
            if sec.get("name"):
                secret_refs.append(str(sec["name"]))
    return env, sorted(set(config_refs)), sorted(set(secret_refs))


def _secret_refs_from_volumes(template_spec: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    for volume in template_spec.get("volumes") or []:
        secret = volume.get("secret") or {}
        if secret.get("secretName"):
            refs.append(str(secret["secretName"]))
    return refs


def _is_plaintext_sensitive(key: str, value: str) -> bool:
    if not SENSITIVE_KEY.search(key):
        # URIs with embedded user:password are also static credentials.
        return bool(re.search(r"(?i)^[a-z][a-z0-9+.-]*://[^\s:/]+:[^\s@]+@", value))
    stripped = str(value).strip()
    return bool(stripped) and not PLACEHOLDER.match(stripped)


def _image_status(images: list[str]) -> tuple[bool | None, bool | None]:
    if not images:
        return None, None
    immutable = all("@sha256:" in image for image in images)
    mutable = any(
        image.endswith(":latest") or (":" not in image.rsplit("/", 1)[-1] and "@sha256:" not in image)
        for image in images
    )
    return immutable, mutable


def _security_context(template_spec: dict[str, Any], containers: list[dict[str, Any]]) -> tuple[bool | None, bool | None, bool | None, bool | None]:
    pod_sc = template_spec.get("securityContext") or {}
    run_non_root = pod_sc.get("runAsNonRoot")
    app_containers = list(template_spec.get("containers") or [])
    if not app_containers:
        return run_non_root, None, None, None
    escalation_values = []
    ro_values = []
    drop_values = []
    for container in app_containers:
        sc = container.get("securityContext") or {}
        escalation_values.append(sc.get("allowPrivilegeEscalation"))
        ro_values.append(sc.get("readOnlyRootFilesystem"))
        drop = ((sc.get("capabilities") or {}).get("drop") or [])
        drop_values.append(any(str(x).lower() == "all" for x in drop))
    allow_escalation = None if all(x is None for x in escalation_values) else any(x is not False for x in escalation_values)
    read_only = None if all(x is None for x in ro_values) else all(x is True for x in ro_values)
    drops_all = None if not drop_values else all(drop_values)
    return run_non_root, allow_escalation, read_only, drops_all


def _durable_storage(kind: str, spec: dict[str, Any], template_spec: dict[str, Any]) -> bool | None:
    if kind != "StatefulSet":
        return None
    if spec.get("volumeClaimTemplates"):
        return True
    volumes = template_spec.get("volumes") or []
    if any("persistentVolumeClaim" in volume for volume in volumes):
        return True
    if any("emptyDir" in volume for volume in volumes):
        return False
    return False


def _topology_spread(template_spec: dict[str, Any]) -> bool | None:
    if template_spec.get("topologySpreadConstraints"):
        return True
    affinity = template_spec.get("affinity") or {}
    pod_anti = affinity.get("podAntiAffinity") or {}
    terms = list(pod_anti.get("requiredDuringSchedulingIgnoredDuringExecution") or []) + list(pod_anti.get("preferredDuringSchedulingIgnoredDuringExecution") or [])
    for term in terms:
        t = term.get("podAffinityTerm", term)
        if "zone" in str(t.get("topologyKey") or "").lower():
            return True
    return None


def _metadata_completeness(node: ArchitectureNode) -> float:
    fields = [
        node.replicas is not None,
        node.owner is not None,
        node.service_account is not None,
        node.health_check is not None,
        node.run_as_non_root is not None,
        node.allow_privilege_escalation is not None,
        node.resource_requests is not None,
        node.resource_limits is not None,
        node.image_immutable is not None,
        node.public_exposure != "unknown",
        node.data_classification != "unknown",
        node.metrics is not None,
        node.tracing is not None,
        node.topology_spread is not None,
    ]
    return round(sum(fields) / len(fields), 4)


def parse_kubernetes(
    paths: Iterable[Path], *, architecture_id: str, name: str, provider: str,
    source_label: str, source_version: str, retrieval_date: str,
) -> ArchitectureGraph:
    files = [Path(p) for p in paths]
    documents: list[tuple[Path, dict[str, Any]]] = []
    kind_counts: Counter[str] = Counter()
    file_checksums: dict[str, str] = {}
    for path in files:
        file_checksums[path.name] = sha256_file(path)
        for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
            if isinstance(doc, dict) and doc.get("kind"):
                documents.append((path, doc))
                kind_counts[str(doc["kind"])] += 1

    configmaps: dict[tuple[str, str], dict[str, str]] = {}
    serviceaccounts: dict[tuple[str, str], dict[str, Any]] = {}
    services: list[tuple[Path, dict[str, Any]]] = []
    workloads: list[tuple[Path, dict[str, Any]]] = []
    network_policies: list[dict[str, Any]] = []
    hpas: list[dict[str, Any]] = []
    pdbs: list[dict[str, Any]] = []

    for path, doc in documents:
        ns, nm, kind = _namespace(doc), _name(doc), str(doc.get("kind"))
        if kind == "ConfigMap":
            configmaps[(ns, nm)] = {str(k): str(v) for k, v in (doc.get("data") or {}).items()}
        elif kind == "ServiceAccount":
            serviceaccounts[(ns, nm)] = doc
        elif kind == "Service":
            services.append((path, doc))
        elif kind in WORKLOAD_KINDS:
            workloads.append((path, doc))
        elif kind == "NetworkPolicy":
            network_policies.append(doc)
        elif kind == "HorizontalPodAutoscaler":
            hpas.append(doc)
        elif kind == "PodDisruptionBudget":
            pdbs.append(doc)

    # Rendered Helm bundles may contain duplicate objects from optional dependency sections.
    # Kubernetes ultimately keys these objects by kind/namespace/name; use the last declaration
    # while preserving duplicate counts in the artifact inventory.
    duplicate_workload_count = len(workloads) - len({(str(d.get("kind")), _namespace(d), _name(d)) for _, d in workloads})
    duplicate_service_count = len(services) - len({(_namespace(d), _name(d)) for _, d in services})
    workloads = list({(str(d.get("kind")), _namespace(d), _name(d)): (path, d) for path, d in workloads}.values())
    services = list({(_namespace(d), _name(d)): (path, d) for path, d in services}.values())

    workload_labels: dict[tuple[str, str], dict[str, str]] = {}
    workload_docs: dict[tuple[str, str], tuple[Path, dict[str, Any]]] = {}
    for path, doc in workloads:
        ns, nm = _namespace(doc), _name(doc)
        labels = {str(k): str(v) for k, v in ((((doc.get("spec") or {}).get("template") or {}).get("metadata") or {}).get("labels") or {}).items()}
        workload_labels[(ns, nm)] = labels
        workload_docs[(ns, nm)] = (path, doc)

    # Associate Services with workloads via selectors.
    service_to_workload: dict[tuple[str, str], tuple[str, str]] = {}
    workload_services: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for path, service in services:
        ns, sn = _namespace(service), _name(service)
        selector = (service.get("spec") or {}).get("selector") or {}
        matches = [(wns, wname) for (wns, wname), labels in workload_labels.items() if wns == ns and _match_labels(selector, labels)]
        if len(matches) == 1:
            service_to_workload[(ns, sn)] = matches[0]
            workload_services[matches[0]].append(service)

    nodes: list[ArchitectureNode] = []
    env_by_node: dict[str, dict[str, str]] = {}
    labels_by_node: dict[str, dict[str, str]] = {}
    node_id_by_workload: dict[tuple[str, str], str] = {}

    for path, doc in workloads:
        ns, nm, kind = _namespace(doc), _name(doc), str(doc["kind"])
        node_id = f"{ns}/{nm}"
        node_id_by_workload[(ns, nm)] = node_id
        spec = doc.get("spec") or {}
        template = spec.get("template") or {}
        template_spec = template.get("spec") or {}
        labels = workload_labels[(ns, nm)]
        containers = _container_list(template_spec)
        app_containers = list(template_spec.get("containers") or [])
        images = [str(c.get("image") or "") for c in app_containers if c.get("image")]
        env, config_refs, secret_refs = _extract_env(containers, configmaps)
        secret_refs += _secret_refs_from_volumes(template_spec)
        secret_refs = sorted(set(secret_refs))
        env_by_node[node_id] = env
        labels_by_node[node_id] = labels

        node_type = _classify_node(nm, kind, labels, images)
        service_docs = workload_services.get((ns, nm), [])
        service_types = [str((s.get("spec") or {}).get("type") or "ClusterIP") for s in service_docs]
        public_exposure: str = "potential" if any(x in {"LoadBalancer", "NodePort"} for x in service_types) else "none"
        if not service_docs and node_type == "test-client":
            public_exposure = "none"

        service_account = str(template_spec.get("serviceAccountName") or template_spec.get("serviceAccount") or "default")
        sa_doc = serviceaccounts.get((ns, service_account))
        annotations = ((sa_doc or {}).get("metadata") or {}).get("annotations") or {}
        workload_identity = any(k in annotations for k in (
            "iam.gke.io/gcp-service-account", "azure.workload.identity/client-id", "eks.amazonaws.com/role-arn"
        )) if sa_doc else False

        readiness = any(bool(c.get("readinessProbe")) for c in app_containers)
        liveness = any(bool(c.get("livenessProbe")) for c in app_containers)
        startup = any(bool(c.get("startupProbe")) for c in app_containers)
        health = readiness or liveness or startup
        run_non_root, allow_escalation, read_only, drops_all = _security_context(template_spec, containers)
        requests = bool(app_containers) and all(bool((c.get("resources") or {}).get("requests")) for c in app_containers)
        limits = bool(app_containers) and all(bool((c.get("resources") or {}).get("limits")) for c in app_containers)
        image_immutable, image_mutable = _image_status(images)
        plaintext = False
        static_credential = False
        for ref in config_refs:
            data = next((v for (rns, rn), v in configmaps.items() if rn == ref and rns == ns), {})
            for key, value in data.items():
                if _is_plaintext_sensitive(key, value):
                    plaintext = True
                    if re.search(r"(?i)://[^\s:/]+:[^\s@]+@", value) or SENSITIVE_KEY.search(key):
                        static_credential = True
        for key, value in env.items():
            if _is_plaintext_sensitive(key, value):
                plaintext = True
                static_credential = True

        metrics = _bool_env(env, ("METRIC", "PROMETHEUS"))
        tracing = _bool_env(env, ("TRACING", "TRACE", "OTEL"))
        logging = True if any("LOG_LEVEL" in k.upper() for k in env) else None
        owner = _owner(labels) or _owner(_labels(doc))

        np_match = any(_namespace(np) == ns and _match_labels(((np.get("spec") or {}).get("podSelector") or {}), labels) for np in network_policies)
        hpa_match = any(_namespace(h) == ns and str((((h.get("spec") or {}).get("scaleTargetRef") or {}).get("name"))) == nm for h in hpas)
        pdb_match = any(_namespace(p) == ns and _match_labels(((p.get("spec") or {}).get("selector") or {}), labels) for p in pdbs)

        facts = [
            EvidenceFact(subject=node_id, predicate="kubernetes.kind", object=kind,
                         epistemic_state=EpistemicState.OBSERVED, source=str(path), locator=f"{kind}/{nm}", confidence=1.0),
            EvidenceFact(subject=node_id, predicate="replicas", object=int(spec.get("replicas", 1) or 1),
                         epistemic_state=EpistemicState.OBSERVED, source=str(path), locator=f"{kind}/{nm}/spec/replicas", confidence=1.0),
        ]
        if public_exposure == "potential":
            facts.append(EvidenceFact(subject=node_id, predicate="publicExposure", object="potential",
                                      epistemic_state=EpistemicState.INFERRED, source=str(path),
                                      locator="Service/spec/type", derivation=["LoadBalancer or NodePort service"], confidence=0.8))

        node = ArchitectureNode(
            id=node_id, name=nm, type=node_type, provider=provider, kind=kind, namespace=ns,
            criticality="high" if public_exposure == "potential" or node_type in {"database", "identity-provider"} else "unknown",
            public_exposure=public_exposure,
            replicas=int(spec.get("replicas", 1) or 1) if kind != "DaemonSet" else None,
            owner=owner, service_account=service_account, workload_identity=workload_identity,
            readiness_probe=readiness, liveness_probe=liveness, startup_probe=startup, health_check=health,
            run_as_non_root=run_non_root, allow_privilege_escalation=allow_escalation,
            read_only_root_fs=read_only, drops_all_capabilities=drops_all,
            resource_requests=requests, resource_limits=limits,
            topology_spread=_topology_spread(template_spec), pod_disruption_budget=pdb_match,
            autoscaling=hpa_match, network_policy=np_match,
            durable_storage=_durable_storage(kind, spec, template_spec),
            image_immutable=image_immutable, image_mutable=image_mutable,
            plaintext_secret=plaintext, static_credential=static_credential,
            uses_secret_reference=bool(secret_refs),
            logging=logging, metrics=metrics, tracing=tracing,
            technology=(images[0].split("/")[-1].split(":")[0] if images else None),
            labels=labels, images=images, config_refs=config_refs, secret_refs=secret_refs,
            facts=facts,
            source_provenance={"file": str(path), "sha256": sha256_file(path), "kind": kind, "name": nm},
        )
        node.metadata_completeness = _metadata_completeness(node)
        nodes.append(node)

    # Add a synthetic external actor only when the artifact contains a potentially public Service.
    public_targets = [n.id for n in nodes if n.public_exposure == "potential"]
    if public_targets:
        nodes.append(ArchitectureNode(
            id="external/internet", name="Internet client", type="actor", provider="external",
            public_exposure="observed", criticality="unknown", data_classification="public",
            metadata_completeness=0.5,
            facts=[EvidenceFact(subject="external/internet", predicate="represents", object="untrusted client",
                                epistemic_state=EpistemicState.ASSUMED, source="EGARE normalization",
                                derivation=["At least one LoadBalancer or NodePort Service exists"], confidence=0.8)],
            source_provenance={"derived": True},
        ))

    node_by_id = {n.id: n for n in nodes}
    service_name_to_node: dict[str, str] = {}
    for (ns, service_name), workload_key in service_to_workload.items():
        node_id = node_id_by_workload.get(workload_key)
        if node_id:
            service_name_to_node[service_name] = node_id
            service_name_to_node[f"{service_name}.{ns}"] = node_id
            service_name_to_node[f"{service_name}.{ns}.svc"] = node_id

    edges: list[ArchitectureEdge] = []
    seen_pairs: set[tuple[str, str, str]] = set()
    edge_counter = 0

    def add_edge(source: str, target: str, edge_type: str, *, provenance: dict[str, Any], confidence: float = 0.9) -> None:
        nonlocal edge_counter
        if source == target or source not in node_by_id or target not in node_by_id:
            return
        key = (source, target, edge_type)
        if key in seen_pairs:
            return
        seen_pairs.add(key)
        edge_counter += 1
        edges.append(ArchitectureEdge(
            id=f"e{edge_counter:04d}", source=source, target=target, type=edge_type,
            synchronous=False if edge_type in {"publishes", "subscribes"} else True,
            encrypted=None, authenticated=None, timeout_configured=None, retry_enabled=None,
            circuit_breaker_enabled=None, trust_boundary_crossing=None,
            facts=[EvidenceFact(subject=source, predicate=edge_type, object=target,
                                epistemic_state=EpistemicState.INFERRED, source=str(provenance.get("file", source_label)),
                                locator=provenance.get("locator"), derivation=provenance.get("derivation", []), confidence=confidence)],
            source_provenance=provenance,
        ))

    # Potential public ingress.
    if public_targets:
        for target in public_targets:
            add_edge("external/internet", target, "routes", provenance={"derived": True, "derivation": ["public Service type"]}, confidence=0.8)

    internal_names = sorted(service_name_to_node, key=len, reverse=True)
    for source_id, env in env_by_node.items():
        source_path = node_by_id[source_id].source_provenance.get("file", source_label)
        for env_key, value in env.items():
            value_s = str(value)
            for service_name in internal_names:
                # Match hostname/service token without matching substrings inside longer names.
                if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(service_name)}(?=[:./]|$)", value_s):
                    target = service_name_to_node[service_name]
                    target_type = node_by_id[target].type
                    upper = env_key.upper()
                    if target_type == "queue" or any(k in upper for k in ("QUEUE", "RABBIT", "KAFKA", "BROKER")):
                        edge_type = "publishes"
                    elif target_type in {"database", "cache"} or any(k in upper for k in ("DB", "DATABASE", "REDIS", "CACHE")):
                        edge_type = "reads"
                    elif target_type == "identity-provider" or "AUTH" in upper:
                        edge_type = "authenticates"
                    else:
                        edge_type = "calls"
                    add_edge(source_id, target, edge_type,
                             provenance={"file": source_path, "locator": f"env/{env_key}", "value": value_s,
                                         "derivation": ["internal service hostname reference"]}, confidence=0.95)
                    break

    assumptions = [
        "LoadBalancer and NodePort Services are modeled as potential, not proven, public exposure.",
        "Dependencies are inferred only from manifest-visible service addresses; code-level defaults are outside scope.",
        "Absence of a Kubernetes object is evidence of absence from the retrieved artifact, not proof that an external platform control is absent.",
        "Data classification is unknown unless explicitly added by a controlled mutation or benchmark annotation.",
    ]
    unknowns = [
        "Cloud perimeter controls, managed WAFs, and controls configured outside the retrieved manifests.",
        "Actual zone placement, failure domains, production traffic, runtime authentication, and observed recovery behavior.",
        "Code-level dependencies not represented by environment variables or ConfigMaps.",
    ]

    return ArchitectureGraph(
        architecture_id=architecture_id, name=name, provider=provider, source_type="kubernetes",
        source_provenance={
            "label": source_label, "version": source_version, "retrieval_date": retrieval_date,
            "files": file_checksums,
        },
        nodes=sorted(nodes, key=lambda n: n.id), edges=sorted(edges, key=lambda e: (e.source, e.target, e.type)),
        artifact_inventory={
            "file_count": len(files), "document_count": len(documents), "kind_counts": dict(sorted(kind_counts.items())),
            "workload_count": len(workloads), "service_count": len(services),
            "bound_service_count": len(service_to_workload), "configmap_count": len(configmaps),
            "secret_resource_count": kind_counts.get("Secret", 0), "network_policy_count": len(network_policies),
            "hpa_count": len(hpas), "pdb_count": len(pdbs),
            "duplicate_workload_declaration_count": duplicate_workload_count,
            "duplicate_service_declaration_count": duplicate_service_count,
        },
        assumptions=assumptions, unknowns=unknowns,
    )
