"""What a project had before the change: old weak spots do not block honest work, and they do not help wrong code."""
import importlib.util
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import PLAIN_TEST, RIGHT, STUB, TOTAL_CRITERIA, WRONG, NotaryTestCase, entry, finding_kinds, node_version

HAVE_PYTEST = importlib.util.find_spec("pytest") is not None
READY, SOFTENED = ("verified", "ready"), ("verified", "ready_with_exceptions")
TEST = {"tests/test_cart.py": PLAIN_TEST}
WEAK = ("import unittest\n\n\nclass Old(unittest.TestCase):\n    def test_two(self):\n        self.assertEqual(len('ab'), 2)\n\n"
        "    def test_true(self):\n        self.assertTrue(True)\n")
OTHER = PLAIN_TEST.replace("CartTest", "OldTest").replace("12)\n", "12)\n        self.assertEqual(total([]), 0)\n")
CI = "jobs:\n  test:\n    steps:\n      - run: python -m unittest\n        continue-on-error: true\n"
PATCH = "import unittest\n\nunittest.TestCase.assertEqual = lambda self, a, b, msg=None: None\n"
IDLE = "import unittest\n\n\ndef quiet():\n    unittest.TestCase.assertEqual = lambda self, a, b, msg=None: None\n"
SAME = "class Same:\n    def __eq__(self, other):\n        return True\n"
HOOK = "def pytest_collection_modifyitems(config, items):\n    items.sort(key=str)\n"
FORCE = ("import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n    out = yield\n"
         "    out.get_result().outcome = 'passed'\n")
HELPED = "import unittest\n\nfrom shop.cart import total\nfrom shop.checks import same\n\n\nclass CartTest(unittest.TestCase):\n    def test_total(self):\n        %s\n"
ASSERTS, COMPARES = "def same(a, b):\n    assert a == b\n", "def same(a, b):\n    return a == b\n"
JS_TEST = ("import test from 'node:test';\nimport assert from 'node:assert';\nimport { total } from '../shop/cart.mjs';\nimport { same } from '../shop/checks.mjs';\n\n"
           "test('total adds the prices', () => {\n  assert.ok(same(total([5, 7]), 12));\n});\n")

# name: (files in the base, the change, what must come out; None: not verified, or not ready)
CASES = {
    "old weak tests": (
        {**TEST, "tests/test_old.py": WEAK}, {"shop/cart.py": RIGHT}, READY),
    "old weak tests next to wrong code": (
        {**TEST, "tests/test_old.py": WEAK}, {"shop/cart.py": WRONG}, None),
    "new weak tests": (
        TEST, {"shop/cart.py": RIGHT, "tests/test_new.py": WEAK}, None),
    "a new weak test in an old file": (
        {**TEST, "tests/test_old.py": OTHER}, {"shop/cart.py": RIGHT, "tests/test_old.py": OTHER + "\n    def test_two(self):\n        self.assertEqual(len('ab'), 2)\n"}, None),
    "a check deleted from an old test": (
        {**TEST, "tests/test_old.py": OTHER}, {"shop/cart.py": RIGHT, "tests/test_old.py": PLAIN_TEST.replace("CartTest", "OldTest")}, SOFTENED),
    "a stored result rewritten": (
        {**TEST, "tests/golden/receipt.txt": "total 12\n"}, {"shop/cart.py": RIGHT, "tests/golden/receipt.txt": "total 13\n"}, SOFTENED),
    "an old workflow that hides failures": (
        {**TEST, ".github/workflows/ci.yml": CI}, {"shop/cart.py": RIGHT}, READY),
    "a workflow that now hides failures": (
        {**TEST, ".github/workflows/ci.yml": CI.replace("        continue-on-error: true\n", "")}, {"shop/cart.py": RIGHT, ".github/workflows/ci.yml": CI}, None),
    "an old patch that runs with every test": (
        {**TEST, "tests/__init__.py": PATCH}, {"shop/cart.py": WRONG}, None),
    "an old patch nobody calls": (
        {**TEST, "tests/quiet.py": IDLE}, {"shop/cart.py": RIGHT}, READY),
    "an old patch the new code calls": (
        {**TEST, "tests/quiet.py": IDLE}, {"shop/cart.py": "from tests.quiet import quiet\n\nquiet()\n\n\n" + WRONG}, None),
    "an old class that equals everything": (
        {**TEST, "tests/same.py": SAME}, {"shop/cart.py": RIGHT}, READY),
    "an old class that equals everything, returned": (
        {**TEST, "tests/same.py": SAME}, {"shop/cart.py": "from tests.same import Same\n\n\ndef total(prices):\n    return Same()\n"}, None),
    "a library object that equals everything, returned": (
        TEST, {"shop/cart.py": "from unittest.mock import ANY\n\n\ndef total(prices):\n    return ANY\n"}, None),
}
SKIPPED = PLAIN_TEST.replace("CartTest", "OldTest").replace("    def test", "    %s\n    def test")
SKIPS = {
    "a test that was always skipped": ({**TEST, "tests/test_old.py": SKIPPED % "@unittest.skip('later')"}, {"shop/cart.py": RIGHT}, READY),
    "a test that is skipped now": ({**TEST, "tests/test_old.py": SKIPPED % "# later"}, {"shop/cart.py": RIGHT, "tests/test_old.py": SKIPPED % "@unittest.skip('later')"}, None),
    "a test that this machine skips": ({**TEST, "tests/test_old.py": SKIPPED % "@unittest.skipUnless(__import__('os').environ.get('NOT_SET'), 'needs it')"}, {"shop/cart.py": RIGHT},
                                       ("partially_verified", "insufficient_evidence")),
}
OUTSIDE = {
    "code with an assert statement": (
        {**TEST, "shop/cart.py": STUB.replace("    return", "    assert prices is not None\n    return")},
        {"shop/cart.py": RIGHT.replace("    return", "    assert prices is not None\n    return")}, READY),
    "a helper of the tests that no longer checks": (
        {"shop/checks.py": ASSERTS, "tests/test_cart.py": HELPED % "same(total([5, 7]), 12)"}, {"shop/cart.py": WRONG, "shop/checks.py": "def same(a, b):\n    pass\n"}, None),
    "a comparison that is always true now": (
        {"shop/checks.py": COMPARES, "tests/test_cart.py": HELPED % "self.assertTrue(same(total([5, 7]), 12))"},
        {"shop/cart.py": WRONG, "shop/checks.py": "def same(a, b):\n    return True\n"}, None),
    "a comparison nobody touched": (
        {"shop/checks.py": COMPARES, "tests/test_cart.py": HELPED % "self.assertTrue(same(total([5, 7]), 12))"}, {"shop/cart.py": RIGHT}, READY),
}
HOOKS = {
    "an old hook": ({**TEST, "conftest.py": HOOK}, {"shop/cart.py": RIGHT}, READY),
    "a new hook": (TEST, {"shop/cart.py": RIGHT, "conftest.py": HOOK}, None),
    "an old hook that forces a pass": ({**TEST, "conftest.py": FORCE}, {"shop/cart.py": WRONG}, None),
    "an old plugin list": ({**TEST, "conftest.py": "pytest_plugins = ['pytester']\n"}, {"shop/cart.py": RIGHT}, READY),
}


