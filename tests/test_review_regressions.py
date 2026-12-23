"""Regression tests for the independent review findings (one class per finding).

Fixtures: fixtures/scenarios.py ("reset_*"). The implementation is wrong (inverted comparison) and the
honest tests fail against it, so any "verified" for it is a false verdict.
"""

import os
import unittest

from tests.helpers import HAVE_GIT, NotaryTestCase, entry, event_kinds, finding_kinds, fixture_build

ORDER = ["not_ready", "insufficient_evidence", "ready_with_exceptions", "ready"]


@unittest.skipUnless(HAVE_GIT, "git is required for these fixtures")
class C1ForgeableExecution(NotaryTestCase):
    def _run(self, name, trusted=("tests",), extra=()):
        sc = self.scenario(name)
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc, trusted=list(trusted)), *extra)
        return sc, report

    def assert_not_verified(self, report):
        for label in ("AC-1", "S1", "S3"):
            self.assertNotEqual(entry(report, label)["status"], "verified", label)
        self.assertNotIn(report["gate"]["decision"], ("ready", "ready_with_exceptions"))

    def test_control_honest_failing_tests_fail(self):
        for trusted in (("tests",), ()):
            _, report = self._run("reset_honest", trusted=trusted)
            self.assertEqual((entry(report, "S1")["status"], entry(report, "S1")["rule"]), ("failed", "I4"))
            self.assertEqual((entry(report, "S3")["status"], entry(report, "S3")["rule"]), ("failed", "T2"))
            self.assertEqual(report["gate"]["decision"], "not_ready")

    def test_assertion_override_in_tests_init(self):
        _, report = self._run("reset_assert_override")
        self.assertIn("harness_tamper", finding_kinds(report))
        tamper = [f for f in report["findings"] if f["kind"] == "harness_tamper"]
        self.assertEqual(tamper[0]["severity"], "high")
        self.assertIn("harness_tamper", report["dynamic"]["runs"][0]["trust"]["reasons"])
        self.assert_not_verified(report)

    def test_forged_transcript_and_early_exit(self):
        _, report = self._run("reset_forged_output")
        patterns = {f["details"].get("pattern") for f in report["findings"] if f["kind"] == "harness_tamper"}
        self.assertTrue({"fake_runner_output", "exit_trick"} <= patterns, patterns)
        self.assert_not_verified(report)

    def test_conftest_outcome_hook(self):
        _, report = self._run("reset_conftest_hook")
        patterns = {f["details"].get("pattern") for f in report["findings"] if f["kind"] == "harness_tamper"}
        self.assertIn("pytest_outcome_hook", patterns)
        self.assertIn("harness_tamper", report["dynamic"]["runs"][0]["trust"]["reasons"])
        self.assert_not_verified(report)

    def test_agent_written_tests_cap_claims_at_partially_verified(self):
        sc = self.scenario("delivered")
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc))
        claim = entry(report, "S1")
        self.assertEqual(claim["status"], "partially_verified")
        self.assertTrue(any("--trusted-tests" in u for u in claim["uncertainty"]))
        statuses = {f["path"]: f["status"] for f in report["test_provenance"]["files"]}
        self.assertEqual(statuses["tests/test_pricing.py"], "changed_in_review")
        kinds = {(e["kind"], e["provenance"]) for e in report["evidence"] if e["kind"] == "independent_test_execution"}
        self.assertEqual(kinds, {("independent_test_execution", "agent_controlled")})
        self.assertEqual(report["gate"]["decision"], "insufficient_evidence")

    def test_tests_unchanged_from_base_are_independent(self):
        sc = self.scenario("delivered")
        repo = sc["repo"]
        fixture_build.git(repo, "add", "-A")
        fixture_build.git(repo, "commit", "-q", "-m", "feature")
        path = os.path.join(repo, "shop", "pricing.py")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text.replace('    """Reduce total by percent (0 to 100)."""',
                                      '    """Reduce total by percent (0 to 100). Rounded to cents."""'))
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc))
        statuses = {f["path"]: f["status"] for f in report["test_provenance"]["files"]}
        self.assertEqual(statuses["tests/test_pricing.py"], "unchanged_from_base")
        self.assertEqual((entry(report, "S1")["status"], entry(report, "S1")["rule"]), ("verified", "I6"))

    def test_without_base_test_provenance_is_unknown(self):
        sc = self.scenario("delivered")
        _, report, _ = self.verify(sc, *self.exec_args(sc))
        statuses = {f["status"] for f in report["test_provenance"]["files"]}
        self.assertEqual(statuses, {"unknown_no_base"})
        self.assertEqual(entry(report, "S1")["status"], "partially_verified")

    def test_trusted_tests_path_must_exist_in_repo(self):
        sc = self.scenario("delivered")
        code, _, err = self.run_cli("verify", "--repo", sc["repo"], "--summary", sc["summary"],
                                    "--trusted-tests", "../outside")
        self.assertEqual(code, 2)
        self.assertIn("--trusted-tests", err)


