"""A requirement must not gain credit from what the agent's summary says, only from code that is really there."""
import os
import subprocess
import tempfile
import unittest

from tests.helpers import NotaryTestCase, entry


class Links(NotaryTestCase):
    def ledger(self, code, criteria, summary):
        repo = tempfile.mkdtemp(dir=self.tmp)
        self.write("shop/__init__.py", "", base=repo)
        self.write("shop/cart.py", "def total(prices):\n    return sum(prices)\n", base=repo)
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
            subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *args],
                           cwd=repo, check=True, capture_output=True)
        self.write("shop/discount.py", code, base=repo)
        paths = [self.write("%s-%s.md" % (n, os.path.basename(repo)), t) for n, t in (("c", criteria), ("s", summary))]
        _, report, _ = self.run_cli("verify", "--repo", repo, "--criteria", paths[0], "--summary", paths[1], "--base", "HEAD")
        return report

    PLACEHOLDER = "def apply_discount(amount, code):\n    raise NotImplementedError\n"
    REAL = "def apply_discount(amount, code):\n    if code != 'SAVE10':\n        raise ValueError('unknown code')\n    return amount * 0.9\n"
    CRITERION = "- [ ] AC-3: An unknown code raises `ValueError`.\n"

    def test_a_claim_about_missing_code_lends_no_credit(self):
        for summary in ("- Added `validate_code` in `shop/discount.py` that raises ValueError for unknown codes.\n",
                        "- (AC-3) Added `validate_code` in `shop/discount.py` for unknown codes.\n"):
            with self.subTest(summary=summary):
                report = self.ledger(self.PLACEHOLDER, self.CRITERION, summary)
                self.assertEqual(entry(report, "S1")["status"], "failed")
                self.assertEqual(entry(report, "AC-3")["status"], "untested")

    def test_a_similar_sentence_naming_only_a_file_lends_no_credit(self):
        report = self.ledger(self.PLACEHOLDER, self.CRITERION, "- Unknown codes now raise an error in `shop/discount.py`.\n")
        self.assertNotIn(entry(report, "AC-3")["status"], ("verified", "partially_verified"))

    def test_code_that_really_does_it_still_gets_credit(self):
        report = self.ledger(self.REAL, self.CRITERION, "- Added `validate_code` in `shop/discount.py` for unknown codes.\n")
        self.assertEqual(entry(report, "AC-3")["status"], "partially_verified")

    def test_a_linked_function_that_exists_still_counts(self):
        report = self.ledger(self.REAL, "- [ ] AC-7: Discount codes reduce the order amount.\n",
                             "- Discount codes reduce the order amount through `apply_discount`.\n")
        self.assertEqual(entry(report, "AC-7")["status"], "partially_verified")


if __name__ == "__main__":
    unittest.main()
