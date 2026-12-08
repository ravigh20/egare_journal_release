"""Independent outcome oracles for controlled research experiments.

These pure functions consume externally observed behavior. They do not import
EGARE graphs, rules, quality scores, predictions, or recommendation policy.
The caller must pin and freeze the expected behavior before candidate runs.
Examples and tests use synthetic identifiers; this module has no network or
production-system access. Raw observation provenance belongs to the registry.

Every result contains ``metrics: {name: {value, unit}}`` and diagnostics. A null
metric means its denominator is zero or the measurement is inconclusive; it
must not be converted to zero when admitting a paired observation.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
import re
from typing import Any

_VERSION = "1.0"
_DECIMAL = re.compile(r"-?[0-9]+(?:\.[0-9]+)?\Z")
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
_TEST_STATES = {"pass", "fail", "error", "not_run"}


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value


def _rows(value: Any, field: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(row, Mapping) for row in value):
        raise ValueError(f"{field} must be a list of objects")
    return value


def _unique_rows(rows: list[Mapping[str, Any]], key: str, label: str) -> dict[str, Mapping[str, Any]]:
    indexed = {}
    for row in rows:
        name = _text(row.get(key), f"{label}.{key}")
        if name in indexed:
            raise ValueError(f"duplicate {key} in {label}: {name}")
        indexed[name] = row
    return indexed


def _metric(value: int | float | None, unit: str = "count") -> dict[str, Any]:
    return {"value": value, "unit": unit}


def _same_ids(expected: set[str], observed: set[str], label: str) -> None:
    if expected != observed:
        raise ValueError(f"{label} identity mismatch; missing={sorted(expected - observed)}, unexpected={sorted(observed - expected)}")


def security_matrix(expectations: list[Mapping[str, Any]], observations: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Evaluate a frozen authorized/unauthorized probe matrix.

    Expectations: ``[{"case_id": "p1", "expected": "allow"|"deny"}]``.
    Observations: ``[{"case_id": "p1", "outcome": "allow"|"deny"|"error",
    "error": "required reason when outcome is error"}]``. Exactly one result
    is required per declared case; missing/duplicate/unexpected rows are errors.
    A deny is an explicitly established enforcement result. A timeout or parser
    failure must be encoded as error, not deny.

    authorized_block_rate = observed denials / expected-authorized cases;
    unauthorized_success_rate = observed allows / expected-unauthorized cases.
    A primary rate is null when its class contains any error or has no cases.
    Diagnostic conclusive-only rates and best/worst-case bounds retain useful
    information without treating unresolved outcomes as successful enforcement.
    """
    expected = _unique_rows(_rows(expectations, "expectations"), "case_id", "expectations")
    observed = _unique_rows(_rows(observations, "observations"), "case_id", "observations")
    _same_ids(set(expected), set(observed), "security observation")
    classes = {name: {"case_ids": [], "allow": [], "deny": [], "error": []} for name in ("allow", "deny")}
    error_reasons = {}
    for case_id, case in expected.items():
        expectation = case.get("expected")
        if not isinstance(expectation, str) or expectation not in classes:
            raise ValueError("security expected must be allow or deny")
        outcome = observed[case_id].get("outcome")
        if not isinstance(outcome, str) or outcome not in {"allow", "deny", "error"}:
            raise ValueError("security outcome must be allow, deny or error")
        if outcome == "error":
            error_reasons[case_id] = _text(observed[case_id].get("error"), "security error reason")
        elif observed[case_id].get("error") is not None:
            raise ValueError("conclusive security observations cannot carry an error reason")
        classes[expectation]["case_ids"].append(case_id)
        classes[expectation][outcome].append(case_id)
    metrics, diagnostics = {}, {}
    for expectation, label, failure in (("allow", "authorized_block_rate", "deny"), ("deny", "unauthorized_success_rate", "allow")):
        group = classes[expectation]
        total, errors, failures = len(group["case_ids"]), len(group["error"]), len(group[failure])
        conclusive = total - errors
        metrics[label] = _metric(failures / total if total and not errors else None, "ratio")
        diagnostics[label] = {
            "n_cases": total, "n_conclusive": conclusive, "n_errors": errors,
            "n_failures_observed": failures,
            "conclusive_only_rate": failures / conclusive if conclusive else None,
            "lower_bound_with_unresolved": failures / total if total else None,
            "upper_bound_with_unresolved": (failures + errors) / total if total else None,
        }
    metrics["probe_error_count"] = _metric(len(error_reasons))
    metrics["probe_count"] = _metric(len(expected))
    diagnostics.update({
        "complete_conclusive_matrix": bool(expected) and not error_reasons,
        "authorized_blocked_cases": sorted(classes["allow"]["deny"]),
        "unauthorized_allowed_cases": sorted(classes["deny"]["allow"]),
        "unresolved_cases": dict(sorted(error_reasons.items())),
        "interpretation": "bounded declared probe outcomes only; errors remain unresolved and do not establish denial",
    })
    return {"schema_version": _VERSION, "oracle": "security_matrix", "metrics": metrics, "diagnostics": diagnostics}


