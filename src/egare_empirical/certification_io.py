"""Verified-file replay for the research certification scheduler.

No subprocess or deployment command is executed. Each event references an
archived JSON payload beneath an explicit root and binds its exact bytes.
The final report includes the next requested action, not an automatic run.
"""
from __future__ import annotations

from pathlib import Path

from .certification import CertificationState
from .models import file_hash, read_json, require_sha256


def replay_certification(design: dict, events: list[dict], raw_root: str | Path,
                         strategy: str = "egare_cert", *, state_factory=CertificationState) -> dict:
    state = state_factory(design)
    root = Path(raw_root).resolve()
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError("each event must be an object")
        rel = event.get("raw_path")
        if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
            raise ValueError("event raw_path must be relative to raw_root")
        path = (root / rel).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("raw artifact is absent or outside raw_root")
        expected = require_sha256(event.get("sha256"), "event.sha256")
        if file_hash(path) != expected:
            raise ValueError("raw artifact digest mismatch")
        payload = read_json(path)
        if not isinstance(payload, dict) or payload.get("data_origin") != design.get("data_origin", "unspecified"):
            raise ValueError("raw payload must retain the session data origin")
        if payload.get("kind") == "probe":
            binding = require_sha256(payload.get("binding_hash"), "probe binding_hash")
            state.observe_probe(payload["atom_id"], payload.get("value"), expected,
                                payload["context_hash"], status=payload.get("status", "observed"),
                                binding_hash=binding)
        elif payload.get("kind") == "sample":
            cid = payload["candidate_id"]
            if payload.get("sample_start") != state.counts.get(cid):
                raise ValueError("observation stream is duplicated or out of order")
            state.observe(cid, payload["rows"], expected,
                          payload["context_hash"], payload["graph_hash"])
        else:
            raise ValueError(f"unknown event kind at event {index}")
    report = state.report()
    return {"report": report, "next_action": state.choose_action(strategy),
            "replayed_events": len(events), "trace": state.events,
            "interpretation": "Finite-context research decision certificates; no action executed by replay."}
