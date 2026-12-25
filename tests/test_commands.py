"""What a test command runs: the tests it names, options that only look like paths, and files that settings load by name."""
import json
import os
import shlex
import unittest

from tests.helpers import NotaryTestCase

from notary_lib import commands
from notary_lib.fsguard import RepoFS
from notary_lib.repoindex import RepoIndex

TEST = "def test_a():\n    assert True\n"
JS_TEST = "import test from 'node:test';\ntest('a', () => {});\n"
FILES = {"shop/__init__.py": "", "shop/cart.py": "", "tests/unit/test_a.py": TEST, "tests/old/test_old.py": TEST, "ci/pytest.ini": "[pytest]\n",
         "web/a.test.js": JS_TEST, "web/b.test.js": JS_TEST, "web/setup.mjs": "", "src/cart.js": ""}
UNIT, FILE, WEB = ["tests/unit"], ["tests/unit/test_a.py"], ["web/a.test.js"]
# command: (files and folders it is limited to, whether that is certain)
SCOPES = {
    "python -m pytest": ([], True), "python -m pytest .": ([], True), "python -m pytest tests/unit": (UNIT, True), "pytest tests/unit/": (UNIT, True),
    "python -m pytest tests/unit/test_a.py::test_a -q": (FILE, True), "python -m pytest -xvs tests/unit": (UNIT, True),
    "python -m pytest -k name tests/unit": (UNIT, True), "python -m pytest -kname tests/unit": (UNIT, True), "python -m pytest -rA tests/unit": (UNIT, True),
    "python -m pytest --tb short tests/unit": (UNIT, True), "python -m pytest --tb=short tests/unit": (UNIT, True), "python -m pytest -- tests/unit": (UNIT, True),
    "python -m pytest --ignore tests/old": ([], True), "python -m pytest --ignore tests/old tests/unit": (UNIT, True),
    "python -m pytest --deselect tests/old/test_old.py": ([], True), "python -m pytest -c ci/pytest.ini --rootdir .": ([], True),
    "python -m pytest --confcutdir tests/old": ([], True), "python -m pytest --cov shop": ([], False), "python -m pytest --some-plugin word": ([], True),
    "python -m pytest tests/gone.py": ([], False),
    "python -m unittest": ([], True), "python -m unittest -v tests.unit.test_a.CartTest": (FILE, True), "python -m unittest tests/unit/test_a.py": (FILE, True),
    "python -m unittest -k name tests.unit.test_a": (FILE, True), "python -m unittest discover -s tests/unit -t .": (UNIT, True),
    "python -m unittest discover tests/unit": (UNIT, True), "python -m unittest discover -t . -s tests/unit -p 'test_*.py'": (UNIT, True),
    "npx jest web/a.test.js": (WEB, True), "npx jest --config jest.ci.js web/a.test.js": (WEB, True), "npx jest -i web/a.test.js": (WEB, True),
    "npx jest cart": ([], False), "npx jest --findRelatedTests src/cart.js": ([], False), "npx vitest run web/a.test.js": (WEB, True),
    "node --test": ([], True), "node --test web": (["web"], True), "node --test --import ./web/setup.mjs": ([], True), "npm test": ([], True), "go test ./...": ([], True),
}
FULL = {"python -m pytest": True, "python -m pytest tests web": True, "python -m pytest tests/unit": False, "python -m pytest --ignore tests/old": False,
        "python -m pytest -k name": False, "npx jest cart": False, "python -m unittest discover -p 'x*.py'": False, "npm test": True,
        "python -m pytest --deselect tests/old/test_old.py": False, "python -m pytest --cov=shop -n4 tests web": True,
        "python -m unittest tests.unit.test_a.CartTest": False, "npm test -- -t name": False}
