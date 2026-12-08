"""Bounded Kubernetes intervention plans and projected live-state verification.

This module does not reconstruct EGARE graphs. It renders a deliberately small
set of executable transformations and verifies the configuration fields on which
those transformations depend. Execution requires an explicit disposable lab
allowlist. A matching projection is not proof of runtime effectiveness.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
import shutil
import subprocess
from typing import Any, Mapping, Sequence


_ALLOWED_KINDS = {"Deployment", "Service", "ServiceAccount", "NetworkPolicy",
                  "PodDisruptionBudget", "ConfigMap"}
_DNS_NAME = re.compile(r"^[a-z0-9](?:[-a-z0-9.]{0,251}[a-z0-9])?$")


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _DNS_NAME.fullmatch(value):
        raise ValueError(f"{field} must be a nonempty Kubernetes-style name")
    return value


def _integer(value: Any, field: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{field} must be an integer in [{low}, {high}]")
    return value


def _objects(manifests: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(manifests, (list, tuple)) or not manifests:
        raise ValueError("manifests must be a nonempty list")
    result = deepcopy(list(manifests))
    keys = set()
    for obj in result:
        if not isinstance(obj, dict):
            raise ValueError("every manifest must be an object")
        # Reject before serialization: Secret data must not enter the journal.
        if obj.get("kind") == "Secret":
            raise ValueError("Secret manifests are prohibited; supply secret references only")
        if obj.get("kind") not in _ALLOWED_KINDS:
            raise ValueError(f"unsupported manifest kind: {obj.get('kind')!r}")
        if not isinstance(obj.get("apiVersion"), str) or not obj["apiVersion"]:
            raise ValueError("apiVersion is required")
        meta = obj.get("metadata")
        if not isinstance(meta, dict):
            raise ValueError("metadata is required")
        name = _name(meta.get("name"), "metadata.name")
        namespace = _name(meta.get("namespace"), "metadata.namespace")
        key = (obj["kind"], namespace, name)
        if key in keys:
            raise ValueError(f"duplicate manifest identity: {key}")
        keys.add(key)
    _canonical(result)  # reject non-JSON/nonfinite values
    return result


def _identity(obj: Mapping[str, Any]) -> tuple[str, str, str]:
    return obj["kind"], obj["metadata"]["namespace"], obj["metadata"]["name"]


def _selector(deployment: Mapping[str, Any]) -> dict[str, str]:
    labels = deployment.get("spec", {}).get("selector", {}).get("matchLabels")
    if not isinstance(labels, dict) or not labels or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in labels.items()):
        raise ValueError("a nonempty matchLabels selector is required")
    pod_labels = deployment.get("spec", {}).get("template", {}).get("metadata", {}).get("labels", {})
    if not all(pod_labels.get(k) == v for k, v in labels.items()):
        raise ValueError("Deployment selector does not match pod labels")
    return deepcopy(labels)


def _probe(probe: Any) -> dict[str, Any]:
    if not isinstance(probe, dict):
        raise ValueError("probe must be an object")
    if set(probe) - {"httpGet", "initialDelaySeconds", "periodSeconds", "timeoutSeconds",
                     "successThreshold", "failureThreshold"}:
        raise ValueError("only bounded HTTP readiness probes are implemented")
    http = probe.get("httpGet")
    if not isinstance(http, dict) or set(http) - {"path", "port", "scheme"}:
        raise ValueError("readiness httpGet needs path, port and optional scheme")
    path = http.get("path")
    if not isinstance(path, str) or not path.startswith("/") or any(c in path for c in "\r\n"):
        raise ValueError("readiness path must be an absolute HTTP path")
    port = http.get("port")
    if isinstance(port, int) and not isinstance(port, bool):
        _integer(port, "readiness port", 1, 65535)
    elif not isinstance(port, str) or not re.fullmatch(r"[a-z][-a-z0-9]{0,14}", port):
        raise ValueError("readiness port must be numeric or a valid named port")
    if http.get("scheme", "HTTP") not in {"HTTP", "HTTPS"}:
        raise ValueError("readiness scheme must be HTTP or HTTPS")
    for field, value in probe.items():
        if field != "httpGet":
            _integer(value, field, 0 if field == "initialDelaySeconds" else 1, 3600)
    return deepcopy(probe)


def _ingress_rules(value: Any) -> list[dict[str, Any]]:
    """Accept empty ingress (default deny) or narrowly selected peer/port rules."""
    if not isinstance(value, list):
        raise ValueError("ingress must be a list")
    for rule in value:
        if not isinstance(rule, dict) or set(rule) != {"from", "ports"}:
            raise ValueError("each ingress rule must explicitly specify from and ports")
        if not isinstance(rule["from"], list) or not rule["from"]:
            raise ValueError("ingress peers must be nonempty")
        for peer in rule["from"]:
            if not isinstance(peer, dict) or not peer or set(peer) - {"podSelector", "namespaceSelector"}:
                raise ValueError("only explicit pod/namespace selectors are supported")
            for selector in peer.values():
                if (not isinstance(selector, dict) or set(selector) != {"matchLabels"}
                        or not isinstance(selector["matchLabels"], dict) or not selector["matchLabels"]
                        or any(not isinstance(k, str) or not isinstance(v, str)
                               for k, v in selector["matchLabels"].items())):
                    raise ValueError("empty or unsupported ingress selector")
        if not isinstance(rule["ports"], list) or not rule["ports"]:
            raise ValueError("ingress ports must be nonempty")
        for port in rule["ports"]:
            if not isinstance(port, dict) or set(port) - {"port", "protocol"}:
                raise ValueError("unsupported ingress port object")
            _integer(port.get("port"), "network port", 1, 65535)
            if port.get("protocol", "TCP") not in {"TCP", "UDP", "SCTP"}:
                raise ValueError("unsupported network protocol")
    return deepcopy(value)


def transform_manifests(manifests: Sequence[Mapping[str, Any]],
                        transformation: Mapping[str, Any]) -> dict[str, Any]:
    """Return immutable-source intervention and rollback data; never deploy.

    transformation has type, target {kind,name,namespace}, plus transformation
    parameters. All five types target a stateless Deployment. scale_replicas
    requires preconditions.stateless=true; add_network_policy requires an
    explicit cni_enforces_policy=true assumption. Those declarations still need
    independent runtime verification in a real experiment.
    """
    before = _objects(manifests)
    if not isinstance(transformation, Mapping):
        raise ValueError("transformation must be an object")
    action = transformation.get("type")
    if action not in {"scale_replicas", "set_readiness_probe", "add_network_policy",
                      "set_service_account", "add_pdb"}:
        raise ValueError(f"unsupported transformation: {action!r}")
    parameters = {"scale_replicas": {"replicas", "preconditions"},
                  "set_readiness_probe": {"container", "probe"},
                  "set_service_account": {"service_account", "automount_token"},
                  "add_network_policy": {"name", "preconditions", "ingress"},
                  "add_pdb": {"name", "min_available"}}
    if set(transformation) - ({"type", "target"} | parameters[action]):
        raise ValueError("unknown transformation fields")
    target = transformation.get("target")
    if not isinstance(target, Mapping) or target.get("kind") != "Deployment":
        raise ValueError("only explicit Deployment targets are supported; stateful scaling is prohibited")
    key = (target["kind"], _name(target.get("namespace"), "target.namespace"),
           _name(target.get("name"), "target.name"))
    after = deepcopy(before)
    matches = [obj for obj in after if _identity(obj) == key]
    if len(matches) != 1:
        raise ValueError("target must resolve to exactly one supplied Deployment")
    workload = matches[0]
    labels = _selector(workload)
    spec = workload.get("spec")
    if not isinstance(spec, dict):
        raise ValueError("Deployment spec must be an object")
    pod_spec = spec.get("template", {}).get("spec")
    if not isinstance(pod_spec, dict):
        raise ValueError("Deployment pod template must have spec")
    assumptions: list[str] = []
    if action == "scale_replicas":
        if transformation.get("preconditions", {}).get("stateless") is not True:
            raise ValueError("scaling requires explicit stateless precondition")
        spec["replicas"] = _integer(transformation.get("replicas"), "replicas", 1, 100)
        assumptions.append("Workload is stateless; capacity and state-service resilience require separate tests")
    elif action == "set_readiness_probe":
        container_name = _name(transformation.get("container"), "container")
        containers = pod_spec.get("containers", [])
        matched_containers = [c for c in containers if c.get("name") == container_name]
        if len(matched_containers) != 1:
            raise ValueError("container must resolve exactly once")
        matched_containers[0]["readinessProbe"] = _probe(transformation.get("probe"))
        assumptions.append("Readiness controls traffic eligibility; it does not restart a failed container")
    elif action == "set_service_account":
        account = _name(transformation.get("service_account"), "service_account")
        if not any(o["kind"] == "ServiceAccount" and o["metadata"]["name"] == account
                   and o["metadata"]["namespace"] == key[1] for o in before):
            raise ValueError("referenced ServiceAccount must be supplied in the same namespace")
        pod_spec["serviceAccountName"] = account
        if "automount_token" in transformation:
            if type(transformation["automount_token"]) is not bool:
                raise ValueError("automount_token must be Boolean")
            pod_spec["automountServiceAccountToken"] = transformation["automount_token"]
        assumptions.append("Selecting a ServiceAccount does not prove least privilege or external workload identity")
    elif action == "add_network_policy":
        if transformation.get("preconditions", {}).get("cni_enforces_policy") is not True:
            raise ValueError("NetworkPolicy requires explicit enforcing-CNI precondition")
        policy = {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
                  "metadata": {"name": _name(transformation.get("name"), "name"), "namespace": key[1]},
                  "spec": {"podSelector": {"matchLabels": labels}, "policyTypes": ["Ingress"],
                           "ingress": _ingress_rules(transformation.get("ingress", []))}}
        after.append(policy)
        assumptions.append("CNI enforces NetworkPolicy; test both permitted and prohibited flows independently")
    else:  # add_pdb
        minimum = _integer(transformation.get("min_available"), "min_available", 0, 100)
        replicas = _integer(spec.get("replicas", 1), "replicas", 1, 100)
        if minimum >= replicas:
            raise ValueError("lab PDB must leave at least one voluntary eviction possible")
        after.append({"apiVersion": "policy/v1", "kind": "PodDisruptionBudget",
                      "metadata": {"name": _name(transformation.get("name"), "name"), "namespace": key[1]},
                      "spec": {"minAvailable": minimum, "selector": {"matchLabels": labels}}})
        assumptions.append("PDB constrains voluntary evictions only; pod-kill and node-failure resilience are separate")
    after = _objects(after)  # rejects duplicate newly-created identities
    return {"schema_version": "1.0", "transformation": deepcopy(dict(transformation)),
            "before": before, "after": after, "before_sha256": _hash(before),
            "after_sha256": _hash(after), "expected_projection": relevant_projection(after),
            "assumptions": assumptions, "executed": False}


def _subset(source: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: deepcopy(source[k]) for k in keys if k in source}


def relevant_projection(manifests: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Canonical configuration projection; ignores controller status/defaults.

    Scope includes declared workload identity, images, probes, replicas, routing,
    policy and PDB fields. It intentionally is not a whole architecture graph.
    ConfigMap values and Secret values are never retained in this projection.
    """
    projected = []
    for obj in _objects(manifests):
        kind = obj["kind"]
        meta = obj["metadata"]
        p = {"kind": kind, "namespace": meta["namespace"], "name": meta["name"]}
        spec = obj.get("spec", {})
        if kind == "Deployment":
            template = spec.get("template", {})
            pod = template.get("spec", {})
            containers = []
            for c in pod.get("containers", []):
                cp = _subset(c, ("name", "image", "command", "args", "readinessProbe", "livenessProbe",
                                  "startupProbe", "resources", "securityContext"))
                # Kubernetes defaults are normalized so live state can be compared.
                for probe_field in ("readinessProbe", "livenessProbe", "startupProbe"):
                    if probe_field in cp:
                        pr = cp[probe_field]
                        for k, default in {"initialDelaySeconds": 0, "periodSeconds": 10,
                                           "timeoutSeconds": 1, "successThreshold": 1,
                                           "failureThreshold": 3}.items():
                            pr.setdefault(k, default)
                        if "httpGet" in pr:
                            pr["httpGet"].setdefault("scheme", "HTTP")
                containers.append(cp)
            p["spec"] = {"replicas": spec.get("replicas", 1),
                         "selector": deepcopy(spec.get("selector", {})),
                         "pod_labels": deepcopy(template.get("metadata", {}).get("labels", {})),
                         "serviceAccountName": pod.get("serviceAccountName", "default"),
                         "containers": sorted(containers, key=lambda c: c.get("name", "")),
                         **_subset(pod, ("automountServiceAccountToken", "affinity", "topologySpreadConstraints"))}
        elif kind == "NetworkPolicy":
            p["spec"] = _subset(spec, ("podSelector", "ingress", "egress", "policyTypes"))
            p["spec"].setdefault("ingress", [])
            p["spec"].setdefault("policyTypes", ["Ingress"])
            p["spec"]["policyTypes"] = sorted(p["spec"]["policyTypes"])
            for direction in ("ingress", "egress"):
                for rule in p["spec"].get(direction, []):
                    for port in rule.get("ports", []):
                        port.setdefault("protocol", "TCP")
        elif kind == "PodDisruptionBudget":
            p["spec"] = _subset(spec, ("minAvailable", "maxUnavailable", "selector", "unhealthyPodEvictionPolicy"))
        elif kind == "Service":
            p["spec"] = _subset(spec, ("selector", "ports", "type"))
            p["spec"].setdefault("type", "ClusterIP")
            for port in p["spec"].get("ports", []):
                port.setdefault("protocol", "TCP")
                port.setdefault("targetPort", port.get("port"))
        elif kind == "ServiceAccount":
            p["automountServiceAccountToken"] = obj.get("automountServiceAccountToken", True)
        elif kind == "ConfigMap":
            p["data_keys"] = sorted(obj.get("data", {}))
        projected.append(p)
    return sorted(projected, key=lambda p: (p["kind"], p["namespace"], p["name"]))


