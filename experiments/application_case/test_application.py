"""Meaningful integration and negative-oracle tests for the application case."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from egare.certification import design_from_graph_candidates
from egare_empirical.certification import CertificationState, predicate_binding_hash
from egare_empirical.models import content_hash

from .architecture import baseline_graph, graph_runtime, render, transform
from .oracles import correct_transfer, ledger_snapshot, policy_contract, unauthorized_blocked
from .run_case import change_task, check_fact, paired_trial, rendered_artifact_hashes, transfer_body
from .service import LedgerService, mint_token, request


class ApplicationCaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.services = []

    def tearDown(self):
        for service in self.services:
            service.close()
        self.tmp.cleanup()

    def make(self, name):
        graph = baseline_graph(content_hash("test-code"))
        if name != "baseline":
            graph = transform(graph, name)
        artifact = self.root / name / "artifact"
        render(graph, artifact)
        service = LedgerService(artifact, self.root / name / "state")
        self.services.append(service)
        return graph, service

    def test_owner_intervention_changes_real_unauthorized_transfer(self):
        _, baseline = self.make("baseline")
        graph, candidate = self.make("auth")
        self.assertEqual(candidate.config, graph_runtime(graph))
        for service, expected in ((baseline, False), (candidate, True)):
            before = ledger_snapshot(service.db_path)
            status, _ = request(service.gateway, transfer_body("attack", token=mint_token("mallory")))
            after = ledger_snapshot(service.db_path)
            self.assertEqual(unauthorized_blocked(status, before, after), expected)
        self.assertNotEqual(ledger_snapshot(baseline.db_path)["balances"], {"alice": 1000, "bob": 100})

    def test_tampered_principal_cannot_reuse_a_valid_signature(self):
        _, service = self.make("auth")
        before = ledger_snapshot(service.db_path)
        token = mint_token("mallory").replace(":mallory:", ":alice:")
        status, _ = request(service.gateway, transfer_body("forged", token=token))
        self.assertTrue(unauthorized_blocked(status, before, ledger_snapshot(service.db_path)))
        status, _ = request(service.gateway, transfer_body("valid", token=mint_token("alice")))
        self.assertTrue(correct_transfer(status, before, ledger_snapshot(service.db_path), "valid", 5))

    def test_render_binding_detects_mutation_outside_runtime_json(self):
        graph, service = self.make("auth")
        artifacts = {"auth": service.artifact}
        frozen = rendered_artifact_hashes(artifacts)
        temporary = self.root / "task"
        temporary.mkdir()
        self.assertTrue(check_fact("render_binding", {"auth": service}, {"auth": graph}, artifacts,
                                   temporary, frozen)["value"])
        path = service.artifact / "worker_policy.py"
        path.write_text(path.read_text() + "\n# unexpected post-freeze artifact change\n")
        self.assertEqual(service.config, graph_runtime(graph))
        self.assertFalse(check_fact("render_binding", {"auth": service}, {"auth": graph}, artifacts,
                                    temporary, frozen)["value"])

    def test_failover_and_common_dependency_are_observed(self):
        _, service = self.make("replicated")
        service.fault = "primary"
        before = ledger_snapshot(service.db_path)
        status, _ = request(service.gateway, transfer_body("success"))
        self.assertTrue(correct_transfer(status, before, ledger_snapshot(service.db_path), "success", 5))
        service.reset()
        service.fault = "common"
        status, _ = request(service.gateway, transfer_body("failure"))
        self.assertEqual(status, 503)
        self.assertEqual(ledger_snapshot(service.db_path)["transfers"], [])

    def test_success_flag_without_conservation_is_rejected(self):
        before = {"balances": {"alice": 1000, "bob": 100}, "transfers": []}
        corrupted = {"balances": {"alice": 995, "bob": 100}, "transfers": [["x", "alice", "bob", 5]]}
        self.assertFalse(correct_transfer(200, before, corrupted, "x", 5))
        self.assertFalse(unauthorized_blocked(403, before, corrupted))

    def test_maintenance_executes_edits_and_detects_inconsistent_component(self):
        _, duplicated = self.make("baseline")
        _, central = self.make("modular")
        temporary = self.root / "task"
        temporary.mkdir()
        a = change_task(duplicated.artifact, "currency", temporary)
        b = change_task(central.artifact, "currency", temporary)
        self.assertEqual(len(a["changed_files"]), 3)
        self.assertEqual(len(b["changed_files"]), 1)
        self.assertTrue(a["contract_passed"] and b["contract_passed"])
        # Mutate one component into a stale independent constant. The reference
        # checker must not infer correctness from the central layout alone.
        (temporary / "worker_policy.py").write_text("POLICY = {'currency':'USD'}\ndef policy():\n return dict(POLICY)\n")
        self.assertFalse(policy_contract(temporary, b["expected"]))

    def test_strict_token_intervention_has_measured_compatibility_loss(self):
        _, baseline = self.make("baseline")
        _, strict = self.make("strict")
        temporary = self.root / "task"
        temporary.mkdir()
        trial = paired_trial(baseline, strict, {"id": 1, "fault": "none", "legacy": True,
                             "attack": 0, "task": "maximum", "amount": 5}, temporary)
        self.assertEqual(trial["effect"], [1, -1, 0.])

    def test_application_scope_change_refuses_prior_attestation(self):
        baseline, _ = self.make("baseline")
        candidate, _ = self.make("combined")
        atom = {"atom_id": "proof", "definition": {"statement": "ledger contract", "scope": "old-session"},
                "initial_value": True, "context_hash": content_hash("old-context"),
                "evidence_hash": content_hash("old-observation"), "cost": .01}
        atom["binding_hash"] = predicate_binding_hash(atom["context_hash"], atom["definition"])
        with self.assertRaisesRegex(ValueError, "another context"):
            design_from_graph_candidates(baseline, {"combined": candidate}, context={"session": "new-session"},
                evidence_atoms=[atom], requirements={"combined": ["proof"]}, hard_rule_ids=["M01"],
                measurement_costs={"combined": .01}, execution_attestations={"combined": True}, budget=1.)


if __name__ == "__main__":
    unittest.main()
