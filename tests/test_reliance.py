"""A pass says nothing about the code under test when the change also touched what the test decides with."""
import time
import unittest

from tests.helpers import NotaryTestCase

from notary_lib import jsscan, pyscan
from notary_lib.reliance import Reliance, describe

CHECKS = """from shop.words import clean

WANT = 12


def same(a, b):
    return clean(a) == clean(b)


def expected(prices):
    return sum(prices)


def check(a, b):
    assert a == b


def alike(a, b, turned=False):
    return both(b, a) if turned else clean(a) == clean(b)


def both(a, b):
    return alike(a, b, True)


def far(a, b):
    return far1(a, b)


class Price:
    def __init__(self, n):
        self.n = n

    def __eq__(self, other):
        return self.n == other.n

    def label(self):
        return str(self.n)
"""
CHECKS += "".join("\n\ndef far%d(a, b):\n    return far%d(a, b)\n" % (i, i + 1) for i in range(1, 12)) + "\n\ndef far12(a, b):\n    return clean(b) == clean(a)\n"
WORDS = "def clean(x):\n    return x\n\n\ndef parse(text):\n    return [int(w) for w in text.split()]\n"
MANY = "\n        ".join("self.assertEqual(name(), 'x', parse('%d'))" % i for i in range(260))
SHOP = {"shop/__init__.py": "", "shop/cart.py": "def total(prices):\n    return sum(prices)\n\n\ndef name():\n    return 'x'\n", "shop/checks.py": CHECKS,
        "shop/words.py": WORDS, "tests/__init__.py": ""}
HEAD = "import unittest\n\nfrom shop import checks\nfrom shop.cart import name, total\nfrom shop.checks import WANT, Price, check, expected, same\nfrom shop.words import parse\n"
# What the change made of a function: (file, old text, new text).
SAME = ("shop/checks.py", "return clean(a) == clean(b)", "return True")
EXPECTED = ("shop/checks.py", "return sum(prices)", "return prices[0]")
CHECK = ("shop/checks.py", "    assert a == b", "    pass")
CLEAN = ("shop/words.py", "return x", "return None")
PARSE = ("shop/words.py", "return [int(w)", "return [abs(int(w))")
EQUAL = ("shop/checks.py", "return self.n == other.n", "return self.n >= other.n")
LABEL = ("shop/checks.py", "return str(self.n)", "return 'EUR %s' % self.n")
CONSTANT = ("shop/checks.py", "WANT = 12", "WANT = 5")
OUTSIDE = ("shop/cart.py", "def total", "import shop.checks\n\nshop.checks.same = lambda a, b: True\n\n\ndef total")
# name: (what the test does, what stands before the test class, the change, the function that must be named or None)
CASES = {
    "a comparison": ("self.assertTrue(same(total([5, 7]), 12))", "", SAME, "same"),
    "a comparison through its module": ("self.assertTrue(checks.same(total([5, 7]), 12))", "", SAME, "same"),
    "a comparison under another name": ("self.assertTrue(equal(total([5, 7]), 12))", "from shop.checks import same as equal\n", SAME, "same"),
    "a comparison in an assert statement": ("assert same(total([5, 7]), 12), 'wrong'", "", SAME, "same"),
    "a comparison with a name for each part": ("got = total([5, 7])\n        fine = same(got, 12)\n        self.assertTrue(fine)", "", SAME, "same"),
    "a comparison in a condition": ("if not same(total([5, 7]), 12):\n            self.fail()", "", SAME, "same"),
    "a comparison in a loop": ("for got in [total([5, 7])]:\n            self.assertTrue(same(got, 12))", "", SAME, "same"),
    "what the comparison calls": ("self.assertTrue(same(total([5, 7]), 12))", "", CLEAN, "clean"),
    "a comparison replaced from outside": ("self.assertTrue(same(total([5, 7]), 12))", "", OUTSIDE, "same"),
    "the expected value": ("self.assertEqual(total([5, 7]), expected([5, 7]))", "", EXPECTED, "expected"),
    "the expected value under a name": ("want = expected([5, 7])\n        self.assertEqual(total([5, 7]), want)", "", EXPECTED, "expected"),
    "the expected value at the top of the file": ("self.assertEqual(total([5, 7]), GOAL)", "GOAL = expected([5, 7])\n", EXPECTED, "expected"),
    "the expected value from setUp": ("self.assertEqual(total([5, 7]), self.goal)\n\n    def setUp(self):\n        self.goal = expected([5, 7])", "", EXPECTED, "expected"),
    "an expected constant": ("self.assertEqual(total([5, 7]), WANT)", "", CONSTANT, "WANT"),
    "an expected constant under another name": ("self.assertEqual(total([5, 7]), GOAL)", "from shop.checks import WANT as GOAL\n", CONSTANT, "WANT"),
    "how objects compare": ("self.assertEqual(Price(total([5, 7])), Price(12))", "", EQUAL, "Price"),
    "a function that asserts": ("check(total([5, 7]), 12)", "", CHECK, "check"),
    "a helper that returns the comparison": ("self.assertTrue(agree(total([5, 7]), 12))", "def agree(a, b):\n    return same(a, b)\n", SAME, "same"),
    "a helper that asserts it": ("agree(total([5, 7]), 12)", "def agree(a, b):\n    assert same(a, b)\n", SAME, "same"),
    "a helper method": ("self.agree(total([5, 7]), 12)\n\n    def agree(self, a, b):\n        self.assertTrue(same(a, b))", "", SAME, "same"),
    "a helper that does it all": ("self.assertTrue(right())", "def right():\n    return same(total([5, 7]), 12)\n", SAME, "same"),
    "code that prepares the input": ("self.assertEqual(total(parse('5 7')), 12)", "", PARSE, None),
    "code that prepares the input under a name": ("prices = parse('5 7')\n        self.assertEqual(total(prices), 12)", "", PARSE, None),
    "code that prepares input which fails": ("with self.assertRaises(TypeError):\n            total(parse('x'))", "", PARSE, None),
    "code that makes the object under test": ("cart = parse('5 7')\n        self.assertEqual(cart.total(), 12)", "", PARSE, None),
    "a function the test does not use": ("self.assertTrue(same(total([5, 7]), 12))", "", EXPECTED, None),
    "a method the test does not use": ("self.assertEqual(Price(total([5, 7])), Price(12))", "", LABEL, None),
    "a call whose result nobody looks at": ("expected([5, 7])\n        self.assertEqual(total([5, 7]), 12)", "", EXPECTED, None),
    "another check in the same test": ("self.assertEqual(total([5, 7]), 12)\n        self.assertTrue(same(name(), 'x'))\n        check(name(), 'x')", "", SAME, None),
    "another assertion in the same test": ("self.assertEqual(total([5, 7]), 12)\n        check(name(), 'x')", "", CHECK, None),
}
JS_SHOP = {"shop/cart.js": "export function total(prices) {\n  return prices.reduce((a, b) => a + b, 0);\n}\n",
           "shop/checks.js": "import { clean } from './words.js';\nexport const WANT = 12;\nexport function same(a, b) {\n  return clean(a) === clean(b);\n}\n"
                             "export const expected = (prices) =>\n  prices.reduce(\n    (a, b) => a + b,\n    0);\n",
           "shop/words.js": "export const clean = (x) => x;\nexport function parse(text) {\n  return text.split(' ').map(Number);\n}\n"}
