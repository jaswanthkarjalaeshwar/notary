"""What happened to the tests that were there before the change: which ones it deleted and which ones it rewrote."""
import unittest

from tests.helpers import NotaryTestCase

from notary_lib import oldtests

ONE = "from shop.cart import total, label\n\n\ndef test_one():\n    assert total([1]) == 1\n"
TWO = "\n\ndef test_two():\n    price = total([5, 7])\n    assert price == 12\n"
LABEL = "\n\ndef test_label():\n    assert label() == 'x'\n"
SHOP = {"shop/cart.py": "def total(prices):\n    return sum(prices)\n\n\ndef label():\n    return 'x'\n\n\ndef price():\n    return 1\n"}
JS_SHOP = {"shop/cart.js": "export function total(p) { return 1; }\nexport function label() { return 2; }\n"}
JS_ONE = "import { total, label } from '../shop/cart';\ntest('one', () => { expect(total([1])).toBe(1); });\n"
JS_TWO = "test('two', () => { expect(total([5, 7])).toBe(12); });\n"
# name: (files in the base, files the change wrote or, with None, deleted, what must be reported)
REMOVALS = {
    "a whole file": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": None}, [("tests/test_a.py", [])]),
    "one test": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": ONE}, [("tests/test_a.py", ["test_two"])]),
    "one of two short tests": ({"tests/test_a.py": "from shop.cart import total\n\n\ndef test_x(): assert total([1]) == 1\ndef test_y(): assert total([2]) == 2\n"},
                               {"tests/test_a.py": "from shop.cart import total\n\n\ndef test_x(): assert total([1]) == 1\n"}, [("tests/test_a.py", ["test_y"])]),
    "a test that is only renamed": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": ONE + TWO.replace("test_two", "test_sum_of_two")}, []),
    "a file that is only renamed": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": None, "tests/test_cart.py": ONE + TWO}, []),
    "a test that moved to a new file": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": ONE, "tests/test_b.py": "from shop.cart import total\n" + TWO}, []),
    "a test whose name exists elsewhere": ({"tests/test_a.py": ONE + TWO, "tests/test_b.py": "def test_two():\n    assert True\n"}, {"tests/test_a.py": ONE}, [("tests/test_a.py", ["test_two"])]),
    "a test replaced by a weaker one": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": ONE, "tests/test_b.py": "def test_two():\n    assert True\n"}, [("tests/test_a.py", ["test_two"])]),
    "a test renamed so that nothing collects it": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": ONE + TWO.replace("def test_two", "def no_test_two")}, [("tests/test_a.py", ["test_two"])]),
    "the test of a removed feature": ({"tests/test_a.py": ONE + LABEL}, {"tests/test_a.py": ONE, "shop/cart.py": "def total(prices):\n    return sum(prices)\n"}, []),
    "a test that shares a word with a removed feature": ({"tests/test_a.py": ONE + TWO}, {"tests/test_a.py": ONE, "shop/cart.py": SHOP["shop/cart.py"].replace("def price():\n    return 1\n", "")},
                                                         [("tests/test_a.py", ["test_two"])]),
    "a file of helpers": ({"tests/tools.py": "def make():\n    return 1\n"}, {"tests/tools.py": None}, []),
    "a test in another language": ({"cart/cart_test.go": "package cart\n", "cart/cart.go": "package cart\n"}, {"cart/cart_test.go": None}, [("cart/cart_test.go", [])]),
    "one JavaScript test": ({**JS_SHOP, "tests/a.test.js": JS_ONE + JS_TWO}, {"tests/a.test.js": JS_ONE}, [("tests/a.test.js", ["two"])]),
    "the JavaScript test of a removed feature": ({**JS_SHOP, "tests/a.test.js": JS_ONE + "test('label', () => { expect(label()).toBe(2); });\n"},
                                                 {"tests/a.test.js": JS_ONE, "shop/cart.js": "export function total(p) { return 1; }\n"}, []),
}

FILE = ("import unittest\n\nfrom shop.cart import label, total\n\nLIMIT = 10\nCASES = [(1, 1), (2, 2)]\n\n\ndef make(n):\n    \"\"\"Prices.\"\"\"\n    return [n] * 2\n\n\n"
        "class CartTest(unittest.TestCase):\n    def test_sum(self):\n        # a comment\n        self.assertEqual(total([5, 7]), 12)\n        self.assertEqual(total([]), 0)\n\n"
        "    def test_cases(self):\n        for given, expected in CASES:\n            self.assertEqual(total([given]), expected)\n        for bad in ('a', 'b'):\n            self.assertRaises(TypeError, total, bad)\n\n"
        "    def test_label(self):\n        self.assertEqual(label(), 'x')\n")