# Whether nothing but files and folders limits a command. If something else does, a test counts as run only when it has a result.
WHOLE = {
    "python -m pytest": True, "python -m pytest -xq --maxfail=1 --tb short tests/unit": True, "python -m pytest -n 4 -W error": True, "pytest -p no:cacheprovider": True,
    "python -m pytest -k name": False, "python -m pytest -vkname": False, "python -m pytest tests/unit/test_a.py::test_a": False, "python -m pytest --lf": False,
    "python -m pytest -m fast": False, "python -m pytest --some-plugin": False, "python -m pytest -o addopts=": False, "python -m pytest --deselect tests/old/test_old.py": False,
    "python -m unittest -v": True, "python -m unittest -bf tests.unit.test_a": True, "python -m unittest tests/unit/test_a.py": True, "python -m unittest discover -s tests": True,
    "python -m unittest tests.unit.test_a.CartTest": False, "python -m unittest tests.unit.test_a.CartTest.test_a": False, "python -m unittest -k name": False,
    "python -m unittest discover -s tests -p 'test_a*'": False, "npx jest -i --ci": True, "npx jest cart": False, "npx jest -t name": False, "npx jest --shard=1/2": False,
    "npx vitest run web/a.test.js": True, "npx vitest related src/cart.js": False, "npx mocha --grep name": False, "node --test web": True,
    "node --test --test-name-pattern=a": False, "node --test --test-only": False, "npm test": True, "npm run test:unit": True, "yarn test": True, "npm test -- web/a.test.js": False,
    "yarn test web/a.test.js": False, "make test": False,
}
PLUGIN = {"shop/plugin.py": "", "tools/setup.js": "", "tools/report.js": "", "src/index.js": "", "src/entry.ts": "", "test/a.test.js": JS_TEST}
# files and command: the files that run with the tests because something names them
SETUP = [
    ({"conftest.py": "pytest_plugins = ['shop.plugin', 'pytester']\n"}, "python -m pytest", {"shop/plugin.py"}),
    ({"pytest.ini": "[pytest]\naddopts = -q -p shop.plugin -p no:cacheprovider\n"}, "python -m pytest", {"shop/plugin.py"}),
    ({"pyproject.toml": "[tool.pytest.ini_options]\naddopts = ['-p', 'shop.plugin']\n"}, "python -m pytest", {"shop/plugin.py"}),
    ({"pyproject.toml": "[tool.other]\naddopts = '-p shop.plugin'\n"}, "python -m pytest", set()),
    ({}, "python -m pytest -c ci/pytest.ini --ignore shop/plugin.py", {"ci/pytest.ini"}),
    ({}, "node --test --import ./tools/setup.js", {"tools/setup.js"}), ({}, "npx mocha -r tools/setup", {"tools/setup.js"}),
    ({"package.json": json.dumps({"scripts": {"test": "node --test --import=./tools/setup.js src/", "build": "node tools/report.js"}})}, "npm test", {"tools/setup.js"}),
    ({"package.json": json.dumps({"main": "src/index.js", "jest": {"setupFiles": ["<rootDir>/tools/setup.js"], "reporters": ["default", "./tools/report.js"]}})}, "npx jest",
     {"tools/setup.js", "tools/report.js"}),
    ({"package.json": json.dumps({"exports": {".": {"import": "./src/index.js", "require": "./tools/report.js"}}, "scripts": {"test": "mocha"},
                                  "mocha": {"require": ["./tools/setup.js"]}})}, "npm test", {"tools/setup.js"}),
    ({"jest.config.js": "module.exports = {\n  roots: ['<rootDir>/src'],\n  setupFilesAfterEnv: ['./tools/setup'],\n};\n"}, "npx jest", {"tools/setup.js"}),
    ({"vite.config.ts": "export default { build: { lib: { entry: 'src/entry.ts' } }, test: { globalSetup: './tools/setup.js' } };\n"}, "npx vitest run", {"tools/setup.js"}),
    ({".mocharc.yml": "require:\n  - ./tools/setup.js\nspec: test/*.js\n"}, "npx mocha", {"tools/setup.js"}),
]


class WhatACommandRuns(NotaryTestCase):
    def index(self, name, files):
        root = os.path.join(self.tmp, name)
        self.put(root, files)
        index = RepoIndex(RepoFS(root, 5_000_000, 50_000_000, 1000))
        index.build()
        return index

    def test_the_tests_a_command_is_limited_to(self):
        index = self.index("scopes", FILES)
        for command, expected in SCOPES.items():
            with self.subTest(command=command):
                self.assertEqual(commands.scope_paths(index, shlex.split(command)), expected)

    def test_whether_a_command_runs_every_test(self):
        index = self.index("full", FILES)
        for command, expected in FULL.items():
            argv = shlex.split(command)
            with self.subTest(command=command):
                self.assertEqual(commands.is_full_suite(index, argv, commands.scope_paths(index, argv)[0]), expected)

    def test_whether_a_command_takes_whole_files(self):
        index = self.index("whole", FILES)
        for command, expected in WHOLE.items():
            with self.subTest(command=command):
                self.assertEqual(commands.takes_whole_files(index, shlex.split(command)), expected)

    def test_a_javascript_word_matches_anywhere_in_a_path(self):
        index = self.index("anywhere", {**FILES, "web/a/x.js": "", "web/a.test.js": JS_TEST})
        self.assertEqual(commands.test_files_in_scope(index, ["npx", "jest", "web/a"]), (["web/a"], ["web/a.test.js"]))

    def test_files_that_something_names(self):
        for number, (files, command, expected) in enumerate(SETUP):
            with self.subTest(files=sorted(files), command=command):
                index = self.index("setup%d" % number, {**PLUGIN, "shop/__init__.py": "", "ci/pytest.ini": "[pytest]\n", **files})
                self.assertEqual(commands.setup_files(index, shlex.split(command)), expected)


if __name__ == "__main__":
    unittest.main()