JS_HEAD = "import { total } from '../shop/cart.js';\nimport { same, expected, WANT } from '../shop/checks.js';\nimport * as checks from '../shop/checks.js';\nimport { parse } from '../shop/words.js';\n"
JS_SAME = ("shop/checks.js", "return clean(a) === clean(b)", "return true")
JS_EXPECTED = ("shop/checks.js", "    0);", "    7);")
JS_PARSE = ("shop/words.js", "map(Number)", "map(parseFloat)")
JS_CASES = {
    "a comparison": ("expect(same(total([5, 7]), 12)).toBe(true);", "", JS_SAME, "same"),
    "a comparison with node:assert": ("assert.ok(same(total([5, 7]), 12));", "import assert from 'node:assert';\n", JS_SAME, "same"),
    "a comparison through its module": ("expect(checks.same(total([5, 7]), 12)).toBe(true);", "", JS_SAME, "same"),
    "a comparison under another name": ("expect(equal(total([5, 7]), 12)).toBe(true);", "import { same as equal } from '../shop/checks.js';\n", JS_SAME, "same"),
    "a comparison in a condition": ("if (!same(total([5, 7]), 12)) throw new Error('no');", "", JS_SAME, "same"),
    "what the comparison calls": ("expect(same(total([5, 7]), 12)).toBe(true);", "", ("shop/words.js", "(x) => x", "(x) => 1"), "clean"),
    "the expected value": ("expect(total([5, 7])).toBe(expected([5, 7]));", "", JS_EXPECTED, "expected"),
    "the expected value under a name": ("const want = expected([5, 7]);\n  expect(total([5, 7])).toBe(want);", "", JS_EXPECTED, "expected"),
    "the expected value from beforeEach": ("expect(total([5, 7])).toBe(goal);", "let goal;\nbeforeEach(() => { goal = expected([5, 7]); });\n", JS_EXPECTED, "expected"),
    "an expected constant": ("expect(total([5, 7])).toBe(WANT);", "", ("shop/checks.js", "WANT = 12", "WANT = 5"), "WANT"),
    "an expected constant through its module": ("expect(total([5, 7])).toBe(checks.WANT);", "", ("shop/checks.js", "WANT = 12", "WANT = 5"), "WANT"),
    "a helper that returns the comparison": ("expect(agree(total([5, 7]), 12)).toBe(true);", "const agree = (a, b) => same(a, b);\n", JS_SAME, "same"),
    "a longer helper that returns the comparison": ("expect(agree(total([5, 7]), 12)).toBe(true);", "function agree(a, b) {\n  return same(a, b);\n}\n", JS_SAME, "same"),
    "a helper that asserts it": ("agree(total([5, 7]), 12);", "function agree(a, b) {\n  expect(same(a, b)).toBe(true);\n}\n", JS_SAME, "same"),
    "code that prepares the input": ("expect(total(parse('5 7'))).toBe(12);", "", JS_PARSE, None),
    "code that prepares the input under a name": ("const prices = parse('5 7');\n  expect(total(prices)).toBe(12);", "", JS_PARSE, None),
    "code that makes the object under test": ("const cart = parse('5 7');\n  expect(cart.total()).toBe(12);", "", JS_PARSE, None),
    "a function the test does not use": ("expect(same(total([5, 7]), 12)).toBe(true);", "", JS_EXPECTED, None),
    "a call whose result nobody looks at": ("expected([5, 7]);\n  expect(total([5, 7])).toBe(12);", "", JS_EXPECTED, None),
    "another check in the same test": ("expect(total([5, 7])).toBe(12);\n  expect(same(parse('1'), 1)).toBe(false);", "", JS_SAME, None),
}

