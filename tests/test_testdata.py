"""Which changed files can a test read? Each case is a small repository in which tests/data/a.json (or the named file) changed."""
import os
import re
import textwrap
import unittest
from unittest import mock

from tests.helpers import NotaryTestCase

from notary_lib import dynamic, testdata
from notary_lib.fsguard import RepoFS
from notary_lib.repoindex import RepoIndex

HEAD = "import json\nimport os\nfrom pathlib import Path\n\nHERE = Path(__file__).resolve().parent\nDIR = os.path.dirname(os.path.abspath(__file__))\n"
LOADER = {"tests/helpers.py": HEAD + "def load(name):\n    return json.loads((HERE / 'data' / name).read_text())\n"}


class Origin:
    """Everything a case does not name is unchanged."""

    base_entries, trusted = {}, []

    def __init__(self, changed):
        self.changed = changed

    def base_status(self, rel):
        return "changed_in_review" if rel in self.changed else "unchanged_since_base"

    def vouched(self, rel):
        return False


# name: (body of the test, other files, changed file)
READS = {
    "relative to the repository": ("open('tests/data/a.json').read()", {}, None),
    "beside the test": ("open(os.path.join(DIR, 'data', 'a.json')).read()", {}, None),
    "through the parent folder": ("open(os.path.join(DIR, os.pardir, 'golden', 'a.json')).read()", {}, "golden/a.json"),
    "through two dots": ("(HERE / '..' / 'golden' / 'a.json').read_text()", {}, "golden/a.json"),
    "with separators added": ("open(DIR + os.sep + 'data' + os.sep + 'a.json').read()", {}, None),
    "with a slash added": ("open(str(HERE) + '/data/a.json').read()", {}, None),
    "percent formatting": ("open('%s/data/%s.json' % (DIR, name)).read()", {}, None),
    "format": ("open('{}/data/{}.json'.format(DIR, name)).read()", {}, None),
    "f-string": ("(HERE / 'data' / f'{name}.json').read_text()", {}, None),
    "one of many patterns": ("for p in [%s, 'tests/data/%%s.json']:\n        open(p %% name).read()" % ", ".join("'x/%d/%%s.txt'" % i for i in range(30)), {}, None),
    "one of very many names": ("for p in [%s, 'tests/data/a.json']:\n        open(p).read()" % ", ".join("'x/%d.txt'" % i for i in range(600)), {}, None),
    "one of very many names with an ending": ("for p in [%s, 'tests/data/a']:\n        open(p + '.json').read()" % ", ".join("'x/%d'" % i for i in range(600)), {}, None),
    "one of many formats": ("for p in [%s, 'tests/data/{}.json']:\n        open(p.format(name)).read()" % ", ".join("'x/%d/{}.txt'" % i for i in range(30)), {}, None),
    "known pattern": ("[p.read_text() for p in HERE.glob('data/*.json')]", {}, None),
    "every file of a folder": ("for p in (HERE / 'data').iterdir():\n        p.read_text()", {}, None),
    "every file of the test folder": ("for p in sorted(HERE.rglob('*')):\n        p.read_text()", {}, None),
    "listed by os": ("for n in os.listdir(os.path.join(DIR, 'data')):\n        open(os.path.join(DIR, 'data', n)).read()", {}, None),
    "a folder with a default": ("open(os.path.join(os.environ.get('CASES', 'tests/data'), 'a.json')).read()", {}, None),
    "same name as the test": ("Path(__file__).with_suffix('.json').read_text()", {}, "tests/test_cart.json"),
    "a sibling by name": ("Path(__file__).with_name('a.json').read_text()", {}, "tests/a.json"),
    "a database": ("import sqlite3\n    sqlite3.connect('tests/data/a.db')", {}, "tests/data/a.db"),
    "package data": ("import pkgutil\n    pkgutil.get_data('tests', 'data/a.json')", {}, None),
    "package resources": ("from importlib import resources\n    (resources.files('tests') / 'data' / 'a.json').read_text()", {}, None),
    "a golden module by dotted name": ("import importlib\n    importlib.import_module('tests.golden.cases')", {}, "tests/golden/cases.py"),
    "helper with the file name": ("from tests.helpers import load\n    load('a.json')", LOADER, None),
    "helper in a module": ("from tests import helpers\n    helpers.load('a.json')", LOADER, None),
    "helper that adds the ending": ("from tests.helpers import load\n    load('a')", {
        "tests/helpers.py": HEAD + "def load(name):\n    return (HERE / 'data' / (name + '.json')).read_text()\n"}, None),
    "helper called with a built name": ("from tests.helpers import load\n    for i in range(3):\n        load(f'case_{i}')", {
        "tests/helpers.py": HEAD + "def load(name):\n    return open(os.path.join(DIR, 'data', '%s.json' % name)).read()\n"}, "tests/data/case_1.json"),
    "helper with separate parts": ("from tests.helpers import fixture\n    fixture('data', 'a.json').read_text()", {
        "tests/helpers.py": HEAD + "def fixture(*parts):\n    return HERE.joinpath(*parts)\n"}, None),
    "helper with a folder": ("from tests.helpers import run_all\n    run_all('cases/good')", {
        "tests/helpers.py": HEAD + "def run_all(folder):\n    for n in os.listdir(os.path.join(DIR, folder)):\n        open(os.path.join(DIR, folder, n)).read()\n"},
        "tests/cases/good/a.json"),
    "helper with an optional folder": ("from tests.helpers import find\n    open(find('a.json', sub='data')).read()", {
        "tests/helpers.py": HEAD + "def find(name, sub=None):\n    if sub is not None:\n        name = os.path.join(sub, name)\n    return os.path.join(DIR, name)\n"}, None),
    "helper behind a helper": ("from tests.helpers import expect\n    expect('a')", {
        "tests/helpers.py": LOADER["tests/helpers.py"] + "\n\ndef expect(name):\n    return load(name + '.json')\n"}, None),
    "helper that gets a path": ("from tests.helpers import read\n    read(HERE / 'data' / 'a.json')", {
        "tests/helpers.py": "def read(path):\n    with open(path) as handle:\n        return handle.read()\n"}, None),
    "helper that opens what it is given": ("from tests.helpers import read\n    read('tests/data/a.json')", {
        "tests/helpers.py": "def read(path):\n    with open(path) as handle:\n        return handle.read()\n"}, None),
    "loader from a fixture": ("load('a.json')", {
        "tests/conftest.py": HEAD + "import pytest\n\n\n@pytest.fixture\ndef load():\n    def inner(name):\n        return (HERE / 'data' / name).read_text()\n    return inner\n"}, None),
    "automatic fixture": ("pass", {
        "tests/conftest.py": HEAD + "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef expected():\n    return (HERE / 'data' / 'a.json').read_text()\n"}, None),
    "constant from another file": ("from tests import paths\n    paths.EXPECTED.read_text()", {
        "tests/paths.py": HEAD + "EXPECTED = HERE / 'data' / 'a.json'\nOTHER = HERE / 'data' / 'b.json'\n"}, None),
    "stored snapshot nobody names": ("assert snapshot == 1", {}, "tests/__snapshots__/test_cart.ambr"),
    "names listed at the top": ("for n in NAMES:\n        (HERE / 'data' / n).read_text()\n\n\nNAMES = ['b.json', 'a.json']", {}, None),
}
IGNORES = {
    "only a web address": ("client.get('/data/a.json')", {}, None),
    "a file in a temporary folder": ("p = tmp_path / 'data' / 'a.json'\n    p.write_text('1')\n    p.read_text()", {}, None),
    "a file the test writes first": ("p = HERE / 'data' / 'a.json'\n    p.write_text('1')\n    assert p.read_text() == '1'", {}, None),
    "a neighbour of the file it reads": ("(HERE / 'data' / 'b.json').read_text()", {}, None),
    "same name in another folder": ("(HERE / 'data' / 'a.json').read_text()", {}, "docs/a.json"),
    "a helper used for something else": ("from tests.helpers import load\n    load('b.json')", LOADER, None),
    "a helper nobody calls here": ("from tests.helpers import other\n    other()", {
        "tests/helpers.py": HEAD + "def other():\n    return 1\n\n\ndef expected():\n    return (HERE / 'data' / 'a.json').read_text()\n"}, None),
    "a constant nobody uses here": ("from tests import paths\n    paths.OTHER.read_text()", {
        "tests/paths.py": HEAD + "EXPECTED = HERE / 'data' / 'a.json'\nOTHER = HERE / 'data' / 'b.json'\n"}, None),
    "a folder to import from": ("import sys\n    sys.path.insert(0, str(HERE.parent / 'config'))", {}, "config/a.json"),
    "a folder to work in": ("import subprocess\n    subprocess.run(['x'], cwd=str(HERE))", {}, None),
    "data only the code reads": ("from shop.rates import load_rates\n    load_rates()", {
        "shop/rates.py": HEAD + "def load_rates():\n    return json.loads((HERE / 'rates.json').read_text())\n"}, "shop/rates.json"),
    "a word in a message": ("assert 1, 'a.json is missing'", {}, None),
}
JS_READS = {
    "read beside the test": ("const fs = require('fs'); const path = require('path');\ntest('t', () => { fs.readFileSync(path.join(__dirname, 'data', 'a.json')); });", {}, None),
    "required": ("const want = require('./data/a.json');\ntest('t', () => { expect(1).toBe(want); });", {}, None),
    "imported": ("import want from './data/a.json';\ntest('t', () => { expect(1).toBe(want); });", {}, None),
    "by address": ("import fs from 'fs';\ntest('t', () => { fs.readFileSync(new URL('./data/a.json', import.meta.url)); });", {}, None),
    "relative to the repository": ("import fs from 'fs';\ntest('t', () => { fs.readFileSync('tests/data/a.json', 'utf8'); });", {}, None),
    "template": ("import fs from 'fs';\ntest('t', () => { fs.readFileSync(`${__dirname}/data/${name}.json`); });", {}, None),
    "helper with the name": ("const { load } = require('./load');\ntest('t', () => { expect(1).toBe(load('a')); });", {
        "tests/load.js": "const fs = require('fs'); const path = require('path');\nexports.load = (name) => JSON.parse(fs.readFileSync(path.join(__dirname, 'data', name + '.json')));\n"}, None),
    "stored snapshot": ("test('t', () => { expect(1).toMatchSnapshot(); });", {}, "tests/__snapshots__/cart.test.js.snap"),
}
JS_IGNORES = {
    "only a web address": ("test('t', async () => { await fetch('/data/a.json'); });", {}, None),
    "a neighbour": ("const want = require('./data/b.json');\ntest('t', () => { expect(1).toBe(want); });", {}, None),
}


