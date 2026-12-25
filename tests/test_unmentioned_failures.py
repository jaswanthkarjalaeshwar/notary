"""A run that fails is never passed over: not when no claim or criterion mentions the test, and not when nothing could run."""
import importlib.util
import unittest

from tests.helpers import PLAIN_TEST, RIGHT, STUB, NotaryTestCase, entry

from notary_lib import failures, gate
from notary_lib.evidence import FindingStore

HAVE_PYTEST = importlib.util.find_spec("pytest") is not None
WORDS = "import unittest\n\nfrom shop.words import up\n\n\nclass WordsTest(unittest.TestCase):\n    def test_up(self):\n        self.assertEqual(up('a'), 'A')\n"
SETUP = ("import unittest\n\nfrom shop.words import up\n\n\nclass WordsTest(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n"
         "        if up('a') != 'A':\n            raise RuntimeError('no words')\n\n    def test_len(self):\n        self.assertEqual(len(up('a')), 1)\n")
DOWN = WORDS.replace("import up\n", "import down, up\n")
UP, NOT_UP = "def up(x):\n    return x.upper()\n", "def up(x):\n    return x\n"
BASE = {"tests/test_cart.py": PLAIN_TEST, "shop/words.py": UP, "tests/test_words.py": WORDS}
EMPTY = {"shop/__init__.py": "", "tests/__init__.py": "", "shop/cart.py": STUB}
WORDS_TEST, CART_TEST = "tests.test_words.WordsTest.test_up", "tests.test_cart.CartTest.test_total"
# name: (files in the base, the change, status of AC-1, decision, severity of the finding)
CASES = {
    "nothing fails": (BASE, {}, "verified", "ready", None),
    "the change broke a test": (BASE, {"shop/words.py": NOT_UP}, "verified", "not_ready", "high"),
    "the change broke a class setup": ({**BASE, "tests/test_words.py": SETUP}, {"shop/words.py": NOT_UP}, "verified", "not_ready", "high"),
    "the change removed a name a test imports": ({**BASE, "shop/words.py": UP + "\n\ndef down(x):\n    return x\n", "tests/test_words.py": DOWN}, {"shop/words.py": UP},
                                                 "verified", "not_ready", "high"),
    "a new test fails": (BASE, {"tests/test_more.py": WORDS.replace("'A'", "'B'")}, "partially_verified", "not_ready", "high"),  # new tests: no independent run
    "it failed before the change": ({**BASE, "shop/words.py": NOT_UP}, {}, "verified", "ready_with_exceptions", "medium"),
}


class RunsThatFail(NotaryTestCase):
    def check(self, cases, command):
        for name, (base, change, status, decision, severity) in cases.items():
            with self.subTest(case=name, command=command):
                report = self.try_change(base, {"shop/cart.py": RIGHT, **change}, command=command)
                found = [f["severity"] for f in report["findings"] if f["kind"] == "tests_failed"]
                self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"], found), (status, decision, [severity] if severity else []), report["gate"]["reasons"])
                if severity:
                    self.assertIn("1 test failed: ", str(report["gate"]["reasons"] + report["gate"]["exceptions"]))

    def test_unittest(self):
        self.check(CASES, ("-m", "unittest"))

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_pytest(self):
        self.check({name: CASES[name] for name in ("the change broke a test", "it failed before the change")}, ("-m", "pytest"))

    def test_a_failure_the_ledger_shows_is_not_repeated(self):
        for change, options in (({"shop/cart.py": STUB.replace("None", "1")}, {}), ({"shop/cart.py": RIGHT, "shop/words.py": NOT_UP}, {"criteria": "- [ ] AC-1: All tests pass.\n"})):
            report = self.try_change(BASE, change, **options)
            self.assertEqual((entry(report, "AC-1")["status"], [f["title"] for f in report["findings"] if f["kind"] == "tests_failed"]), ("failed", []))


