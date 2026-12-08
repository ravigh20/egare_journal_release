"""Regression tests for the follow-up's raw-evidence reviewer."""
import copy
import json
from pathlib import Path
import unittest

from .evaluate import readrows, verify_matrix, verify_transfer, wilson

RESULTS = Path(__file__).resolve().parents[2] / "results/ledger_budget"


class LedgerFollowupTests(unittest.TestCase):
    def test_contract_rejects_a_duplicate_cell(self):
        original = next(readrows(RESULTS / "attested-contract.jsonl.gz"))["evidence"]
        self.assertTrue(verify_matrix(original))
        duplicate = copy.deepcopy(original)
        duplicate["cells"][-1] = duplicate["cells"][0]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            verify_matrix(duplicate)

    def test_successful_http_requires_correct_ledger(self):
        example = next(readrows(RESULTS / "attested-contract.jsonl.gz"))["evidence"]["cells"][0]["transfer"]
        self.assertEqual(verify_transfer(example), 1)
        damaged = copy.deepcopy(example)
        damaged["after"]["balances"]["bob"] += 1
        with self.assertRaisesRegex(ValueError, "ledger snapshots"):
            verify_transfer(damaged)

    def test_two_fixed_budgets_and_paired_eligibility(self):
        summary = json.loads((RESULTS / "analysis/summary.json").read_text())
        traces = list(readrows(RESULTS / "analysis/sessions.jsonl.gz"))
        self.assertEqual(summary["sessions"], 64)
        self.assertEqual(len({(r["cap_units"],r["policy"],r["block"]) for r in traces}),64)
        for r in traces:
            self.assertLessEqual(r["charged"], r["cap"] + 1e-8)
            if not r["first_front"]:
                self.assertEqual(r["cost_to_certificate_restricted"], r["cap"])
            self.assertIn("unresolved_evidence", r["report"])
        for point in summary["sensitivity"]:
            lo, hi = wilson(point["loss_observations"], point["vectors"])
            self.assertEqual(point["effect_interval"], [-hi, -lo])


    def test_selected_deadline_uses_disjoint_blocks_and_fixed_cap(self):
        heldout = RESULTS.parent / "ledger_deadline"
        plan = json.loads((heldout / "frozen.json").read_text())["analysis_plan"]
        first = json.loads((RESULTS / "frozen.json").read_text())["study"]
        self.assertTrue(set(plan["fresh_blocks"]).isdisjoint(first["blocks"]))
        traces = list(readrows(heldout / "sessions.jsonl.gz"))
        self.assertEqual(len({(r["block"], r["policy"]) for r in traces}), 32)
        for r in traces:
            self.assertEqual(r["cap"], plan["cap_seconds"])
            self.assertLessEqual(r["charged"], r["cap"] + 1e-8)
            self.assertEqual(r["trace"][0]["offset"] or 0, 0)


if __name__ == "__main__":
    unittest.main()