class WhatATestCanRead(NotaryTestCase):
    def index(self, name, texts):
        root = os.path.join(self.tmp, "".join(c if c.isalnum() else "_" for c in name))
        self.put(root, texts)
        index = RepoIndex(RepoFS(root, 5_000_000, 50_000_000, 1000))
        index.build()
        return index

    def said(self, name, test, body, files, changed):
        texts = {"tests/__init__.py": "", "shop/__init__.py": "", "tests/data/a.json": "{}", "tests/data/b.json": "{}", **files, test: body}
        texts.setdefault(changed, "1\n")
        index = self.index(name, texts)
        origin = Origin({changed})
        found = dynamic.changed_data(index, origin, testdata.TestData(index, origin), [r for r in texts if r.endswith("conftest.py")] + [test])
        return found.get(test, {"changed": []})["changed"]

    def check(self, cases, wrap, test, expected):
        for name, (body, files, changed) in cases.items():
            changed = changed or "tests/data/a.json"
            with self.subTest(name=name):
                self.assertEqual(self.said(name, test, wrap(body), files, changed), [changed] if expected else [])

    @staticmethod
    def python(body):
        given = [n for n in ("name", "tmp_path", "client", "snapshot", "load") if re.search(r"\b%s\b" % n, body) and "import " + n not in body]
        return HEAD + "\n\n%sdef test_cart(%s):\n    %s\n" % ("" if "@" not in body else body.split("def ")[0], ", ".join(given), body.split("def ")[-1])

    def test_python_reads_are_found(self):
        self.check(READS, self.python, "tests/test_cart.py", True)

    def test_python_files_that_are_not_read_are_left_out(self):
        self.check(IGNORES, self.python, "tests/test_cart.py", False)

    def test_javascript_reads_are_found(self):
        self.check(JS_READS, str, "tests/cart.test.js", True)

    def test_javascript_files_that_are_not_read_are_left_out(self):
        self.check(JS_IGNORES, str, "tests/cart.test.js", False)

    def test_attributes_and_base_classes(self):
        base = HEAD + textwrap.dedent('''
            import unittest


            class GoldenCase(unittest.TestCase):
                golden = None

                def check(self, value):
                    self.assertEqual(value, (HERE / "data" / self.golden).read_text())
        ''')
        test = "from tests.helpers import GoldenCase\n\n\nclass CartTest(GoldenCase):\n    golden = '%s'\n\n    def test_it(self):\n        self.check('1')\n"
        self.assertEqual(self.said("base class", "tests/test_cart.py", test % "a.json", {"tests/helpers.py": base}, "tests/data/a.json"), ["tests/data/a.json"])

    def test_strange_sources_neither_crash_nor_hang(self):
        deep = "x = " + "(" * 60 + "1" + ")" * 60 + "\n"
        growing = "def test_a(p='tests'):\n    for i in range(9):\n        p = os.path.join(p, p, 'a' + p)\n        q = p + q + '*' + q\n    open(p).read()\n    open(q).read()\n"
        many = "def test_a(a, b, c):\n    " + "\n    ".join("open('/'.join(['tests', a, 'x%d', b, 'y', c, 'z', a, 'w', b, 'v']))" % i for i in range(60)) + "\n"
        for name, body in {"deep": deep, "growing": growing, "many": many, "broken": "def (:\n", "empty": "", "bytes": "x = '\\ud800'\n"}.items():
            with self.subTest(name=name):
                self.assertIsInstance(self.said("strange " + name, "tests/test_cart.py", HEAD + body, {}, "tests/data/a.json"), list)


if __name__ == "__main__":
    unittest.main()
