"""Reconstruct paired effects from primitive records and compare four budget-aware acquisition policies."""
import argparse
from collections import Counter
import gzip
import json
import math
from pathlib import Path
import statistics

from egare_empirical.certification import CertificationState
from egare_empirical.models import content_hash, file_hash
from .attest import contract_binding
from .measure import CIDS, HERE, PROTO, ROOT, compact, draw, save, stream
from experiments.application_case.architecture import POLICY
from .tasks import TASKS


def readrows(path):
    with gzip.open(path,"rt",encoding="utf8") as source:
        for line in source:
            yield json.loads(line)


def verify_transfer(raw):
    before,after=raw["before"],raw["after"]
    amount=raw["amount"]
    # Each observation performs a fresh reset. Verify it directly in the pre-state.
    if before!={"balances":{"alice":1000,"bob":100},"transfers":[]}:
        raise ValueError("Unexpected initial ledger state.")
    if raw["empty_credential"]:
        value=int(raw["status"]==403 and after==before)
    else:
        balances={"alice":1000-amount,"bob":100+amount}
        value=int(raw["status"]==200 and after["balances"]==balances
                  and after["transfers"]==[[raw["id"],"alice","bob",amount]])
    if value!=raw["score"]:
        raise ValueError("Mismatch between ledger snapshots and recorded outcome.")
    return value


def verify_arm(raw,task):
    edit=raw["edit"]
    expected=dict(POLICY,**{task:TASKS[task]})
    changes=sorted(n for n in edit["before_hashes"] if edit["before_hashes"][n]!=edit["after_hashes"].get(n))
    executed=all(edit["executed_policy_values"][component]==expected for component in ("gateway","worker","client"))
    passed=edit["contract_passed"] and executed
    score=(1-len(changes)/3) if passed else 0.
    if changes!=sorted(edit["changed_files"]) or score!=edit["score"] or edit["expected"]!=expected:
        raise ValueError("Mismatch in edit or executable component contract.")
    return [verify_transfer(raw["security"]),verify_transfer(raw["availability"]),score]


def vector(row,cid):
    baseline,candidate=[verify_arm(row["arms"][c],row["case"]["task"]) for c in ("baseline",cid)]
    return [y-x for x,y in zip(baseline,candidate)]


def verify_matrix(record):
    keys=set()
    values=[]
    for c in record["cells"]:
        item=c["transfer"]
        key=(c["cid"],c["legacy"],item["amount"])
        if key in keys: raise ValueError("Duplicate compatibility matrix cell.")
        keys.add(key)
        values.append(verify_transfer(item))
    if keys!={(cid,k,a) for cid in PROTO["required_by"] for k in (True,False) for a in range(1,101)}:
        raise ValueError("Incomplete compatibility matrix.")
    if all(values)!=record["passed"]: raise ValueError("Incorrect matrix sign-off.")
    return record["passed"]


def make_design(charges,ctx,definition,cap):
    return {"context_hash":ctx,"alpha":PROTO["alpha"],"batch_size":PROTO["batch_size"],"n0":PROTO["n0"],
            "bounds":PROTO["bounds"],"noninferiority":[PROTO["delta"]]*3,"gain":[PROTO["gamma"]]*3,
            "data_origin":"measured","budget":cap*min(charges["candidate_seconds"].values()),
            "atoms":[{"atom_id":"release_matrix","definition":definition,"context_hash":ctx,"cost":charges["gate_seconds"]}],
            "candidates":[{"candidate_id":cid,"context_hash":ctx,"graph_hash":charges["graphs"][cid],
               "required_atoms":["release_matrix"] if cid in PROTO["required_by"] else [],
               "measurement_cost":charges["candidate_seconds"][cid],"execution_verified":True} for cid in CIDS]}


def session(design,strategy,blocks,paths,attestation,digest,blockid):
    state=CertificationState(design)
    trace=[]
    first_front=None
    gate_step=None
    actual=0.
    while (action:=state.choose_action(strategy)) is not None:
        if action["kind"]=="probe":
            state.observe_probe("release_matrix",attestation["evidence"]["passed"],digest,
                                attestation["context_hash"],binding_hash=attestation["binding_hash"])
            actual+=attestation["evidence"]["wall"]
            gate_step=len(trace)+1
        else:
            cid=action["candidate_id"]
            lo=state.counts[cid]
            selected=blocks[cid][lo:lo+action["count"]]
            if len(selected)!=action["count"]: raise ValueError("Recorded stream exhausted.")
            source_record={"corpus_sha256":paths[cid],"candidate":cid,"offset":lo,"count":len(selected),
                           "rows_sha256":content_hash([x[0] for x in selected])}
            state.observe(cid,[r[0] for r in selected],content_hash(source_record),design["context_hash"],
                          state.candidates[cid]["graph_hash"])
            actual+=sum(r[1] for r in selected)
        frontier=state._snapshot()["certified_front"]
        if first_front is None and frontier:
            first_front={"step":len(trace)+1,"charged":state.spent,"members":frontier}
        trace.append({"action":action["key"],"charged":state.spent,"corpus_work_seconds":actual,
                      "certified_front":frontier,"count":action.get("count",0),"offset":action.get("sample_start")})
    report=state.report()
    return {"block":blockid,"policy":strategy,"cap":design["budget"],"charged":state.spent,
            "archived_task_seconds":actual,"cost_to_certificate_restricted":first_front["charged"] if first_front else design["budget"],
            "first_front":first_front,"first_action":trace[0]["action"] if trace else None,
            "gate_step":gate_step,"trace":trace,"report":report}


