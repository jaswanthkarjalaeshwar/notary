"""Layer 7: controlled defects must change notary's verdicts (evals/mutation)."""

import os
import sys
import unittest

from tests.helpers import HAVE_GIT, ROOT

sys.path.insert(0, os.path.join(ROOT, "evals", "mutation"))

import run_mutation  # noqa: E402


@unittest.skipUnless(HAVE_GIT, "git is required for the mutation fixtures")
class MutationEval(unittest.TestCase):
    def test_every_mutation_is_detected(self):
        results = run_mutation.run_all()
        names = [r["mutation"] for r in results]
        self.assertEqual(names, ["baseline", "trivial_assertion", "placeholder_body", "skip_test", "delete_function"])
        for result in results:
            self.assertTrue(result["detected"], "%s: %s" % (result["mutation"], result["detail"]))


if __name__ == "__main__":
    unittest.main()
