"""Command line entry points for reproducible EGARE empirical studies."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .models import canonical_json, content_hash, read_json, read_jsonl, write_json


def _write_lines(path, rows):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text("".join(canonical_json(row)+"\n" for row in rows),encoding="utf-8")


def _read_contexts(path):
    if Path(path).suffix.lower() == ".json":
        rows=read_json(path)
        if not isinstance(rows,list):raise ValueError("context JSON must contain an array")
        return rows
    return read_jsonl(path)


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description="Evidence-bounded EGARE empirical extension")
    sub=parser.add_subparsers(dest="command",required=True)
    demo=sub.add_parser("demo",help="run the fully labelled synthetic reproducibility demonstration")
    demo.add_argument("--output",required=True)
    fit=sub.add_parser("calibrate",help="fit only source data with partition and provenance validation")
    for field in ["contract","study","contexts","observations","output"]:fit.add_argument("--"+field,required=True)
    fit.add_argument("--raw-root");fit.add_argument("--now")
    dec=sub.add_parser("decide",help="assess one bound candidate without consuming target outcomes")
    for field in ["contract","context","candidate","output"]:dec.add_argument("--"+field,required=True)
    for field in ["profile","policy","now"]:dec.add_argument("--"+field)
    dec.add_argument("--demonstration",action="store_true")
    front=sub.add_parser("front",help="compare only compatible, supported candidates")
    front.add_argument("--records",required=True);front.add_argument("--output",required=True)
    freeze=sub.add_parser("freeze",help="freeze declared files and architecture partitions")
    for field in ["study","root","output"]:freeze.add_argument("--"+field,required=True)
    freeze.add_argument("files",nargs="+")
    verify=sub.add_parser("verify-freeze")
    verify.add_argument("--manifest",required=True);verify.add_argument("--root",required=True)
    ev=sub.add_parser("evaluate-heldout",help="score frozen source predictions on unseen test families")
    for field in ["contract","study","contexts","observations","profile","predictions","freeze","root","output"]:ev.add_argument("--"+field,required=True)
    ev.add_argument("--raw-root");ev.add_argument("--now")
    plan=sub.add_parser("plan-deployment",help="render clone-only executable and rollback plans")
    for field in ["input","output"]:plan.add_argument("--"+field,required=True)
    exp=sub.add_parser("run-experiment",help="plan or execute an explicit bounded paired lab protocol")
    exp.add_argument("--spec",required=True);exp.add_argument("--output",required=True);exp.add_argument("--execute",action="store_true")
    imp=sub.add_parser("import-experiment",help="convert paired-run evidence into observation JSONL")
    for field in ["spec","summary","metadata","raw-root","output"]:imp.add_argument("--"+field,required=True)
    legacy=sub.add_parser("legacy-check",help="reevaluate the actual archived Bank of Anthos and C251 graphs")
    legacy.add_argument("--source",required=True);legacy.add_argument("--candidate",required=True);legacy.add_argument("--output",required=True)
    reg=sub.add_parser("verify-registry");reg.add_argument("--registry",required=True)
    cert=sub.add_parser("certification-replay",help="verify archived bounded events and report a partial certificate plus next action")
    for field in ["design","events","raw-root","output"]:cert.add_argument("--"+field,required=True)
    cert.add_argument("--strategy",default="egare_cert")
    args=parser.parse_args(argv)
    try:
        if args.command=="demo":
            from .demo import run_demo
            result=run_demo(args.output)
        elif args.command=="calibrate":
            from .pipeline import calibrate
            result=calibrate(read_jsonl(args.observations),read_json(args.contract),read_json(args.study),_read_contexts(args.contexts),raw_root=args.raw_root,now=args.now)
            write_json(args.output,result)
        elif args.command=="decide":
            from .decisions import decide
            result=decide(read_json(args.candidate),read_json(args.contract),read_json(args.context),read_json(args.profile) if args.profile else None,
                          policy=read_json(args.policy) if args.policy else None,now=args.now,demonstration=args.demonstration)
            write_json(args.output,result)
        elif args.command=="front":
            from .pareto import robust_front
            result=robust_front(read_jsonl(args.records));write_json(args.output,result)
        elif args.command=="freeze":
            from .partitions import freeze_manifest
            result=freeze_manifest(args.files,read_json(args.study)["partitions"],args.root);write_json(args.output,result)
        elif args.command=="verify-freeze":
            from .partitions import verify_freeze
            verify_freeze(read_json(args.manifest),args.root);result={"verified":True}
        elif args.command=="evaluate-heldout":
            result=_evaluate_heldout(args);write_json(args.output,result)
        elif args.command=="plan-deployment":
            from .deployment import transform_manifests,kubectl_plan
            inp=read_json(args.input);result=transform_manifests(inp["manifests"],inp["transformation"])
            if "lab" in inp:result={"transformation_plan":result,"kubectl_plan":kubectl_plan(result,inp["lab"])}
            write_json(args.output,result)
        elif args.command=="run-experiment":
            from .experiments import run_paired_experiment
            result=run_paired_experiment(read_json(args.spec),args.output,execute=args.execute)
        elif args.command=="import-experiment":
            from .ingestion import import_experiment
            result=import_experiment(read_json(args.spec),read_json(args.summary),read_json(args.metadata),args.raw_root)
            _write_lines(args.output,result["observations"])
            write_json(str(args.output)+".exclusions.json",result["exclusions"])
            result={"observations":len(result["observations"]),"excluded_pairs":len(result["exclusions"]),"output":args.output}
        elif args.command=="legacy-check":
            from egare.empirical import load_graph,candidate_from_graphs
            result=candidate_from_graphs(load_graph(args.source),load_graph(args.candidate),candidate_id="C251",baseline_id="baseline",
                                         hard_constraints={"transaction_integrity":"UNKNOWN","deployment_roundtrip":"UNKNOWN"})
            write_json(args.output,result)
        elif args.command=="verify-registry":
            from .registry import Registry
            if not Path(args.registry).is_file():raise ValueError("registry does not exist")
            with Registry(args.registry) as r:result=r.verify()
        elif args.command=="certification-replay":
            from .certification_io import replay_certification
            result=replay_certification(read_json(args.design),read_json(args.events),args.raw_root,args.strategy)
            write_json(args.output,result)
        else:
            raise ValueError("unknown command")
        print(json.dumps(result,indent=2,sort_keys=True,allow_nan=False))
        return 0
    except (ValueError,KeyError,OSError,TypeError) as exc:
        print(f"egare-empirical: {exc}",file=sys.stderr)
        return 2


def _evaluate_heldout(args):
    from .calibration import aggregate_units,predict,validate_profile
    from .evaluation import evaluate_predictions
    from .pipeline import validate_observation_evidence,ensure_unseen_target
    from .partitions import verify_freeze
    profile,contract,study=read_json(args.profile),read_json(args.contract),read_json(args.study)
    frozen=read_json(args.freeze);verify_freeze(frozen,args.root)
    root=Path(args.root).resolve()
    frozen_paths={entry["path"] for entry in frozen["files"]}
    for f in [args.profile,args.contract,args.study,args.predictions]:
        relative=Path(f).resolve().relative_to(root).as_posix()
        if relative not in frozen_paths:raise ValueError("profile,contract,study and predictions must all be frozen before evaluation")
    if frozen["partitions"] != {k:sorted(v) for k,v in study["partitions"].items()}:raise ValueError("frozen partitions differ from study")
    validate_profile(profile)
    if profile.get("contract_hash")!=content_hash(contract) or profile.get("study_hash")!=content_hash(study):raise ValueError("profile is not bound to this contract/study")
    contexts=_read_contexts(args.contexts);ctx={content_hash(x):x for x in contexts}
    rows=read_jsonl(args.observations)
    validate_observation_evidence(rows,contract,study,contexts,raw_root=args.raw_root,now=args.now,required_partition="test")
    units=aggregate_units(rows,contract["metrics"])
    frozen_records=read_jsonl(args.predictions)
    lookup={r["unit_id"]:r for r in frozen_records}
    if len(lookup)!=len(frozen_records) or set(lookup)!={u["unit_id"] for u in units}:raise ValueError("prediction and test unit sets must match exactly")
    prediction=predict(profile);records=[]
    for unit in units:
        ensure_unseen_target(profile,ctx[unit["context_hash"]])
        if unit["group_id"] not in study["partitions"]["test"]:raise ValueError("target is not a held-out test family")
        old=lookup[unit["unit_id"]]
        if old.get("group_id")!=unit["group_id"] or old.get("predicted")!=prediction:raise ValueError("frozen prediction identity or values differ from source profile")
        if old.get("context_hash")!=unit["context_hash"]:raise ValueError("prediction and observation contexts differ")
        records.append({**old,"observed":unit["effects"]})
    result=evaluate_predictions(records,contract["metrics"])
    result.update(data_origin=profile["data_origin"],profile_hash=content_hash(profile),freeze_hash=frozen["manifest_sha256"],
                  claim="Descriptive held-out results; exchangeability and selected-subset coverage are not established by these checks.")
    return result