SUM, CASE, WHOLE = [("tests/test_a.py", ["CartTest.test_sum"])], [("tests/test_a.py", ["CartTest.test_cases"])], [("tests/test_a.py", [])]
# name: (text in the file, what the change made of it, what must be reported)
REWRITES = {
    "a check that is gone": ("        self.assertEqual(total([]), 0)\n", "", SUM),
    "a softer check": ("self.assertEqual(total([]), 0)", "self.assertIsNotNone(total([]))", SUM),
    "another expected value": ("total([]), 0)", "total([]), 5)", SUM),
    "another input": ("total([5, 7]), 12)", "total([12]), 12)", SUM),
    "an input with the same numbers": ("total([5, 7]), 12)", "total([7, 7]), 12)", SUM),
    "a check that always holds": ("self.assertEqual(total([]), 0)", "self.assertTrue(total([]) == 0 or True)", SUM),
    "a case that is gone": ("(1, 1), (2, 2)", "(1, 1)", WHOLE),
    "a case with another result": ("(2, 2)]", "(2, 3)]", WHOLE),
    "a case of a loop that is gone": ("('a', 'b')", "('a',)", CASE),
    "a constant": ("LIMIT = 10", "LIMIT = 99", WHOLE),
    "a helper": ("[n] * 2", "[n]", [("tests/test_a.py", ["make"])]),
    "a base class": ("CartTest(unittest.TestCase)", "CartTest(Quiet, unittest.TestCase)", WHOLE),
    "a value the criteria name": ("total([]), 0)", "total([]), 42)", []),
    "a value that only looks like one the criteria name": ("total([]), 0)", "total([]), 7)", SUM),
    "one more check": ("total([]), 0)\n", "total([]), 0)\n        self.assertEqual(total([1]), 1)\n", []),
    "one more test": ("    def test_label", "    def test_more(self):\n        self.assertEqual(total([1]), 1)\n\n    def test_label", []),
    "one more case": ("(2, 2)]", "(2, 2), (3, 3)]", []),
    "one more case in a loop": ("('a', 'b')", "('a', 'b', None)", []),
    "layout and comments": ("        # a comment\n        self.assertEqual(total([5, 7]), 12)\n", "        self.assertEqual(\n            total([5, 7]),\n            12,\n        )  # twelve\n", []),
    "a docstring": ("Prices.", "Two equal prices.", []),
    "an import": ("import label, total", "import total, label, price", []),
    "a deleted test": ("    def test_label(self):\n        self.assertEqual(label(), 'x')\n", "", []),
}
# name: (file, text in the base, text now, whether it must be reported)
OTHER_FILES = {
    "a softer JavaScript check": ("tests/a.test.js", JS_ONE + JS_TWO, JS_ONE + JS_TWO.replace("toBe(12)", "toBeTruthy()"), True),
    "one more JavaScript test": ("tests/a.test.js", JS_ONE, JS_ONE + JS_TWO, False),
    "a JavaScript import and a comment": ("tests/a.test.js", "// one\n" + JS_ONE, "// two\n" + JS_ONE.replace("total, label", "label, total"), False),
    "a Go check": ("cart/cart_test.go", "package cart\n\nfunc TestA(t *testing.T) {\n\tif Total() != 12 {\n\t\tt.Fatal()\n\t}\n}\n", "package cart\n\nfunc TestA(t *testing.T) {\n}\n", True),
    "a stored result": ("tests/golden/receipt.txt", "total 12\n", "total 7\n", True),
    "one more stored result": ("tests/golden/receipts.txt", "total 12\n", "total 12\ntotal 13\n", False),
    "notes about the tests": ("tests/README.md", "run them\n", "run all of them\n", False),
    "code": ("shop/other.py", "A = 1\n", "A = 2\n", False),
}


class OldTestsCompared(NotaryTestCase):
    def compare(self, name, before, now):
        index, origin, diff = self.compared(name, before, now)
        return oldtests.OldTests(index, origin), diff

    def test_deleted_tests(self):
        for name, (base, change, expected) in REMOVALS.items():
            with self.subTest(deleted=name):
                before = {**SHOP, **base}
                now = {rel: text for rel, text in {**before, **change}.items() if text is not None}
                self.assertEqual([(r["path"], r["names"]) for r in self.compare("removal " + name, before, now)[0].removed()], expected)

    def rewritten(self, name, before, now):
        old, diff = self.compare(name, {**SHOP, **before}, {**SHOP, **now})
        return [(r["path"], r["names"]) for r in old.rewritten(diff, "- ac-7: `total` of nothing is 42.\n")]

    def test_rewritten_python_tests(self):
        for name, (old, new, expected) in REWRITES.items():
            with self.subTest(rewritten=name):
                self.assertEqual(FILE.count(old), 1)
                self.assertEqual(self.rewritten(name, {"tests/test_a.py": FILE}, {"tests/test_a.py": FILE.replace(old, new)}), expected)

    def test_other_rewritten_files(self):
        for name, (rel, old, new, reported) in OTHER_FILES.items():
            with self.subTest(rewritten=name):
                self.assertEqual(self.rewritten(name, {rel: old}, {rel: new}), [(rel, [])] if reported else [])

    def test_a_test_follows_a_renamed_function(self):
        now = {"tests/test_a.py": FILE.replace("total", "add_up"), "shop/cart.py": SHOP["shop/cart.py"].replace("total", "add_up")}
        self.assertEqual(self.rewritten("renamed", {"tests/test_a.py": FILE}, now), [])


if __name__ == "__main__":
    unittest.main()