def verify_roundtrip(expected: Sequence[Mapping[str, Any]],
                     live: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compare complete sets of supplied objects within the stated projection."""
    ep, lp = relevant_projection(expected), relevant_projection(live)
    index = lambda records: {(x["kind"], x["namespace"], x["name"]): x for x in records}
    ei, li = index(ep), index(lp)
    missing, unexpected = sorted(set(ei) - set(li)), sorted(set(li) - set(ei))
    changed = sorted(k for k in set(ei) & set(li) if ei[k] != li[k])
    return {"verified": not (missing or unexpected or changed),
            "expected_projection_sha256": _hash(ep), "live_projection_sha256": _hash(lp),
            "missing": [list(k) for k in missing], "unexpected": [list(k) for k in unexpected],
            "changed": [list(k) for k in changed],
            "scope": "declared configuration projection; runtime efficacy is not verified"}


def rollback_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    before, after = _objects(plan.get("before", [])), _objects(plan.get("after", []))
    if _hash(before) != plan.get("before_sha256") or _hash(after) != plan.get("after_sha256"):
        raise ValueError("intervention plan hash mismatch")
    prior = {_identity(o) for o in before}
    created = [_identity(o) for o in after if _identity(o) not in prior]
    return {"restore": before, "delete_created": [list(k) for k in created],
            "restore_sha256": _hash(before), "executed": False}


def _lab_config(lab: Mapping[str, Any]) -> tuple[str, str, int]:
    if not isinstance(lab, Mapping) or lab.get("lab_only") is not True:
        raise ValueError("an explicit lab_only=true configuration is required")
    context = lab.get("context")
    namespace = lab.get("namespace")
    if not isinstance(context, str) or not context or context not in lab.get("allowed_contexts", []):
        raise ValueError("explicit context must occur in allowed_contexts")
    _name(namespace, "lab namespace")
    if namespace not in lab.get("allowed_namespaces", []) or not namespace.startswith("egare-"):
        raise ValueError("disposable namespace must begin egare- and occur in allowed_namespaces")
    return context, namespace, _integer(lab.get("timeout_seconds", 30), "timeout_seconds", 1, 300)


def kubectl_plan(plan: Mapping[str, Any], lab: Mapping[str, Any], *,
                  rollback: bool = False) -> dict[str, Any]:
    """Build explicit commands. No cluster reads or writes occur here."""
    context, namespace, timeout = _lab_config(lab)
    restore = rollback_plan(plan)
    objects = restore["restore"] if rollback else _objects(plan["after"])
    if any(o["metadata"]["namespace"] != namespace for o in objects):
        raise ValueError("all manifests must belong to the disposable lab namespace")
    base = ["kubectl", "--context", context, "--namespace", namespace,
            "--request-timeout", f"{timeout}s"]
    commands = []
    if rollback:
        for kind, ns, name in restore["delete_created"]:
            commands.append({"argv": base + ["delete", kind, name, "--ignore-not-found=true"], "stdin": None})
    payload = json.dumps({"apiVersion": "v1", "kind": "List", "items": objects},
                         sort_keys=True, allow_nan=False)
    # Strict validation and server dry-run are a separate preflight operation.
    commands = [{"argv": base + ["apply", "--dry-run=server", "--validate=strict", "-f", "-"],
                 "stdin": payload}] + commands + [
                    {"argv": base + ["apply", "--validate=strict", "-f", "-"], "stdin": payload}]
    result = {"schema_version": "1.0", "lab": deepcopy(dict(lab)), "commands": commands,
              "rollback": rollback, "executed": False,
              "timeout_seconds": timeout, "desired_projection": relevant_projection(objects)}
    result["plan_sha256"] = _hash(result)
    return result


def execute_kubectl_plan(command_plan: Mapping[str, Any], *, execute: bool = False) -> dict[str, Any]:
    """Execute only a hash-validated lab plan when explicitly requested.

    This is an application operation, not a successful experiment: callers must
    subsequently fetch the named non-Secret objects, verify their projection,
    wait for readiness and run independent outcomes. Automatic compensation
    after a failed apply is not possible without the original intervention plan.
    """
    clean = deepcopy(dict(command_plan))
    expected_hash = clean.pop("plan_sha256", None)
    if _hash(clean) != expected_hash:
        raise ValueError("kubectl plan hash mismatch")
    context, namespace, timeout = _lab_config(clean.get("lab", {}))
    base = ["kubectl", "--context", context, "--namespace", namespace,
            "--request-timeout", f"{timeout}s"]
    commands = clean.get("commands")
    if not isinstance(commands, list) or len(commands) < 2:
        raise ValueError("a plan requires preflight followed by application")
    for position, command in enumerate(commands):
        argv = command.get("argv")
        if not isinstance(argv, list) or argv[:len(base)] != base:
            raise ValueError("command is outside the planned explicit lab scope")
        suffix = argv[len(base):]
        is_preflight = suffix == ["apply", "--dry-run=server", "--validate=strict", "-f", "-"]
        is_apply = suffix == ["apply", "--validate=strict", "-f", "-"]
        is_delete = (len(suffix) == 4 and suffix[0] == "delete" and suffix[1] in _ALLOWED_KINDS
                     and suffix[3] == "--ignore-not-found=true" and bool(_DNS_NAME.fullmatch(suffix[2])))
        if not (is_preflight or is_apply or (is_delete and clean.get("rollback") is True)):
            raise ValueError("command grammar is outside the supported lab operation")
        if (position == 0) != is_preflight or (position == len(commands) - 1) != is_apply:
            raise ValueError("preflight must be first and application last")
        if is_apply or is_preflight:
            try:
                payload = json.loads(command.get("stdin", ""))
                objects = _objects(payload["items"])
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError("invalid application payload") from exc
            if payload.get("kind") != "List" or payload.get("apiVersion") != "v1":
                raise ValueError("invalid application envelope")
            if any(obj["metadata"]["namespace"] != namespace for obj in objects):
                raise ValueError("payload is outside the disposable lab namespace")
            if relevant_projection(objects) != clean.get("desired_projection"):
                raise ValueError("payload and desired projection do not match")
        elif command.get("stdin") is not None:
            raise ValueError("delete operations do not accept stdin")
    if not execute:
        return {"executed": False, "status": "DRY_RUN", "plan_sha256": expected_hash,
                "commands": clean["commands"], "roundtrip_verified": False}
    if shutil.which("kubectl") is None:
        raise RuntimeError("kubectl is unavailable; no commands were executed")
    outcomes = []
    for command in clean["commands"]:
        try:
            completed = subprocess.run(command["argv"], input=command.get("stdin"), text=True,
                                       capture_output=True, timeout=timeout + 5, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("kubectl operation timed out; inspect lab and execute rollback plan") from exc
        record = {"argv": command["argv"], "returncode": completed.returncode,
                  "stdout": completed.stdout, "stderr": completed.stderr}
        outcomes.append(record)
        if completed.returncode:
            return {"executed": True, "status": "FAILED", "outcomes": outcomes,
                    "roundtrip_verified": False, "rollback_required": True}
    return {"executed": True, "status": "APPLIED", "outcomes": outcomes,
            "roundtrip_verified": False, "rollback_required": False}


def read_live_manifests(expected: Sequence[Mapping[str, Any]], lab: Mapping[str, Any], *,
                        execute: bool = False) -> dict[str, Any]:
    """Fetch exactly the declared non-Secret resources and compare projections.

    Other objects in the namespace are outside this check. A real security study
    must inventory additional applicable policies/RBAC independently; a policy
    added elsewhere can change behavior without changing the declared objects.
    """
    objects = _objects(expected)
    context, namespace, timeout = _lab_config(lab)
    if any(o["metadata"]["namespace"] != namespace for o in objects):
        raise ValueError("all expected objects must belong to the lab namespace")
    commands = [["kubectl", "--context", context, "--namespace", namespace,
                 "--request-timeout", f"{timeout}s", "get", obj["kind"],
                 obj["metadata"]["name"], "-o", "json"] for obj in objects]
    if not execute:
        return {"executed": False, "commands": commands, "verified": False,
                "scope": "exact declared resources only"}
    if shutil.which("kubectl") is None:
        raise RuntimeError("kubectl is unavailable; no commands were executed")
    live = []
    for command in commands:
        try:
            reply = subprocess.run(command, stdin=subprocess.DEVNULL, text=True,
                                   capture_output=True, timeout=timeout + 5, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("live-state read timed out") from exc
        if reply.returncode:
            return {"executed": True, "verified": False, "reason": "LIVE_READ_FAILED",
                    "stderr": reply.stderr, "scope": "exact declared resources only"}
        try:
            obj = json.loads(reply.stdout)
            _objects([obj])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid live-state response") from exc
        live.append(obj)
    return {"executed": True, **verify_roundtrip(objects, live),
            "live": live, "object_scope": "exact declared resources only"}
