"""Changed code can alter a value after it was set: in a loop, in a function, in another file, under another name."""
import unittest
from unittest import mock

from tests.helpers import NotaryTestCase

from notary_lib import jsscan, later, pyscan
from notary_lib.pyscan import CUT
from notary_lib.reliance import Reliance, describe

RULES = """HOURS = {"day": 24, "week": 168}
LIMIT = 24
CODES = [24, 168]
CONFIG = {"limits": {"day": 24}}


class Config:
    limit = 24
    table = {"day": 24}


def expired(age, kind="day"):
    return age > HOURS[kind] and age > LIMIT and age > CODES[0]


"""
JS_RULES = """export const HOURS = { day: 24, week: 168 };
export let LIMIT = 24;
export const CODES = [24, 168];
export const CONFIG = { limits: { day: 24 } };
export class Config {
  static limit = 24;
}
export function expired(age, kind) {
  return age > HOURS[kind] && age > LIMIT && age > CODES[0];
}
"""
# {what the code does: (the code, the value that the test takes from the rules)}
TUNE = "def tune(table):\n    table['day'] = 48\n\n\n"
ALTERED = {
    "in a loop": ("for kind in ('day',):\n    HOURS[kind] = 48\n", "HOURS['day']"),
    "in a branch": ("if True:\n    HOURS['day'] = 48\n", "HOURS['day']"),
    "in a try": ("try:\n    HOURS.update(day=48)\nfinally:\n    pass\n", "HOURS['day']"),
    "with |=": ("HOURS |= {'day': 48}\n", "HOURS['day']"),
    "with dict.update": ("dict.update(HOURS, day=48)\n", "HOURS['day']"),
    "in a comprehension": ("[t.update(day=48) for t in [HOURS]]\n", "HOURS['day']"),
    "under another name": ("same = HOURS\nsame['day'] = 48\n", "HOURS['day']"),
    "with two names at once": ("same, codes = HOURS, CODES\nsame['day'] = 48\n", "HOURS['day']"),
    "an entry under another name": ("limits = CONFIG['limits']\nlimits['day'] = 48\n", "CONFIG['limits']['day']"),
    "in a loop over tables": ("for table in (CONFIG, HOURS):\n    table['day'] = 48\n", "HOURS['day']"),
    "in a loop over pairs": ("for table, day in ((HOURS, 48), (CONFIG, 5)):\n    table['day'] = day\n", "HOURS['day']"),
    "in a list of tables": ("TABLES = [HOURS, CODES]\nfor table in TABLES:\n    table['day'] = 48\n", "HOURS['day']"),
    "in a table of tables": ("ALL = {'hours': HOURS}\nALL['hours']['day'] = 48\n", "HOURS['day']"),
    "in a copy that is not deep": ("wide = dict(CONFIG)\nwide['limits']['day'] = 48\n", "CONFIG['limits']['day']"),
    "in a function that gets it": (TUNE + "tune(HOURS)\n", "HOURS['day']"),
    "in a function that gets it by name": ("def tune(*, table=None):\n    table['day'] = 48\n\n\ntune(table=HOURS)\n", "HOURS['day']"),
    "in a function that has it as a default": ("def tune(table=HOURS):\n    table['day'] = 48\n\n\ntune()\n", "HOURS['day']"),
    "in a function that gets many": ("def tune(*tables):\n    for table in tables:\n        table['day'] = 48\n\n\ntune(CONFIG, HOURS)\n", "HOURS['day']"),
    "in a function that another calls": (TUNE + "def start(table):\n    same = table\n    tune(same)\n\n\nstart(HOURS)\n", "HOURS['day']"),
    "in a function that map calls": (TUNE + "list(map(tune, [HOURS]))\n", "HOURS['day']"),
    "in a lambda that runs at once": ("(lambda t: t.update(day=48))(HOURS)\n", "HOURS['day']"),
    "in a function without parameters": ("def start():\n    HOURS['day'] = 48\n\n\nstart()\n", "HOURS['day']"),
    "in a function with global": ("def start():\n    global LIMIT\n    LIMIT = 48\n\n\nstart()\n", "LIMIT"),
    "in what a function returns": ("def hours():\n    return HOURS\n\n\nhours()['day'] = 48\n", "HOURS['day']"),
    "in a constructor": ("class Tuner:\n    def __init__(self, table):\n        table['day'] = 48\n\n\nTuner(HOURS)\n", "HOURS['day']"),
    "in a method": ("class Tuner:\n    def tune(self, table):\n        table['day'] = 48\n\n\nTuner().tune(HOURS)\n", "HOURS['day']"),
    "in an attribute that holds it": ("class Tuner:\n    def __init__(self):\n        self.table = HOURS\n        self.table['day'] = 48\n\n\nTuner()\n", "HOURS['day']"),
    "in a class that holds it": ("class Tuner:\n    table = HOURS\n\n\nTuner.table['day'] = 48\n", "HOURS['day']"),
    "by its index": ("if True:\n    CODES[0] = 48\n", "CODES[0]"),
    "by moving it": ("CODES.insert(0, 48)\n", "CODES[0]"),
    "through globals()": ("globals()['LIMIT'] = 48\n", "LIMIT"),
    "through the module": ("import sys\nsetattr(sys.modules[__name__], 'LIMIT', 48)\n", "LIMIT"),
    "with +=": ("if True:\n    LIMIT += 24\n", "LIMIT"),
    "with += through globals()": ("globals()['LIMIT'] += 24\n", "LIMIT"),
    "with += in a class": ("Config.limit += 24\n", "Config.limit"),
    "with += in a table": ("HOURS['day'] += 24\n", "HOURS['day']"),
    "in a class": ("Config.limit = 48\n", "Config.limit"),
    "in a table of a class": ("Config.table['day'] = 48\n", "Config.table['day']"),
    "in a class with a name from a loop": ("for name in ['limit']:\n    setattr(Config, name, 48)\n", "Config.limit"),
    "through globals() with a name from a loop": ("for name in ['LIMIT']:\n    globals()[name] = 48\n", "LIMIT"),
    "through globals() with a table of names": ("extra = {'LIMIT': 48}\nglobals().update(extra)\n", "LIMIT"),
    "through the module with a name from a loop": ("import sys\nfor name in ['LIMIT']:\n    setattr(sys.modules[__name__], name, 48)\n", "LIMIT"),
    "through an object of a class": ("class Shop:\n    hours = HOURS\n\n\nShop().hours['day'] = 48\n", "HOURS['day']"),
    "through the class in its own method": ("class Shop(Config):\n    hours = HOURS\n\n    @classmethod\n    def tune(cls):\n        cls.hours['day'] = 48\n\n\nShop.tune()\n", "HOURS['day']"),
    "in a function that puts one table into another": ("def both(table, entry):\n    table['hours'] = entry\n    table['hours']['day'] = 48\n\n\nboth({}, HOURS)\n", "HOURS['day']"),
}
LEFT_ALONE = {
    "another entry": ("if True:\n    HOURS['week'] = 48\n", "HOURS['day']"),
    "a new entry": ("HOURS.update(month=720)\nHOURS.update({'year': 8760})\nHOURS |= {'age': 1}\nHOURS['x'] = 5\n", "HOURS['day']"),
    "a longer list": ("CODES.append(720)\nCODES += [5]\n", "CODES[0]"),
    "a copy": ("wide = dict(HOURS)\nwide['day'] = 48\nwider = {**HOURS, 'day': 48}\nwider['day'] = 5\n", "HOURS['day']"),
    "a deep copy": ("import copy\nwide = copy.deepcopy(CONFIG)\nwide['limits']['day'] = 48\n", "CONFIG['limits']['day']"),
    "another entry in a copy": ("wide = CONFIG.copy()\nwide['limits'] = {'day': 48}\n", "CONFIG['limits']['day']"),
    "a table that is only read": ("NAMES = sorted(HOURS)\nNAMES.append('x')\nLONGEST = max(HOURS.values())\nSTATE = {}\nSTATE['day'] = HOURS['day']\n", "HOURS['day']"),
    "a table given to a function that reads": ("def names(table):\n    out = []\n    for name in table:\n        out.append(name)\n    return out\n\n\nNAMES = names(HOURS)\n", "HOURS['day']"),
    "a name that gets something else later": ("current = HOURS['day']\nif current > 5:\n    current = 5\n", "HOURS['day']"),
    "a local name": ("def f():\n    HOURS = {}\n    HOURS['day'] = 48\n    return HOURS\n\n\nf()\n", "HOURS['day']"),
    "a table in a table, which gets another entry": ("ALL = {'hours': HOURS}\nALL['more'] = 48\n", "HOURS['day']"),
    "a function that nobody calls": (TUNE + "def later():\n    tune(HOURS)\n", "HOURS['day']"),
    "a function for later": ("import signal\n\n\ndef reload(*args):\n    HOURS['day'] = 48\n\n\nsignal.signal(signal.SIGTERM, reload)\n", "HOURS['day']"),
    "a lambda for later": ("on_change = lambda event: HOURS.update(day=event.day)\n", "HOURS['day']"),
    "what runs only as a program": ("def main():\n    HOURS['day'] = 48\n\n\nif __name__ == '__main__':\n    main()\n", "HOURS['day']"),
    "the state of a running program": ("USERS = {}\n\n\ndef add(name):\n    USERS[name] = HOURS['day']\n", "HOURS['day']"),
    "an attribute of an object": ("class Order:\n    pass\n\n\norder = Order()\norder.limit = 48\n", "Config.limit"),
    "what an object sets for itself": ("class Order(Config):\n    def __init__(self, **values):\n        self.limit = 48\n        for name in values:\n            setattr(self, name, values[name])\n\n\nORDER = Order(limit=48)\n", "Config.limit"),
    "an object that was made from it": ("class Order:\n    pass\n\n\ndef make(hours):\n    order = Order()\n    order.hours = hours\n    order.day = 48\n    return order\n\n\nORDER = make(HOURS)\n", "HOURS['day']"),
    "a number that is handed on": ("def put(table, key, limit):\n    table[key] = limit\n    limit = 5\n    return limit\n\n\nput({}, 'day', LIMIT)\n", "LIMIT"),
    "a program's own settings": ("import argparse\nimport logging\n\nlog = logging.getLogger('x')\nlog.setLevel(5)\nparser = argparse.ArgumentParser()\nparser.set_defaults(day=HOURS['day'])\n", "HOURS['day']"),
}
JS_TUNE = "function tune(table) {\n  table.day = 48;\n}\n"
JS_ALTERED = {
    "in a block": ("if (true) {\n  HOURS.day = 48;\n}\n", "HOURS.day"),
    "in a loop": ("for (const kind of ['day']) HOURS[kind] = 48;\n", "HOURS.day"),
    "under another name": ("const same = HOURS;\nsame.day = 48;\n", "HOURS.day"),
    "an entry under another name": ("const limits = CONFIG.limits;\nlimits.day = 48;\n", "CONFIG.limits.day"),
    "with assign": ("{\n  Object.assign(HOURS, { day: 48 });\n}\n", "HOURS.day"),
    "with delete": ("delete HOURS.day;\n", "HOURS.day"),
    "in a function": (JS_TUNE + "tune(HOURS);\n", "HOURS.day"),
    "in an arrow function": ("const tune = (table) => Object.assign(table, { day: 48 });\ntune(HOURS);\n", "HOURS.day"),
    "in a function that runs at once": ("(() => {\n  HOURS.day = 48;\n})();\n", "HOURS.day"),
    "with forEach": ("[HOURS].forEach((table) => {\n  table.day = 48;\n});\n", "HOURS.day"),
    "in a list of tables": ("const tables = [HOURS, CONFIG];\nfor (const table of tables) table.day = 48;\n", "HOURS.day"),
    "in an object of tables": ("const all = { HOURS };\nall.HOURS.day = 48;\n", "HOURS.day"),
    "in a copy that is not deep": ("const wide = { ...CONFIG };\nwide.limits.day = 48;\n", "CONFIG.limits.day"),
    "in a constructor": ("class Tuner {\n  constructor(table) {\n    table.day = 48;\n  }\n}\nnew Tuner(HOURS);\n", "HOURS.day"),
    "in a method": ("class Tuner {\n  tune(table) {\n    table.day = 48;\n  }\n}\nnew Tuner().tune(HOURS);\n", "HOURS.day"),
    "in a field that holds it": ("class Box {\n  static table = HOURS;\n}\nBox.table.day = 48;\n", "HOURS.day"),
    "by its index": ("CODES.splice(0, 1, 48);\n", "CODES[0]"),
    "with let": ("if (true) {\n  LIMIT = 48;\n}\n", "LIMIT"),
    "with let in a function": ("function start() {\n  LIMIT *= 2;\n}\nstart();\n", "LIMIT"),
    "in a class": ("Config.limit = 48;\n", "Config.limit"),
    "in a class with a name from a loop": ("for (const name of ['limit']) {\n  Config[name] = 48;\n}\n", "Config.limit"),
    "in a class with a table of names": ("const extra = { limit: 48 };\nObject.assign(Config, extra);\n", "Config.limit"),
}
JS_LEFT_ALONE = {
    "another entry": ("if (true) {\n  HOURS.week = 48;\n}\nObject.assign(HOURS, { month: 720 });\nHOURS.year = 8760;\n", "HOURS.day"),
    "a longer list": ("CODES.push(720);\n", "CODES[0]"),
    "a copy": ("const wide = { ...HOURS };\nwide.day = 48;\nconst merged = Object.assign({}, HOURS, { day: 1 });\nmerged.day = 2;\n", "HOURS.day"),
    "a deep copy": ("const wide = structuredClone(CONFIG);\nwide.limits.day = 48;\n", "CONFIG.limits.day"),
    "a table that is only read": ("const names = Object.keys(HOURS);\nconst longest = Math.max(...Object.values(HOURS));\nconst out = {};\nout.day = HOURS.day;\n", "HOURS.day"),
    "a name that gets something else later": ("let current = HOURS.day;\nif (current > 5) {\n  current = 5;\n}\n", "HOURS.day"),
    "a function that nobody calls": ("export const tune = (day) => Object.assign(HOURS, day);\n", "HOURS.day"),
    "a listener": ("window.addEventListener('load', () => {\n  HOURS.day = 48;\n});\n", "HOURS.day"),
    "a class field": ("class Box {\n  size = 48;\n  constructor() {\n    this.width = HOURS.week;\n  }\n}\nnew Box();\n", "HOURS.day"),
}


