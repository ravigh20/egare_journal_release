"""Produce a fresh release sign-off whose context is bound before executing the matrix."""
import argparse
import json
from pathlib import Path

from egare_empirical.certification import predicate_binding_hash
from egare_empirical.models import content_hash, file_hash
from .measure import HERE, ROOT, PROTO, compact, contract, laboratory


def contract_binding(out):
    freeze=json.loads((out/"frozen.json").read_text())
    costs=json.loads((out/"charges.json").read_text())
    for name,digest in freeze["files"].items():
        if file_hash(ROOT/name)!=digest:
            raise ValueError(f"Acquisition-source drift: {name}")
    ctx=content_hash({"sources":freeze["files"],"protocol":freeze["study"],"graphs":costs["graphs"]})
    definition={"condition":PROTO["gate"],"implementations":{c:costs["graphs"][c] for c in PROTO["required_by"]},
                "calibration_source_sha256":file_hash(out/"charges.json"),"matrix":400}
    return ctx,definition,predicate_binding_hash(ctx,definition)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    out=parser.parse_args().destination
    dest=out/"attested-contract.jsonl.gz"
    if dest.exists():
        raise SystemExit("A bound release sign-off already exists.")
    ctx,definition,binding=contract_binding(out)
    with laboratory() as (services,_):
        evidence=contract(services)
    compact(dest,[{"context_hash":ctx,"definition":definition,"binding_hash":binding,
                   "producer_sha256":file_hash(Path(__file__)),"evidence":evidence}])
    print("Produced bound 400-cell contract sign-off",evidence["passed"],flush=True)


if __name__=="__main__":main()