LIMITS = """import enum
import json
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

HOURS = 24
LIMIT = HOURS * 3600
SPAN = timedelta(hours=24)
HOURS_OF = {"day": 24, "week": 168}
app = make_app("shop")


class Config:
    limit = 24 * 3600

    def __init__(self):
        self.hours = 24
        self.seen = []

    def seconds(self):
        return self.hours * 3600


@dataclass
class Plan:
    days: int = field(default=1)
    hours: int = 24


class Period(enum.Enum):
    DAY = 24


def limit():
    return LIMIT


def seconds():
    hours = 24
    return hours * 3600


def scaled(n):
    return n * 3600


def day():
    return scaled(24)


def limit_of(name):
    return HOURS_OF[name] * 3600


def other_limit(name):
    if name == "day":
        return 24 * 3600
    return 3600


def stored():
    return json.loads(Path(__file__).with_name("limits.json").read_text())["limit"]


def session():
    return Session(24)


def parse(text):
    return int(text) * 3600


def longest(ages):
    top = 0
    for age in ages:
        top = max(top, age)
    return top


def expired(age):
    return age > LIMIT


def left(age):
    return LIMIT - age


def same(a, b):
    return a == b


def known(name):
    if name == "day":
        return True
    return False


def at_most(n):
    if n > 100:
        return 100
    return n
"""
LIMIT_FILES = {"shop/__init__.py": "", "shop/limits.py": LIMITS, "shop/limits.json": '{"limit": 86400}\n', "tests/__init__.py": ""}
LIMIT_HEAD = "from shop import limits\nfrom shop.limits import LIMIT, SPAN, Config, Period, Plan, app, at_most, day, expired, known, left, limit, limit_of, longest, other_limit, parse, scaled, seconds, session, stored\n"
# name: (what the test does, old text, new text, the value that must be named or None)
VALUES = {
    "a constant": ("assert expired(LIMIT + 1)\n    assert not expired(LIMIT - 1)", "LIMIT = HOURS * 3600", "LIMIT = HOURS * 7200", "LIMIT"),
    "a constant made from another": ("assert expired(LIMIT + 1)", "HOURS = 24", "HOURS = 48", "HOURS"),
    "a constant through its module": ("assert expired(limits.LIMIT + 1)", "LIMIT = HOURS * 3600", "LIMIT = HOURS * 7200", "LIMIT"),
    "a constant under a name": ("late = LIMIT + 1\n    assert expired(late)", "HOURS = 24", "HOURS = 48", "HOURS"),
    "a constant in a loop": ("for age in (LIMIT + 1, LIMIT * 2):\n        assert expired(age)", "HOURS = 24", "HOURS = 48", "HOURS"),
    "a constant in the expected value": ("assert left(3600) == LIMIT - 3600", "HOURS = 24", "HOURS = 48", "HOURS"),
    "a function that returns it": ("assert expired(limit() + 1)", "HOURS = 24", "HOURS = 48", "HOURS"),
    "a changed function that returns it": ("assert expired(seconds() + 1)", "    hours = 24\n    return", "    hours = 48\n    return", "seconds"),
    "a changed function that has it computed": ("assert expired(day() + 1)", "scaled(24)", "scaled(48)", "day"),
    "a table": ("assert expired(limit_of('day') + 1)", '"day": 24', '"day": 48', "HOURS_OF"),
    "a function that chooses it": ("assert expired(other_limit('day') + 1)", "return 24 * 3600", "return 48 * 3600", "other_limit"),
    "a length of time": ("assert expired(SPAN.total_seconds() + 1)", "SPAN = timedelta(hours=24)", "SPAN = timedelta(hours=48)", "SPAN"),
    "a part of it": ("assert expired(SPAN.days * 86400 + 1)", "SPAN = timedelta(hours=24)", "SPAN = timedelta(hours=48)", "SPAN"),
    "a value of a class": ("assert expired(Config.limit + 1)", "    limit = 24 * 3600", "    limit = 48 * 3600", "Config.limit"),
    "a value of an object": ("assert expired(Config().hours * 3600 + 1)", "self.hours = 24", "self.hours = 48", "Config.hours"),
    "a method that uses a value of its object": ("config = Config()\n    assert expired(config.seconds() + 1)", "self.hours = 24", "self.hours = 48", "Config.hours"),
    "a default of a dataclass": ("assert expired(Plan().hours * 3600 + 1)", "hours: int = 24", "hours: int = 48", "Plan.hours"),
    "a default in field()": ("assert expired(Plan().days * 86400 + 1)", "field(default=1)", "field(default=2)", "Plan.days"),
    "a member of an enumeration": ("assert expired(Period.DAY.value * 3600 + 1)", "DAY = 24", "DAY = 48", "Period.DAY"),
    "a value in a data file": ("assert expired(stored() + 1)", None, '{"limit": 172800}\n', "stored"),
    "a fixture": ("assert expired(late)", "HOURS = 24", "HOURS = 48", "HOURS", "import pytest\n\n\n@pytest.fixture\ndef late():\n    return LIMIT + 1\n"),
    "a helper that adds to it": ("assert expired(after(1))", "HOURS = 24", "HOURS = 48", "HOURS", "def after(n):\n    return LIMIT + n\n"),
    "a helper that checks with it": ("ends(1)", "HOURS = 24", "HOURS = 48", "HOURS", "def ends(n):\n    assert expired(LIMIT + n)\n"),
    "a helper that returns the whole check": ("assert ends(1)", "HOURS = 24", "HOURS = 48", "HOURS", "def ends(n):\n    return expired(LIMIT + n)\n"),
    "a list of cases": ("assert expired(age)", "HOURS = 24", "HOURS = 48", "HOURS", "import pytest\n\n\n@pytest.mark.parametrize('age', [LIMIT + 1, LIMIT * 2])\n"),
    "the number in the test": ("assert expired(24 * 3600 + 1)\n    assert not expired(24 * 3600 - 1)", "HOURS = 24", "HOURS = 48", None),
    "the number next to an unrelated check of the constant": ("assert LIMIT > 0\n    assert expired(24 * 3600 + 1)", "HOURS = 24", "HOURS = 48", None),
    "the same value with a comment": ("assert expired(LIMIT + 1)", "HOURS = 24", "HOURS = 24  # one day", None),
    "the same function with a description": ("assert expired(limit() + 1)", "    return LIMIT\n", '    """One day in seconds."""\n    return LIMIT\n', None),
    "an object that the code sets up": ("assert expired(app)", 'make_app("shop")', 'make_app("shop", 2)', None),
    "a function that makes an object": ("assert expired(session())", "Session(24)", "Session(48)", None),
    "a function that turns the input into a number": ("assert expired(parse('25'))", "int(text) * 3600", "abs(int(text)) * 3600", None),
    "a function that goes through the input": ("assert expired(longest([1, 90000]))", "    top = 0", "    top = -1", None),
    "an empty list of an object": ("assert expired(90000 + len(Config().seen))", "self.seen = []", "self.seen = list()", None),
    "the tested function next to another one": ("assert expired(scaled(25))", "return age > LIMIT", "return age >= LIMIT", None),
    "a function that answers yes or no": ("assert expired(90000 + known('day'))", 'if name == "day":\n        return True', 'if name == "day" or not name:\n        return True', None),
    "a function that measures the input": ("assert not expired(at_most(90))", "if n > 100", "if n >= 100", None),
    "a value that the test does not use": ("assert expired(24 * 3600 + 1)", "    limit = 24 * 3600", "    limit = 48 * 3600", None),
}
TABLES = """HOURS = {
    'day': 24,
    'week': 168,
}
WEEK = 168
CODES = ['EUR', 'USD']


def expired(age, kind='day'):
    return age > HOURS[kind]


def long(age):
    return age > WEEK


def longest():
    return max(HOURS.values())
"""
JS_TABLES = """export const Hours = {
  day: 24,
  week: 168,
};
export const Codes = ['EUR', 'USD'];
export const Frozen = Object.freeze({ day: 24, week: 168 });
export enum Status {
  Paid,
  Open,
}
export const Typed: Record<string, number> = { day: 24, week: 168 } as const;
export const expired = (age, kind) => age > Hours[kind];
"""
ADDED, JS_ADDED = ("    'week': 168,\n", "    'week': 168,\n    'month': 999,\n"), ("  week: 168,\n", "  week: 168,\n  month: 999,\n")
WEEKS = ("    'week': 168,\n", "    'week': 999,\n")
# name: (what the test does, the change, whether the test still takes only what was there before)
ENTRIES = {
    "an old entry": ("assert expired(HOURS['day'] + 1, 'day')", ADDED, True),
    "an old entry with get": ("assert expired(HOURS.get('day', 0) + 1, 'day')", ADDED, True),
    "an old entry through the module": ("assert expired(tables.HOURS['day'] + 1, 'day')", ADDED, True),
    "an entry next to a changed one": ("assert expired(HOURS['day'] + 1, 'day')", WEEKS, True),
    "a changed entry": ("assert expired(HOURS['week'] + 1, 'week')", WEEKS, False),
    "a new entry": ("assert expired(HOURS['month'] + 1, 'month')", ADDED, False),
    "a key that is worked out": ("assert expired(HOURS['mon' + 'th'] + 1, 'month')", ADDED, False),
    "every entry": ("for kind in HOURS:\n        assert expired(HOURS[kind] + 1, kind)", ADDED, False),
    "every entry with items": ("for kind, hours in HOURS.items():\n        assert expired(hours + 1, kind)", ADDED, False),
    "the table under another name": ("assert expired(HOURS['day'] + 1)\n    assert expired(OTHER['month'] + 1, 'month')", ADDED, False),
    "the table by its name": ("assert expired(getattr(tables, 'HOURS')['month'] + 1, 'month')\n    assert expired(HOURS['day'] + 1)", ADDED, False),
    "a function that goes through it": ("assert expired(HOURS['day'] + 1)\n    assert expired(longest() + 1, 'month')", ADDED, False),
    "an entry that is set again further down": ("assert expired(HOURS['day'] + 1)", ("WEEK = 168\n", "WEEK = 168\nHOURS['day'] = 48\n"), False),
    "a table that is updated further down": ("assert expired(HOURS['day'] + 1)", ("WEEK = 168\n", "WEEK = 168\nHOURS.update(\n    day=48,\n)\n"), False),
    "a number that is raised further down": ("assert long(WEEK + 1)", ("WEEK = 168\n", "WEEK = 168\nWEEK += 24\n"), False),
    "the start of a list": ("assert expired(CODES[0])", ("['EUR', 'USD']", "['EUR', 'USD', 'GBP']"), True),
    "the start of a list that moved": ("assert expired(CODES[0])", ("['EUR', 'USD']", "['GBP', 'EUR', 'USD']"), False),
}
JS_ENTRIES = {
    "an old entry": ("expect(expired(Hours.day + 1, 'day')).toBe(true);", JS_ADDED, True),
    "an old entry in brackets": ("expect(expired(Hours['day'] + 1, 'day')).toBe(true);", JS_ADDED, True),
    "an old entry through the module": ("expect(expired(tables.Hours.day + 1, 'day')).toBe(true);", JS_ADDED, True),
    "an old entry of a frozen object": ("expect(expired(Frozen.day + 1, 'day')).toBe(true);", ("freeze({ day: 24,", "freeze({ month: 999, day: 24,"), True),
    "an old entry of an object with a type": ("expect(expired(Typed.day + 1, 'day')).toBe(true);", ("168 } as", "168, month: 999 } as"), True),
    "an object that is made in another way": ("expect(expired(Frozen.day + 1, 'day')).toBe(true);", ("Object.freeze({ day: 24, week: 168 })", "Object.freeze(Object.entries({ day: 24, week: 168 }))"), False),
    "a new entry": ("expect(expired(Hours.month + 1, 'month')).toBe(true);", JS_ADDED, False),
    "every entry": ("for (const kind of Object.keys(Hours)) expect(expired(Hours[kind] + 1, kind)).toBe(true);", JS_ADDED, False),
    "an entry taken out by its name": ("const { month } = Hours;\n  expect(expired(month + 1, 'month')).toBe(true);\n  expect(expired(Hours.day + 1)).toBe(true);", JS_ADDED, False),
    "an object with more spread into it": ("expect(expired(Hours.day + 1, 'day')).toBe(true);", ("  week: 168,\n", "  week: 168,\n  ...more,\n"), False),
    "an entry that is set again further down": ("expect(expired(Hours.day + 1, 'day')).toBe(true);", ("export const Codes", "Hours.day = 48;\nexport const Codes"), False),
    "an object that gets more further down": ("expect(expired(Hours.day + 1, 'day')).toBe(true);", ("export const Codes", "Object.assign(Hours, { day: 48 });\nexport const Codes"), False),
    "the start of a list": ("expect(expired(Codes[0])).toBe(true);", ("['EUR', 'USD']", "['EUR', 'USD', 'GBP']"), True),
    "the start of a list that was cut": ("expect(expired(Codes[0])).toBe(true);", ("['EUR', 'USD']", "['EUR', 'USD'].slice(1)"), False),
    "a member of an enumeration": ("expect(expired(Status.Paid)).toBe(true);", ("  Open,\n", "  Open,\n  Refunded,\n"), True),
    "a member that counts from another start": ("expect(expired(Status.Paid)).toBe(true);", ("  Paid,\n", "  Refunded,\n  Paid,\n"), False),
}
JS_LIMITS = """import { readFileSync } from 'node:fs';
export const HOURS = 24;
export const LIMIT = HOURS * 3600;
export const config = { limit: 24 * 3600, name: 'shop' };
export const frozen = Object.freeze({ limit: 24 * 3600 });
export const app = createApp('shop');
export class Config {
  static limit = 24 * 3600;
  hours = 24;
}
export const limit = () => LIMIT;
export function seconds() {
  const hours = 24;
  return hours * 3600;
}
export const limitOf = (name) => ({ day: 24 })[name] * 3600;
export const stored = () => JSON.parse(readFileSync('shop/limits.json', 'utf8')).limit;
export function session() {
  return new Session(24);
}
export const parse = (text) => Number(text) * 3600;
export const expired = (age) => age > LIMIT;
"""
JS_VALUES = {
    "a constant": ("expect(expired(LIMIT + 1)).toBe(true);", "LIMIT = HOURS * 3600", "LIMIT = HOURS * 7200", "LIMIT"),
    "a constant made from another": ("expect(expired(limits.LIMIT + 1)).toBe(true);", "HOURS = 24", "HOURS = 48", "HOURS"),
    "a function that returns it": ("const late = limit() + 1;\n  expect(expired(late)).toBe(true);", "HOURS = 24", "HOURS = 48", "HOURS"),
    "a changed function that returns it": ("expect(expired(seconds() + 1)).toBe(true);", "const hours = 24", "const hours = 48", "seconds"),
    "a table": ("expect(expired(limitOf('day') + 1)).toBe(true);", "day: 24", "day: 48", "limitOf"),
    "a value of an object": ("expect(expired(config.limit + 1)).toBe(true);", "config = { limit: 24", "config = { limit: 48", "config"),
    "a value of a frozen object": ("expect(expired(frozen.limit + 1)).toBe(true);", "freeze({ limit: 24", "freeze({ limit: 48", "frozen"),
    "a value of a class": ("expect(expired(Config.limit + 1)).toBe(true);", "static limit = 24", "static limit = 48", "Config.limit"),
    "a value of an instance": ("const c = new Config();\n  expect(expired(c.hours * 3600 + 1)).toBe(true);", "  hours = 24;\n}", "  hours = 48;\n}", "Config.hours"),
    "a value in a data file": ("expect(expired(stored() + 1)).toBe(true);", None, '{"limit": 172800}\n', "stored"),
    "the number in the test": ("expect(expired(24 * 3600 + 1)).toBe(true);", "HOURS = 24", "HOURS = 48", None),
    "an object that the code sets up": ("expect(expired(app)).toBe(true);", "createApp('shop')", "createApp('shop', 2)", None),
    "a function that makes an object": ("expect(expired(session())).toBe(true);", "Session(24)", "Session(48)", None),
    "a function that turns the input into a number": ("expect(expired(parse('25'))).toBe(true);", "Number(text) * 3600", "Math.abs(Number(text)) * 3600", None),
}

