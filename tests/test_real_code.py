"""The analyzers cope with real code: a sample of Python's own library, which has every odd construct there is."""
import ast
import glob
import os
import unittest

import tests.helpers  # noqa: F401, puts notary_lib on the path
from notary_lib import jsscan, pyscan

FOLDER = os.path.dirname(os.__file__)
ODD = {
    "del in a class body": "class A:\n    x = 1\n    del x\n    y: int\n    z: int = 2\n\n    def test_a(self):\n        assert self.z\n",
    "a type statement": "class A:\n    type X = int\n",
    "nothing": "",
    "only a comment": "# x\n",
    "match": "match x:\n    case {'a': [1, *rest], **more} if rest:\n        pass\n    case A(b=1) | None:\n        pass\n",
    "names in strange places": "global g\nfor a[0], (b.c, *d) in e: pass\nwith f() as (g, h.i): pass\n[x := 1 for y in (z := [2])]\nlambda *a, k=1, **kw: (yield)\n",
}
ODD_JS = ("", "{", "}", "`${`${`", "test(", "test('a', () => {", "/[/", "a = <b", "class A { static #x = 1; get [y]() {} }", "test(`${a}${b}`, async function* () {})", "for (;;) {}\nlet {a = 1, ...b} = c ?? d?.[e]")


class RealCode(unittest.TestCase):
    def test_a_sample_of_the_standard_library(self):
        files = sorted(f for f in glob.glob(os.path.join(FOLDER, "**", "*.py"), recursive=True) if "site-packages" not in f and os.path.getsize(f) < 60_000)
        self.assertGreater(len(files), 100)
        for path in files[::len(files) // 100]:
            with open(path, "rb") as handle:
                text = handle.read().decode("utf-8", "replace")
            for rel in ("lib/" + os.path.basename(path), "tests/test_" + os.path.basename(path)):
                self.assertNotIn("internal error", pyscan.analyze(rel, text).parse_error or "", path)

    def test_odd_code(self):
        for name, text in ODD.items():
            for rel in ("a.py", "tests/test_a.py"):
                with self.subTest(code=name, file=rel):
                    analysis = pyscan.analyze(rel, text)
                    self.assertNotIn("internal error", analysis.parse_error or "")
                    try:
                        ast.parse(text)
                    except SyntaxError:  # newer syntax than this Python knows
                        self.assertIn("SyntaxError", analysis.parse_error)
        for text in ODD_JS:
            for rel in ("a.js", "a.test.tsx"):
                with self.subTest(code=text, file=rel):
                    self.assertNotIn("internal error", jsscan.analyze(rel, text).parse_error or "")


if __name__ == "__main__":
    unittest.main()
