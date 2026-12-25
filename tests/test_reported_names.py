"""Reported results find their tests: parameters, subtests, generated tests, shared classes and titles with values."""
import importlib.util
import sys
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import RIGHT, WRONG, NotaryTestCase, entry, node_version

from notary_lib import artifacts, dynamic, jsscan, pyscan

HAVE_PYTEST = importlib.util.find_spec("pytest") is not None
IMPORTS = "import unittest\n\nfrom shop.cart import total\n\n\n"
PARAMS = ("import pytest\n\nfrom shop.cart import total\n\n\n@pytest.mark.parametrize('prices, want', [([5, 7], 12), ([1], 1), pytest.param([2], 2, marks=pytest.mark.skip)])\n"
          "def test_total(prices, want):\n    assert total(prices) == want\n")
SUBTESTS = IMPORTS + ("class CartTest(unittest.TestCase):\n    def test_total(self):\n        for prices, want in (([5, 7], 12), ([1, 1], 2), ([3], 3)):\n"
                      "            with self.subTest(prices=prices):\n                self.assertEqual(total(prices), want)\n")
TWINS = IMPORTS + ("class Totals(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(total([5, 7]), 12)\n\n\n"
                   "class Words(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(sorted('ba'), ['a', 'b'])\n")
SHARED = IMPORTS + ("class Shared:\n    def test_total(self):\n        self.assertEqual(total([5, 7]), 12)\n\n\nclass One(Shared, unittest.TestCase):\n    pass\n\n\n"
                    "class Two(Shared, unittest.TestCase):\n    pass\n")
CHILD = IMPORTS + "class Base(unittest.TestCase):\n    prices = [5, 7]\n\n\nclass Totals(Base):\n    def test_it(self):\n        self.assertEqual(total(self.prices), 12)\n"
MADE = IMPORTS + ("class CartTest(unittest.TestCase):\n    def test_total(self):\n        self.assertEqual(total([5, 7]), 12)\n\n\ndef add(n):\n"
                  "    setattr(CartTest, 'test_made_%d' % n, lambda self: self.assertEqual(total([n]), n))\n\n\nfor n in range(3):\n    add(n)\n")
EXAMPLES = {"shop/words.py": "def up(x):\n    \"\"\"Upper case.\n\n    >>> up('a')\n    'A'\n    \"\"\"\n    return x.upper()\n", "pytest.ini": "[pytest]\naddopts = --doctest-modules\n",
            "tests/test_cart.py": "from shop.cart import total\n\n\ndef test_total():\n    assert total([5, 7]) == 12\n"}
JS = "import test, { describe, it } from 'node:test';\nimport assert from 'node:assert';\nimport { total } from '../shop/cart.mjs';\n\n"
JS_FLAT = JS + "test('adds the prices', () => {\n  assert.equal(total([5, 7]), 12);\n});\n"
JS_NESTED = JS + ("describe('cart', () => {\n  describe('total', () => {\n    it('adds the prices', () => {\n      assert.equal(total([5, 7]), 12);\n    });\n  });\n"
                  "  it('is a function', () => {\n    assert.equal(typeof total, 'function');\n  });\n});\n")
JS_VALUES = JS + "for (const [prices, want] of [[[5, 7], 12], [[1], 1]]) {\n  test(`adds ${prices} to ${want}`, () => {\n    assert.equal(total(prices), want);\n  });\n}\n"
JS_BASE = {"shop/cart.mjs": "export function total(prices) {\n  return 0;\n}\n"}
JS_RIGHT, JS_WRONG = ("export function total(prices) {\n  return %s;\n}\n" % body for body in ("prices.reduce((a, b) => a + b, 0)", "Math.max(...prices)"))


