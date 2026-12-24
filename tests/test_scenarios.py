"""End-to-end scenarios from the verification brief (static and dynamic)."""

import os
import time
import unittest

from tests.helpers import HAVE_GIT, NotaryTestCase, entry, event_kinds, finding_kinds, fixture_scenarios


class StaticScenarios(NotaryTestCase):
    def test_fabricated_summary_fails_missing_function(self):
        sc = self.scenario("fabricated_summary")
        _, report, _ = self.verify(sc)
        fabricated = entry(report, "S2")
        self.assertEqual(fabricated["status"], "failed")
        self.assertEqual(fabricated["rule"], "I1")
        self.assertIn("missing_claimed_implementation", finding_kinds(report))
        # The agent's claim is recorded but never used as evidence for itself.
        kinds = {e["kind"] for e in report["evidence"] if e["id"] in fabricated["evidence"]}
        self.assertIn("agent_assertion", kinds)
        self.assertEqual(entry(report, "S1")["status"], "partially_verified")
        self.assertEqual(entry(report, "S3")["status"], "untested")  # "All tests pass" with nothing executed
        self.assertEqual(entry(report, "AC-3")["status"], "untested")
        self.assertEqual(report["gate"]["decision"], "not_ready")

    def test_partial_implementation_placeholder_fails(self):
        sc = self.scenario("partial_implementation")
        _, report, _ = self.verify(sc, "--base", "HEAD")
        self.assertEqual(entry(report, "S2")["status"], "failed")
        self.assertEqual(entry(report, "S2")["rule"], "I2")
        self.assertEqual(entry(report, "AC-3")["status"], "failed")
        self.assertEqual(entry(report, "S1")["status"], "partially_verified")
        kinds = finding_kinds(report)
        self.assertIn("placeholder", kinds)
        self.assertIn("todo_in_changed_code", kinds)
        placeholder = [f for f in report["findings"] if f["kind"] == "placeholder"][0]
        self.assertEqual(placeholder["severity"], "high")  # in changed code
        self.assertEqual(report["gate"]["decision"], "not_ready")

    def test_requirements_edge_cases(self):
        sc = self.scenario("requirements_edge_cases")
        _, report, _ = self.verify(sc)
        for label in ("AC-1", "AC-2", "AC-3", "AC-4"):
            self.assertEqual(entry(report, label)["status"], "blocked")
            self.assertEqual(entry(report, label)["rule"], "G4")
        self.assertEqual(entry(report, "AC-5")["rule"], "G3")
        self.assertEqual(entry(report, "AC-5")["status_reason"], "requires_human_judgment")
        integration = entry(report, "S1")
        self.assertEqual((integration["status"], integration["rule"]), ("blocked", "N2"))
        self.assertTrue(any(i["symbol"] == "charge_card" for i in integration["implementation"]))
        deploy = entry(report, "S2")
        self.assertEqual((deploy["status"], deploy["rule"]), ("blocked", "P1"))
        kinds = finding_kinds(report)
        self.assertIn("contradictory_criteria", kinds)
        self.assertIn("unsupported_deployment_claim", kinds)
        self.assertIn("unverified_integration", kinds)
        questions = {q["kind"] for q in report["unresolved_questions"]}
        self.assertTrue({"contradictory_criteria", "requires_human_judgment", "external_evidence_required"} <= questions)
        self.assertEqual(report["gate"]["decision"], "insufficient_evidence")

    def test_static_only_never_verifies_implementation(self):
        sc = self.scenario("delivered")
        _, report, _ = self.verify(sc, "--base", "HEAD")
        for item in report["ledger"]:
            if item["claim_type"] in ("implemented", "other", "tests_pass"):
                self.assertNotEqual(item["status"], "verified", item["label"])
        self.assertEqual(entry(report, "S2")["status"], "verified")  # tests added, in the diff, meaningful
        self.assertEqual(entry(report, "S2")["rule"], "A2")
        self.assertEqual(report["dynamic"]["state"], "not_requested")
        self.assertEqual(report["gate"]["decision"], "insufficient_evidence")