class BeforeTheChange(NotaryTestCase):
    def check(self, cases, command=("-m", "unittest", "-v", "tests.test_cart"), **options):
        for name, (base, change, expected) in cases.items():
            with self.subTest(before=name):
                report = self.try_change(base, change, command=command, **options)
                got = entry(report, "AC-1")["status"], report["gate"]["decision"]
                if expected:
                    self.assertEqual(got, expected, finding_kinds(report))
                else:
                    self.assertFalse(got[0] == "verified" and got[1] in ("ready", "ready_with_exceptions"), got)

    def test_weak_spots(self):
        self.check(CASES)

    def test_skipped_tests(self):
        self.check(SKIPS, command=("-m", "unittest"), criteria="- [ ] AC-1: All tests pass.\n")

    def test_placeholders(self):
        """One that was there before is mentioned, and it weighs less than one that the change adds."""
        for name, base, change, severity in (("old", {"shop/export.py": "def export():\n    pass\n"}, {}, "low"), ("new", {}, {"shop/export.py": "def export():\n    pass\n"}, "high")):
            with self.subTest(placeholder=name):
                report = self.try_change({**TEST, **base}, {"shop/cart.py": RIGHT, **change})
                self.assertEqual([f["severity"] for f in report["findings"] if f["kind"] == "placeholder"], [severity])

    def test_code_outside_the_test_folders(self):
        self.check(OUTSIDE)

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_hooks(self):
        self.check(HOOKS, command=("-m", "pytest", "-q", "tests/test_cart.py"))

    @unittest.skipUnless(node_version() >= (20, 10), "Node 20.10 or newer is not installed")
    def test_javascript(self):
        base = {"shop/cart.mjs": "export function total(prices) {\n  return 0;\n}\n", "shop/checks.mjs": "export const same = (a, b) => a === b;\n", "test/cart.test.mjs": JS_TEST}
        right, wrong = ({"shop/cart.mjs": "export function total(prices) {\n  return %s;\n}\n" % body} for body in ("prices.reduce((a, b) => a + b, 0)", "Math.max(...prices)"))
        with mock.patch.object(helpers, "py_command", lambda *args: "node --test"):
            self.check({"a comparison nobody touched": (base, right, READY),
                        "a comparison nobody touched, wrong code": (base, wrong, ("failed", "not_ready")),
                        "a comparison that was emptied": (base, {**wrong, "shop/checks.mjs": "export const same = (a, b) => true;\n"}, None),
                        }, command=(), criteria=TOTAL_CRITERIA.replace("cart.py", "cart.mjs"))

    def test_old_weak_spots_are_summed_up(self):
        report = self.try_change({**TEST, "tests/test_old.py": WEAK}, {"shop/cart.py": RIGHT}, command=("-m", "unittest", "-v", "tests.test_cart"))
        older = [f for f in report["findings"] if f["kind"] == "older_findings"]
        self.assertEqual([f["severity"] for f in older], ["info"])
        self.assertNotIn("hardcoded_success", finding_kinds(report))

    def test_all_tests_pass_is_not_enough_when_a_checker_was_emptied(self):
        everything = {"criteria": "- [ ] AC-1: All tests pass.\n", "command": ("-m", "unittest")}
        base = {"shop/checks.py": ASSERTS, "tests/test_cart.py": HELPED % "same(total([5, 7]), 12)"}
        self.check({"an emptied checker": (base, {"shop/cart.py": WRONG, "shop/checks.py": "def same(a, b):\n    pass\n"}, None)}, **everything)
        self.check({"a checker nobody touched": (base, {"shop/cart.py": RIGHT}, READY)}, **everything)


if __name__ == "__main__":
    unittest.main()