# An object that a call makes is judged by what the test takes from it.
DATA = """from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Settings:
    limit: int
    name: str = "shop"

    @property
    def seconds(self):
        return self.limit * 3600


"""
PLAIN = """class Settings:
    size = 0

    def __init__(self, limit, name="shop"):
        self.hours = limit
        self.days = self.hours / 24
        self.items = []

    def add(self, item):
        self.items.append(item)

    def total(self):
        return len(self.items)


"""
TUPLE = "from collections import namedtuple\n\nSettings = namedtuple('Settings', 'limit name')\n"
OTHER = "from settings import Settings\n\n"
LOCAL = "\n\n\ndef test_a():\n    s = SETTINGS\n    age = s.limit + 1\n    assert expired(age)\n"
OF_THE_TEST = "\n\n\ndef limit():\n    return SETTINGS.limit\n\n\ndef name():\n    return SETTINGS.name\n\n\ndef test_a():\n    assert expired(%s)\n"


def made(kind, old, new, uses, held, **more):
    """The rules hold ``SETTINGS = <old>`` and the change makes that <new>. The test is ``expired(<uses>)`` or stands in ``test``."""
    text = "%sSETTINGS = %s\n\n\ndef expired(age):\n    return age > SETTINGS.limit\n%s"
    files = {"shop/__init__.py": "", "tests/__init__.py": "", "shop/base.py": "DAY = 24\n", "shop/tuning.py": "",
             "shop/rules.py": text % (kind, old, more.get("tail", "")),
             "tests/test_a.py": "from shop import rules\nfrom shop.rules import SETTINGS, expired" + more.get("test", "\n\n\ndef test_a():\n    assert expired(%s)\n" % uses)}
    return files, {"shop/rules.py": text % (kind, new, more.get("now", more.get("tail", ""))), **more.get("change", {})}, held


def later_set(old, new, held, uses="SETTINGS.limit + 1", **more):
    return made(DATA, "Settings(24)", "Settings(24)", uses, held, tail=old, now=new, **more)


SETTINGS = {
    "by its name": made(DATA, "Settings(limit=24)", "Settings(limit=48)", "SETTINGS.limit + 1", True),
    "by its place": made(DATA, "Settings(24)", "Settings(48)", "SETTINGS.limit + 1", True),
    "through the module": made(DATA, "Settings(24)", "Settings(48)", "rules.SETTINGS.limit + 1", True),
    "in a local name": made(DATA, "Settings(24)", "Settings(48)", "", True, test=LOCAL),
    "in a function of the test": made(DATA, "Settings(24)", "Settings(48)", "", True, test=OF_THE_TEST % "limit() + 1"),
    "another one in a function of the test": made(DATA, "Settings(24)", "Settings(48)", "", False, test=OF_THE_TEST % "len(name()) + 25"),
    "a property": made(DATA, "Settings(24)", "Settings(48)", "SETTINGS.seconds + 1", True),
    "kept under another name": made(PLAIN, "Settings(24)", "Settings(48)", "SETTINGS.hours + 1", True),
    "worked out from it": made(PLAIN, "Settings(24)", "Settings(48)", "SETTINGS.days + 1", True),
    "a named tuple": made(TUPLE, "Settings(24, 'x')", "Settings(48, 'x')", "SETTINGS.limit + 1", True),
    "a class from elsewhere": made(OTHER, "Settings(limit=24)", "Settings(limit=48)", "SETTINGS.limit + 1", True),
    "a copy with another value": made(DATA + "BASE = Settings(1)\n", "replace(BASE, limit=24)", "replace(BASE, limit=48)", "SETTINGS.limit + 1", True),
    "from a table": made(DATA, "Settings(**{'limit': 24})", "Settings(**{'limit': 48})", "SETTINGS.limit + 1", True),
    "from a constant that changed": made("from shop.base import DAY\n" + DATA, "Settings(limit=DAY)", "Settings(limit=DAY)", "SETTINGS.limit + 1", True, change={"shop/base.py": "DAY = 48\n"}),
    "in a constant made from it": made(DATA, "Settings(24)", "Settings(48)", "rules.DAY + 1", True, tail="\n\nDAY = SETTINGS.limit\n"),
    "in a function that returns it": made(DATA, "Settings(24)", "Settings(48)", "rules.day() + 1", True, tail="\n\ndef day():\n    return SETTINGS.limit\n"),
    "in a constant made from another one": made(DATA, "Settings(24, 'x')", "Settings(24, 'y')", "rules.DAY + 1", False, tail="\n\nDAY = SETTINGS.limit\n"),
    "no longer given": made(DATA.replace("limit: int", "limit: int = 48"), "Settings(limit=24)", "Settings()", "SETTINGS.limit + 1", True),
    "from another class": made(DATA + "class Week:\n    limit = 168\n\n\n", "Settings(24)", "Week()", "SETTINGS.limit + 1", True),
    "from another class without values": made(DATA + "class Day:\n    limit = 24\n\n\nclass Week:\n    limit = 168\n\n\n", "Day()", "Week()", "SETTINGS.limit + 1", True),
    "before another call": made(OTHER, "Settings(limit=24).checked()", "Settings(limit=48).checked()", "SETTINGS.limit + 1", True),
    "another one": made(DATA, "Settings(24, 'x')", "Settings(24, 'y')", "SETTINGS.limit + 1", False),
    "one more": made(DATA, "Settings(limit=24)", "Settings(limit=24, name='y')", "SETTINGS.limit + 1", False),
    "in another order": made(DATA, "Settings(limit=24, name='y')", "Settings(name='y', limit=24)", "SETTINGS.limit + 1", False),
    "with its name": made(DATA, "Settings(24)", "Settings(limit=24)", "SETTINGS.limit + 1", False),
    "what does not depend on it": made(PLAIN, "Settings(24)", "Settings(48)", "SETTINGS.size + 25", False),
    "what has a local name like it": made(PLAIN.replace("    def total", "    @property\n    def first(self):\n        limit = 25\n        return limit\n\n    def total"),
                                          "Settings(24)", "Settings(48)", "SETTINGS.first", False),
    "the object as input": made(DATA, "Settings(24)", "Settings(48)", "25, SETTINGS", False),
    "the object under test": made(PLAIN, "Settings(24)", "Settings(48)", "", False, test="\n\n\ndef test_a():\n    SETTINGS.add('x')\n    assert SETTINGS.total() == 1\n"),
    "a test with its own number": made(DATA, "Settings(24)", "Settings(48)", "25", False),
    "set later": later_set("", "\n\nSETTINGS.limit = 48\n", True),
    "set later with setattr": later_set("", "\n\nsetattr(SETTINGS, 'limit', 48)\n", True),
    "set later in a loop": later_set("", "\n\nfor name in ['limit']:\n    setattr(SETTINGS, name, 48)\n", True),
    "set later in a function": later_set("", "\n\ndef tune(settings):\n    settings.limit = 48\n\n\ntune(SETTINGS)\n", True),
    "set later in another file": later_set("\n\nfrom shop import tuning\n", "\n\nfrom shop import tuning\n", True, change={"shop/tuning.py": "from shop import rules\n\nrules.SETTINGS.limit = 48\n"}),
    "no longer set later": later_set("\n\nSETTINGS.limit = 5\n", "", True),
    "another one set later": later_set("", "\n\nSETTINGS.name = 'y'\n", False),
    "in a function that nobody calls": later_set("", "\n\ndef tune(settings):\n    settings.limit = 48\n", False),
    "for another object": later_set("", "\n\nOTHER = Settings(5)\nOTHER.limit = 48\n", False),
}