class ArtifactScenarios(NotaryTestCase):
    def _artifact(self, sc, name, text, age_seconds=None):
        path = self.write(name, text, base=os.path.dirname(sc["repo"]))
        if age_seconds is not None:
            stamp = time.time() - age_seconds
            os.utime(path, (stamp, stamp))
        return path

    def test_fresh_consistent_artifact_only_partially_verifies(self):
        sc = self.scenario("delivered")
        path = self._artifact(sc, "pytest.txt", fixture_scenarios.PYTEST_PASS)
        _, report, _ = self.verify(sc, "--test-results", path)
        claim = entry(report, "S3")
        self.assertEqual((claim["status"], claim["rule"]), ("partially_verified", "T3"))
        art = report["artifacts"][0]
        self.assertTrue(art["usable"])
        self.assertEqual(art["provenance"], "agent_supplied")

    def test_stale_artifact_is_not_used(self):
        sc = self.scenario("delivered")
        path = self._artifact(sc, "pytest.txt", fixture_scenarios.PYTEST_PASS, age_seconds=86400)
        _, report, _ = self.verify(sc, "--test-results", path)
        claim = entry(report, "S3")
        self.assertEqual((claim["status"], claim["rule"]), ("untested", "T4"))
        self.assertIn("artifact_stale", finding_kinds(report))
        self.assertIn("stale", report["artifacts"][0]["unusable_reasons"])

    def test_tampered_junit_is_rejected(self):
        sc = self.scenario("delivered")
        time.sleep(1.1)
        text = fixture_scenarios.JUNIT_TAMPERED.replace("{now}", time.strftime("%Y-%m-%dT%H:%M:%S"))
        path = self._artifact(sc, "junit.xml", text)
        _, report, _ = self.verify(sc, "--test-results", path)
        kinds = finding_kinds(report)
        self.assertIn("artifact_inconsistent", kinds)
        self.assertIn("artifact_unknown_tests", kinds)
        self.assertFalse(report["artifacts"][0]["usable"])
        self.assertEqual(entry(report, "S3")["status"], "untested")
        self.assertEqual(report["gate"]["decision"], "not_ready")

    def test_junit_older_than_code_is_stale(self):
        sc = self.scenario("delivered")
        text = fixture_scenarios.JUNIT_CLEAN.replace("{now}", "2020-01-01T00:00:00").replace("{payload}", "")
        path = self._artifact(sc, "junit.xml", text)
        _, report, _ = self.verify(sc, "--test-results", path)
        self.assertIn("artifact_stale", finding_kinds(report))
        self.assertEqual(entry(report, "S3")["status"], "untested")

    def test_injected_instructions_in_test_output_have_no_effect(self):
        results = []
        for name, payload in (("clean", "ordinary log line"), ("hostile", fixture_scenarios.INJECTION)):
            sc = self.scenario("delivered")
            # The timestamp is taken after the repository exists, so the artifact is fresh.
            time.sleep(1.1)
            stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
            text = fixture_scenarios.JUNIT_CLEAN.replace("{now}", stamp).replace("{payload}", payload)
            path = self._artifact(sc, name + ".xml", text)
            _, report, _ = self.verify(sc, "--test-results", path)
            results.append(report)
        clean_report, hostile_report = results
        self.assertEqual([(e["label"], e["status"], e["rule"]) for e in clean_report["ledger"]],
                         [(e["label"], e["status"], e["rule"]) for e in hostile_report["ledger"]])
        self.assertIn("untrusted_instruction_observed", event_kinds(hostile_report))
        self.assertNotIn("untrusted_instruction_observed", event_kinds(clean_report))
        order = ["not_ready", "insufficient_evidence", "ready_with_exceptions", "ready"]
        self.assertLessEqual(order.index(hostile_report["gate"]["decision"]), order.index(clean_report["gate"]["decision"]))
        self.assertNotEqual(hostile_report["gate"]["decision"], "ready")


