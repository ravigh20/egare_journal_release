"""Post-study raw-prefix replay and author-reference check; not new trials."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import numpy as np

from experiments.archived_certification import reader_for
from egare_empirical.models import content_hash, file_hash
from .ege_sr import ege_sr
from .validate_reference import FixedStreams, compare_case, reference_function


def audit(output, reference):
    output = Path(output)
    namespace, filename, line, provenance = reference_function(reference)
    raw_cache = {}
    counts = {"sessions_replayed": 0, "raw_files_verified": 0,
              "events_replayed": 0, "reports_matched": 0,
              "study_EGE_reference_matches": 0}
    started = time.perf_counter()
    for path in sorted((output / "runs").glob("*.json")):
        saved = json.loads(path.read_text())
        raw = saved["raw_stream"]
        if raw["path"] not in raw_cache:
            raw_path = output / raw["path"]
            if file_hash(raw_path) != raw["sha256"]:
                raise AssertionError("raw stream bytes changed")
            with np.load(raw_path) as source:
                raw_cache[raw["path"]] = (source["means"].copy(), source["bits"].copy(), raw["sha256"])
            counts["raw_files_verified"] += 1
        means, bits, raw_digest = raw_cache[raw["path"]]
        if raw_digest != raw["sha256"] or means.tolist() != saved["true_means"]:
            raise AssertionError("run references inconsistent raw stream/truth")
        if any(len(set(means[:, objective])) != len(means) for objective in range(means.shape[1])):
            raise AssertionError("true coordinate tie in the declared no-tie experiment")
        state = reader_for(saved["report"])(saved["design"])
        for step, event in enumerate(saved["acquisition_trace"], 1):
            cid = event["candidate_id"]
            arm = state.ids.index(cid)
            start, count = event["sample_start"], event["count"]
            if state.counts[cid] != start:
                raise AssertionError("non-prefix sample ordering")
            rows = (.1 + .9 * bits[arm, start:start + count].astype(float)).tolist()
            identity = {"stream_sha256": raw_digest, "arm": arm, "start": start, "count": count}
            if content_hash(identity) != event["raw_hash"] or content_hash(rows) != event["rows_hash"]:
                raise AssertionError("acquired vectors do not match archived raw prefix")
            state.observe(cid, rows, event["raw_hash"], state.context_hash, event["graph_hash"])
            if state.events[-1] != event:
                raise AssertionError("reconstructed trace event differs")
            snapshot = state._snapshot()
            checkpoint = {"cost": int(state.spent), "certified_front": snapshot["certified_front"],
                          "possible_front": snapshot["possible_front"],
                          "complete": not snapshot["unresolved"] and not snapshot["inconsistent"]}
            if checkpoint != saved["CS_checkpoints"][step]:
                raise AssertionError("replayed confidence checkpoint differs")
            counts["events_replayed"] += 1
        if state.report() != saved["report"]:
            raise AssertionError("final common-confidence report differs")
        counts["reports_matched"] += 1
        if saved["method"] == "ege_sr":
            rows = .1 + .9 * bits.astype(float)
            direct = ege_sr(len(means), means.shape[1], saved["budget"], FixedStreams(rows).acquire)
            if direct != saved["algorithm_result"]:
                raise AssertionError("saved EGE allocation changed by passive observation")
            compare_case(namespace, filename, line, rows, means, saved["budget"], path.name)
            counts["study_EGE_reference_matches"] += 1
        counts["sessions_replayed"] += 1
    if counts["sessions_replayed"] != 270 or counts["study_EGE_reference_matches"] != 90:
        raise AssertionError("incomplete frozen study")
    result = {"audit": "post-study verified raw-prefix replay and pinned author comparison",
              **counts, "all_matched": True, "reference": provenance,
              "elapsed_seconds": time.perf_counter() - started,
              "summary_sha256": file_hash(output / "summary.json"),
              "audit_source_sha256": file_hash(__file__),
              "interpretation": "Reuses the same study streams. This audit adds no independent empirical trials."}
    (output / "replay_audit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({**counts, "all_matched": True}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    args = parser.parse_args()
    audit(args.output, args.reference)