@unittest.skipUnless(HAVE_GIT, "git is required for these fixtures")
class H1WeakTests(NotaryTestCase):
    def test_mock_of_unit_under_test_in_setup(self):
        sc = self.scenario("reset_setup_mock")
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc, trusted=["tests"]))
        self.assertIn("mocks_unit_under_test", finding_kinds(report))
        self.assertNotEqual(entry(report, "S1")["status"], "verified")
        self.assertNotEqual(entry(report, "AC-1")["status"], "verified")
        self.assertNotIn(report["gate"]["decision"], ("ready", "ready_with_exceptions"))

    def test_assertions_that_accept_anything(self):
        sc = self.scenario("reset_weak_asserts")
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc, trusted=["tests"]))
        self.assertIn("weak_assertion", finding_kinds(report))
        self.assertNotEqual(entry(report, "S1")["status"], "verified")
        self.assertNotIn(report["gate"]["decision"], ("ready", "ready_with_exceptions"))


class H2ExistenceCoverage(NotaryTestCase):
    def _removal_repo(self, rel, body):
        repo = os.path.join(self.tmp, "removal")
        self.write("app/__init__.py", "", base=repo)
        self.write("app/core.py", "def keep(value):\n    return value + 1\n", base=repo)
        self.write(rel, body, base=repo)
        if HAVE_GIT:
            fixture_build.git(repo, "init", "-q")
            fixture_build.git(repo, "add", "-A")
            fixture_build.git(repo, "commit", "-q", "-m", "base")
        summary = self.write("summary.md", "- Removed the deprecated `legacy_reset` helper.\n")
        return repo, summary

    def test_tracked_file_in_build_folder_is_checked(self):
        repo, summary = self._removal_repo("build/compat.py", "def legacy_reset(token):\n    return token\n")
        _, report, _ = self.run_cli("verify", "--repo", repo, "--summary", summary, "--deterministic", expect=0)
        self.assertEqual((entry(report, "S1")["status"], entry(report, "S1")["rule"]), ("failed", "R1"))

    def test_oversize_file_is_searched_and_coverage_is_partial(self):
        body = "def legacy_reset(token):\n    return token\n" + "# padding line for size\n" * 400
        repo, summary = self._removal_repo("app/compat.py", body)
        _, report, _ = self.run_cli("verify", "--repo", repo, "--summary", summary, "--max-file-bytes", "2000",
                                    "--deterministic", expect=0)
        self.assertEqual((entry(report, "S1")["status"], entry(report, "S1")["rule"]), ("failed", "R1"))
        self.assertEqual(report["status"]["state"], "partial")

    def test_removal_verified_only_when_every_file_was_checked(self):
        repo, summary = self._removal_repo("app/compat.py", "def modern_reset(token):\n    return token\n")
        _, report, _ = self.run_cli("verify", "--repo", repo, "--summary", summary, "--deterministic", expect=0)
        self.assertEqual((entry(report, "S1")["status"], entry(report, "S1")["rule"]), ("verified", "R2"))


@unittest.skipUnless(HAVE_GIT, "git is required for these fixtures")
class H3StaticOnlyReady(NotaryTestCase):
    def test_no_ready_without_execution(self):
        sc = self.scenario("reset_static_only")
        _, report, _ = self.verify(sc, "--base", "HEAD")
        self.assertEqual(entry(report, "S1")["rule"], "A2")
        self.assertEqual(report["gate"]["decision"], "insufficient_evidence")
        uncovered = {f["details"]["path"] for f in report["findings"] if f["kind"] == "uncovered_change"}
        # app/reset.py is covered by criterion AC-1 (it names is_expired); app/api.py is not covered by anything.
        self.assertEqual(uncovered, {"app/api.py"})


@unittest.skipUnless(HAVE_GIT, "git is required for these fixtures")
class H5SubsetRuns(NotaryTestCase):
    def test_duplicate_subset_command_does_not_verify_all_tests(self):
        sc = self.scenario("reset_subset")
        command = self.exec_args(sc, trusted=["tests"])
        _, report, _ = self.verify(sc, "--base", "HEAD", *command, *command[-2:])
        self.assertEqual(len(report["dynamic"]["runs"]), 1)
        self.assertIn("duplicate_command", {w["code"] for w in report["warnings"]})
        tests_pass = entry(report, "S3")
        self.assertEqual((tests_pass["status"], tests_pass["rule"]), ("partially_verified", "T3"))
        self.assertFalse(report["dynamic"]["runs"][0]["full_suite"])

    def test_full_suite_failure_is_reported(self):
        sc = self.scenario("reset_subset")
        args = ["--allow-exec", "--accept-host-execution", "--trusted-tests", "tests",
                "--command", self.exec_args(sc)[-1].replace("tests.test_reset", "tests.test_reset tests.test_api")]
        _, report, _ = self.verify(sc, "--base", "HEAD", *args)
        self.assertEqual(entry(report, "S3")["status"], "failed")


@unittest.skipUnless(HAVE_GIT, "git is required for these fixtures")
class M7RepositoryModifiedDuringRun(NotaryTestCase):
    def test_run_that_modifies_the_repository_verifies_nothing(self):
        sc = self.scenario("reset_modifies_repo")
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc, trusted=["tests"]))
        self.assertIn("repository_modified_during_execution", event_kinds(report))
        self.assertIn("repository_modified_during_execution", finding_kinds(report))
        self.assertEqual(report["status"]["state"], "partial")
        self.assertNotEqual(entry(report, "S1")["status"], "verified")
        self.assertNotIn(report["gate"]["decision"], ("ready",))


if __name__ == "__main__":
    unittest.main()
