"""Enumerate all worlds of a small finite decision problem, independently of the classifier."""
from itertools import product
import argparse
import json
from pathlib import Path

from egare_empirical.certification import CertificationState, predicate_binding_hash
from egare_empirical.models import content_hash

GATES = ("q", "t")
REQUIREMENTS = ((), ("q",), ("t",), ("q", "t"))
AXIS = (-1, 0, 1)
# Closed boxes cover point ties, a boundary on one or both objectives, partial
# overlap, robust dominance, and incomparable candidate pairs.
BOXES = (
    ((0, 0), (1, 1)), ((1, 1), (0, 0)), ((1, 1), (1, 1)),
    ((0, 1), (0, 1)), ((-1, 0), (0, 1)), ((-1, 1), (1, 1)),
    ((0, 0), (0, 0)), ((-1, -1), (1, 1)),
)


def possible_values(box):
    return tuple(v for v in product(AXIS, repeat=2)
                 if all(lo <= x <= hi for x, (lo, hi) in zip(v, box)))


def oracle(gate_values, requirements, values):
    admitted = {i for i in range(len(requirements))
                if all(gate_values[x] for x in requirements[i])
                and min(values[i]) >= 0 and max(values[i]) > 0}
    frontier = set(admitted)
    for i in admitted:
        for j in admitted - {i}:
            if all(y >= x for x, y in zip(values[i], values[j])) and values[i] != values[j]:
                frontier.discard(i)
    return admitted, frontier


def state_for(requirements, known):
    context = content_hash({"domain": "finite two-objective truth-table audit"})
    atoms = []
    for name, status in zip(GATES, known):
        definition = {"predicate": name}
        row = dict(atom_id=name, context_hash=context, definition=definition, cost=1,
                   initial_value=status)
        if status is not None:
            row.update(binding_hash=predicate_binding_hash(context, definition),
                       evidence_hash=content_hash([name, status]))
        atoms.append(row)
    candidates = [dict(candidate_id=str(i), graph_hash=content_hash(["graph", i]),
                       required_atoms=list(gates), execution_verified=True, measurement_cost=1)
                  for i, gates in enumerate(requirements)]
    return CertificationState(dict(context_hash=context, atoms=atoms, candidates=candidates,
                                  bounds=[[-1,1],[-1,1]], noninferiority=[0,0],
                                  gain=[0,0], budget=100))


def run(candidate_count):
    values = {box: possible_values(box) for box in BOXES}
    cases = worlds = conditional_cases = 0
    for requirements in product(REQUIREMENTS, repeat=candidate_count):
        for known in product((None, False, True), repeat=2):
            assignments = [dict(zip(GATES,v)) for v in product((False,True),repeat=2)
                           if all(k is None or k == x for k,x in zip(known,v))]
            state = state_for(requirements, known)
            for boxes in product(BOXES, repeat=candidate_count):
                # Inject boxes directly to isolate set logic from statistical coverage.
                state.intervals = {str(i):[list(x) for x in box] for i,box in enumerate(boxes)}
                report = state._snapshot()
                if any(w['kind']=='conditional_dominance' for w in report['witnesses'].values()):
                    conditional_cases += 1
                f_lower, f_upper, p_lower, p_upper = (
                    set(map(int,report[k])) for k in ('certified_acceptable','possible_acceptable','certified_front','possible_front'))
                attainable = set()
                for assignment,*means in product(assignments, *(values[box] for box in boxes)):
                    admitted,frontier = oracle(assignment,requirements,means)
                    if not (f_lower <= admitted <= f_upper and p_lower <= frontier <= p_upper):
                        raise AssertionError((requirements,known,boxes,assignment,means,report))
                    attainable.update(frontier)
                    worlds += 1
                if attainable != p_upper:
                    raise AssertionError(("outer set differs from attainable union on the declared grid",requirements,known,boxes))
                cases += 1
    return dict(candidates=candidate_count,states=cases,compatible_grid_worlds=worlds,conditional_witness_states=conditional_cases,
                outer_set_equals_attainable_union_in_all_grid_states=True,violations=0,
                interpretation="Finite-grid logical check of the classifier, with fixed input boxes. World counts include repeats across overlapping states, and do not estimate statistical coverage.")


if __name__ == '__main__':
    ap=argparse.ArgumentParser(); ap.add_argument('--output',type=Path,required=True)
    path=ap.parse_args().output;path.parent.mkdir(parents=True,exist_ok=True)
    result={'audits':[run(k) for k in (2,3)]};print(result);path.write_text(json.dumps(result,indent=2)+'\n')
