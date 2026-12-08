"""Original ledger task definitions, shared verbatim with the historical executable study."""
from pathlib import Path
import shutil
from experiments.application_case.architecture import POLICY
from experiments.application_case.oracles import file_digests, maintenance_score, policy_contract
from experiments.application_case.service import load_policy, mint_token

TASKS = {"issuer": "lab-v2", "currency": "EUR", "minimum": 2, "maximum": 80}


def transfer_body(index, amount=5, token=None) -> dict:
    return {"id": str(index), "src": "alice", "dst": "bob", "amount": amount,
            "currency": "USD", "token": mint_token("alice") if token is None else token}


def change_task(artifact: Path, task: str, temporary: Path) -> dict:
    """Apply a concrete edit, execute the changed modules, and check its effect."""
    for old in temporary.glob("*.py"):
        old.unlink()
    for source in artifact.glob("*.py"):
        shutil.copyfile(source, temporary / source.name)
    before = file_digests(temporary)
    expected = dict(POLICY)
    expected[task] = TASKS[task]
    if (temporary / "shared_policy.py").exists():
        targets = [temporary / "shared_policy.py"]
    else:
        targets = [temporary / f"{c}_policy.py" for c in ("gateway", "worker", "client")]
    for target in targets:
        text = "POLICY = " + repr(expected) + "\n"
        if target.name != "shared_policy.py":
            text += "def policy():\n    return dict(POLICY)\n"
        target.write_text(text)
    # Execute all changed component modules and compare with an independently
    # constructed task expectation; the AST checker is a separate cross-check.
    executed = {c: load_policy(temporary, c) for c in ("gateway", "worker", "client")}
    passed = all(v == expected for v in executed.values()) and policy_contract(temporary, expected)
    after = file_digests(temporary)
    score, changed = maintenance_score(before, after, passed)
    return {"task": task, "expected": expected, "executed_policy_values": executed,
            "contract_passed": passed, "changed_files": changed, "before_hashes": before,
            "after_hashes": after, "score": score}