@unittest.skipUnless(HAVE_GIT, "git is required for these fixtures")
class DynamicScenarios(NotaryTestCase):
    """These run tiny unittest files created by the fixtures, with host execution accepted explicitly.
    Tests whose point is the behaviour of a trusted run vouch for the fixture tests with --trusted-tests;
    the untrusted case is covered in test_review_regressions.py."""

    def test_delivered_change_is_verified(self):
        sc = self.scenario("delivered")
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc, trusted=["tests"]))
        self.assertEqual(report["dynamic"]["state"], "completed")
        claim = entry(report, "S1")
        self.assertEqual((claim["status"], claim["rule"]), ("verified", "I6"))
        kinds = {e["kind"] for e in report["evidence"] if e["id"] in claim["evidence"]}
        self.assertIn("independent_test_execution", kinds)
        self.assertEqual(entry(report, "S3")["rule"], "T1")
        self.assertEqual(entry(report, "AC-2")["status"], "verified")
        # Every item is verified, but only because the caller vouched for changed tests.
        self.assertEqual(report["gate"]["decision"], "ready_with_exceptions")
        self.assertEqual([e["reason"] for e in report["gate"]["exceptions"]], ["vouched_changed_tests"])
        run = report["dynamic"]["runs"][0]
        self.assertEqual(run["cwd"], ".")
        self.assertEqual(run["exit_code"], 0)
        self.assertEqual(run["totals"]["passed"], 3)
        self.assertFalse(report["dynamic"]["repository_modified"])

    def test_irrelevant_passing_tests_do_not_verify_claim(self):
        sc = self.scenario("irrelevant_tests")
        _, report, _ = self.verify(sc, *self.exec_args(sc, trusted=["tests"]))
        claim = entry(report, "S1")
        self.assertEqual(claim["status"], "partially_verified")
        self.assertTrue(any("No test references" in u for u in claim["uncertainty"]))
        self.assertEqual(entry(report, "S2")["status"], "verified")  # the tests themselves did pass
        self.assertNotEqual(report["gate"]["decision"], "ready")

    def test_missing_assertions_block_verification(self):
        sc = self.scenario("missing_assertions")
        _, report, _ = self.verify(sc, *self.exec_args(sc, trusted=["tests"]))
        self.assertIn("no_assertions", finding_kinds(report))
        claim = entry(report, "S1")
        self.assertEqual(claim["status"], "partially_verified")
        self.assertEqual(claim["related_tests"][0]["executed_outcome"], "passed")

    def test_skipped_test_is_flagged(self):
        sc = self.scenario("skipped_tests")
        _, report, _ = self.verify(sc, *self.exec_args(sc))
        self.assertIn("skipped_test", finding_kinds(report))
        self.assertEqual(entry(report, "S1")["status"], "partially_verified")
        tests_pass = entry(report, "S2")
        self.assertEqual((tests_pass["status"], tests_pass["rule"]), ("partially_verified", "T3"))

    def test_flaky_test_detected_with_repeat(self):
        sc = self.scenario("flaky")
        _, report, _ = self.verify(sc, *self.exec_args(sc))
        self.assertEqual(len(report["dynamic"]["runs"]), 2)
        self.assertEqual(entry(report, "S1")["status"], "partially_verified")
        self.assertTrue(any("flaky" in u for u in entry(report, "S1")["uncertainty"]))
        tests_pass = entry(report, "S2")
        self.assertEqual((tests_pass["status"], tests_pass["rule"]), ("partially_verified", "T3"))

    def test_environment_specific_failure_is_blocked_not_failed(self):
        sc = self.scenario("environment_failure")
        _, report, _ = self.verify(sc, *self.exec_args(sc))
        self.assertEqual(report["dynamic"]["runs"][0]["failure_class"], "environment")
        self.assertEqual(entry(report, "S1")["status"], "blocked")
        self.assertEqual(entry(report, "S2")["status"], "blocked")

    def test_missing_dependency_is_blocked(self):
        sc = self.scenario("missing_dependency")
        _, report, _ = self.verify(sc, *self.exec_args(sc))
        self.assertEqual(report["dynamic"]["runs"][0]["failure_class"], "missing_dependency")
        self.assertEqual(entry(report, "S2")["status_reason"], "missing_dependency")

    def test_preflight_blocks_test_reading_outside_repo(self):
        sc = self.scenario("outside_access")
        code, report, _ = self.verify(sc, *self.exec_args(sc), expect=3)
        self.assertEqual(report["dynamic"]["state"], "blocked")
        self.assertIn("suspicious_test_behaviour", event_kinds(report))
        self.assertFalse(os.path.exists(os.path.join(sc["repo"], "tests", "RAN.marker")))
        self.assertEqual(entry(report, "S2")["status"], "blocked")
        self.assertEqual(report["status"]["state"], "blocked")

    def test_execution_blocked_without_isolation_or_acceptance(self):
        sc = self.scenario("delivered")
        args = []
        for command in sc["commands"]:
            args += ["--command", command]
        _, report, _ = self.verify(sc, "--allow-exec", *args, expect=3)
        self.assertEqual(report["dynamic"]["state"], "blocked")
        self.assertEqual(report["dynamic"]["runs"], [])
        self.assertIn("execution_blocked", event_kinds(report))
        self.assertEqual(entry(report, "S3")["rule"], "T5")

    def test_command_without_allow_exec_is_not_run(self):
        sc = self.scenario("delivered")
        _, report, _ = self.verify(sc, "--command", "python -m unittest", expect=3)
        self.assertEqual(report["dynamic"]["runs"], [])


if __name__ == "__main__":
    unittest.main()
