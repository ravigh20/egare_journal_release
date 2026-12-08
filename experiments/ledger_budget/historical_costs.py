"""Audit calibrated and observed task durations in the original release."""
import argparse
import json
from pathlib import Path
import statistics


def historical_comparison(path):
    read=lambda p:json.loads(p.read_text())
    summary=read(path/"summary.json")
    trials={}
    for folder in (path/"corpus").iterdir():
        trials[folder.name]=[r for batch in sorted(folder.glob("*.json")) for r in read(batch)["trials"]]
    aligned=all([r["scenario"] for r in rows]==[r["scenario"] for r in trials["combined"]] for rows in trials.values())
    matching=sum(a["effect"][1]==b["effect"][1] for a,b in zip(trials["combined"],trials["replicated"]))
    acquisition={}
    for p in sorted((path/"replays").iterdir()):
        report=read(p/"verified_report.json")["report"]
        actions=read(p/"events.json")
        probes=[x["raw_path"] for x in actions if x["raw_path"].startswith("probes/")]
        obs=sum(r["elapsed_seconds"] for cid,n in report["counts"].items() for r in trials[cid][:n])
        acquisition[p.name]={"charged_seconds":report["spent"],"recorded_work_seconds":obs+sum(read(path/f)["elapsed_seconds"] for f in probes),
                             "first_five_actions_all_probes":len(probes)==5 and [e["raw_path"] for e in actions[:5]]==probes}
    return {"aligned_scenarios_all_candidates":aligned,"aligned_observations":len(trials["combined"]),
            "combined_replicated_availability_coordinates_equal":matching,"calibration_seconds_budget":summary["cost_budget_seconds"],
            "sum_five_check_charges":sum(summary["probe_costs_seconds"].values()),"cheapest_batch_charge":64*min(summary["measurement_costs_seconds"].values()),
            "distinct_credit_by_candidate":{cid:{name:sorted({r["effect"][idx] for r in rows}) for idx,name in enumerate(("S","A","M"))} for cid,rows in trials.items()},
            "policies":acquisition}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("result",type=Path)
    a=parser.parse_args()
    a.result.write_text(json.dumps(historical_comparison(a.source),indent=2,sort_keys=True)+"\n")
