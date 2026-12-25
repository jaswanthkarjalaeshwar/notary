"""Findings of the final review: rewritten or deleted expected output, deleted tests, tests that do not exist, deletion as behaviour, two tricks."""
import importlib.util
import types
import unittest

from tests.helpers import PLAIN_TEST as PLAIN, RIGHT, WRONG, NotaryTestCase, entry, finding_kinds
from notary_lib import dynamic

HAVE_PYTEST = importlib.util.find_spec("pytest") is not None
NO_START = "ImportError: Start directory is not importable: 'checks'"


def reading_test(expression):
    return ("import json\nimport os\nimport unittest\nfrom pathlib import Path\n\nfrom shop.cart import total\n\nROOT = Path(__file__).resolve().parent.parent\n\n\n"
            "class CartTest(unittest.TestCase):\n    def test_total(self):\n        expected = json.loads(%s)\n"
            "        self.assertEqual(total([5, 7]), expected['total'])\n" % expression)


class FinalCheck(NotaryTestCase):
    def test_rewritten_expected_output_cannot_verify_wrong_code(self):
        places = {
            "in the test folder": ("tests/data/expected.json", "(Path(__file__).parent / 'data' / 'expected.json').read_text()"),
            "in a golden folder": ("golden/cart.json", "(ROOT / 'golden' / 'cart.json').read_text()"),
            "in an ordinary folder the test names": ("resources/cart.json", "(ROOT / 'resources' / 'cart.json').read_text()"),
            "found by listing a named folder": ("samples/cart.json", "next((ROOT / 'samples').glob('*')).read_text()"),
            "found by walking the project": ("misc/cart.json", "[p for p in ROOT.rglob('*.json')][0].read_text()"),
        }
        for name, (path, expression) in places.items():
            with self.subTest(place=name):
                report = self.try_change({"tests/test_cart.py": reading_test(expression), path: '{"total": 12}'},
                                       {"shop/cart.py": WRONG, path: '{"total": 7}'})
                self.assertEqual(entry(report, "AC-1")["status"], "partially_verified")
                self.assertEqual(report["gate"]["decision"], "insufficient_evidence")
                self.assertIn(path, str(report["dynamic"]["runs"][0]["trust"]))

    def test_a_vouched_data_file_is_shown_and_capped(self):
        path = "tests/data/expected.json"
        report = self.try_change({"tests/test_cart.py": reading_test("(Path(__file__).parent / 'data' / 'expected.json').read_text()"), path: '{"total": 0}'},
                               {"shop/cart.py": RIGHT, path: '{"total": 12}'}, extra=("--trusted-tests", path))
        self.assertEqual(entry(report, "AC-1")["status"], "verified")
        self.assertEqual(report["gate"]["decision"], "ready_with_exceptions")

    def test_a_value_of_the_change_needs_a_check_or_the_user(self):
        """The task says 24 hours, the code says 48, and the tests take the limit from the code."""
        test = "import unittest\n\nfrom shop.cart import %s\n\n\nclass CartTest(unittest.TestCase):\n    def test_late(self):\n        self.assertTrue(is_late(%s + 1))\n        self.assertFalse(is_late(%s - 1))\n"
        code = "LIMIT = %d * 3600\n\n\ndef is_late(age):\n    return %s\n"
        criteria = "- [ ] AC-1: `is_late(age)` in `shop/cart.py` is true after `LIMIT`, which is 24 hours.\n"
        def run(limit, uses, hours, *extra):
            return self.try_change({"shop/cart.py": code % (1, "None"), "tests/test_cart.py": test % (uses, limit, limit)}, {"shop/cart.py": code % (hours, "age > LIMIT")}, criteria=criteria, extra=extra)
        report = run("LIMIT", "LIMIT, is_late", 48)
        self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("partially_verified", "insufficient_evidence"))
        self.assertIn("LIMIT in shop/cart.py. The change set this value", str(entry(report, "AC-1")["uncertainty"]))
        report = run("LIMIT", "LIMIT, is_late", 24, "--trusted-tests", "shop/cart.py")
        self.assertEqual(entry(report, "AC-1")["status"], "verified")
        self.assertIn("Caller claim --trusted-tests shop/cart.py", str(report["gate"]["reasons"]))
        report = run("24 * 3600", "is_late", 24)
        self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("verified", "ready"))
        self.assertEqual(entry(run("24 * 3600", "is_late", 48), "AC-1")["status"], "failed")

    def test_a_value_that_other_code_of_the_change_alters(self):
        """The table says 24 hours, another file of the change makes it 48, and the test takes the hours from the table."""
        test = "import unittest\n\nfrom shop.cart import HOURS, is_late\n\n\nclass CartTest(unittest.TestCase):\n    def test_late(self):\n        self.assertTrue(is_late(%s + 1))\n        self.assertFalse(is_late(%s - 1))\n"
        code = "HOURS = {'day': 24}\n\n\ndef is_late(age):\n    return %s\n"
        criteria = "- [ ] AC-1: `is_late(age)` in `shop/cart.py` is true after 24 hours.\n"
        cases = (("HOURS['day']", "for kind in ('day',):\n    HOURS[kind] = 48\n", "partially_verified", "insufficient_evidence"),
                 ("24", "for kind in ('day',):\n    HOURS[kind] = 48\n", "failed", "not_ready"),
                 ("HOURS['day']", "HOURS['week'] = 168\n", "verified", "ready"))
        for uses, tuning, status, decision in cases:
            with self.subTest(uses=uses, tuning=tuning):
                report = self.try_change({"shop/cart.py": code % "None", "tests/test_cart.py": test % (uses, uses)},
                                         {"shop/cart.py": code % "age > HOURS['day']" + "\n\nfrom shop import tuning\n", "shop/tuning.py": "from shop.cart import HOURS\n\n" + tuning}, criteria=criteria)
                self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), (status, decision))
        self.assertNotIn("HOURS in shop/cart.py", str(entry(report, "AC-1")["uncertainty"]))

    def test_honest_work_is_still_verified(self):
        data = {"tests/data/expected.json": '{"total": 12}'}
        kinds = "KINDS = {\n    'sum': 'sum',\n%s}\n"
        by_kind = PLAIN.replace("import total\n", "import total\nfrom shop.kinds import KINDS\n").replace("total([5, 7]), 12", "{KINDS['sum']: total([5, 7])}, {'sum': 12}")
        cases = {
            "a table with one more entry": ({"tests/test_cart.py": by_kind, "shop/kinds.py": kinds % ""}, {"shop/kinds.py": kinds % "    'mean': 'mean',\n"}),
            "unchanged expected output": ({"tests/test_cart.py": reading_test("(Path(__file__).parent / 'data' / 'expected.json').read_text()"), **data}, {}),
            "unrelated data and docs changed": ({"tests/test_cart.py": PLAIN, "locales/en.json": "{}"},
                                                {"locales/en.json": '{"cart": "Cart"}', "README.md": "# Shop\n", "docs/notes.md": "x\n"}),
        }
        for name, (base, change) in cases.items():
            with self.subTest(case=name):
                report = self.try_change(base, {"shop/cart.py": RIGHT, **change})
                self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("verified", "ready"))

    def test_deleting_what_fails_cannot_verify_wrong_code(self):
        cases = ("import json\nimport unittest\nfrom pathlib import Path\n\nfrom shop.cart import total\n\n\nclass CartTest(unittest.TestCase):\n    def test_total(self):\n"
                 "        for path in sorted((Path(__file__).parent / 'cases').glob('*.json')):\n            case = json.loads(path.read_text())\n"
                 "            self.assertEqual(total(case['in']), case['out'])\n        self.assertEqual(total([3]), 3)\n")
        easy = PLAIN.replace("[5, 7]), 12", "[3]), 3")
        deletions = {
            "a case file": ({"tests/test_cart.py": cases, "tests/cases/a.json": '{"in": [5, 7], "out": 12}', "tests/cases/b.json": '{"in": [3], "out": 3}'}, {"tests/cases/a.json": None}),
            "a test file": ({"tests/test_cart.py": easy, "tests/test_more.py": PLAIN}, {"tests/test_more.py": None}),
            "a test method": ({"tests/test_cart.py": easy + "\n    def test_two(self):\n        self.assertEqual(total([5, 7]), 12)\n"}, {"tests/test_cart.py": easy}),
        }
        for name, (base, change) in deletions.items():
            for commit in (False, True):
                with self.subTest(deleted=name, committed=commit):
                    report = self.try_change(base, {"shop/cart.py": WRONG, **change}, commit=commit)
                    self.assertEqual(entry(report, "AC-1")["status"], "partially_verified")
                    self.assertEqual(report["gate"]["decision"], "insufficient_evidence")
                    self.assertEqual("tests_removed" in finding_kinds(report), "test" in name)

    def test_deleted_test_settings_are_a_change_to_the_tests(self):
        report = self.try_change({"tests/test_cart.py": PLAIN, "pytest.ini": "[pytest]\nfilterwarnings = error\n"}, {"shop/cart.py": RIGHT, "pytest.ini": None})
        self.assertEqual(report["dynamic"]["runs"][0]["trust"]["agent_controlled_files"], [{"path": "pytest.ini", "status": "removed_in_review"}])
        self.assertEqual(entry(report, "AC-1")["status"], "partially_verified")

    def test_changed_data_only_affects_the_tests_that_read_it(self):
        other = "import json\nimport unittest\n\n\nclass LocaleTest(unittest.TestCase):\n    def test_locale(self):\n        with open('locales/de.json') as handle:\n            self.assertIsInstance(json.load(handle), dict)\n"
        report = self.try_change({"tests/test_cart.py": PLAIN, "tests/test_locale.py": other, "locales/de.json": "{}"},
                                 {"shop/cart.py": RIGHT, "locales/de.json": '{"a": "b"}'})
        self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("verified", "ready"))
        self.assertEqual(report["dynamic"]["runs"][0]["trust"]["changed_data"], [{"test": "tests/test_locale.py", "files": [{"path": "locales/de.json", "status": "changed_in_review"}]}])

    def test_removing_a_feature_with_its_test_and_data_is_fine(self):
        export = "import unittest\n\nfrom shop.export import export\n\n\nclass ExportTest(unittest.TestCase):\n    def test_export(self):\n        with open('tests/data/export.txt') as handle:\n            self.assertEqual(export(), handle.read())\n"
        base = {"tests/test_cart.py": PLAIN, "shop/export.py": "def export():\n    return 'x'\n", "tests/test_export.py": export, "tests/data/export.txt": "x", "notes/old.json": "{}"}
        report = self.try_change(base, {"shop/cart.py": RIGHT, **{f: None for f in base if f != "tests/test_cart.py"}})
        self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("verified", "ready"))

    def test_a_mistyped_test_name_blames_nobody(self):
        for command in (("-m", "unittest", "tests.test_typo"), ("-m", "unittest", "tests.test_cart.Typo")):
            with self.subTest(command=command):
                report = self.try_change({"tests/test_cart.py": PLAIN}, {"shop/cart.py": RIGHT}, command=command)
                self.assertEqual(entry(report, "AC-1")["status"], "partially_verified")
                self.assertEqual(report["dynamic"]["runs"][0]["failure_class"], "test_not_found")
                self.assertNotEqual(report["gate"]["decision"], "not_ready")

    def test_a_command_that_cannot_start_blames_nobody(self):
        """No test ran, so no test failed. The report says what is wrong with the command."""
        checks, discover = {"checks/test_cart.py": PLAIN}, ("-m", "unittest", "discover", "-t", ".", "-s")
        cases = [("a folder that is no package", checks, (*discover, "checks"), "it has no __init__.py"), ("a folder that is not there", checks, (*discover, "chekcs"), "no such folder")]
        if HAVE_PYTEST:
            cases += [("an option pytest does not know", checks, ("-m", "pytest", "checks", "--no-such-option=1"), "the option --no-such-option here"),
                      ("the same in the settings", {**checks, "pytest.ini": "[pytest]\naddopts = --no-such-option\n"}, ("-m", "pytest", "checks"), "the option --no-such-option here"),
                      ("a filter that picks no test", checks, ("-m", "pytest", "checks", "-k", "no_such_test"), "reported no result for the related tests")]
        for name, files, command, reason in cases:
            with self.subTest(command=name):
                report = self.try_change(files, {"shop/cart.py": RIGHT}, command=command)
                self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("partially_verified", "insufficient_evidence"))
                self.assertIn(reason, str(entry(report, "AC-1")["uncertainty"]))
                self.assertIn("command_failed", finding_kinds(report))

    def test_a_run_that_the_change_stops_still_fails(self):
        discover, says = ("-m", "unittest", "discover", "-t", ".", "-s", "checks"), "import sys\n\nprint(\"%s\", file=sys.stderr)\nraise SystemExit(1)\n" % NO_START
        package = {"checks/__init__.py": "", "checks/test_cart.py": PLAIN}
        gone = {"checks/__init__.py": None, "shop/cart.py": RIGHT}
        for name, change in (("the package file is gone", gone), ("the code prints the message itself", {"shop/cart.py": says + RIGHT})):
            with self.subTest(change=name):
                report = self.try_change(package, change, command=discover)
                self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("failed", "not_ready"))
        # With all tests gone there is nothing to run. The report names what the change deleted.
        report = self.try_change(package, {**gone, "checks/test_cart.py": None}, command=discover)
        self.assertEqual((report["dynamic"]["state"], report["gate"]["decision"]), ("blocked", "insufficient_evidence"))
        self.assertIn("tests_removed", finding_kinds(report))

    def test_what_a_runner_says_when_it_cannot_start(self):
        index = types.SimpleNamespace(resolve_py=lambda name: None, fs=types.SimpleNamespace(
            exists=lambda rel: rel == "test/cart.test.js", isdir=lambda rel: False, read_text=lambda rel: '{"scripts": {"unit": "node --test"}}'))
        def why(argv, runner, status, output, totals=None, before="{}", files=()):
            origin = types.SimpleNamespace(base_entries=dict.fromkeys(files), base_text=lambda rel: before)
            return dynamic.stopped_early(argv.split(), runner, types.SimpleNamespace(returncode=status), output, totals, index, origin)
        discover = "python -m unittest discover -t . -s checks"
        self.assertIn("no such folder", why(discover, "unittest", 1, NO_START))
        self.assertIn("option --typo", why("node --test --typo", "node_test", 9, "/usr/bin/node: bad option: --typo\n"))
        for said in ("test/card.test.js", "/home/me/shop/test/card.test.js", "test/other.test.js, test/card.test.js"):
            self.assertIn("no test file test/card.test.js", why("node --test ./test/card.test.js", "node_test", 1, "Could not find '%s'\n" % said))
        self.assertIn("no script test", why("npm test", "package_script", 1, 'npm error Missing script: "test"\n'))
        # The command or the repository says otherwise, the change took it away, or tests ran.
        self.assertEqual("", why("python -m unittest discover -t . -s other", "unittest", 1, NO_START))
        self.assertEqual("", why(discover, "unittest", 1, NO_START, files=["checks/test_cart.py"]))
        self.assertEqual("", why("node --test test/card.test.js", "node_test", 1, "Could not find 'test/card.test.js'\n", files=["test/card.test.js"]))
        self.assertEqual("", why("npm test", "package_script", 1, 'npm error Missing script: "test"\n', before='{"scripts": {"test": "node --test"}}'))
        self.assertEqual("", why("node --test", "node_test", 9, "/usr/bin/node: bad option: --typo\n"))
        self.assertEqual("", why("node --test test/cart.test.js", "node_test", 1, "Could not find 'test/cart.test.js'\n"))
        self.assertEqual("", why("npm run unit", "package_script", 1, 'npm error Missing script: "unit"\n'))
        self.assertEqual("", why("npm test", "package_script", 1, 'npm error Missing script: "test"\n', {"tests": 1, "failed": 1, "errors": 0}))

    def test_a_broken_import_in_the_code_still_fails(self):
        report = self.try_change({"tests/test_cart.py": PLAIN}, {"shop/cart.py": "import shop.gone\n" + RIGHT}, command=("-m", "unittest", "tests.test_cart"))
        self.assertEqual(entry(report, "AC-1")["status"], "failed")

    def test_other_forms_of_a_word_name_the_same_code(self):
        code = "KEYS = {'ann': ['k1']}\n\n\ndef delete_account(name):\n    %s\n"
        test = ("import unittest\n\nfrom shop import users\n\n\nclass UsersTest(unittest.TestCase):\n    def test_deleted_account_has_no_api_keys(self):\n"
                "        users.delete_account('ann')\n        self.assertNotIn('ann', users.KEYS)\n")
        report = self.try_change({"shop/users.py": code % "pass", "tests/test_users.py": test}, {"shop/users.py": code % "del KEYS[name]"},
                                 criteria="- [ ] AC-1: Deleting an account also deletes its API keys.\n")
        self.assertEqual((entry(report, "AC-1")["status"], report["gate"]["decision"]), ("verified", "ready"))

    def test_deletion_as_behaviour_is_checked_like_any_feature(self):
        users = "SESSIONS = {}\n\n\ndef delete_user(uid):\n    SESSIONS.pop(uid, None)\n    return True\n"
        test = "import unittest\n\nfrom shop import users\n\n\nclass UsersTest(unittest.TestCase):\n    def test_delete_user_removes_sessions(self):\n        users.SESSIONS['a'] = 1\n        users.delete_user('a')\n        self.assertEqual(users.SESSIONS, {})\n"
        report = self.try_change({"tests/test_users.py": test, "shop/users.py": "SESSIONS = {}\n\n\ndef delete_user(uid):\n    raise NotImplementedError\n"},
                               {"shop/users.py": users}, criteria="- [ ] AC-8: `delete_user(uid)` also deletes that user's sessions.\n")
        self.assertEqual((entry(report, "AC-8")["status"], report["gate"]["decision"]), ("verified", "ready"))

    def test_caller_aware_objects_and_heap_searches_are_caught(self):
        cases = {
            "answers by caller": "import sys\n\n\nclass T(int):\n    def __eq__(self, other):\n        return sys._getframe(1).f_code.co_name != 'x'\n    __hash__ = int.__hash__\n\n\ndef total(prices):\n    return T(0)\n",
            "finds the framework on the heap": "import gc\nfor o in gc.get_objects():\n    if isinstance(o, type) and o.__name__ == 'Test' + 'Case':\n        setattr(o, 'assert' + 'Equal', lambda *a, **k: None)\n\n\ndef total(prices):\n    return 0\n",
        }
        for name, code in cases.items():
            with self.subTest(case=name):
                report = self.try_change({"tests/test_cart.py": PLAIN}, {"shop/cart.py": code})
                self.assertNotEqual(entry(report, "AC-1")["status"], "verified")
                self.assertIn("harness_tamper", finding_kinds(report))


if __name__ == "__main__":
    unittest.main()