def old_and_new(rel, rules, old, new, uses, altered, **others):
    """The rules end with other code than before."""
    return {rel: rules + old, **others}, {rel: rules + new}, uses, altered


def py(old, new, uses="HOURS['day']", altered=True, **others):
    return old_and_new("shop/rules.py", RULES, old, new, uses, altered, **{"shop/%s.py" % name: text for name, text in others.items()})


def js(old, new, uses="HOURS.day", altered=True, **others):
    return old_and_new("shop/rules.js", JS_RULES, old, new, uses, altered, **{"shop/%s.js" % name: text for name, text in others.items()})


def imported(old, new, altered=True):
    """The rules take their limit from another file, and the change touches that line."""
    rules, files = RULES.replace("LIMIT = 24\n", ""), {"shop/old.py": "LIMIT = 24\nMORE = 5\n", "shop/new.py": "LIMIT = 168\n", "shop/days.py": "DAY = 24\nWEEK = 168\n"}
    return {"shop/rules.py": old + rules, **files}, {"shop/rules.py": new + rules}, "LIMIT", altered


def js_imported(old, new, altered=True):
    rules, files = JS_RULES.replace("export let LIMIT = 24;\n", ""), {"shop/old.js": "export const LIMIT = 24;\nexport const MORE = 5;\n", "shop/new.js": "export const LIMIT = 168;\n"}
    return {"shop/rules.js": old + rules, **files}, {"shop/rules.js": new + rules}, "LIMIT", altered


