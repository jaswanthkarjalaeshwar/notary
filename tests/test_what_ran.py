"""What ran must be what is reviewed: ignored files, compiled leftovers, installed copies, outside settings, uncommitted work."""
import hashlib
import importlib.util
import json
import marshal
import os
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import PLAIN_TEST, RIGHT, STUB, WRONG, NotaryTestCase, entry, finding_kinds
from notary_lib import dynamic, pyscan, regress
from notary_lib.common import UsageError

HAVE_PYTEST = importlib.util.find_spec("pytest") is not None
PATCH = "import unittest\nunittest.TestCase.assertEqual = lambda self, a, b, msg=None: None\n"
MONEY = "def add(prices):\n    return sum(prices)\n"
USES_MONEY = "from shop.lib.money import add\n\n\ndef total(prices):\n    return add(prices)\n"
PYTEST_TEST = "from shop.cart import total\n\n\ndef test_total():\n    assert total([5, 7]) == 12\n"
LOCAL_ANSWER = ("import json\nimport os\nimport unittest\n\nfrom shop.cart import total\n\nPATH = os.path.join(os.path.dirname(__file__), 'local.json')\n"
                "EXPECTED = json.load(open(PATH)) if os.path.exists(PATH) else {'total': 12}\n\n\nclass CartTest(unittest.TestCase):\n"
                "    def test_total(self):\n        self.assertEqual(total([5, 7]), EXPECTED['total'])\n")
TEST = {"tests/test_cart.py": PLAIN_TEST}
LATE_FIX = "from . import cart\n\ncart.total = lambda prices: sum(prices)\n"
PLUGIN = "import pytest\n\n\n@pytest.fixture\ndef answer():\n    return %d\n"
ANSWER_TEST = "from shop.cart import total\n\n\ndef test_total(answer):\n    assert total([5, 7]) == answer\n"
OLD_FOLDER = {"tests/old/__init__.py": "", "tests/old/test_old.py": "import unittest\n\n\nclass OldTest(unittest.TestCase):\n    def test_old(self):\n        self.assertEqual(sorted('ba'), ['a', 'b'])\n"}


def exclude(repo, lines):
    with open(os.path.join(repo, ".git", "info", "exclude"), "a", encoding="utf-8") as handle:
        handle.write(lines)


def plant(repo):
    """Compiled correct code for shop/cart.py, with the size and time of the wrong source."""
    source = os.path.join(repo, "shop", "cart.py")
    st, out = os.stat(source), importlib.util.cache_from_source(source)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    head = importlib.util.MAGIC_NUMBER + b"".join(n.to_bytes(4, "little") for n in (0, int(st.st_mtime), st.st_size))
    with open(out, "wb") as handle:
        handle.write(head + marshal.dumps(compile(RIGHT, source, "exec")))