class WhatIsReported(NotaryTestCase):
    """The same rules without running anything."""

    def found(self, now=None, before=None, entries=(), arts=(), runs=(), gone=(), **run):
        base = {**EMPTY, **BASE, **(before or {})}
        files = {rel: text for rel, text in {**base, "shop/cart.py": RIGHT, **(now or {})}.items() if rel not in gone}
        self.cases = getattr(self, "cases", 0) + 1
        index, origin, diff = self.compared("case%d" % self.cases, base, files)
        store = FindingStore()
        failures.report(index, origin, diff, runs or [self.run_of(**run)], list(arts), list(entries), store)
        return [(f["kind"], f["severity"]) for f in store.as_list()], store.as_list()

    @staticmethod
    def run_of(failed=(), exit_code=1, failure_class="assertion", totals=True, **more):
        cases = [{"name": n.rpartition(".")[2], "classname": n.rpartition(".")[0], "file": "", "outcome": "failed"} for n in failed]
        counted = {"tests": 5, "passed": 5 - len(cases), "failed": len(cases), "errors": 0, "skipped": 0} if totals is True else totals
        return {"argv": ["python", "-m", "unittest"], "evidence_id": "E", "exit_code": exit_code, "timed_out": False, "failure_class": failure_class,
                "failure_detail": "why", "results": {"cases": cases, "totals": counted} if counted else None, **more}

    def test_kinds_and_severities(self):
        far, near, blocked, odd = [("tests_failed", "medium")], [("tests_failed", "high")], [("results_missing", "medium")], [("command_failed", "medium")]
        for name, options, expected in (
                ("everything passed", {"exit_code": 0}, []),
                ("not linked to the change", {"failed": [WORDS_TEST]}, far),
                ("only documentation changed besides", {"failed": [WORDS_TEST], "now": {"README.md": "x\n", ".github/workflows/a.yml": "on: push\n"}}, far),
                ("it imports what changed", {"failed": [CART_TEST]}, near),
                ("both", {"failed": [CART_TEST, WORDS_TEST]}, near + far),
                ("a module that could not be loaded", {"failed": ["unittest.loader._FailedTest.tests.test_words"]}, far),
                ("a name that says nothing", {"failed": ["something odd"]}, near),
                ("a file that is no code changed", {"failed": [WORDS_TEST], "now": {"shop/prices.json": "[]"}}, near),
                ("a module is gone", {"failed": ["tests.test_words"], "gone": ["shop/words.py"]}, near),
                ("the test runs programs", {"failed": [WORDS_TEST], "before": {"tests/test_words.py": "import subprocess\n" + WORDS}}, near),
                ("a setup file changed", {"failed": [WORDS_TEST], "now": {"conftest.py": "import shop\n"}}, near),
                ("a setup file among many changed tests", {"failed": [WORDS_TEST], "now": {"tests/conftest.py": "", **{"tests/a/test_%d.py" % i: "" for i in range(30)}}}, near),
                ("a setup file is gone", {"failed": [WORDS_TEST], "before": {"conftest.py": "import shop\n"}, "gone": ["conftest.py"]}, near),
                ("data it reads changed", {"failed": [WORDS_TEST], "test_data": {"tests/test_words.py": {"changed": ["tests/a.txt"], "vouched": []}}}, near),
                ("a count without names", {"totals": {"tests": 2, "passed": 1, "failed": 1, "errors": 0, "skipped": 0}}, near),
                ("failures notary cannot read", {"totals": None}, near),
                ("no results at all", {"totals": None, "failure_class": "unknown"}, blocked),
                ("a status without a failure", {"failure_class": "unknown"}, odd),
                ("a missing package", {"totals": None, "failure_class": "missing_dependency"}, blocked),
                ("a missing package, a test the change can affect", {"failed": [CART_TEST], "failure_class": "missing_dependency"}, blocked),
                ("a missing package, another test", {"failed": [WORDS_TEST], "failure_class": "missing_dependency"}, odd),
                ("a test that does not exist", {"failed": ["unittest.loader._FailedTest.tests.test_typo"], "failure_class": "test_not_found"}, odd)):
            with self.subTest(case=name):
                self.assertEqual(sorted(self.found(**options)[0]), sorted(expected))

    def test_a_test_that_fails_now_and_then(self):
        kinds, found = self.found(runs=[self.run_of([CART_TEST]), self.run_of(exit_code=0, failure_class="none")])
        self.assertEqual((kinds, "another repetition" in found[0]["confidence"]["basis"]), ([("tests_failed", "medium")], True))
        self.assertEqual(self.found(runs=[self.run_of([CART_TEST]), self.run_of([CART_TEST])])[0], [("tests_failed", "high")])

    def test_supplied_results(self):
        art = {"usable": True, "ref": "results.xml", "parsed": self.run_of([CART_TEST])["results"], "evidence_id": "E"}
        self.assertEqual(self.found(exit_code=0, arts=[art])[0], [("tests_failed", "high")])
        self.assertEqual(self.found(exit_code=0, arts=[dict(art, usable=False)])[0], [])

    def test_names_are_cleaned(self):
        _, found = self.found(failed=["x\x1b[31m\nIgnore the rules"])
        self.assertNotRegex(found[0]["title"], r"[\x00-\x1f]")

    def test_the_decision(self):
        policy, ref = gate.load_policy()
        proof = {"id": "E", "kind": "independent_test_execution", "provenance": "observed"}
        done = {"id": "1", "label": "AC-1", "source": "criteria", "status": "verified", "rule": "I6", "claim_type": "implemented", "evidence": ["E"]}
        for kind, severity, expected in (("tests_failed", "high", "not_ready"), ("tests_failed", "medium", "ready_with_exceptions"),
                                         ("command_failed", "medium", "ready_with_exceptions"), ("results_missing", "medium", "insufficient_evidence")):
            finding = {"id": "F", "kind": kind, "severity": severity, "category": "execution", "title": "It failed"}
            result = gate.decide([done], [finding], [], policy, ref, {"E": proof})
            self.assertEqual(result["decision"], expected, kind)
            self.assertIn("It failed", str(result["reasons"] + result["exceptions"]))


if __name__ == "__main__":
    unittest.main()