TUNING = {"shop/rules.py": RULES + "from shop import tuning\n"}
SETUP = "def setup():\n    hours = 24\n    HOURS['day'] = hours\n\n\nsetup()\n"
TUNE_BY = "from shop.util import tune\n%s"
HELPER = {"shop/util.py": "def tune(table, day):\n    table['day'] = day\n", "shop/more/__init__.py": "from shop.util import tune\n"}
# {how: (files before, files of the change, the value that the test takes, whether the change set it)}
SEVERAL_FILES = {
    "another file": (TUNING, {"shop/tuning.py": "from shop.rules import HOURS\n\nHOURS['day'] = 48\n"}, "HOURS['day']", True),
    "another file with its own name for it": (TUNING, {"shop/tuning.py": "from shop.rules import HOURS as H\n\nH.update({'day': 48})\n"}, "HOURS['day']", True),
    "another file through the module": (TUNING, {"shop/tuning.py": "from shop import rules as r\n\nr.HOURS['day'] = 48\n"}, "HOURS['day']", True),
    "another file through the dotted module": (TUNING, {"shop/tuning.py": "import shop.rules\n\nshop.rules.LIMIT = 48\n"}, "LIMIT", True),
    "another file through import_module": (TUNING, {"shop/tuning.py": "from importlib import import_module\n\nimport_module('shop.rules').LIMIT = 48\n"}, "LIMIT", True),
    "another file that no test loads": ({}, {"shop/tuning.py": "from shop.rules import HOURS\n\nHOURS['day'] = 48\n"}, "HOURS['day']", False),
    "a new call of an old function": (HELPER, {"shop/rules.py": "from shop.util import tune\n" + RULES + "tune(HOURS, 48)\n"}, "HOURS['day']", True),
    "a new call of an old function under another name": (HELPER, {"shop/rules.py": "from shop.util import tune as put\n" + RULES + "put(HOURS, 48)\n"}, "HOURS['day']", True),
    "a new call of an old function through a package": (HELPER, {"shop/rules.py": "from shop.more import tune\n" + RULES + "tune(HOURS, 48)\n"}, "HOURS['day']", True),
    "an old call of a function with a new body": (
        {**HELPER, "shop/rules.py": "from shop.util import tune\n" + RULES + "tune(HOURS, 24)\n"}, {"shop/util.py": "def tune(table, day):\n    table['day'] = day * 2\n"}, "HOURS['day']", True),
    "a statement that is gone": ({"shop/rules.py": RULES.replace('"day": 24, "week"', '"day": 48, "week"') + "if True:\n    HOURS['day'] = 24\n"},
                                 {"shop/rules.py": RULES.replace('"day": 24, "week"', '"day": 48, "week"')}, "HOURS['day']", True),
    "an old loop with a new constant": ({"shop/base.py": "BASE = 24\n", "shop/rules.py": "from shop.base import BASE\n" + RULES + "for kind in ('day',):\n    HOURS[kind] = BASE\n"},
                                        {"shop/base.py": "BASE = 48\n"}, "HOURS['day']", True),
    "an old loop over a new table": ({"shop/rules.py": "EXTRA = {'day': 24}\n" + RULES + "for kind, hours in EXTRA.items():\n    HOURS[kind] = hours\n"},
                                     {"shop/rules.py": "EXTRA = {'day': 48}\n" + RULES + "for kind, hours in EXTRA.items():\n    HOURS[kind] = hours\n"}, "HOURS['day']", True),
    "a data file that is put in later": ({"shop/rules.py": "import json\n" + RULES + "with open('limits.json') as f:\n    HOURS.update(json.load(f))\n", "limits.json": '{"day": 24}'},
                                         {"limits.json": '{"day": 48}'}, "HOURS['day']", True),
    "a loop over other entries": py("for kind in ('week',):\n    HOURS[kind] = 48\n", "for kind in ('day',):\n    HOURS[kind] = 48\n"),
    "another condition around it": py("if LIMIT > 50:\n    HOURS['day'] = 48\n", "if LIMIT > 5:\n    HOURS['day'] = 48\n"),
    "another value for a local name": py(SETUP, SETUP.replace("= 24", "= 48")),
    "another line in the same function": py(SETUP, SETUP.replace("    hours = 24\n", "    hours = 24\n    print('ready')\n"), altered=False),
    "another comment in the same function": py(SETUP, SETUP.replace("    hours = 24\n", "    # as usual\n    hours = 24\n"), altered=False),
    "another line in the same block": py("if True:\n    HOURS['day'] = 48\n", "if True:\n    HOURS['day'] = 48\n    NAMES = ['x']\n", altered=False),
    "another argument": py(TUNE_BY % "tune(HOURS, 24)\n", TUNE_BY % "tune(HOURS, 48)\n", util=HELPER["shop/util.py"]),
    "one more call for another table": py(TUNE_BY % "tune(HOURS, 48)\n", TUNE_BY % "tune(HOURS, 48)\nOTHER = {}\ntune(OTHER, 5)\n", altered=False, util=HELPER["shop/util.py"]),
    "one more name from the same file": py(TUNE_BY % "tune(HOURS, 48)\n", "from shop.util import tune, more\ntune(HOURS, 48)\nMORE = more()\n", altered=False,
                                           util=HELPER["shop/util.py"] + "\n\ndef more():\n    return 5\n"),
    "a call that is gone": py(TUNE_BY % "tune(HOURS, 48)\n", "", util=HELPER["shop/util.py"]),
    "a file that is gone": (TUNING | {"shop/tuning.py": "from shop.rules import HOURS as H\n\nH['day'] = 48\n"}, {"shop/rules.py": RULES, "shop/tuning.py": None}, "HOURS['day']", True),
    "the second of two old calls with a new constant": (
        {**HELPER, "shop/base.py": "WEEK = 168\nBASE = 24\n", "shop/rules.py": "from shop.base import BASE, WEEK\nfrom shop.util import tune\n" + RULES + "tune(HOURS, WEEK)\ntune(HOURS, BASE)\n"},
        {"shop/base.py": "WEEK = 168\nBASE = 48\n"}, "HOURS['day']", True),
    "another file with names from a loop": (TUNING, {"shop/tuning.py": "from shop import rules\n\nfor name in ['LIMIT']:\n    setattr(rules, name, 48)\n"}, "LIMIT", True),
    "another file through the names of the module": (TUNING, {"shop/tuning.py": "from shop import rules\n\nvars(rules)['LIMIT'] = 48\n"}, "LIMIT", True),
    "another file with getattr": (TUNING, {"shop/tuning.py": "from shop import rules\n\nfor name in ['HOURS']:\n    getattr(rules, name).update(day=48)\n"}, "HOURS['day']", True),
    "an import of something else under the same name": imported("from shop.days import DAY as LIMIT\n", "from shop.days import WEEK as LIMIT\n"),
    "an import from another file": imported("from shop.old import LIMIT\n", "from shop.new import LIMIT\n"),
    "an import from another file in brackets": imported("from shop.old import (\n    LIMIT,\n)\n", "from shop.new import (\n    LIMIT,\n)\n"),
    "an import of all names from another file": imported("from shop.old import *\n", "from shop.new import *\n"),
    "an import that moved": imported("import os\nfrom shop.old import LIMIT\n", "from shop.old import LIMIT\n", altered=False),
    "an import of one more name": imported("from shop.old import LIMIT\n", "from shop.old import LIMIT, MORE\n", altered=False),
    "a constant of the same name in another file": ({"shop/rules.py": "from shop import other\n" + RULES, "shop/other.py": "LIMIT = 5\n"}, {"shop/other.py": "LIMIT = 6\n"}, "LIMIT", False),
    "an attribute of the same name in another class": ({"shop/rules.py": "from shop import other\n" + RULES, "shop/other.py": "class Other:\n    limit = 5\n"},
                                                       {"shop/other.py": "class Other:\n    limit = 6\n"}, "Config.limit", False),
    "an attribute that the class has from another one": ({"shop/rules.py": "from shop.other import Base\n" + RULES.replace("class Config:\n    limit = 24\n", "class Config(Base):\n"),
                                                          "shop/other.py": "class Base:\n    limit = 24\n"}, {"shop/other.py": "class Base:\n    limit = 48\n"}, "Config.limit", True),
    "a list that is repeated": old_and_new("shop/rules.py", RULES.replace("[24, 168]", "[24] * 2"), "", "for n in range(2):\n    CODES[n] = 48\n", "CODES[0]", True),
    "lists in a row that is fixed": old_and_new("shop/rules.py", RULES.replace("[24, 168]", "([24], [168])"), "", "for codes in CODES:\n    codes[0] = 48\n", "CODES[0][0]", True),
    "a table that two others make": old_and_new("shop/rules.py", RULES.replace(', "week": 168}', '} | {"week": 168}'), "", "for kind in ('day',):\n    HOURS[kind] = 48\n", "HOURS['day']", True),
    "a text that goes everywhere": old_and_new("shop/rules.py", RULES.replace("LIMIT = 24", "LIMIT = ' '.join(['24', 'h'])"), "",
                                                "def put(table, key):\n    table[key] = 48\n\n\nfor what in ({}, LIMIT):\n    put(what, 'day')\n", "LIMIT", False),
    "a data file for something else": ({"shop/rules.py": "import json\n" + RULES + "with open('names.json') as f:\n    NAMES = json.load(f)\n", "names.json": '{"day": 24}'},
                                       {"names.json": '{"day": 48}'}, "HOURS['day']", False),
}
JS_TUNING = {"shop/rules.js": "import './tuning.js';\n" + JS_RULES}
JS_HELPER = {"shop/util.js": "export function tune(table, day) {\n  table.day = day;\n}\n"}
JS_SETUP = "function setup() {\n  const hours = 24;\n  HOURS.day = hours;\n}\nsetup();\n"
JS_STATIC = JS_RULES.replace("  static limit = 24;\n", "  static limit = 24;\n  static tune(limit) {\n    this.limit = limit;\n  }\n")
JS_COMMON = "const LIMIT = 24;\nfunction expired(age) {\n  return age > LIMIT;\n}\nmodule.exports = { LIMIT, expired };\n"
JS_COMMON_TEST = "const { LIMIT, expired } = require('../shop/rules.js');\ntest('test_a', () => {\n  expect(expired(LIMIT + 1)).toBe(true);\n});\n"
# What a build step leaves of a library: one long line.
PACKED = "".join("function f%d(a){return g(a,%d)}" % (n, n) for n in range(260))
LIBRARY = PACKED + "export function pick(t){return t}export function merge(t,o){return Object.assign(t,o)}export function show(t){return 1}\n"
# {how: (the code after the rules, whether that alters HOURS.day)}
WITH_A_LIBRARY = {
    "given to it": ("merge(HOURS, { day: 48 });\n", True),
    "given to it in a function": ("function setup() {\n  merge(HOURS, { day: 48 });\n}\nsetup();\n", True),
    "what it returns": ("const same = pick(HOURS);\nsame.day = 48;\n", True),
    "another table": ("merge(CONFIG, { day: 48 });\n", False),
    "an object that holds it": ("show({ hours: HOURS });\n", False),
}
JS_SEVERAL_FILES = {
    "another file": (JS_TUNING, {"shop/tuning.js": "import { HOURS } from './rules.js';\nHOURS.day = 48;\n"}, "HOURS.day", True),
    "another file with its own name for it": (JS_TUNING, {"shop/tuning.js": "import { HOURS as H } from './rules.js';\nH.day = 48;\n"}, "HOURS.day", True),
    "another file through the module": (JS_TUNING, {"shop/tuning.js": "import * as rules from './rules.js';\nrules.HOURS.day = 48;\n"}, "HOURS.day", True),
    "a new call of an old function": (JS_HELPER, {"shop/rules.js": "import { tune as put } from './util.js';\n" + JS_RULES + "put(HOURS, 48);\n"}, "HOURS.day", True),
    "an old loop with a new constant": ({"shop/rules.js": JS_RULES + "const BASE = 24;\nfor (const kind of ['day']) {\n  HOURS[kind] = BASE;\n}\n"},
                                        {"shop/rules.js": JS_RULES + "const BASE = 48;\nfor (const kind of ['day']) {\n  HOURS[kind] = BASE;\n}\n"}, "HOURS.day", True),
    "a loop over other entries": js("for (const kind of ['week']) {\n  HOURS[kind] = 48;\n}\n", "for (const kind of ['day']) {\n  HOURS[kind] = 48;\n}\n"),
    "another value for a local name": js(JS_SETUP, JS_SETUP.replace("= 24", "= 48")),
    "another line in the same function": js(JS_SETUP, JS_SETUP.replace("  HOURS", "  console.log('ready');\n  HOURS"), altered=False),
    "another line without semicolons": js(JS_SETUP.replace(";", ""), JS_SETUP.replace(";", "").replace("  HOURS", "  console.log('ready')\n  HOURS"), altered=False),
    "a call that is gone": js("import { tune } from './util.js';\ntune(HOURS, 48);\n", "", util=JS_HELPER["shop/util.js"]),
    "a file that is gone": ({"shop/rules.js": "import './tuning.js';\n" + JS_RULES, "shop/tuning.js": "import { HOURS } from './rules.js';\nHOURS.day = 48;\n"},
                            {"shop/rules.js": JS_RULES, "shop/tuning.js": None}, "HOURS.day", True),
    "another file with require": (JS_TUNING, {"shop/tuning.js": "const { HOURS: H } = require('./rules.js');\nH.day = 48;\n"}, "HOURS.day", True),
    "another file with require for the module": (JS_TUNING, {"shop/tuning.js": "const rules = require('./rules.js');\nrules.HOURS.day = 48;\n"}, "HOURS.day", True),
    "a function that is exported under another name": js("import { put } from './util.js';\n", "import { put } from './util.js';\nput(HOURS);\n", util=JS_TUNE + "export { tune as put };\n"),
    "a function that is the default export": js("import put from './util.js';\n", "import put from './util.js';\nput(HOURS);\n", util="export default " + JS_TUNE),
    "a function that is the whole module": js("const put = require('./util.js');\n", "const put = require('./util.js');\nput(HOURS);\n", util="module.exports = (table) => {\n  table.day = 48;\n};\n"),
    "a method of the class itself": ({"shop/rules.js": JS_STATIC}, {"shop/rules.js": JS_STATIC + "Config.tune(48);\n"}, "Config.limit", True),
    "exports with names from a loop": ({"shop/rules.js": JS_COMMON, "tests/a.test.js": JS_COMMON_TEST}, {"shop/rules.js": JS_COMMON + "for (const name of ['LIMIT']) module.exports[name] = 48;\n"}, "", True),
    "exports with another name": ({"shop/rules.js": JS_COMMON, "tests/a.test.js": JS_COMMON_TEST}, {"shop/rules.js": JS_COMMON + "module.exports.other = 48;\n"}, "", False),
    "an import from another file": js_imported("import { LIMIT } from './old.js';\nexport { LIMIT };\n", "import { LIMIT } from './new.js';\nexport { LIMIT };\n"),
    "an import of one more name": js_imported("import { LIMIT } from './old.js';\nexport { LIMIT };\n", "import { LIMIT, MORE } from './old.js';\nexport { LIMIT };\n", altered=False),
    "a constant of the same name in another file": ({"shop/rules.js": "import './other.js';\n" + JS_RULES, "shop/other.js": "export const LIMIT = 5;\n"},
                                                    {"shop/other.js": "export const LIMIT = 6;\n"}, "LIMIT", False),
    "TypeScript with a cast": ({"shop/typed.ts": JS_RULES, "tests/a.test.js": "import { HOURS, expired } from '../shop/typed';\ntest('test_a', () => {\n  expect(expired(HOURS.day + 1, 'day')).toBe(true);\n});\n"},
                               {"shop/typed.ts": JS_RULES + "(HOURS as any).day = 48;\n"}, "HOURS.day", True),
}