def _amount(value: Any, field: str, *, expected: bool = False) -> Decimal:
    if not isinstance(value, str) or len(value) > 128 or not _DECIMAL.fullmatch(value):
        raise ValueError(f"{field} must be a finite plain decimal string (never a JSON number)")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"invalid decimal amount in {field}") from exc
    if not result.is_finite() or (expected and result <= 0):
        raise ValueError(f"{field} must be finite and expected transfers must be positive")
    return result


def _transfer(row: Mapping[str, Any], label: str, *, expected: bool) -> dict[str, Any]:
    result = {name: _text(row.get(name), f"{label}.{name}") for name in ("transaction_id", "from_account", "to_account", "currency")}
    if not _CURRENCY.fullmatch(result["currency"]):
        raise ValueError("currency must be a three-letter uppercase code")
    result["amount"] = _amount(row.get("amount"), f"{label}.amount", expected=expected)
    return result


def transaction_integrity(expected_transactions: list[Mapping[str, Any]], observed_committed_transfers: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Check exact transfer outcomes independently of HTTP success or EGARE.

    Expected rows contain unique transaction_id, from_account, to_account,
    currency and positive ``amount`` as a decimal string. Observed rows contain
    those fields plus a unique commit_id. Observed amount may be zero/negative
    so wrong financial effects are counted rather than discarded as bad schema.
    Multiple distinct commit IDs for one transaction are duplicate *effects* and
    must remain in the input; repeated commit IDs are rejected as ambiguous
    duplicate log records. Missing transactions are outcomes, not schema errors.

    A correct expected transaction has exactly one matching committed transfer
    with the exact accounts, currency and Decimal amount. HTTP status, if present,
    is intentionally ignored. Additional unexpected commits are counted even
    when every expected transaction is individually correct. Therefore study
    contracts must also constrain unexpected/duplicate/wrong-effect counts;
    correct_transaction_ratio alone is not a full ledger integrity certificate.
    This oracle checks transfer events, not double-entry balances or isolation.
    """
    expected_rows = _unique_rows(_rows(expected_transactions, "expected_transactions"), "transaction_id", "expected_transactions")
    observed_rows = _unique_rows(_rows(observed_committed_transfers, "observed_committed_transfers"), "commit_id", "observed_committed_transfers")
    expected = {tid: _transfer(row, "expected transfer", expected=True) for tid, row in expected_rows.items()}
    by_transaction: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    unexpected, wrong_amount, wrong_accounts, wrong_currency = [], [], [], []
    invalid_commit_ids = set()
    for commit_id, row in observed_rows.items():
        transfer = _transfer(row, "observed transfer", expected=False)
        tid = transfer["transaction_id"]
        by_transaction[tid].append((commit_id, transfer))
        if tid not in expected:
            unexpected.append(commit_id)
            continue
        planned = expected[tid]
        if transfer["amount"] != planned["amount"]:
            wrong_amount.append(commit_id); invalid_commit_ids.add(commit_id)
        if (transfer["from_account"], transfer["to_account"]) != (planned["from_account"], planned["to_account"]):
            wrong_accounts.append(commit_id); invalid_commit_ids.add(commit_id)
        if transfer["currency"] != planned["currency"]:
            wrong_currency.append(commit_id); invalid_commit_ids.add(commit_id)
    missing, duplicate_transactions, correct = [], [], []
    duplicate_commit_count = 0
    for tid in expected:
        transfers = by_transaction.get(tid, [])
        if not transfers:
            missing.append(tid)
        elif len(transfers) > 1:
            duplicate_transactions.append(tid)
            duplicate_commit_count += len(transfers) - 1
        elif transfers[0][0] not in invalid_commit_ids:
            correct.append(tid)
    total = len(expected)
    # Each category is explicit: a duplicate wrong-value commit can contribute
    # both an excess effect and a wrong effect; this is a count of violations,
    # not a count of unique affected transactions.
    violation_count = len(missing) + duplicate_commit_count + len(unexpected) + len(invalid_commit_ids)
    metrics = {
        "correct_transaction_ratio": _metric(len(correct) / total if total else None, "ratio"),
        "expected_transaction_count": _metric(total),
        "correct_transaction_count": _metric(len(correct)),
        "missing_transaction_count": _metric(len(missing)),
        "duplicate_transaction_count": _metric(len(duplicate_transactions)),
        "duplicate_commit_count": _metric(duplicate_commit_count),
        "unexpected_commit_count": _metric(len(unexpected)),
        "wrong_amount_commit_count": _metric(len(wrong_amount)),
        "wrong_account_commit_count": _metric(len(wrong_accounts)),
        "wrong_currency_commit_count": _metric(len(wrong_currency)),
        "integrity_violation_count": _metric(violation_count),
    }
    diagnostics = {
        "all_expected_transfers_exact": bool(expected) and violation_count == 0,
        "correct_transaction_ids": sorted(correct), "missing_transaction_ids": sorted(missing),
        "duplicate_transaction_ids": sorted(duplicate_transactions), "unexpected_commit_ids": sorted(unexpected),
        "wrong_amount_commit_ids": sorted(wrong_amount), "wrong_account_commit_ids": sorted(wrong_accounts),
        "wrong_currency_commit_ids": sorted(wrong_currency),
        "http_status_used": False,
        "interpretation": "exact committed transfer-event matching; additional ledger balance and concurrency invariants require separate checks",
    }
    return {"schema_version": _VERSION, "oracle": "transaction_integrity", "metrics": metrics, "diagnostics": diagnostics}


def _module_set(values: Any, label: str) -> set[str]:
    if not isinstance(values, list):
        raise ValueError(f"{label} must be a list")
    items = [_text(value, label) for value in values]
    if len(items) != len(set(items)):
        raise ValueError(f"duplicate module in {label}")
    return set(items)


def maintainability_task(predicted_modules: list[str], changed_modules: list[str], tests: Mapping[str, Any]) -> dict[str, Any]:
    """Compare predicted impact with a verified change and regression outcomes.

    predicted_modules and changed_modules are unique module identifiers from,
    respectively, the frozen impact prediction and the independently produced
    change diff. ``tests`` is {"required_ids": ["t1"], "results": [{"test_id":
    "t1", "baseline": "pass", "candidate": "pass"}]}. Every required test must
    have one row; statuses are pass/fail/error/not_run. Explicit error/not_run
    remain inconclusive. A new failing test with a passing baseline is a
    regression. A timeout/error is not silently counted as a passing test.

    Precision is overlap/predicted count and recall is overlap/changed count;
    a zero denominator gives null, including an unchanged empty module set.
    These measure bounded impact and test outcomes, not developer effort or
    maintainability of the entire system.
    """
    predicted = _module_set(predicted_modules, "predicted_modules")
    changed = _module_set(changed_modules, "changed_modules")
    if not isinstance(tests, Mapping):
        raise ValueError("tests must declare required_ids and results")
    required = _module_set(tests.get("required_ids"), "required test IDs")
    if not required:
        raise ValueError("at least one independent regression test is required")
    results = _unique_rows(_rows(tests.get("results"), "test results"), "test_id", "test results")
    _same_ids(required, set(results), "regression test observation")
    regressions, inconclusive, candidate_failures, baseline_failures = [], [], [], []
    for test_id, row in results.items():
        for phase in ("baseline", "candidate"):
            if not isinstance(row.get(phase), str) or row[phase] not in _TEST_STATES:
                raise ValueError(f"{phase} test status must be pass, fail, error or not_run")
        if row["baseline"] == "pass" and row["candidate"] == "fail":
            regressions.append(test_id)
        if row["baseline"] in {"error", "not_run"} or row["candidate"] in {"error", "not_run"}:
            inconclusive.append(test_id)
        if row["candidate"] == "fail":
            candidate_failures.append(test_id)
        if row["baseline"] == "fail":
            baseline_failures.append(test_id)
    overlap = predicted & changed
    metrics = {
        "impact_precision": _metric(len(overlap) / len(predicted) if predicted else None, "ratio"),
        "impact_recall": _metric(len(overlap) / len(changed) if changed else None, "ratio"),
        "changed_module_count": _metric(len(changed)),
        "regression_count": _metric(len(regressions)),
        "candidate_failing_test_count": _metric(len(candidate_failures)),
        "inconclusive_test_count": _metric(len(inconclusive)),
    }
    diagnostics = {
        "matched_modules": sorted(overlap), "missed_modules": sorted(changed - predicted),
        "unnecessarily_predicted_modules": sorted(predicted - changed),
        "regression_test_ids": sorted(regressions), "inconclusive_test_ids": sorted(inconclusive),
        "baseline_failing_test_ids": sorted(baseline_failures), "candidate_failing_test_ids": sorted(candidate_failures),
        "all_required_tests_pass_on_both_versions": all(row["baseline"] == row["candidate"] == "pass" for row in results.values()),
        "interpretation": "bounded impact-set accuracy and independent test outcomes; no developer effort measurement",
    }
    return {"schema_version": _VERSION, "oracle": "maintainability_task", "metrics": metrics, "diagnostics": diagnostics}
