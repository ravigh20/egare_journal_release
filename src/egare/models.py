from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EpistemicState(str, Enum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    ASSUMED = "assumed"
    UNKNOWN = "unknown"
    CONFLICTING = "conflicting"


class RuleStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARNING = "WARNING"
    INDETERMINATE = "INDETERMINATE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class EvidenceFact(BaseModel):
    model_config = ConfigDict(extra="allow")

    subject: str
    predicate: str
    object: Any
    epistemic_state: EpistemicState
    source: str
    locator: str | None = None
    derivation: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    valid_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ArchitectureNode(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    type: str
    subtype: str | None = None
    provider: str | None = None
    kind: str | None = None
    namespace: str = "default"
    criticality: str = "unknown"
    data_classification: str = "unknown"
    public_exposure: Literal["observed", "potential", "none", "unknown"] = "unknown"
    replicas: int | None = None
    owner: str | None = None
    service_account: str | None = None
    workload_identity: bool | None = None
    readiness_probe: bool | None = None
    liveness_probe: bool | None = None
    startup_probe: bool | None = None
    health_check: bool | None = None
    run_as_non_root: bool | None = None
    allow_privilege_escalation: bool | None = None
    read_only_root_fs: bool | None = None
    drops_all_capabilities: bool | None = None
    resource_requests: bool | None = None
    resource_limits: bool | None = None
    topology_spread: bool | None = None
    pod_disruption_budget: bool | None = None
    autoscaling: bool | None = None
    network_policy: bool | None = None
    durable_storage: bool | None = None
    image_immutable: bool | None = None
    image_mutable: bool | None = None
    plaintext_secret: bool = False
    static_credential: bool = False
    uses_secret_reference: bool = False
    logging: bool | None = None
    metrics: bool | None = None
    tracing: bool | None = None
    technology: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    images: list[str] = Field(default_factory=list)
    config_refs: list[str] = Field(default_factory=list)
    secret_refs: list[str] = Field(default_factory=list)
    facts: list[EvidenceFact] = Field(default_factory=list)
    source_provenance: dict[str, Any] = Field(default_factory=dict)
    metadata_completeness: float = Field(default=0.0, ge=0.0, le=1.0)


class ArchitectureEdge(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    source: str
    target: str
    type: str = "calls"
    protocol: str | None = None
    port: int | None = None
    synchronous: bool | None = None
    encrypted: bool | None = None
    authenticated: bool | None = None
    timeout_configured: bool | None = None
    retry_enabled: bool | None = None
    circuit_breaker_enabled: bool | None = None
    trust_boundary_crossing: bool | None = None
    data_classification: str = "unknown"
    facts: list[EvidenceFact] = Field(default_factory=list)
    source_provenance: dict[str, Any] = Field(default_factory=dict)


class ArchitectureGraph(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str = "1.0"
    architecture_id: str
    name: str
    provider: str
    source_type: str
    source_provenance: dict[str, Any]
    nodes: list[ArchitectureNode]
    edges: list[ArchitectureEdge]
    requirements: dict[str, Any] = Field(default_factory=dict)
    artifact_inventory: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    transformation_history: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_graph(self) -> "ArchitectureGraph":
        ids = [n.id for n in self.nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate node IDs")
        edge_ids = [e.id for e in self.edges]
        if len(edge_ids) != len(set(edge_ids)):
            raise ValueError("duplicate edge IDs")
        idset = set(ids)
        for edge in self.edges:
            if edge.source not in idset or edge.target not in idset:
                raise ValueError(f"invalid edge endpoints: {edge.id}")
        return self

    def semantic_payload(self) -> dict[str, Any]:
        # Exclude source path/retrieval noise and evidence timestamps from the semantic hash.
        nodes = []
        for node in sorted(self.nodes, key=lambda n: n.id):
            d = node.model_dump(mode="json")
            d.pop("source_provenance", None)
            for fact in d.get("facts", []):
                fact.pop("valid_at", None)
                fact.pop("source", None)
                fact.pop("locator", None)
            nodes.append(d)
        edges = []
        for edge in sorted(self.edges, key=lambda e: e.id):
            d = edge.model_dump(mode="json")
            d.pop("source_provenance", None)
            for fact in d.get("facts", []):
                fact.pop("valid_at", None)
                fact.pop("source", None)
                fact.pop("locator", None)
            edges.append(d)
        return {
            "schema_version": self.schema_version,
            "architecture_id": self.architecture_id,
            "provider": self.provider,
            "nodes": nodes,
            "edges": edges,
            "requirements": self.requirements,
            "transformation_history": self.transformation_history,
        }

    def semantic_hash(self) -> str:
        payload = json.dumps(self.semantic_payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RuleResult(BaseModel):
    rule_id: str
    title: str
    quality: Literal["security", "availability", "maintainability"]
    severity: str
    status: RuleStatus
    summary: str
    affected_nodes: list[str] = Field(default_factory=list)
    affected_edges: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class QualityResult(BaseModel):
    score: float
    evidence_coverage: float
    pass_count: int
    fail_count: int
    warning_count: int
    indeterminate_count: int
    not_applicable_count: int


class EvaluationResult(BaseModel):
    architecture_id: str
    architecture_hash: str
    rule_set_version: str
    results: list[RuleResult]
    qualities: dict[str, QualityResult]
    raw_metrics: dict[str, Any]
    graph_analytics: dict[str, Any]
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
