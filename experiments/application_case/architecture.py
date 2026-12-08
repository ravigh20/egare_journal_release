"""Graph transformations and an executable renderer for the ledger laboratory."""
from __future__ import annotations

import difflib
import json
from pathlib import Path

from egare.models import ArchitectureGraph, ArchitectureNode, ArchitectureEdge
from egare_empirical.models import content_hash

POLICY = {"issuer": "lab", "currency": "USD", "minimum": 1, "maximum": 100}
VARIANTS = {
    "auth": {"auth": "owner", "replicas": 1, "layout": "duplicated"},
    "strict": {"auth": "strict", "replicas": 1, "layout": "duplicated"},
    "replicated": {"auth": "none", "replicas": 2, "layout": "duplicated"},
    "modular": {"auth": "none", "replicas": 1, "layout": "central"},
    "combined": {"auth": "owner", "replicas": 2, "layout": "central"},
}


def baseline_graph(source_digest: str) -> ArchitectureGraph:
    return ArchitectureGraph(
        architecture_id="ledger-laboratory-v1", name="Local ledger laboratory",
        provider="local", source_type="executable-laboratory",
        source_provenance={"source_digest": source_digest},
        nodes=[
            ArchitectureNode(id="gateway", name="Gateway", type="service", owner="laboratory",
                             protocol="HTTP loopback only"),
            ArchitectureNode(id="worker", name="Ledger worker", type="service", replicas=1,
                             owner="laboratory", readiness_probe=False, auth_mode="none"),
            ArchitectureNode(id="ledger", name="SQLite ledger", type="datastore", durable_storage=True,
                             owner="laboratory"),
            ArchitectureNode(id="policy", name="Policy modules", type="configuration",
                             module_layout="duplicated", owner="laboratory"),
        ],
        edges=[ArchitectureEdge(id="gw-worker", source="gateway", target="worker"),
               ArchitectureEdge(id="worker-ledger", source="worker", target="ledger"),
               ArchitectureEdge(id="gw-policy", source="gateway", target="policy"),
               ArchitectureEdge(id="worker-policy", source="worker", target="policy")],
        assumptions=["Loopback laboratory only", "Deliberately permissive baseline",
                     "SQLite host failure is common to all worker replicas"],
    )


def transform(source: ArchitectureGraph, candidate_id: str) -> ArchitectureGraph:
    variant = VARIANTS[candidate_id]
    graph = source.model_copy(deep=True)
    by_id = {n.id: n for n in graph.nodes}
    by_id["worker"].auth_mode = variant["auth"]
    by_id["worker"].replicas = variant["replicas"]
    by_id["policy"].module_layout = variant["layout"]
    graph.transformation_history = [f"auth={variant['auth']}", f"replicas={variant['replicas']}",
                                    f"policy-layout={variant['layout']}"]
    return graph


def graph_runtime(graph: ArchitectureGraph) -> dict:
    nodes = {n.id: n for n in graph.nodes}
    return {"auth": nodes["worker"].auth_mode, "replicas": nodes["worker"].replicas,
            "layout": nodes["policy"].module_layout, "graph_hash": graph.semantic_hash()}


def render(graph: ArchitectureGraph, destination: Path) -> dict:
    """Render only explicit graph properties; never consult an outcome score."""
    destination.mkdir(parents=True, exist_ok=True)
    config = graph_runtime(graph)
    (destination / "runtime.json").write_text(json.dumps(config, indent=2) + "\n")
    if config["layout"] == "central":
        (destination / "shared_policy.py").write_text("POLICY = " + repr(POLICY) + "\n")
        module = "from shared_policy import POLICY\ndef policy():\n    return dict(POLICY)\n"
    else:
        module = "POLICY = " + repr(POLICY) + "\ndef policy():\n    return dict(POLICY)\n"
    for component in ("gateway", "worker", "client"):
        (destination / f"{component}_policy.py").write_text(module)
    return config


def snapshot_tree(directory: Path) -> dict[str, str]:
    return {p.name: p.read_text() for p in sorted(directory.glob("*.py"))}


def executable_diff(baseline: Path, candidate: Path) -> str:
    before = {p.name: p.read_text() for p in baseline.iterdir() if p.is_file()}
    after = {p.name: p.read_text() for p in candidate.iterdir() if p.is_file()}
    chunks = []
    for name in sorted(set(before) | set(after)):
        chunks.extend(difflib.unified_diff(before.get(name, "").splitlines(True),
                                          after.get(name, "").splitlines(True),
                                          fromfile="baseline/" + name, tofile="candidate/" + name))
    return "".join(chunks)