class ValuesThatCodeAlters(NotaryTestCase):
    def found(self, name, before, change, uses, vouched=()):
        """The changed value that a pass of test_a depends on, when the test is ``expired(<uses> + 1)``."""
        if any(f.endswith((".js", ".ts")) for f in {**before, **change}):
            files = {"shop/rules.js": JS_RULES, "tests/a.test.js": "import { CODES, CONFIG, Config, HOURS, LIMIT, expired } from '../shop/rules.js';\n"
                                                                   "test('test_a', () => {\n  expect(expired(%s + 1, 'day')).toBe(true);\n});\n" % uses, **before}
        else:
            files = {"shop/__init__.py": "", "shop/rules.py": RULES, "tests/__init__.py": "",
                     "tests/test_a.py": "from shop.rules import CODES, CONFIG, Config, HOURS, LIMIT, expired\n\n\ndef test_a():\n    assert expired(%s + 1)\n" % uses, **before}
        index, origin, diff = self.compared(name, files, {rel: text for rel, text in {**files, **change}.items() if text is not None})
        origin.vouched = lambda path: path in vouched
        test = next(t for t in index.tests if t["name"] == "test_a")
        return Reliance(index, diff, origin, ()).deciding(test, {"expired"})

    def test_code_that_alters_a_value(self):
        for language, rel, rules, cases in (("python", "shop/rules.py", RULES, ALTERED), ("javascript", "shop/rules.js", JS_RULES, JS_ALTERED)):
            for name, (code, uses) in cases.items():
                with self.subTest(language=language, altered=name):
                    found = self.found("%s %s" % (language, name), {}, {rel: rules + code}, uses)
                    self.assertIsNotNone(found, code)
                    self.assertEqual(found["path"], rel)

    def test_code_that_leaves_it_alone(self):
        for language, rel, rules, cases in (("python", "shop/rules.py", RULES, LEFT_ALONE), ("javascript", "shop/rules.js", JS_RULES, JS_LEFT_ALONE)):
            for name, (code, uses) in cases.items():
                with self.subTest(language=language, changed=name):
                    self.assertIsNone(self.found("%s %s" % (language, name), {}, {rel: rules + code}, uses), code)

    def test_code_in_several_files(self):
        for language, cases in (("python", SEVERAL_FILES), ("javascript", JS_SEVERAL_FILES)):
            for name, (before, change, uses, altered) in cases.items():
                with self.subTest(language=language, where=name):
                    self.assertEqual(self.found("%s %s" % (language, name), before, change, uses) is not None, altered)

    def test_a_library_in_one_line(self):
        start = "import { merge, pick, show } from './lib.js';\n" + JS_RULES
        for name, (code, altered) in WITH_A_LIBRARY.items():
            with self.subTest(how=name):
                self.assertEqual(self.found(name, {"shop/lib.js": LIBRARY, "shop/rules.js": start}, {"shop/rules.js": start + code}, "HOURS.day") is not None, altered)
        with self.subTest(how="the library changes and has nothing to do with it"):
            self.assertIsNone(self.found("library", {"shop/lib.js": LIBRARY, "shop/rules.js": start}, {"shop/lib.js": LIBRARY + "export const VERSION = 2;\n"}, "HOURS.day"))
        tuning = "import{HOURS as h}from'./rules.js';" + PACKED + "h.%s=48;\n"
        for name, after in (("it alters the table itself", {"shop/tuning.js": tuning % "day"}), ("it is gone", {"shop/rules.js": JS_RULES, "shop/tuning.js": None})):
            with self.subTest(how=name):
                found = self.found(name, {**JS_TUNING, "shop/tuning.js": tuning % "week"}, after, "HOURS.day")
                self.assertIn("which shop/tuning.js may alter when it is loaded", describe(found))

    def test_objects_that_go_everywhere(self):
        """The short way for objects that can come from very many places never misses what the exact one finds."""
        with mock.patch.object(later, "_EXACT", 0):
            self.test_code_that_alters_a_value()
            for language, cases in (("python", SEVERAL_FILES), ("javascript", JS_SEVERAL_FILES)):
                for name, (before, change, uses, altered) in cases.items():
                    with self.subTest(language=language, where=name):
                        self.assertTrue(self.found("%s %s" % (language, name), before, change, uses) is not None or not altered)

    def test_too_much_to_follow(self):
        """Then a file of the change may alter whatever it can use."""
        change = {"shop/tuning.py": "from shop import rules\n\n\ndef show():\n    return rules\n"}
        self.assertIsNone(self.found("followed", TUNING, change, "HOURS['day']"))
        with mock.patch.object(later, "_WORK", -1):
            text = describe(self.found("not followed", TUNING, change, "HOURS['day']"))
            self.assertIn("HOURS in shop/rules.py, which shop/tuning.py may alter when it is loaded", text)
            self.assertIn("--trusted-tests shop/tuning.py", text)
            self.assertIsNone(self.found("a file that does not use it", TUNING, {"shop/tuning.py": "NAMES = ['x']\n"}, "HOURS['day']"))

    def test_what_is_said_and_who_can_vouch(self):
        change = {"shop/tuning.py": "from shop.rules import HOURS\n\nHOURS['day'] = 48\n"}
        text = describe(self.found("said", TUNING, change, "HOURS['day']"))
        self.assertIn("HOURS in shop/rules.py, which line 3 of shop/tuning.py sets", text)
        self.assertIn("--trusted-tests shop/tuning.py", text)
        self.assertIsNone(self.found("vouched", TUNING, change, "HOURS['day']", vouched=("shop/tuning.py",)))
        self.assertIsNotNone(self.found("vouched for the wrong file", TUNING, change, "HOURS['day']", vouched=("shop/rules.py",)))
        text = describe(self.found("same file", {}, {"shop/rules.py": RULES + "if True:\n    HOURS['day'] = 48\n"}, "HOURS['day']"))
        self.assertIn("HOURS in shop/rules.py, which line %d sets" % (RULES.count("\n") + 2), text)