def wilson(loss,n):
    z=1.959963984540054
    p=loss/n
    den=1+z*z/n
    center=(p+z*z/(2*n))/den
    radius=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return [max(0.,center-radius),min(1.,center+radius)]


def run(out,dest):
    dest.mkdir(parents=True,exist_ok=True)
    freeze=json.loads((out/"frozen.json").read_text())
    assert PROTO==freeze["study"]
    files=json.loads((out/"collection.json").read_text())["measured_source_sha256"]
    for name,sha in files.items():
        if file_hash(out/name)!=sha: raise ValueError(f"Changed observation file: {name}")
    charges=json.loads((out/"charges.json").read_text())
    ctx,definition,binding=contract_binding(out)
    path=out/"attested-contract.jsonl.gz"
    attestation=next(readrows(path))
    if (attestation["context_hash"],attestation["definition"],attestation["binding_hash"])!=(ctx,definition,binding):
        raise ValueError("Stale, unbound or mismatched release contract.")
    verify_matrix(attestation["evidence"])
    for sweep in readrows(out/"calibration-contracts.jsonl.gz"):verify_matrix(sweep)
    verify_matrix(next(readrows(out/"release-contract.jsonl.gz")))
    cal={cid:[] for cid in CIDS}
    for row in readrows(out/"calibration-trials.jsonl.gz"):
        vector(row,row["candidate"])
        cal[row["candidate"]].append(row["wall"])
    for cid,r in cal.items():
        assert len(r)==PROTO["calibration_vectors_per_candidate"] and statistics.median(r)==charges["candidate_seconds"][cid]
    assert statistics.median(r["wall"] for r in readrows(out/"calibration-contracts.jsonl.gz"))==charges["gate_seconds"]
    all_sessions=[]
    sensitivity={share:[] for share in PROTO["sensitivity_legacy_shares"]}
    for blockid in PROTO["blocks"]:
        blocks={}
        hashes={}
        for cid in CIDS:
            p=out/f"study-{blockid}-{cid}.jsonl.gz"
            rng=stream("study",blockid,cid)
            paired=[]
            for idx,row in enumerate(readrows(p)):
                assert row["case"]==draw(rng,PROTO["study_legacy_share"],idx)
                assert row["order"]==([cid,"baseline"] if idx%2 else ["baseline",cid])
                paired.append((vector(row,cid),row["wall"]))
            assert len(paired)==PROTO["vectors_per_candidate_per_block"]
            blocks[cid]=paired
            hashes[cid]=files[p.name]
        for share,rows in sensitivity.items():
            losses=[]
            rng=stream(f"sensitivity-{share:.2f}",blockid,"strict")
            for idx,row in enumerate(readrows(out/f"sensitivity-{blockid}-{share:.2f}.jsonl.gz")):
                assert row["case"]==draw(rng,share,idx)
                losses.append(verify_transfer(row["arms"]["strict"])-verify_transfer(row["arms"]["baseline"]))
            assert len(losses)==PROTO["sensitivity_trials_per_mix_per_block"]
            rows.append(losses)
        for cap in PROTO["cap_multipliers"]:
            design=make_design(charges,ctx,definition,cap)
            for strategy in PROTO["policies"]:
                s=session(design,strategy,blocks,hashes,attestation,file_hash(path),blockid)
                s["cap_units"]=cap
                all_sessions.append(s)
    compact(dest/"sessions.jsonl.gz",all_sessions)
    estimates=[]
    for share,per_block in sensitivity.items():
        diffs=[v for group in per_block for v in group]
        loss_count=diffs.count(-1)
        interval=wilson(loss_count,len(diffs)) if set(diffs)<={-1,0} else None
        estimates.append({"legacy_share":share,"vectors":len(diffs),"empirical_effect":statistics.mean(diffs),"loss_observations":loss_count,
                          "observed_differences":dict(Counter(diffs)),"block_mean_effects":[statistics.mean(g) for g in per_block],
                          "effect_interval":[-interval[1],-interval[0]] if interval else None,"ideal_response_model":-.5*share})
    groups=[]
    for cap in PROTO["cap_multipliers"]:
        for policy in PROTO["policies"]:
            s=[r for r in all_sessions if (r["cap_units"],r["policy"])==(cap,policy)]
            groups.append({"cap_units":cap,"cap_seconds":s[0]["cap"],"policy":policy,"blocks":len(s),
               "blocks_with_certified_front":sum(r["first_front"] is not None for r in s),
               "mean_restricted_first_front_cost":statistics.mean(r["cost_to_certificate_restricted"] for r in s),
               "mean_unresolved":statistics.mean(len(r["report"]["unresolved"]) for r in s),
               "mean_charged":statistics.mean(r["charged"] for r in s),
               "mean_realized_seconds":statistics.mean(r["archived_task_seconds"] for r in s),
               "first_actions":dict(Counter(r["first_action"] for r in s)),
               "gate_action_positions":dict(Counter(str(r["gate_step"]) for r in s))})
    import egare_empirical.certification as cert
    save(dest/"summary.json",{"scope":PROTO["independent_unit"],"source_sha256":{x.name:file_hash(x) for x in [Path(__file__),Path(cert.__file__),HERE/"protocol.json"]},
         "study_vectors":len(PROTO["blocks"])*len(CIDS)*PROTO["vectors_per_candidate_per_block"],
         "sensitivity":estimates,"sessions":len(all_sessions),"groups":groups,"calibration":charges,
         "attested_contract_sha256":file_hash(path),"release_contract_actual_seconds":attestation["evidence"]["wall"],
         "all_observations_recomputed":True})
    for r in groups: print(r)
    print(estimates)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("analysis",type=Path)
    args=parser.parse_args()
    run(args.source,args.analysis)
