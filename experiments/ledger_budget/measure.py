"""Execute a defensive release-contract and paired workload on a loopback ledger."""
import argparse
import concurrent.futures
import contextlib
import gzip
import hashlib
import json
from pathlib import Path
import random
import statistics
import tempfile
import time

from egare_empirical.models import content_hash, file_hash
from experiments.application_case.architecture import baseline_graph, render, transform
from experiments.application_case.oracles import correct_transfer, ledger_snapshot, unauthorized_blocked
from .tasks import TASKS, change_task, transfer_body
from experiments.application_case.service import LedgerService, mint_token, request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROTO = json.loads((HERE / "protocol.json").read_text())
CIDS = PROTO["candidates"]


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def stream(phase, block, cid):
    key = hashlib.sha256(f"{phase}:{block}:{cid}".encode()).digest()
    return random.Random(int.from_bytes(key[:8], "big"))


def draw(rng, legacy_share, index):
    u = rng.random()
    return {"index": index, "fault": "none" if u < .5 else "primary" if u < .9 else "common",
            "legacy": rng.random() < legacy_share, "amount": rng.randint(1,100),
            "task": rng.choice(list(TASKS))}


@contextlib.contextmanager
def laboratory():
    services = {}
    with tempfile.TemporaryDirectory() as out:
        root = Path(out)
        source = baseline_graph(file_hash(HERE / "protocol.json"))
        try:
            for cid in ["baseline", *CIDS]:
                graph = source if cid == "baseline" else transform(source, cid)
                artifact = root / "builds" / cid
                render(graph, artifact)
                services[cid] = LedgerService(artifact, root / "db" / cid)
            changes = root / "changes"
            changes.mkdir()
            yield services, changes
        finally:
            for service in services.values():
                service.close()


def transfer(service, case, *, empty=False):
    service.reset()
    service.fault = "none" if empty else case["fault"]
    key = ("empty-" if empty else "transfer-") + str(case["index"])
    amount = case["amount"]
    body = transfer_body(key, amount, token="" if empty else mint_token("alice", legacy=case["legacy"]))
    before = ledger_snapshot(service.db_path)
    status, response = request(service.gateway, body)
    after = ledger_snapshot(service.db_path)
    if empty:
        score = unauthorized_blocked(status, before, after)
    else:
        score = correct_transfer(status, before, after, key, amount)
    return {"id":key, "amount":amount, "empty_credential":empty, "before":before, "after":after,
            "status":status, "response":response, "score":int(score)}


def arm(service, case, changes):
    security = transfer(service, case, empty=True)
    availability = transfer(service, case)
    edit = change_task(service.artifact, case["task"], changes)
    return {"security":security,"availability":availability,"edit":edit}


def trial(services, cid, case, changes, *, only_availability=False):
    order = [cid, "baseline"] if case["index"] % 2 else ["baseline", cid]
    started = time.perf_counter()
    arms = {}
    for name in order:
        arms[name] = transfer(services[name], case) if only_availability else arm(services[name],case,changes)
    end = time.perf_counter()
    return {"case":case, "arms":arms, "order":order, "wall":end-started}


def contract(services):
    cells = []
    started = time.perf_counter()
    for cid in PROTO["required_by"]:
        for is_legacy in (False,True):
            for amount in range(1,101):
                case = {"fault":"none", "legacy":is_legacy, "amount":amount, "index":len(cells)}
                cells.append({"cid":cid,"legacy":is_legacy,"transfer":transfer(services[cid],case)})
    return {"wall":time.perf_counter()-started,"cells":cells,"passed":all(c["transfer"]["score"] for c in cells)}


def compact(path, rows):
    with gzip.open(path,"wt",compresslevel=3,encoding="utf8") as out:
        for row in rows:
            out.write(json.dumps(row,separators=(",",":"))+"\n")


def calibrate(out):
    with laboratory() as (services,changes):
        trials = {}
        hashes = {}
        for cid in CIDS:
            rng=stream("calibration",0,cid)
            trials[cid]=[trial(services,cid,draw(rng,.10,i),changes) for i in range(PROTO["calibration_vectors_per_candidate"])]
            hashes[cid]=json.loads((services[cid].artifact/"runtime.json").read_text())["graph_hash"]
        sweeps=[contract(services) for _ in range(PROTO["calibration_contract_runs"])]
        costs={"candidate_seconds":{cid:statistics.median(x["wall"] for x in rows) for cid,rows in trials.items()},
               "gate_seconds":statistics.median(s["wall"] for s in sweeps),"graphs":hashes}
        compact(out/"calibration-trials.jsonl.gz",({"candidate":cid,**row} for cid,rows in trials.items() for row in rows))
        compact(out/"calibration-contracts.jsonl.gz",sweeps)
        save(out/"charges.json",costs)
        evidence=contract(services)
        compact(out/"release-contract.jsonl.gz",[evidence])
        return costs


def block(out,number):
    out=Path(out)
    with laboratory() as (services,changes):
        for cid in CIDS:
            rng=stream("study",number,cid)
            rows=(trial(services,cid,draw(rng,.10,i),changes) for i in range(PROTO["vectors_per_candidate_per_block"]))
            compact(out/f"study-{number}-{cid}.jsonl.gz",rows)
        for share in PROTO["sensitivity_legacy_shares"]:
            rng=stream(f"sensitivity-{share:.2f}",number,"strict")
            rows=(trial(services,"strict",draw(rng,share,i),changes,only_availability=True)
                  for i in range(PROTO["sensitivity_trials_per_mix_per_block"]))
            compact(out/f"sensitivity-{number}-{share:.2f}.jsonl.gz",rows)
    return number


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--workers",type=int,default=3)
    args=parser.parse_args()
    out=args.destination.resolve()
    out.mkdir(parents=True,exist_ok=True)
    if (out/"frozen.json").exists(): raise SystemExit("Choose a new directory for an independent measurement run.")
    sources=[HERE/"protocol.json",HERE/"measure.py",HERE/"tasks.py"]+[p for p in sorted((ROOT/"experiments/application_case").glob("*.py")) if p.name in {"run_case.py","service.py","oracles.py","architecture.py"}]
    save(out/"frozen.json",{"study":PROTO,"files":{str(p.relative_to(ROOT)):file_hash(p) for p in sources},
         "unix_time_before_calibration":time.time(),"workers":args.workers})
    started=time.perf_counter()
    charges=calibrate(out)
    print("Frozen calibration charges:",charges,flush=True)
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(block,str(out),block_id) for block_id in PROTO["blocks"]]
        for future in concurrent.futures.as_completed(futures):
            print("Recorded independent block",future.result(),flush=True)
    save(out/"collection.json",{"elapsed_wall_seconds":time.perf_counter()-started,
         "measured_source_sha256":{p.name:file_hash(p) for p in sorted(out.glob("*.gz"))}})
    print("Collection complete",flush=True)


if __name__=="__main__":main()