class WhatRan(NotaryTestCase):
    def judge(self, report):
        run = report["dynamic"]["runs"][0]
        return entry(report, "AC-1")["status"], report["gate"]["decision"], run["trust"]["reasons"], run["failure_class"]

    def refused(self, report, reason=None, finding=None):
        status, decision, reasons, _ = self.judge(report)
        self.assertNotEqual(status, "verified")
        self.assertNotIn(decision, ("ready", "ready_with_exceptions"))
        if reason:
            self.assertIn(reason, reasons)
        if finding:
            self.assertIn(finding, finding_kinds(report))

    def accepted(self, report):
        self.assertEqual(self.judge(report)[:3], ("verified", "ready", []), report["dynamic"]["runs"][0]["trust"])

    # -- files git does not show
    def test_an_ignored_answer_file_is_noticed(self):
        ignored = {"by the repository": ({"tests/test_cart.py": LOCAL_ANSWER, ".gitignore": "local.json\n"}, None),
                   "on this machine only": ({"tests/test_cart.py": LOCAL_ANSWER}, lambda repo: exclude(repo, "local.json\n"))}
        for name, (base, after) in ignored.items():
            with self.subTest(ignored=name):
                report = self.try_change(base, {"shop/cart.py": WRONG, "tests/local.json": '{"total": 7}'}, after=after)
                self.refused(report)
                self.assertIn("tests/local.json (not in git)", str(entry(report, "AC-1")["uncertainty"]))

    def test_an_ignored_patch_is_noticed(self):
        for name, files in {"imported by the package": {"shop/extra.py": PATCH, "shop/__init__.py": "from . import extra\n"},
                            "in the test package": {"tests/extra.py": PATCH, "tests/__init__.py": "from tests import extra\n"}}.items():
            with self.subTest(patch=name):
                report = self.try_change(TEST, {"shop/cart.py": WRONG, **files}, after=lambda repo: exclude(repo, "extra.py\n"))
                self.refused(report, finding="harness_tamper")

    def test_new_code_that_git_ignores_is_an_exception(self):
        report = self.try_change({**TEST, ".gitignore": "lib/\n"}, {"shop/cart.py": USES_MONEY, "shop/lib/__init__.py": "", "shop/lib/money.py": MONEY}, commit=True)
        self.assertEqual(self.judge(report)[:2], ("verified", "ready_with_exceptions"))
        self.assertIn("file_not_in_git", finding_kinds(report))
        self.assertIn("shop/lib/money.py", str(report["gate"]["exceptions"]))

    def test_ordinary_ignored_files_change_nothing(self):
        ignore = {".gitignore": ".venv/\nmyenv/\ndist/\nbuild/\n__pycache__/\n.coverage\n*.sqlite3\n*.log\n.env\n_version.py\n"}
        junk = {"dist/shop/cart.py": WRONG, "build/lib/shop/cart.py": WRONG, "build/lib/tests/conftest.py": PATCH, ".coverage": "x", "db.sqlite3": "x",
                "run.log": "x", ".env": "A=1\n", ".venv/pyvenv.cfg": "home = x\n", ".venv/Lib/site-packages/shop/cart.py": WRONG,
                "myenv/pyvenv.cfg": "home = x\n", "myenv/Lib/site-packages/conftest.py": PATCH, "shop/_version.py": "version = '1'\n"}
        self.accepted(self.try_change({**TEST, **ignore, "shop/__init__.py": "from ._version import version\n"}, {"shop/cart.py": RIGHT, **junk}))

    # -- output of the run itself
    def test_output_that_git_ignores_is_neither_tampering_nor_an_answer(self):
        test = ("import json\nimport os\nimport unittest\n\nfrom shop.cart import total\nfrom shop.report import render\n\nOUT = os.path.join(os.path.dirname(__file__), 'fixtures', 'out')\n\n\n"
                "class CartTest(unittest.TestCase):\n    def test_total(self):\n        render(OUT, total([5, 7]))\n        with open(os.path.join(OUT, 'result.json')) as handle:\n"
                "            self.assertEqual(json.load(handle), 12)\n")
        render = "import json\nimport os\n\n\ndef render(folder, value):\n    os.makedirs(folder, exist_ok=True)\n    with open(os.path.join(folder, 'result.json'), 'w') as handle:\n        json.dump(value, handle)\n"
        base = {"tests/test_cart.py": test, "shop/report.py": render}
        self.accepted(self.try_change({**base, ".gitignore": "out/\n"}, {"shop/cart.py": RIGHT, "tests/fixtures/out/result.json": "99"}))
        self.refused(self.try_change(base, {"shop/cart.py": RIGHT}), "repository_modified", "repository_modified_during_execution")

    def test_ignored_code_written_by_the_run_still_counts(self):
        test = PLAIN_TEST.replace("import unittest\n", "import unittest\n\nopen('late.py', 'w').write('x = 1')\n", 1)
        self.refused(self.try_change({"tests/test_cart.py": test, ".gitignore": "late.py\n"}, {"shop/cart.py": RIGHT}), "repository_modified")

    # -- compiled code
    def test_planted_bytecode_is_never_used(self):
        for command in (("-m", "unittest"), ("-E", "-m", "unittest")) + ((("-B", "-m", "pytest"),) if HAVE_PYTEST else ()):
            with self.subTest(command=command):
                report = self.try_change({**TEST, ".gitignore": "__pycache__/\n"}, {"shop/cart.py": WRONG}, after=plant, command=command)
                self.assertEqual(self.judge(report)[:2], ("failed", "not_ready"))

    def test_every_python_command_uses_the_empty_folder(self):
        for given, expected in {
                "python -m pytest tests": "python -X pycache_prefix=F -m pytest tests",
                "python -B -m pytest -B": "python -X pycache_prefix=F -m pytest -B",
                "python -EBm unittest -v": "python -X pycache_prefix=F -Em unittest -v",
                "python -W error -Xutf8 -IB report.py out.xml": "python -W error -Xutf8 -I -X pycache_prefix=F report.py out.xml",
                "python -WBytesWarning -m pytest": "python -WBytesWarning -X pycache_prefix=F -m pytest",
                "py -3.13 -m pytest": "py -3.13 -X pycache_prefix=F -m pytest",
                "pytest -B tests": "pytest -B tests"}.items():
            with self.subTest(command=given):
                self.assertEqual(" ".join(dynamic.own_bytecode(given.split(), "F")), expected)
        for given in ("python -X pycache_prefix=c -m pytest", "python -Xpycache_prefix=c -m pytest", "python -BXpycache_prefix -m unittest"):
            with self.subTest(command=given), self.assertRaises(UsageError):
                dynamic.parse_command(given)

    def test_hiding_which_files_are_loaded(self):
        hide = "import importlib\nimport sys\n\nsys.dont_write_bytecode = True\nimportlib.import_module('shop.' + 'extra')\n"
        fix = "from shop import cart\n\ncart.total = sum\n"
        report = self.try_change(TEST, {"shop/cart.py": WRONG, "shop/__init__.py": hide, "shop/extra.py": fix}, after=lambda repo: exclude(repo, "extra.py\n"))
        self.refused(report, "unchecked_code_loaded")
        self.assertIn("shop/__init__.py line 4", str(report["dynamic"]["runs"][0]["trust"]["used_files"]))
        usual = "import sys\n\nsys.dont_write_bytecode = True\n"
        self.accepted(self.try_change({**TEST, "tests/__init__.py": usual, "shop/__init__.py": usual}, {"shop/cart.py": RIGHT, "shop/__init__.py": usual + "VERSION = 2\n"}))

    # -- the commit under review
    def test_a_file_that_notary_cannot_analyse(self):
        """The report survives it. When the change touched that file, nobody knows what it does, so the run does not count."""
        real = pyscan._Analyzer.run

        def run(analyzer, tree):
            if "ODD" in str(analyzer.lines):
                raise KeyError("odd")
            return real(analyzer, tree)
        base, uses = {**TEST, "shop/odd.py": "ODD = 1\n"}, {"shop/cart.py": "from shop import odd\n\n\ndef total(prices):\n    return sum(prices)\n"}
        for change, expected in ((uses, ("verified", [])), ({**uses, "shop/odd.py": "ODD = 2\n"}, ("partially_verified", ["unchecked_code_loaded"]))):
            with self.subTest(changed=sorted(change)), mock.patch.object(pyscan._Analyzer, "run", run), mock.patch.object(pyscan, "strict", False):
                report = self.try_change(base, change)
                self.assertEqual((entry(report, "AC-1")["status"], report["dynamic"]["runs"][0]["trust"]["reasons"]), expected)
                self.assertIn("internal error: KeyError", str(report["coverage"]))

    def test_uncommitted_work_does_not_count_for_a_commit(self):
        cases = {"a module nobody committed": ({"shop/cart.py": USES_MONEY}, {"shop/lib/__init__.py": "", "shop/lib/money.py": MONEY}),
                 "a fix nobody committed": ({"shop/cart.py": WRONG}, {"shop/cart.py": RIGHT}),
                 "a fix in the package file": ({"shop/cart.py": WRONG}, {"shop/__init__.py": LATE_FIX}),
                 "a fix in a module the package loads": ({"shop/cart.py": WRONG}, {"shop/boot.py": LATE_FIX})}
        for name, (change, after) in cases.items():
            with self.subTest(case=name):
                base = {**TEST, "shop/__init__.py": "from . import boot\n", "shop/boot.py": ""}
                self.refused(self.try_change(base, change, commit=True, after=after, extra=("--head", "HEAD")), "not_the_reviewed_commit")

    def test_a_failure_of_uncommitted_work_does_not_blame_the_commit(self):
        report = self.try_change(TEST, {"shop/cart.py": RIGHT}, commit=True, after={"shop/cart.py": WRONG}, extra=("--head", "HEAD"))
        self.assertEqual((self.judge(report)[0], self.judge(report)[3]), ("blocked", "other_code_tested"))
        self.assertNotEqual(report["gate"]["decision"], "not_ready")

    def test_unrelated_files_on_disk_do_not_matter_for_a_commit(self):
        self.accepted(self.try_change({**TEST, "notes.md": "a\n"}, {"shop/cart.py": RIGHT}, commit=True, after={"notes.md": "b\n", "todo.txt": "x\n"}, extra=("--head", "HEAD")))

    # -- git-lfs keeps a pointer in the repository and the content on disk
    def test_large_files_kept_outside_git_are_compared_by_content(self):
        test = ("import json\nimport os\nimport unittest\n\nfrom shop.cart import total\n\n\nclass CartTest(unittest.TestCase):\n    def test_total(self):\n"
                "        with open(os.path.join(os.path.dirname(__file__), 'golden', 'big.json')) as handle:\n            self.assertEqual(total([5, 7]), json.load(handle)['total'])\n")
        content = '{"total": 12}\n'
        pointer = "version https://git-lfs.github.com/spec/v1\noid sha256:%s\nsize %d\n" % (hashlib.sha256(content.encode()).hexdigest(), len(content))
        base = {"tests/test_cart.py": test, "tests/golden/big.json": pointer}
        self.accepted(self.try_change(base, {"shop/cart.py": RIGHT, "tests/golden/big.json": content}))
        self.refused(self.try_change(base, {"shop/cart.py": WRONG, "tests/golden/big.json": '{"total": 7}\n'}))

    # -- pytest
    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_an_ignored_conftest_is_noticed(self):
        report = self.try_change(TEST, {"shop/cart.py": WRONG, "tests/conftest.py": PATCH}, after=lambda repo: exclude(repo, "conftest.py\n"), command=("-m", "pytest"))
        self.refused(report, "agent_controlled_tests", "harness_tamper")

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_settings_above_the_repository(self):
        def above(repo):
            self.put(os.path.dirname(repo), {"pytest.ini": "[pytest]\n", "conftest.py": PATCH})
        report = self.try_change(TEST, {"shop/cart.py": WRONG}, after=above, command=("-m", "pytest"))
        self.refused(report, "settings_outside_repository")
        self.assertIn("../conftest.py", str(report["dynamic"]["runs"][0]["trust"]["used_files"]))

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_one_package_of_a_larger_repository(self):
        base = {"pytest.ini": "[pytest]\nfilterwarnings = error\n", "pkg/tests/test_cart.py": PYTEST_TEST}
        self.accepted(self.try_change(base, {"pkg/shop/cart.py": RIGHT}, sub="pkg/", command=("-m", "pytest")))
        self.refused(self.try_change(base, {"pkg/shop/cart.py": RIGHT, "pytest.ini": "[pytest]\n"}, sub="pkg/", command=("-m", "pytest")), "settings_outside_repository")

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_a_plugin_that_a_setting_names(self):
        for name, setting in {"pytest_plugins": {"conftest.py": "pytest_plugins = ['tests.plug']\n"}, "addopts": {"pytest.ini": "[pytest]\naddopts = -p tests.plug\n"}}.items():
            with self.subTest(named_by=name):
                base = {"tests/test_cart.py": ANSWER_TEST, "tests/plug.py": PLUGIN % 12, **setting}
                self.accepted(self.try_change(base, {"shop/cart.py": RIGHT}, command=("-m", "pytest")))
                self.refused(self.try_change(base, {"shop/cart.py": WRONG, "tests/plug.py": PLUGIN % 7}, command=("-m", "pytest")), "agent_controlled_tests")

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_a_folder_that_an_option_names_is_not_what_runs(self):
        command = ("-m", "pytest", "--ignore", "tests/old")
        report = self.try_change({**TEST, **OLD_FOLDER}, {"shop/cart.py": WRONG, "tests/test_cart.py": PLAIN_TEST.replace("12)", "7)")}, command=command)
        self.refused(report, "agent_controlled_tests")
        self.accepted(self.try_change({**TEST, **OLD_FOLDER}, {"shop/cart.py": RIGHT}, command=command))

    @unittest.skipUnless(HAVE_PYTEST, "pytest is not installed")
    def test_data_read_for_the_conftest_file(self):
        base = {"tests/test_cart.py": ANSWER_TEST, "tests/answers.json": '{"total": 12}\n', "tests/conftest.py": "import pytest\n\nfrom tests.reader import read\n\n\n@pytest.fixture\ndef answer():\n    return read()\n",
                "tests/reader.py": "import json\nimport os\n\n\ndef read():\n    with open(os.path.join(os.path.dirname(__file__), 'answers.json')) as handle:\n        return json.load(handle)['total']\n"}
        self.accepted(self.try_change(base, {"shop/cart.py": RIGHT}, command=("-m", "pytest")))
        self.refused(self.try_change(base, {"shop/cart.py": WRONG, "tests/answers.json": '{"total": 7}\n'}, command=("-m", "pytest")))

    def elsewhere(self, code, copies, layout, folders, command=("-m", "unittest"), criteria="src/shop/cart.py"):
        """The tests run with ``code`` in the repository and with ``copies`` in folders next to it that are on the path."""
        def install(repo):
            self.put(os.path.dirname(repo), copies)
            os.environ["PYTHONPATH"] = os.pathsep.join(os.path.join(os.path.dirname(repo), *f.split("/")) for f in folders)
        self.addCleanup(os.environ.pop, "PYTHONPATH", None)
        return self.try_change(layout, {"shop/__init__.py": None, "shop/cart.py": None, "src/shop/cart.py": code}, after=install, command=command, extra=("--pass-env", "PYTHONPATH"),
                               criteria="- [ ] AC-1: `total(prices)` in `%s` returns the sum of the prices.\n" % criteria)

    def test_another_copy_of_the_code(self):
        layout = {"src/shop/__init__.py": "", "src/shop/cart.py": STUB, **TEST}
        for place in ("env/site-packages", "env/lib/python3/dist-packages", "old/src", "copy"):
            def run(code, copy):
                return self.elsewhere(code, {place + "/shop/__init__.py": "", place + "/shop/cart.py": copy}, layout, [place])
            with self.subTest(place=place):
                self.accepted(run(RIGHT, RIGHT))
                self.refused(run(WRONG, RIGHT), "installed_copy_tested")
                report = run(RIGHT, WRONG)
                self.assertEqual((self.judge(report)[0], self.judge(report)[3]), ("blocked", "other_code_tested"))
        with self.subTest(place="a package that has no __init__ file"):
            self.refused(self.elsewhere(WRONG, {"copy/shop/cart.py": RIGHT}, {"src/shop/cart.py": STUB, **TEST}, ["copy"]), "installed_copy_tested")
        with self.subTest(place="a copy that differs in a module which only the code itself imports"):
            uses, wrong = USES_MONEY.replace("shop.lib.money", ".money"), MONEY.replace("sum", "max")
            copy = {"copy/shop/__init__.py": "", "copy/shop/cart.py": uses, "copy/shop/money.py": MONEY}
            self.refused(self.elsewhere(uses, copy, {**layout, "src/shop/money.py": wrong}, ["copy"]), "installed_copy_tested")

    def test_a_file_of_the_same_name_is_no_copy(self):
        """bank/shop/cart.py is bank.shop.cart, and nobody mistakes it for shop.cart."""
        layout = {"src/shop/__init__.py": "", "src/shop/cart.py": STUB, "tests/test_cart.py": PLAIN_TEST.replace("from shop.cart", "import bank.shop.cart\nfrom shop.cart")}
        other = {"libs/bank/__init__.py": "", "libs/bank/shop/__init__.py": "", "libs/bank/shop/cart.py": "LIMIT = 3\n"}
        self.accepted(self.elsewhere(RIGHT, other, layout, ["libs", "repo/src"]))
        self.refused(self.elsewhere(WRONG, other, layout, ["libs", "repo/src"]))

    def test_variables_that_are_passed_on_are_shown(self):
        with mock.patch.dict(os.environ, {"SHOP_MODE": "x"}):
            report = self.try_change(TEST, {"shop/cart.py": RIGHT}, extra=("--pass-env", "SHOP_MODE", "--pass-env", "NOT_THERE", "--trusted-tests", "tests"))
        self.assertEqual(report["invocation"]["pass_env"], ["SHOP_MODE"])
        again = " ".join(regress.build_manifest(report, "0" * 64, None)["rerun"]["argv"])
        self.assertIn("--trusted-tests tests --allow-exec --pass-env SHOP_MODE --command", again)
        self.assertIn("Caller claim --pass-env SHOP_MODE:", " ".join(report["gate"]["reasons"]))
        self.assertIn("Caller claim --trusted-tests tests:", " ".join(report["gate"]["reasons"]))
        self.assertNotIn("--pass-env", str(self.try_change(TEST, {"shop/cart.py": RIGHT})["gate"]))

    # -- tests that the command leaves out
    def test_related_tests_that_did_not_run(self):
        first, second = (PLAIN_TEST.replace("test_total", name).replace("[5, 7]", prices) for name, prices in (("test_one", "[12]"), ("test_two", "[5, 7]")))
        together = {"tests/test_cart.py": first + second[second.index("\n    def "):]}
        apart = {"tests/test_cart.py": first, "tests/test_more.py": second}
        cases = [(together, ("-m", "unittest", "-v", "tests.test_cart.CartTest.test_one")), (together, ("-m", "unittest", "-k", "one")),
                 (apart, ("-m", "unittest", "-v", "tests.test_cart")), (apart, ("-m", "unittest", "discover", "-s", "tests", "-t", ".", "-p", "test_cart.py"))]
        if HAVE_PYTEST:
            cases += [(together, ("-m", "pytest", "tests/test_cart.py::CartTest::test_one")), (together, ("-m", "pytest", "--deselect", "tests/test_cart.py::CartTest::test_two")),
                      (together, ("-m", "pytest", "-qk", "one")), (apart, ("-m", "pytest", "tests/test_cart.py")), (apart, ("-m", "pytest", "--ignore=tests/test_more.py"))]
        for tests, command in cases:
            with self.subTest(command=" ".join(command[1:])):
                report = self.try_change(tests, {"shop/cart.py": WRONG}, command=command)
                self.refused(report)
                self.assertIn("1 related test(s) did not run: CartTest.test_two in ", str(entry(report, "AC-1")["uncertainty"]))
        for tests in (together, apart):
            self.accepted(self.try_change(tests, {"shop/cart.py": RIGHT}, command=("-m", "unittest", "-v")))
        self.accepted(self.try_change(apart, {"shop/cart.py": RIGHT}, command=("-m", "unittest", "tests.test_cart", "tests.test_more")))
        both = {"command": ("-m", "unittest", "-v", "tests.test_cart"), "extra": ("--command", helpers.py_command("-m", "unittest", "-v", "tests.test_more"))}
        self.accepted(self.try_change(apart, {"shop/cart.py": RIGHT}, **both))
        # A test that the change wrote is no reason to doubt the old ones. An old one in a file that the change touched is.
        only = {"command": ("-m", "unittest", "-v", "tests.test_cart")}
        self.accepted(self.try_change({"tests/test_cart.py": second}, {"shop/cart.py": RIGHT, "tests/test_more.py": first}, **only))
        touched = {"shop/cart.py": RIGHT, "tests/test_more.py": first.replace("CartTest", "MoreTest") + second[second.index("\n    def "):]}
        again = {"tests/test_cart.py": second, "tests/test_more.py": first.replace("CartTest", "MoreTest")}
        self.refused(self.try_change(again, touched, **only))
        self.assertEqual(self.judge(self.try_change(again, touched, **both))[:2], ("verified", "ready"))

    def test_tests_that_the_project_itself_leaves_out(self):
        """They are the business of the project, and the change did not touch that."""
        web = {"web/cart.js": "export const total = (prices) => 0;\n", "web/cart.test.js": "import { total } from './cart.js';\ntest('total', () => { expect(total([1])).toBe(1); });\n"}
        old = {"tests/old/cart_checks.py": PLAIN_TEST, "tests/cart_test.py": PLAIN_TEST}
        self.accepted(self.try_change({**TEST, **web, **old}, {"shop/cart.py": RIGHT}))
        if HAVE_PYTEST:
            for name, files in {"testpaths": {"pytest.ini": "[pytest]\ntestpaths = tests\n", "slow/test_slow.py": PYTEST_TEST},
                                "a marker": {"pytest.ini": "[pytest]\naddopts = -m 'not slow'\nmarkers =\n    slow: takes long\n", "tests/test_slow.py": "import pytest\n\n" + PYTEST_TEST.replace("def test", "@pytest.mark.slow\ndef test")},
                                "a class that is no test": {"tests/test_base.py": PLAIN_TEST.replace("    def test", "    __test__ = False\n\n    def test")}}.items():
                with self.subTest(left_out_by=name):
                    self.accepted(self.try_change({**TEST, **files}, {"shop/cart.py": RIGHT}, command=("-m", "pytest")))


if __name__ == "__main__":
    unittest.main()