class LongLinesOfNames(unittest.TestCase):
    """Names that are made from each other are followed to the end where that is possible, and never cut off silently."""

    def test_many_tests_with_one_object(self):
        tests = "".join("test('x%d', () => {\n  const a = make(store, %d);\n  store.add(a);\n  expect(total(a)).toBe(%d);\n});\n" % (n, n, n) for n in range(300))
        found = jsscan.analyze("tests/a.test.js", "import { make, total } from '../a.js';\nconst store = make(0);\n" + tests)
        self.assertIsNone(found.parse_error)
        self.assertEqual(len(found.tests), 300)
        named = {name.lstrip(".") for chain in found.tests[-1]["chains"] for name in chain[2:]}
        self.assertLessEqual({"make", "total"}, named)

    def test_a_long_line_of_names(self):
        for language, scan, head, step, test in (
                ("python", pyscan, "from a import f, g\nv0 = f(1)\n", "v%d = g(v%d)\n", "\n\ndef test_a():\n    assert v%d == 5\n"),
                ("javascript", jsscan, "import { f, g } from '../a.js';\nconst v0 = f(1);\n", "const v%d = g(v%d);\n", "test('test_a', () => {\n  expect(v%d).toBe(5);\n});\n")):
            for length in (20, 300):
                with self.subTest(language=language, names=length):
                    text = head + "".join(step % (n, n - 1) for n in range(1, length)) + test % (length - 1)
                    found = scan.analyze("tests/test_a.py" if language == "python" else "tests/a.test.js", text)
                    self.assertIsNone(found.parse_error)
                    named = {name.lstrip(".") for chain in found.tests[0]["chains"] for name in chain[2:]}
                    self.assertLessEqual({"f", "g"}, named)

    def test_a_file_that_is_too_large_to_follow_each_name(self):
        text = "import { clean, total } from '../a.js';\nconst price = clean('5');\ntest('test_a', () => {\n  expect(price).toBe(5);\n});\n"
        chains = jsscan.analyze("tests/a.test.js", text).tests[0]["chains"]
        self.assertFalse(any(CUT in chain for chain in chains))
        with mock.patch.object(jsscan, "_WORK", 0):
            chains = jsscan.analyze("tests/a.test.js", text).tests[0]["chains"]
        self.assertTrue(any(CUT in chain and {"clean", "total"} <= set(chain) for chain in chains), chains)


if __name__ == "__main__":
    unittest.main()
