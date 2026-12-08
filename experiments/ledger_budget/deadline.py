"""Freeze, collect and evaluate a freshly seeded diagnostic deadline chosen after the first ledger study."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import shutil
import statistics
import time

from egare_empirical.models import file_hash
from .attest import contract_binding
from .evaluate import make_design, readrows, session, vector, verify_matrix
from .measure import CIDS, HERE, PROTO, compact, draw, laboratory, save, stream, trial

PLAN = json.loads((HERE / "deadline.json").read_text())


def collect_block(destination, block):
    with laboratory() as (services, changes):
        for cid in CIDS:
            rng = stream("deadline", block, cid)
            rows = (trial(services, cid, draw(rng, PLAN["legacy_share"], index), changes)
                    for index in range(PLAN["vectors_per_candidate_per_block"]))
            compact(destination / f"deadline-{block}-{cid}.jsonl.gz", rows)
    return block


def collect(source, destination, workers):
    if (destination / "frozen.json").exists():
        raise ValueError("Choose a new directory for the follow-on measurements.")
    destination.mkdir(parents=True, exist_ok=True)
    charges = json.loads((source / "charges.json").read_text())
    assert PLAN["vectors_per_candidate_per_block"] >= int(PLAN["cap_seconds"] /
        min(charges["candidate_seconds"].values()))
    assert set(PLAN["fresh_blocks"]).isdisjoint(PROTO["blocks"])
    contract_binding(source)
    freeze = {"analysis_plan": PLAN, "source_sha256": {p.name:file_hash(p) for p in [
        Path(__file__),HERE/"deadline.json",HERE/"measure.py",HERE/"evaluate.py"]},
        "original_summary_sha256": file_hash(source/"analysis/summary.json"),
        "ledger_freeze_sha256":file_hash(source/"frozen.json"),
        "calibration_sha256":file_hash(source/"charges.json"),
        "predicate_sha256":file_hash(source/"attested-contract.jsonl.gz"),
        "unix_time_before_fresh_observations":time.time(),"workers":workers}
    save(destination / "frozen.json", freeze)
    # Governance note: eligibility does not depend on any fresh outcomes.
    print("Protocol frozen before eight new measured blocks.",flush=True)
    started=time.perf_counter()
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(collect_block, destination, block) for block in PLAN["fresh_blocks"]]
        for future in concurrent.futures.as_completed(futures):
            print("Recorded deadline block",future.result(),flush=True)
    save(destination/"collection.json",{"elapsed_seconds":time.perf_counter()-started,
         "files_sha256":{p.name:file_hash(p) for p in sorted(destination.glob("deadline-*.gz"))}})


def analyze(source,destination):
    frozen = json.loads((destination/"frozen.json").read_text())
    assert frozen["analysis_plan"] == PLAN
    for p in (Path(__file__),HERE/"deadline.json",HERE/"measure.py",HERE/"evaluate.py"):
        assert file_hash(p)==frozen["source_sha256"][p.name]
    for p,key in [(source/"charges.json","calibration_sha256"),(source/"attested-contract.jsonl.gz","predicate_sha256"),
                  (source/"frozen.json","ledger_freeze_sha256")]:
        assert file_hash(p)==frozen[key]
    hashes=json.loads((destination/"collection.json").read_text())["files_sha256"]
    att=next(readrows(source/"attested-contract.jsonl.gz"))
    ctx,definition,binding=contract_binding(source)
    assert (ctx,binding,definition)==(att["context_hash"],att["binding_hash"],att["definition"])
    verify_matrix(att["evidence"])
    charges=json.loads((source/"charges.json").read_text())
    design=make_design(charges,ctx,definition,1)
    design["budget"]=PLAN["cap_seconds"]
    records=[]
    for blockid in PLAN["fresh_blocks"]:
        blocks={}
        file_ids={}
        for cid in CIDS:
            p=destination/f"deadline-{blockid}-{cid}.jsonl.gz"
            file_ids[cid]=file_hash(p)
            assert file_ids[cid]==hashes[p.name]
            rng=stream("deadline",blockid,cid)
            parsed=[]
            for index,row in enumerate(readrows(p)):
                assert row["case"]==draw(rng,PLAN["legacy_share"],index)
                assert row["order"]==([cid,"baseline"] if index%2 else ["baseline",cid])
                parsed.append((vector(row,cid),row["wall"]))
            assert len(parsed)==PLAN["vectors_per_candidate_per_block"]
            blocks[cid]=parsed
        for policy in PLAN["policies"]:
            records.append(session(design,policy,blocks,file_ids,att,frozen["predicate_sha256"],blockid))
    compact(destination/"sessions.jsonl.gz",records)
    rows=[]
    for policy in PLAN["policies"]:
        runs=[r for r in records if r["policy"]==policy]
        rows.append({"policy":policy,"n":len(runs),"successes":sum(r["first_front"] is not None for r in runs),
                     "certified_members":sorted({cid for r in runs for cid in r["report"]["certified_front"]}),
                     "mean_capped_first_front":statistics.mean(r["cost_to_certificate_restricted"] for r in runs),
                     "mean_charged":statistics.mean(r["charged"] for r in runs),
                     "mean_recorded_work":statistics.mean(r["archived_task_seconds"] for r in runs)})
    from egare_empirical import certification
    save(destination/"summary.json",{"scope":PLAN["interpretation"],"primary_endpoint":PLAN["primary_endpoint"],
          "recorded_new_pairs":len(PLAN["fresh_blocks"])*len(CIDS)*PLAN["vectors_per_candidate_per_block"],
          "source_sha256":file_hash(Path(certification.__file__)),"traces":len(records),
          "cap_seconds":PLAN["cap_seconds"],"calibration":charges,"results":rows})
    print(rows,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["collect","analyze"])
    parser.add_argument("original",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--workers",type=int,default=4)
    a=parser.parse_args()
    if a.phase=="collect":
        collect(a.original,a.destination,a.workers)
    else:
        analyze(a.original,a.destination)
