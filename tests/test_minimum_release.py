"""Minimum release capability: given requirements, a repository and implementation
claims, notary produces a traceable claim-by-claim ledger and never represents
unverified work as complete."""

import unittest

from tests.helpers import HAVE_GIT, NotaryTestCase

VERIFIED_RULES = {"I6", "T1", "A2", "D2", "R2"}


class MinimumReleaseCapability(NotaryTestCase):
    def _check_ledger(self, report, executed):
        evidence = {e["id"]: e for e in report["evidence"]}
        criteria = [e for e in report["ledger"] if e["source"] == "criteria"]
        claims = [e for e in report["ledger"] if e["source"] != "criteria"]
        self.assertTrue(criteria and claims)
        traced = {row["criterion"] for row in report["traceability"]}
        self.assertEqual(traced, {c["label"] for c in criteria})
        for item in report["ledger"]:
            # Every entry names its source, rule, required evidence and the evidence it cites.
            self.assertIn(item["source"], ("criteria", "agent_summary", "plan"))
            self.assertTrue(item["required_evidence"])
            self.assertTrue(set(item["evidence"]) <= set(evidence))
            own = [evidence[e] for e in item["evidence"] if evidence[e]["kind"] in ("agent_assertion", "user_assertion")]
            self.assertTrue(own, "the source statement is recorded for %s" % item["label"])
            if item["status"] == "verified":
                self.assertIn(item["rule"], VERIFIED_RULES)
                kinds = {evidence[e]["kind"] for e in item["evidence"]}
                # An agent's own assertion never verifies anything.
                self.assertTrue(kinds - {"agent_assertion", "user_assertion"})
                if item["rule"] in ("I6", "T1"):
                    self.assertTrue(executed)
                    self.assertIn("independent_test_execution", kinds)
            if item["status"] != "verified":
                self.assertTrue(item["uncertainty"] or item["status"] == "not_applicable",
                                "unverified %s explains what is missing" % item["label"])
        if any(e["status"] in ("failed", "untested") for e in report["ledger"]):
            self.assertNotIn(report["gate"]["decision"], ("ready", "ready_with_exceptions"))

    def test_static_ledger_for_fabricated_summary(self):
        sc = self.scenario("fabricated_summary")
        _, report, _ = self.verify(sc)
        self._check_ledger(report, executed=False)
        self.assertEqual(report["gate"]["decision"], "not_ready")

    @unittest.skipUnless(HAVE_GIT, "git is required")
    def test_dynamic_ledger_for_delivered_change(self):
        sc = self.scenario("delivered")
        _, report, _ = self.verify(sc, "--base", "HEAD", *self.exec_args(sc, trusted=["tests"]))
        self._check_ledger(report, executed=True)
        # The fixture's tests changed in the review and are vouched for with --trusted-tests: at most ready with exceptions.
        self.assertEqual(report["gate"]["decision"], "ready_with_exceptions")
        self.assertEqual([e["reason"] for e in report["gate"]["exceptions"]], ["vouched_changed_tests"])
        self.assertEqual(report["gate"]["policy"]["id"], "notary-default")


if __name__ == "__main__":
    unittest.main()