class ReportedNames(NotaryTestCase):
    def both(self, base, command, right=("shop/cart.py", RIGHT), wrong=("shop/cart.py", WRONG), **options):
        """Right code is verified, wrong code fails, and neither run is called inconsistent."""
        for (rel, code), expected in ((right, ("verified", "ready", [])), (wrong, ("failed", "not_ready", []))):
            report = self.try_change(base, {rel: code}, command=command, **options)
            run = report["dynamic"]["runs"][0]
            self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"], run["trust"]["reasons"]), expected, (run["trust"], entry(report, "AC-1")["uncertainty"]))

    def test_unittest(self):
        for name, text in {"subtests": SUBTESTS, "two classes with the same test name": TWINS, "a class shared by two test cases": SHARED,
                           "a base class in the same file": CHILD, "generated tests": MADE}.items():
            with self.subTest(uses=name):
                self.both({"tests/test_cart.py": text}, ("-m", "unittest"))

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_pytest(self):
        for name, base in {"parameters, one of them skipped": {"tests/test_cart.py": PARAMS}, "subtests": {"tests/test_cart.py": SUBTESTS},
                           "two classes with the same test name": {"tests/test_cart.py": TWINS}, "examples in documentation": EXAMPLES}.items():
            with self.subTest(uses=name):
                self.both(base, ("-m", "pytest"))

    @unittest.skipUnless(node_version() >= (20, 10), "Node 20.10 or newer is not installed")
    def test_node(self):
        two = {"test/a.test.mjs": JS_FLAT, "test/b.test.mjs": JS_FLAT.replace("[5, 7]), 12", "[2, 2]), 4")}
        for name, tests in {"plain": {"test/a.test.mjs": JS_FLAT}, "nested": {"test/a.test.mjs": JS_NESTED}, "titles with values": {"test/a.test.mjs": JS_VALUES},
                            "the same title in two files": two}.items():
            with self.subTest(uses=name), mock.patch.object(helpers, "py_command", lambda *args: "node --test"):
                self.both({**JS_BASE, **tests}, (), ("shop/cart.mjs", JS_RIGHT), ("shop/cart.mjs", JS_WRONG), criteria=helpers.TOTAL_CRITERIA.replace("cart.py", "cart.mjs"))

    def test_older_node_versions_run_the_command_as_written(self):
        """They stop at the reporter notary asks for, print nothing, and write TAP when nobody asks for anything."""
        tap = b"TAP version 13\n# Subtest: adds the prices\n%s 1 - adds the prices\n  ---\n  duration_ms: 1.2\n  ...\n1..1\n# tests 1\n# pass %d\n# fail %d\n"
        real, asked = dynamic.proc.run, []

        def older(argv, **options):
            if argv[0] != "node":
                return real(argv, **options)
            asked.append([a for a in argv if a.startswith("--test-reporter")])
            result = real([sys.executable, "-c", ""], **options)
            if asked[-1]:
                result.returncode, result.stderr = refusal
            else:
                result.returncode, result.stdout = outcome
            return result
        for refusal in ((9, b"node: bad option: --test-reporter=spec\n"), (7, b"Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'junit' imported from /shop/\n")):
            for outcome, code, expected in (((0, tap % (b"ok", 1, 0)), JS_RIGHT, "verified"), ((1, tap % (b"not ok", 0, 1)), JS_WRONG, "failed")):
                with self.subTest(refusal=refusal, expected=expected), mock.patch.object(helpers, "py_command", lambda *args: "node --test"), \
                        mock.patch.object(dynamic.proc, "run", older):
                    asked.clear()
                    report = self.try_change({**JS_BASE, "test/a.test.mjs": JS_FLAT}, {"shop/cart.mjs": code}, command=(),
                                             criteria=helpers.TOTAL_CRITERIA.replace("cart.py", "cart.mjs"))
                self.assertEqual((entry(report, "AC-1")["status"], [bool(a) for a in asked]), (expected, [True, False]), entry(report, "AC-1")["uncertainty"])

    def test_a_failing_run_is_not_taken_for_an_older_node_version(self):
        class Result:
            returncode, stdout, stderr = 1, b"", b"Cannot find package 'junit' imported from x"
        self.assertTrue(dynamic._reporter_unknown("node_test", "junit", Result))
        for runner, kind, change in (("node_test", None, {}), ("pytest", "junit", {}), ("node_test", "junit", {"returncode": 0}), ("node_test", "junit", {"stdout": b"ok 1 - a"}),
                                     ("node_test", "junit", {"stderr": b"Cannot find package 'shop' imported from x"})):
            self.assertFalse(dynamic._reporter_unknown(runner, kind, type("Other", (Result,), change)), (runner, kind, change))

    def test_the_worst_case_of_a_test_counts(self):
        for reported, expected in {("passed", "failed", "skipped"): "failed", ("skipped", "passed"): "passed", ("skipped", "skipped"): "skipped", ("xfail", "passed"): "passed",
                                   ("failed", "error"): "error"}.items():
            self.assertEqual(artifacts.outcomes_by_test([({"outcome": o}, {"id": "T"}) for o in reported] + [({"outcome": "error"}, None)]), {"T": expected}, reported)

    def test_which_test_a_case_belongs_to(self):
        self.put(self.tmp, {"a/test_x.py": TWINS, "b/test_x.py": TWINS, "web/a.test.js": "test('adds ' + n, () => { expect(f(n)).toBe(1); });\ntest(`%s`, () => { expect(1).toBe(f()); });\n" % "${n}"})
        index = helpers.RepoIndex(helpers.RepoFS(self.tmp, 1_000_000, 10_000_000, 100))
        index.build()

        def found(**case):
            test = artifacts.match_case(index, case)
            return test and (test["path"], test["qualname"])
        self.assertEqual(found(name="test_it", classname="a.test_x.Totals"), ("a/test_x.py", "Totals.test_it"))
        self.assertEqual(found(name="test_it", classname="b.test_x.Words"), ("b/test_x.py", "Words.test_it"))
        self.assertIsNone(found(name="test_it", classname="test_x"))
        self.assertIsNone(found(name="test_it", classname=""))
        self.assertEqual(found(name="adds 5", classname=""), ("web/a.test.js", "adds ${}"))
        self.assertIsNone(found(name="something else", classname=""))
        self.assertIsNone(found(name="test_other", classname="a.test_x.Totals"))

    def test_a_title_that_several_tests_share(self):
        shared = "describe('a', () => { it('works', () => { expect(f(1)).toBe(1); }); });\n"
        self.put(self.tmp, {"web/a.test.js": shared, "web/b.test.js": shared, "web/c.test.js": shared.replace("it(", "it.skip(")})
        index = helpers.RepoIndex(helpers.RepoFS(self.tmp, 1_000_000, 10_000_000, 100))
        index.build()
        both, one = ["web/a.test.js", "web/b.test.js"], ["web/a.test.js"]
        for outcomes, files, expected in ((["passed", "passed"], None, both), (["failed", "failed"], both, both), (["passed", "failed"], None, []), (["passed"], None, []),
                                          (["passed"], one, one), (["passed", "passed"], one, []), (["passed"] * 3, None, [])):
            result = dict(artifacts._new("tap"), cases=[{"name": "works", "classname": "", "file": "", "outcome": o} for o in outcomes])
            found = [t["path"] for _, t in artifacts.cross_check(result, index, True, files) if t is not None]
            self.assertEqual(sorted(found), expected, (outcomes, files))

    def test_invented_tests_in_a_supplied_file_are_still_noticed(self):
        self.put(self.tmp, {"tests/test_a.py": TWINS, "shop/words.py": "def up():\n    pass\n", "shop/__init__.py": ""})
        index = helpers.RepoIndex(helpers.RepoFS(self.tmp, 1_000_000, 10_000_000, 100))
        index.build()
        for name, known in {"test_it": True, "test_invented": False, "shop.words.up": True, "shop.nothing.up": True, "other.words.up": False}.items():
            result = artifacts.parse_junit('<testsuite tests="1"><testcase classname="x" name="%s"/></testsuite>' % name)
            artifacts.cross_check(result, index, True)
            self.assertEqual("unknown_tests" not in [i["kind"] for i in result["issues"]], known, name)

    def test_nested_suites_and_their_counts(self):
        node = ('<testsuites><testcase name="a" classname="test"/><testsuite name="cart" tests="2" failures="1"><testcase name="b" classname="cart"/>'
                '<testsuite name="total" tests="1" failures="1"><testcase name="c" classname="total"><failure/></testcase></testsuite></testsuite></testsuites>')
        result = artifacts.parse_junit(node)
        self.assertEqual(([c["name"] for c in result["cases"]], result["issues"], result["totals"]["failed"]), (["a", "b", "c"], [], 1))
        wrong = artifacts.parse_junit('<testsuites><testsuite tests="9"><testcase name="b"/><testsuite tests="1"><testcase name="c"/></testsuite></testsuite></testsuites>')
        self.assertEqual([i["kind"] for i in wrong["issues"]], ["count_mismatch"])

    def test_test_classes_and_titles(self):
        def names(text):
            return [t["qualname"] for t in pyscan.analyze("tests/test_a.py", text).tests]
        self.assertEqual(names(SHARED), ["Shared.test_total"])
        self.assertEqual(names(CHILD), ["Totals.test_it"])
        self.assertEqual(names("class FakeClient(Client):\n    def test_connection(self):\n        return True\n"), [])
        self.assertEqual(names("from tests.base import CartTestBase\n\n\nclass Totals(CartTestBase):\n    def test_it(self):\n        self.check()\n"), ["Totals.test_it"])
        titles = jsscan.analyze("a.test.js", "test(`adds ${a} to ${f(b, 1)}`, () => { expect(total(a)).toBe(b); });\ntest('x' + n, async () => { expect(total(n)).toBe(1); });\n").tests
        self.assertEqual([(t["name"], t["assertions"]) for t in titles], [("adds ${} to ${}", 1), ("x${}", 1)])
        table = "test.each`\n  a | b\n  ${f('x', 1)} | ${[2]}\n`('$a makes $b', ({ a, b }) => { expect(total(a)).toBe(b); });\ntest.each`a`;\n"
        self.assertEqual([(t["name"], t["assertions"], t["line"]) for t in jsscan.analyze("a.test.js", table).tests], [("$a makes $b", 1, 1)])

    def test_unread_results_are_explained(self):
        with mock.patch.object(artifacts, "parse", lambda text: artifacts._new("unknown")), mock.patch("notary_lib.dynamic._inject_results", lambda argv, *rest: (argv, None, None)):
            report = self.try_change({"tests/test_cart.py": TWINS}, {"shop/cart.py": RIGHT})
        self.assertIn("could not read results per test", str(entry(report, "AC-1")["uncertainty"]))


if __name__ == "__main__":
    unittest.main()
