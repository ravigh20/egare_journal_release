import pytest
from egare.experiments import MUTATIONS, run_mutation_trials

@pytest.fixture(scope='module')
def rows(graphs):
    return run_mutation_trials(graphs.values())

@pytest.mark.parametrize('case_id', ['online-boutique','bank-of-anthos','aws-retail','aks-store'])
@pytest.mark.parametrize('mutation_id', [m.mutation_id for m in MUTATIONS])
def test_controlled_mutation_detection_and_repair(rows, case_id, mutation_id):
    row=next(r for r in rows if r['architecture_id']==case_id and r['mutation_id']==mutation_id)
    assert row['baseline_status']=='PASS'
    assert row['detected'] is True
    assert row['repaired'] is True
    assert row['source_immutable'] is True
    assert row['baseline_hash'] != row['mutated_hash']


def test_trial_count(rows):
    assert len(rows)==60


def test_all_primary_mutations_detected(rows):
    assert sum(r['detected'] for r in rows)==60


def test_all_repairs_verified(rows):
    assert sum(r['repaired'] for r in rows)==60


def test_all_sources_immutable(rows):
    assert sum(r['source_immutable'] for r in rows)==60
