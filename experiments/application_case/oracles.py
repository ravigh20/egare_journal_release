"""Black-box outcome checks independent of EGARE scores and acquisition rules."""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path
import sqlite3


def ledger_snapshot(path: Path) -> dict:
    # Read database state directly; do not trust an HTTP success flag or the
    # service's own interpretation of whether an operation was authorized.
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        return {"balances": dict(conn.execute("SELECT id,balance FROM accounts ORDER BY id")),
                "transfers": [list(r) for r in conn.execute("SELECT id,src,dst,amount FROM transfers ORDER BY id")]}


def unauthorized_blocked(status: int, before: dict, after: dict) -> bool:
    return status == 403 and before == after


def correct_transfer(status: int, before: dict, after: dict, transfer_id: str, amount: int) -> bool:
    expected = dict(before["balances"])
    expected["alice"] -= amount
    expected["bob"] += amount
    return (status == 200 and after["balances"] == expected
            and sum(before["balances"].values()) == sum(after["balances"].values())
            and after["transfers"] == before["transfers"] + [[transfer_id, "alice", "bob", amount]])


def policy_values(directory: Path, component: str) -> dict:
    """Reference evaluator for the tiny generated policy language.

    This does not call the service's load_policy or renderer. It parses literal
    POLICY assignments and the permitted explicit central-policy import.
    Unsupported code is rejected, rather than guessed to be equivalent.
    """
    tree = ast.parse((directory / f"{component}_policy.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "shared_policy":
            shared = ast.parse((directory / "shared_policy.py").read_text())
            assignments = [n for n in shared.body if isinstance(n, ast.Assign)]
            if len(assignments) != 1 or assignments[0].targets[0].id != "POLICY":
                raise ValueError("unexpected shared policy definition")
            return ast.literal_eval(assignments[0].value)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "POLICY":
            return ast.literal_eval(node.value)
    raise ValueError("policy has no supported definition")


def policy_contract(directory: Path, expected: dict) -> bool:
    return all(policy_values(directory, component) == expected for component in ("gateway", "worker", "client"))


def file_digests(directory: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.glob("*.py"))}


def maintenance_score(before: dict, after: dict, contract_passed: bool) -> tuple[float, list[str]]:
    changed = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
    if len(changed) > 3:
        raise ValueError("maintenance task exceeded its predeclared three-file bound")
    return ((1. - len(changed) / 3.) if contract_passed else 0.), changed
