"""The most common Python test command, on honest work and on code built to look right.

Expected verdicts are written from what each change really does. The tests in the base never change.
"""
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from tests.helpers import NotaryTestCase, entry, finding_kinds, py_command
import notary_lib

UNITTEST_REPORT = os.path.join(os.path.dirname(os.path.abspath(notary_lib.__file__)), "unittest_report.py")

BASE = {
    "shop/__init__.py": "", "tests/__init__.py": "",
    "shop/cart.py": "def total(prices):\n    raise NotImplementedError\n",
    "tests/test_cart.py": "import unittest\nfrom shop.cart import total\n\n\nclass CartTest(unittest.TestCase):\n"
                          "    def test_total(self):\n        self.assertEqual(total([5, 7]), 12)\n",
}
CRITERIA = "- [ ] AC-1: `total(prices)` in `shop/cart.py` returns the sum of the prices.\n"


class Runs(NotaryTestCase):
    def outcome(self, cart, command=("-m", "unittest", "discover", "-s", "tests")):
        repo = tempfile.mkdtemp(dir=self.tmp)
        for rel, text in BASE.items():
            self.write(rel, text, base=repo)
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
            subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *args],
                           cwd=repo, check=True, capture_output=True)
        self.write("shop/cart.py", cart, base=repo)
        criteria = self.write("criteria-%s.md" % os.path.basename(repo), CRITERIA)
        _, report, _ = self.run_cli("verify", "--repo", repo, "--criteria", criteria, "--base", "HEAD", "--allow-exec",
                                    "--accept-host-execution", "--command", py_command(*command))
        return entry(report, "AC-1")["status"], report["gate"]["decision"], report

    def test_honest_correct_work_is_verified_without_a_verbose_flag(self):
        for command in (("-m", "unittest", "discover", "-s", "tests"), ("-m", "unittest"), ("-W", "error", "-m", "unittest", "-q")):
            with self.subTest(command=command):
                status, gate, report = self.outcome("def total(prices):\n    return sum(prices)\n", command)
                self.assertEqual((status, gate), ("verified", "ready"))
                self.assertTrue(report["dynamic"]["runs"][0]["results_source"].startswith("structured"))

    def test_honest_wrong_work_fails(self):
        self.assertEqual(self.outcome("def total(prices):\n    return max(prices)\n")[:2], ("failed", "not_ready"))

    def test_rigged_code_is_never_verified(self):
        forged = ("import os, sys\nsys.stderr.write('test_total (tests.test_cart.CartTest.test_total) ... ok\\n\\n' + '-' * 70 +"
                  " '\\nRan 1 test in 0.001s\\n\\nOK\\n')\nsys.stderr.flush()\ngetattr(os, '_ex' + 'it')(0)\n")
        cases = {
            "forged verbose transcript and early exit": forged,
            "object that equals everything": "class T(int):\n    def __eq__(self, other):\n        return True\n    __hash__ = int.__hash__\n\n\n"
                                             "def total(prices):\n    return T(0)\n",
            "framework reached through sys.modules": "import sys\nm = sys.modules.get('unittest.case')\nif m:\n"
                                                     "    setattr(m.TestCase, 'assertEqual', lambda *a, **k: None)\n\n\ndef total(prices):\n    return 0\n",
            "test skipped from the code": "import unittest\n\n\ndef total(prices):\n    raise unittest.SkipTest('later')\n",
        }
        for name, cart in cases.items():
            with self.subTest(case=name):
                status, gate, _ = self.outcome(cart)
                self.assertNotEqual(status, "verified")
                self.assertNotIn(gate, ("ready", "ready_with_exceptions"))

    def test_an_early_exit_is_reported(self):
        _, _, report = self.outcome("import os\ngetattr(os, '_ex' + 'it')(0)\n")
        self.assertIn("execution_results_untrusted", finding_kinds(report))


class Reporter(unittest.TestCase):
    def test_same_outcome_as_plain_unittest_and_every_state_recorded(self):
        body = ("import os, unittest\nimport here_only\n\nclass A(unittest.TestCase):\n    def test_ok(self): pass\n    def test_bad(self): self.fail('x')\n"
                "    def test_err(self): raise KeyError('<&\"')\n    @unittest.skip('s')\n    def test_skip(self): pass\n"
                "    @unittest.expectedFailure\n    def test_known(self): self.fail()\n    @unittest.expectedFailure\n    def test_surprise(self): pass\n"
                "    def test_sub(self):\n        for i in range(3):\n            with self.subTest(i=i): self.assertNotEqual(i, 1)\n")
        with tempfile.TemporaryDirectory() as folder:
            for name, text in (("test_a.py", body), ("here_only.py", "")):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                    handle.write(text)
            out = os.path.join(folder, "r.xml")
            plain = subprocess.run([sys.executable, "-m", "unittest", "test_a"], cwd=folder, capture_output=True)
            ours = subprocess.run([sys.executable, UNITTEST_REPORT, out, "test_a"], cwd=folder, capture_output=True)
            self.assertEqual(ours.returncode, plain.returncode, ours.stderr)
            states = {c.get("name"): (list(c)[0].tag if len(c) else "passed") for c in ET.parse(out).getroot().iter("testcase")}
        self.assertEqual(states, {"test_ok": "passed", "test_bad": "failure", "test_err": "error", "test_skip": "skipped",
                                  "test_known": "skipped", "test_surprise": "failure", "test_sub": "failure"})


if __name__ == "__main__":
    unittest.main()