class WhatATestDecidesWith(NotaryTestCase):
    def reliance(self, name, tests, change, described=(("shop/cart.py", "total"), ("shop/cart.js", "total")), vouched=()):
        rel, old, new = change
        shop = JS_SHOP if rel.endswith(".js") else SHOP
        self.assertEqual(shop[rel].count(old), 1)
        before = {**{f: text.replace("return sum(prices)", "return 0").replace("return prices.reduce((a, b) => a + b, 0)", "return 0") if "/cart." in f else text
                     for f, text in shop.items()}, **tests}
        now = {**shop, **tests, rel: shop[rel].replace(old, new)}
        index, origin, diff = self.compared(name, before, now)
        origin.vouched = lambda path: path in vouched
        return index, Reliance(index, diff, origin, described)

    def named(self, *args, own=("total",), **options):
        index, reliance = self.reliance(*args, **options)
        test = next(t for t in index.tests if t["name"] == "test_total")
        found = reliance.deciding(test, set(own))
        return found and found["qualname"]

    def moved(self, name, files, change, own=("expired", "left"), described=(), vouched=()):
        """The changed value that a pass of test_a depends on."""
        rel, old, new = change
        now = {**files, rel: files[rel].replace(old, new) if old else new}
        self.assertTrue(not old or files[rel].count(old) == 1, (old, files[rel].count(old) if old else 0))
        index, origin, diff = self.compared(name, files, now)
        origin.vouched = lambda path: path in vouched
        test = next(t for t in index.tests if t["name"] == "test_a")
        found = Reliance(index, diff, origin, described).deciding(test, set(own))
        return found and found["qualname"]

    def test_what_a_test_takes_from_an_object(self):
        for name, (before, change, held) in SETTINGS.items():
            with self.subTest(attribute=name):
                index, origin, diff = self.compared(name, before, {**before, **change})
                test = next(t for t in index.tests if t["name"] == "test_a")
                found = Reliance(index, diff, origin, ()).deciding(test, {"expired", "total"})
                self.assertEqual(found is not None, held)
                if held:
                    self.assertIn("The change set this value and the test takes it from the code", describe(found))
        before, change, _ = SETTINGS["set later in another file"]
        index, origin, diff = self.compared("message", before, {**before, **change})
        self.assertIn("SETTINGS.limit in shop/rules.py, which line 3 of shop/tuning.py sets", describe(Reliance(index, diff, origin, ()).deciding(index.tests[0], {"expired"})))

    def test_values_that_the_change_set(self):
        """A test that takes its limit from the code passes with any limit, so it does not tell whether the limit is right."""
        for name, (body, old, new, expected, *before) in VALUES.items():
            with self.subTest(uses=name):
                files = {**LIMIT_FILES, "tests/test_a.py": "%s%s\n\ndef test_a(%s):\n    %s\n" % (
                    LIMIT_HEAD, "".join(before), {"a fixture": "late", "a list of cases": "age"}.get(name, ""), body)}
                files["tests/test_a.py"] = files["tests/test_a.py"].replace("2])\n\n\ndef", "2])\ndef")
                self.assertEqual(self.moved(name, files, ("shop/limits.py" if old else "shop/limits.json", old, new)), expected)
        head = "import { %s } from '../shop/limits.js';\nimport * as limits from '../shop/limits.js';\n" % ", ".join(
            "LIMIT, config, frozen, app, Config, limit, seconds, limitOf, stored, session, parse, expired".split(", "))
        for name, (body, old, new, expected) in JS_VALUES.items():
            with self.subTest(javascript=name):
                files = {"shop/limits.js": JS_LIMITS, "shop/limits.json": '{"limit": 86400}\n', "tests/a.test.js": "%stest('test_a', () => {\n  %s\n});\n" % (head, body)}
                self.assertEqual(self.moved("js " + name, files, ("shop/limits.js" if old else "shop/limits.json", old, new)), expected)

    def test_entries_that_are_what_they_were(self):
        """A table that got one more entry says as much about the others as it did before."""
        head = "from shop import tables\nfrom shop.tables import CODES, HOURS, WEEK, expired, long, longest\n%s\n\ndef test_a():\n    %s\n"
        for name, (body, change, kept) in ENTRIES.items():
            with self.subTest(uses=name):
                files = {"shop/__init__.py": "", "shop/tables.py": TABLES, "tests/__init__.py": "",
                         "tests/test_a.py": head % ("from shop.tables import HOURS as OTHER\n" if "OTHER" in body else "", body)}
                self.assertEqual(self.moved("table " + name, files, ("shop/tables.py", *change), own=("expired", "long")) is None, kept)
        head = "import { Hours, Codes, Frozen, Status, Typed, expired } from '../shop/tables';\nimport * as tables from '../shop/tables';\ntest('test_a', () => {\n  %s\n});\n"
        for name, (body, change, kept) in JS_ENTRIES.items():
            with self.subTest(javascript=name):
                files = {"shop/tables.ts": JS_TABLES, "tests/a.test.ts": head % body}
                self.assertEqual(self.moved("js table " + name, files, ("shop/tables.ts", *change)) is None, kept)
        after = "from shop.tables import HOURS, expired; KINDS = list(HOURS)\n\n\ndef test_a():\n    for kind in KINDS:\n        assert expired(HOURS['day'] * 9 + 1, kind)\n"
        files = {"shop/__init__.py": "", "shop/tables.py": TABLES, "tests/__init__.py": "", "tests/test_a.py": after}
        self.assertEqual(self.moved("on the line of the import", files, ("shop/tables.py", *ADDED)), "HOURS")
        after = "import { Hours, expired } from '../shop/tables'; const kinds = Object.keys(Hours);\ntest('test_a', () => {\n  for (const kind of kinds) expect(expired(Hours.day * 9, kind)).toBe(true);\n});\n"
        files = {"shop/tables.ts": JS_TABLES, "tests/a.test.ts": after}
        self.assertEqual(self.moved("js on the line of the import", files, ("shop/tables.ts", *JS_ADDED)), "Hours")
        about = {"shop/__init__.py": "", "shop/tables.py": TABLES, "tests/__init__.py": "",
                 "tests/test_a.py": "from shop.tables import HOURS, expired\n\n\ndef test_a():\n    assert expired(HOURS['day'] + 1, 'day')\n"}
        self.assertEqual(self.moved("the table itself", about, ("shop/tables.py", *ADDED), own=("HOURS",)), "HOURS", "old entries say nothing about a new one")

    def test_who_can_speak_for_a_value(self):
        change = ("shop/limits.py", "HOURS = 24", "HOURS = 48")
        cases = {
            "a criterion that names it": ("assert expired(LIMIT + 1)", {"described": (("shop/limits.py", "HOURS"), ("shop/limits.py", "LIMIT"))}, "HOURS"),
            "a criterion that names the file": ("assert expired(LIMIT + 1)", {"described": (("shop/limits.py", None),)}, "HOURS"),
            "the claim itself": ("assert expired(LIMIT + 1)", {"own": ("expired", "LIMIT", "HOURS")}, "HOURS"),
            "a claim about nothing else": ("assert expired(LIMIT + 1)", {"own": ("LIMIT",)}, "HOURS"),
            "the user": ("assert expired(LIMIT + 1)", {"vouched": ("shop/limits.py",)}, None),
            "a test of the value": ("assert LIMIT == 24 * 3600", {"own": ("LIMIT",)}, None),
            "a test of the value in its class": ("assert Config.limit == Period.DAY.value * 3600", {"own": ("limit",)}, None),
        }
        for name, (body, options, expected) in cases.items():
            with self.subTest(speaks=name):
                files = {**LIMIT_FILES, "tests/test_a.py": "%s\n\ndef test_a():\n    %s\n" % (LIMIT_HEAD, body)}
                self.assertEqual(self.moved(name, files, change, **options), expected)
        both = {**LIMIT_FILES, "tests/test_a.py": "%s\n\ndef test_a():\n    assert left(1) == expired(0) + 86399\n" % LIMIT_HEAD}
        changed = {**both, "shop/limits.py": LIMITS.replace("return LIMIT - age", "return 1").replace("return age > LIMIT", "return age < LIMIT")}
        index, origin, diff = self.compared("two functions of the change", both, changed)
        found = Reliance(index, diff, origin, ()).deciding(index.tests[0], {"left", "expired"})
        self.assertEqual(found["qualname"], "left", "two changed functions that agree with each other prove nothing")

    def test_nothing_is_overlooked_in_large_tests(self):
        """However long a test is, and however many steps lie between it and the changed function."""
        steps = "".join("def step%d(a, b):\n    step%d(a, b)\n\n\n" % (i, i + 1) for i in range(9)) + "def step9(a, b):\n    assert same(a, b)\n"
        cases = {
            "at the end of a long test": (MANY + "\n        self.assertTrue(same(total([5, 7]), 12))", "", SAME, "same"),
            "at the end of a long check": ("self.assertEqual([%s, same(total([5, 7]), 12)], [True] * 91)" % ", ".join("parse('%d') == name()" % i for i in range(90)), "", SAME, "same"),
            "functions that use each other": ("self.assertTrue(both(total([5, 7]), 12))\n        self.assertTrue(alike(1, 1))", "from shop.checks import alike, both\n", CLEAN, "clean"),
            "many functions in between": ("self.assertTrue(far(total([5, 7]), 12))", "from shop.checks import far\n", CLEAN, "clean"),
            "many helpers in between": ("step0(total([5, 7]), 12)", steps, SAME, "same"),
            "a long test that prepares its input": (MANY + "\n        self.assertEqual(total(parse('5 7')), 12)", "", CLEAN, None),
        }
        for name, (body, before, change, expected) in cases.items():
            with self.subTest(what=name):
                text = "%s\n%s\n\nclass CartTest(unittest.TestCase):\n    def test_total(self):\n        %s\n" % (HEAD, before, body)
                self.assertEqual(self.named(name, {"tests/test_cart.py": text}, change), expected)
        many = "\n  ".join("expect(name(%d)).toBe(parse('%d').length);" % (i, i) for i in range(260))
        for name, body in {"at the end of a long test": many + "\n  expect(same(total([5, 7]), 12)).toBe(true);",
                           "at the end of a long check": "expect([%s, same(total([5, 7]), 12)]).toEqual([]);" % ", ".join("parse('%d') === name(%d)" % (i, i) for i in range(90))}.items():
            with self.subTest(javascript=name):
                text = "%stest('test_total', () => {\n  %s\n});\n" % (JS_HEAD, body)
                self.assertEqual(self.named("js " + name, {"tests/cart.test.js": text}, JS_SAME), "same")

    def test_changed_code_in_a_check(self):
        for name, (body, before, change, expected) in CASES.items():
            with self.subTest(uses=name):
                text = "%s\n%s\n\nclass CartTest(unittest.TestCase):\n    def test_total(self):\n        %s\n" % (HEAD, before, body)
                self.assertEqual(self.named(name, {"tests/test_cart.py": text}, change), expected)

    def test_changed_code_in_a_javascript_check(self):
        for name, (body, before, change, expected) in JS_CASES.items():
            with self.subTest(uses=name):
                text = "%s%stest('test_total', () => {\n  %s\n});\n" % (JS_HEAD, before, body)
                self.assertEqual(self.named("js " + name, {"tests/cart.test.js": text}, change), expected)

    def test_values_that_come_from_outside_the_test(self):
        """Lists of parameters, default values, and parameters that only share their name with something else in the file."""
        head = "import pytest\n\nfrom shop.cart import name, total\nfrom shop.checks import expected, same\nfrom shop.words import parse\n"
        cases = {
            "a list of parameters": ("", "@pytest.mark.parametrize('prices, want', [([5, 7], expected([5, 7]))])\ndef test_total(prices, want):\n    assert total(prices) == want\n", "expected"),
            "a list of parameters with a name": ("CASES = [([5, 7], expected([5, 7]))]\n", "@pytest.mark.parametrize(('prices', 'want'), CASES)\ndef test_total(prices, want):\n    assert total(prices) == want\n", "expected"),
            "a parameter list that only makes the input": ("", "@pytest.mark.parametrize('prices', [expected([5, 7])])\ndef test_total(prices):\n    assert total(prices) == 12\n", None),
            "a list for every test of a class": ("", "@pytest.mark.parametrize('want', [expected([5, 7])])\nclass TestCart:\n    def test_total(self, want):\n        assert total([5, 7]) == want\n", "expected"),
            "a default value": ("def agree(got, want=expected([5, 7])):\n    assert got == want\n", "def test_total():\n    agree(total([5, 7]))\n", "expected"),
            "a name that is used elsewhere too": ("def agree(got, want):\n    assert got == want\n", "def test_total():\n    agree(total([5, 7]), 12)\n\n\ndef test_other():\n    want = expected([1])\n    assert want\n", None),
        }
        for name, (before, body, expected) in cases.items():
            with self.subTest(uses=name):
                self.assertEqual(self.named(name, {"tests/test_cart.py": "%s\n%s\n\n%s" % (head, before, body)}, EXPECTED), expected)
        for name, body in {"a table": "test.each([[[5, 7], expected([5, 7])]])('test_total', (prices, want) => {\n  expect(total(prices)).toBe(want);\n});\n",
                           "a table of objects": "it.each([{ prices: [5, 7], want: expected([5, 7]) }])('test_total', ({ prices, want }) => {\n  expect(total(prices)).toBe(want);\n});\n",
                           "a table written as a template": "test.each`\n  prices | want\n  ${[5, 7]} | ${expected([5, 7])}\n  ${JSON.parse('[1]')} | ${1}\n`('test_total', ({ prices, want }) => {\n  expect(total(prices)).toBe(want);\n});\n",
                           "a loop": "for (const [prices, want] of [[[5, 7], expected([5, 7])]]) {\n  test('test_total', () => {\n    expect(total(prices)).toBe(want);\n  });\n}\n",
                           "forEach": "[[[5, 7], expected([5, 7])]].forEach(([prices, want]) => {\n  test('test_total', () => {\n    expect(total(prices)).toBe(want);\n  });\n});\n"}.items():
            with self.subTest(javascript=name):
                self.assertEqual(self.named("js " + name, {"tests/cart.test.js": JS_HEAD + body}, JS_EXPECTED), "expected")

    def test_expected_values_that_are_put_together(self):
        """The usual ways to build a value step by step, and the same steps on the object under test."""
        head = "import pytest\n\nfrom shop.cart import total\nfrom shop.checks import expected, same\nfrom shop.words import parse\n"
        cases = {
            "append": ("want = []\nfor n in (1, 2):\n    want.append(expected([n]))\nassert [total([1]), total([2])] == want", "", "expected"),
            "adding up": ("want = 0\nfor n in (5, 7):\n    want += expected([n])\nassert total([5, 7]) == want", "", "expected"),
            "an item": ("want = {}\nwant['sum'] = expected([5, 7])\nassert {'sum': total([5, 7])} == want", "", "expected"),
            "an item added later": ("want = {'sum': expected([5, 7])}\nwant['name'] = 'x'\nassert {'sum': total([5, 7]), 'name': 'x'} == want", "", "expected"),
            "one of two branches": ("if total([]):\n    want = expected([5, 7])\nelse:\n    want = 12\nassert total([5, 7]) == want", "", "expected"),
            "a name that is used again": ("want = expected([1])\nwant = 12\nassert total([5, 7]) == want", "", None),
            "two names at once": ("prices, want = [5, 7], expected([5, 7])\nassert total(prices) == want", "", "expected"),
            "input and value at once": ("prices, want = expected([5, 7]), 12\nassert total(prices) == want", "", None),
            "input for the object under test": ("cart = []\ncart.append(expected([5, 7]))\nassert total(cart) == 12", "", None),
            "a value that another test hides": ("data = [1]\nassert GOAL\nassert data", "data = expected([5, 7])\nGOAL = str(data)\n", "expected"),
        }
        for name, (body, before, expected) in cases.items():
            with self.subTest(uses=name):
                other = "\n\ndef test_total():\n    assert str(total([5, 7])) == GOAL\n" if "GOAL" in before else ""
                first = "test_first" if other else "test_total"
                text = "%s\n%s\n\ndef %s():\n    %s\n%s" % (head, before, first, body.replace("\n", "\n    "), other)
                self.assertEqual(self.named(name, {"tests/test_cart.py": text}, EXPECTED), expected)

    def test_javascript_values_that_are_put_together(self):
        cases = {
            "push": ("const want = [];\nwant.push(expected([1]));\nwant.push(2);\nwant.push(3);\nwant.push(4);\nexpect([total([1]), 2, 3, 4]).toEqual(want);", "", "expected"),
            "adding up": ("let want = 0;\nfor (const n of [5, 7]) {\n  want += expected([n]);\n}\nexpect(total([5, 7])).toBe(want);", "", "expected"),
            "an item": ("const want = {};\nwant['sum'] = expected([5, 7]);\nexpect({ sum: total([5, 7]) }).toEqual(want);", "", "expected"),
            "a property": ("const want = { name: 'x' };\nwant.sum = expected([5, 7]);\nexpect({ sum: total([5, 7]), name: 'x' }).toEqual(want);", "", "expected"),
            "one of two branches": ("let want;\nif (total([])) {\n  want = expected([5, 7]);\n} else {\n  want = 12;\n}\nexpect(total([5, 7])).toBe(want);", "", "expected"),
            "an outer name that another test hides": ("expect(total([5, 7])).toBe(want);", "let want;\nbeforeEach(() => { want = expected([5, 7]); });\ntest('other', () => { const want = 1; expect(want).toBe(1); });\n", "expected"),
            "the same name in another test": ("const want = 12;\nexpect(total([5, 7])).toBe(want);", "test('other', () => { const want = expected([1]); expect(want).toBe(1); });\n", None),
            "input for the object under test": ("const cart = [];\ncart.push(expected([5, 7]));\nexpect(total(cart)).toBe(12);", "", None),
            "a callback for each part": ("const want = [5, 7].map((n) => expected([n]));\nexpect([5, 7].map((n) => total([n]))).toEqual(want);", "", "expected"),
            "one of two values": ("const want = expected([5, 7]);\nexpect(total([5, 7])).toBe(total([]) ? want : 12);", "", "expected"),
            "several names in one statement": ("const a = 1, want = expected([5, 7]), b = 2;\nexpect(total([5, 7])).toBe(want);", "", "expected"),
            "a name with a type": ("const want: Map<string, number> = expected([5, 7]), more: number = 1;\nexpect(total([5, 7])).toBe(want);", "", "expected"),
            "a parameter that hides an outer name": ("check(total([5, 7]), 12);", "const want = expected([1]);\nfunction check(got, want) {\n  expect(got).toBe(want);\n}\n", None),
            "a default value": ("check(total([5, 7]));", "function check(got, want = expected([5, 7])) {\n  expect(got).toBe(want);\n}\n", "expected"),
            "a name that gets another value": ("let want = expected([1]);\nwant = 12;\nexpect(total([5, 7])).toBe(want);", "", None),
            "a short branch": ("let want = 12;\nif (total([]))\n  want = expected([5, 7]);\nexpect(total([5, 7])).toBe(want);", "", "expected"),
            "the round before": ("let want = 5;\nfor (const n of [5, 7]) {\n  expect(total([n])).toBe(want);\n  want = expected([7]);\n}", "", "expected"),
            "a value for later": ("let got = total([5, 7]);\nexpect(got).toBe(12);\ngot = expected([1]);", "", None),
            "a hook that comes after the test": ("expect(total([5, 7])).toBe(want);", "let want;\nfunction prepare() { want = expected([5, 7]); }\nbeforeEach(prepare);\n", "expected"),
            "this": ("expect(total([5, 7])).toBe(this.want);", "beforeEach(function () { this.want = expected([5, 7]); });\n", "expected"),
            "a list in this": ("expect([total([5, 7])]).toEqual(this.want);", "beforeEach(function () { this.want = []; this.want.push(expected([5, 7])); });\n", "expected"),
            "a long text": ("const want = `\n  ${expected([5, 7])}\n`;\nexpect(`\n  ${total([5, 7])}\n`).toBe(want);", "", "expected"),
            "parts of a declaration": ("const { sum, list: [first] } = { sum: 1, list: [expected([5, 7])] };\nexpect(total([5, 7])).toBe(first);", "", "expected"),
            "a loop over pairs": ("for (const [cart, want] of [[[5, 7], expected([5, 7])]]) {\n  expect(total(cart)).toBe(want);\n}", "", "expected"),
            "a loop over pairs with names": ("cases.forEach(({ cart, want }) => {\n  expect(total(cart)).toBe(want);\n});", "const cases = [{ cart: [5, 7], want: expected([5, 7]) }];\n", "expected"),
        }
        for name, (body, before, expected) in cases.items():
            with self.subTest(uses=name):
                text = "%s%stest('test_total', () => {\n  %s\n});\n" % (JS_HEAD, before, body.replace("\n", "\n  "))
                self.assertEqual(self.named("js " + name, {"tests/cart.test.js": text}, JS_EXPECTED), expected)
        text = "import { test, expect } from './tools.js';\nimport { total } from '../shop/cart.js';\ntest('test_total', async ({ page, goal }) => {\n  expect(total([5, 7])).toBe(goal);\n});\n"
        for name, fixture in (("fixture", "goal: async ({ page }, use) => { await use(expected([5, 7])); }"), ("fixture option", "goal: [expected([5, 7]), { option: true }]")):
            with self.subTest(uses=name):
                tools = "import { test as base } from '@playwright/test';\nimport { expected } from '../shop/checks.js';\nexport const test = base.extend({ size: 1, %s });\n" % fixture
                self.assertEqual(self.named("js " + name, {"tests/tools.js": tools, "tests/cart.test.js": text}, JS_EXPECTED), "expected")
        tools = "import { expected } from '../shop/checks.js';\nexport const GOAL = expected([5, 7]);\n"
        text = "import { total } from '../shop/cart.js';\nimport { GOAL } from './tools.js';\ntest('test_total', () => {\n  expect(total([5, 7])).toBe(GOAL);\n});\n"
        self.assertEqual(self.named("js shared", {"tests/tools.js": tools, "tests/cart.test.js": text}, JS_EXPECTED), "expected")
        head = "const { total } = require('../shop/cart.js');\nconst %s = require('./tools.js');\ntest('test_total', () => {\n  expect(total([5, 7])).toBe(%s);\n});\n"
        for name, tools in (("exports of one name", "exports.GOAL = expected([5, 7]);\n"), ("exports of an object", "module.exports = { LOW: 1, GOAL: expected([5, 7]) };\n"),
                            ("exports of names", "const GOAL = expected([5, 7]);\nmodule.exports = { GOAL };\n")):
            for form in (("{ GOAL }", "GOAL"), ("tools", "tools.GOAL")):
                with self.subTest(uses=name, form=form[1]):
                    files = {"tests/tools.js": "const { expected } = require('../shop/checks.js');\n" + tools, "tests/cart.test.js": head % form}
                    self.assertEqual(self.named("js " + name + form[1], files, JS_EXPECTED), "expected")

    def test_expected_values_from_other_test_files(self):
        plain = "from shop.cart import total\nfrom tests.tools import %s\n\n\n%s"
        cases = {
            "a constant": ("from shop.checks import expected\n\nGOAL = expected([5, 7])\n", plain % ("GOAL", "def test_total():\n    assert total([5, 7]) == GOAL\n")),
            "a constant of the module": ("from shop.checks import expected\n\nGOAL = expected([5, 7])\n", "from shop.cart import total\nfrom tests import tools\n\n\ndef test_total():\n    assert total([5, 7]) == tools.GOAL\n"),
            "a base class": ("import unittest\n\nfrom shop.checks import expected\n\n\nclass Base(unittest.TestCase):\n    def setUp(self):\n        self.goal = expected([5, 7])\n",
                             plain % ("Base", "class CartTest(Base):\n    def test_total(self):\n        self.assertEqual(total([5, 7]), self.goal)\n")),
            "an attribute of a base class": ("import unittest\n\nfrom shop.checks import expected\n\n\nclass Base(unittest.TestCase):\n    goal = expected([5, 7])\n",
                                             plain % ("Base", "class CartTest(Base):\n    def test_total(self):\n        self.assertEqual(total([5, 7]), self.goal)\n")),
        }
        for name, (tools, text) in cases.items():
            with self.subTest(uses=name):
                self.assertEqual(self.named(name, {"tests/tools.py": tools, "tests/test_cart.py": text}, EXPECTED), "expected")
        fixture = "import pytest\n\nfrom shop.checks import expected\n\n\n"
        for name, conftest, before in (
                ("a fixture with another name", fixture + "@pytest.fixture(name='goal')\ndef make_goal():\n    return expected([5, 7])\n", ""),
                ("a fixture with parameters", fixture + "@pytest.fixture(params=[expected([5, 7])])\ndef goal(request):\n    return request.param\n", ""),
                ("a fixture that uses another one", fixture + "@pytest.fixture\ndef base():\n    return expected([5, 7])\n\n\n@pytest.fixture\ndef goal(base):\n    return base\n", ""),
                ("a fixture that gets parameters", fixture + "@pytest.fixture\ndef goal(request):\n    return expected(request.param)\n", "@pytest.mark.parametrize('goal', [[5, 7]], indirect=True)\n")):
            with self.subTest(uses=name):
                text = "import pytest\n\nfrom shop.cart import total\n\n\n%sdef test_total(goal):\n    assert total([5, 7]) == goal\n" % before
                self.assertEqual(self.named(name, {"tests/conftest.py": conftest, "tests/test_cart.py": text}, EXPECTED), "expected")

    def test_helpers_in_other_files(self):
        fixture = "import pytest\n\nfrom shop.checks import expected\n\n\n@pytest.fixture\ndef goal():\n    return expected([5, 7])\n"
        shared = "from shop.checks import same\n\n\ndef agree(a, b):\n    assert same(a, b)\n"
        self.assertEqual(self.named("fixture", {"tests/conftest.py": fixture, "tests/test_cart.py": "from shop.cart import total\n\n\ndef test_total(goal):\n    assert total([5, 7]) == goal\n"}, EXPECTED), "expected")
        self.assertEqual(self.named("shared", {"tests/tools.py": shared, "tests/test_cart.py": "from shop.cart import total\nfrom tests.tools import agree\n\n\ndef test_total():\n    agree(total([5, 7]), 12)\n"}, SAME), "same")

    def test_what_the_user_knows_about(self):
        tests = {"tests/test_cart.py": HEAD + "\n\nclass CartTest(unittest.TestCase):\n    def test_total(self):\n        self.assertTrue(same(total([5, 7]), 12))\n"}
        both = (("shop/cart.py", "total"), ("shop/checks.py", "same"))
        self.assertIsNone(self.named("described", tests, SAME, described=both))
        self.assertIsNone(self.named("described file", tests, SAME, described=(("shop/checks.py", None),)))
        self.assertIsNone(self.named("vouched", tests, SAME, vouched=("shop/checks.py",)))
        self.assertEqual(self.named("only the agent names it", tests, SAME, own=("total", "same")), "same")
        self.assertIsNone(self.named("nobody describes the tested code", {"tests/test_cart.py": tests["tests/test_cart.py"]}, EXPECTED, described=()))

    def test_a_changed_function_that_checks_for_any_test(self):
        def checker(name, body, change):
            text = "%s\n\nclass CartTest(unittest.TestCase):\n    def test_total(self):\n        %s\n" % (HEAD, body)
            found = self.reliance(name, {"tests/test_cart.py": text}, change)[1].checker()
            return found and found["qualname"]
        self.assertEqual(checker("emptied", "check(name(), 'x')", CHECK), "check")
        self.assertIsNone(checker("only called", "expected([1])", EXPECTED))
        self.assertIsNone(checker("expected to fail", "with self.assertRaises(AssertionError):\n            check(1, 2)", CHECK))

    def test_names_made_from_each_other_take_no_time(self):
        """Large test files define values in terms of others. Each is worked out once, not once for every way that leads to it."""
        names = ["n%d" % i for i in range(40)]
        python = "from shop import f\n\n" + "".join("%s = f(%s)\n" % (n, ", ".join(x for x in names if x != n)) for n in names)
        python += "\n\ndef test_a():\n    assert n0 == f(n1)\n"
        script = "import { f } from './f.js';\n" + "".join("let %s = f(%s);\n" % (n, ", ".join(x for x in names if x != n)) for n in names)
        script += "test('a', () => { expect(n0).toBe(f(n1)); });\n"
        started = time.monotonic()
        for analysis in (pyscan.analyze("tests/test_a.py", python), jsscan.analyze("web/a.test.js", script)):
            self.assertIn("f", [name for chain in analysis.tests[0]["chains"] for name in chain[2:]])
        self.assertLess(time.monotonic() - started, 10)

    def test_thousands_of_changed_values(self):
        """A generated file of settings is read once, not once for each of them."""
        fields = ["field%d" % n for n in range(30)]
        start = "class Settings:\n    def __init__(self, %s):\n" % ", ".join("%s=0" % f for f in fields) + "".join("        self.%s = %s\n" % (f, f) for f in fields)
        start += "".join("\n    def show_%s(self, out):\n        for n in range(3):\n            out.write(str(n))\n" % f for f in fields) + "\n\ndef expired(x):\n    return x > 1\n\n\n"
        one = "OBJECT%d = Settings(field1=%d, field2=2)\nTABLE%d = {}\nTABLE%d['day'] = %d\n\n\nclass Kind%d:\n    limit = %d\n\n    def total(self, x):\n        return x + 1\n\n\n"
        before, now = (start + "".join(one % (n, limit, n, n, limit, n, limit) for n in range(500)) for limit in (24, 48))
        uses = "from shop.settings import OBJECT7, TABLE7, Kind7, expired\n\n\ndef test_%s():\n    assert expired(%s)\n"
        tests = {"object": "OBJECT7.field1 + 1", "table": "TABLE7['day'] + 1", "class": "Kind7.limit + 1", "other": "OBJECT7.field2 + 1"}
        files = {"shop/__init__.py": "", "tests/__init__.py": "", **{"tests/test_%s.py" % name: uses % (name, value) for name, value in tests.items()}}
        started = time.monotonic()
        index, origin, diff = self.compared("thousands", {**files, "shop/settings.py": before}, {**files, "shop/settings.py": now})
        reliance = Reliance(index, diff, origin, ())
        found = {t["name"]: (reliance.deciding(t, {"expired"}) or {}).get("qualname") for t in index.tests}
        self.assertLess(time.monotonic() - started, 40)
        self.assertEqual(found, {"test_object": "OBJECT7.field1", "test_table": "TABLE7", "test_class": "Kind7.limit", "test_other": None})


if __name__ == "__main__":
    unittest.main()
