"""Values that the code alone decides: a limit, a table, a setting, a function that returns one of them.

A test that takes its limit from the code under review passes with any limit. So when the change set such a value, a pass
does not tell whether the value is right, not even when it only goes into the function that is checked. Functions that build
something from what the test gives them are different: the test still decides what goes in and what has to come out.
An entry of a table that is what it was before the change was not set by it, whatever happened to the other entries. An object
that a call makes, such as Settings(limit=24), is no value itself, but what a test takes from it is one: SETTINGS.limit.
"""

from __future__ import annotations

import ast
import re

from . import jsscan, pyscan
from .jsnames import Brackets, is_token

# Calls that write a value down or compute with it. Any other call may build an object that the test goes on working with.
_VALUES = set("""int float str bytes bool complex list dict set frozenset tuple range min max sum abs round sorted len timedelta datetime date
    time Decimal Fraction Path PurePath PurePosixPath UUID MappingProxyType OrderedDict Counter compile get getenv join split strip lower upper
    encode decode format replace total_seconds auto field Number String Boolean BigInt parseInt parseFloat Date Map Set RegExp freeze seal pow
    floor ceil toFixed toString concat slice fromEntries entries keys values items""".split())
_MEASURES = (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.BinOp, ast.Call)  # a condition with one of these works with what is given
# Calls that give a number, a text or something else that nothing can be put into.
_FIXED = set("""int float str bytes bool complex frozenset range sum abs round len timedelta datetime date time Decimal Fraction Path PurePath PurePosixPath
    UUID compile join strip lower upper encode decode format replace total_seconds""".split())
_WRITTEN = re.compile(r"""\s*(?:-?[\d.][\w.]*(?:\s*[-+*/]\s*[\d.][\w.]*)*|true|false|null|undefined|"[^"\\]*"|'[^'\\]*'|`[^`$\\]*`)\s*(?:;|$)""")
_JS_WORDS = {"if", "for", "while", "switch", "return", "typeof", "catch", "function"}


def tells(node):
    """Whether an expression holds more than a start value such as 0, None or an empty list."""
    return any(isinstance(n, ast.Constant) and not isinstance(n.value, bool) and n.value not in (None, 0, 1, "", b"", ...) for n in ast.walk(node))


def _is_fixed(node):
    """Whether what an expression gives is a number, a text or the like."""
    if isinstance(node, ast.BinOp):  # a list times a number is a list, a text plus anything a text
        sides = [_is_fixed(side) and not isinstance(side, ast.Tuple) for side in (node.left, node.right)]
        return all(sides) if isinstance(node.op, ast.Mult) else any(sides)
    if isinstance(node, (ast.Tuple, ast.BoolOp, ast.IfExp)):
        return all(map(_is_fixed, node.elts if isinstance(node, ast.Tuple) else node.values if isinstance(node, ast.BoolOp) else (node.body, node.orelse)))
    if isinstance(node, ast.Call):
        return (getattr(node.func, "id", None) or getattr(node.func, "attr", None)) in _FIXED
    return isinstance(node, (ast.Constant, ast.JoinedStr, ast.Compare, ast.UnaryOp))


def _targets(node):
    """The names that an assignment gives a value."""
    return [t.id for t in (node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else ()) if isinstance(t, ast.Name)]


def names_in(nodes):
    """({name: its first value}, {name: the first function that is called so}) for all nodes of a Python file."""
    values, functions = {}, {}
    for n in nodes:
        if isinstance(n, pyscan._FUNCTIONS):
            functions.setdefault(n.name, n)
        elif getattr(n, "value", None) is not None:
            for name in _targets(n):
                values.setdefault(name, n.value)
    return values, functions


def _keeps(made, place):
    """The attributes that tell what an object of this class got for a parameter: the one of the same name and those that the class makes from it."""
    out, before = {place}, 0
    while made is not None and before != len(out):
        before = len(out)
        for node in ast.walk(made):
            if isinstance(node, pyscan._FUNCTIONS) and node.name != "__init__" and any(getattr(n, "attr", None) in out for n in ast.walk(node)):
                out.add(node.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and any((getattr(n, "attr", None) or getattr(n, "id", None)) in out for n in ast.walk(node)):
                out.update(t.attr for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Attribute))
    return sorted(out)


class SetValues:
    def __init__(self, texts, nodes, by_name):
        """``nodes(path)``: every node of a Python file. ``by_name``: {name: functions, classes and constants of the project}."""
        self.texts, self.nodes, self.by_name = texts, nodes, by_name
        self.stored = set()  # (path, qualified name) of what reads a data file that the change touched
        self._alone, self._computes, self._read, self._fixed, self._made, self._found, self._kept = {}, {}, {}, {}, {}, {}, {}

    def is_value(self, node):
        """Whether an expression only writes a value down or computes one."""
        for n in ast.walk(node):
            if isinstance(n, (ast.Lambda, ast.Await, ast.YieldFrom)):
                return False
            if isinstance(n, ast.Call):
                name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
                if name not in _VALUES and not self._computed_by(name):
                    return False
        return True

    def _computed_by(self, name):
        """Whether this is a function of the project that only computes with what it is given."""
        if name not in self._computes:
            self._computes[name] = False  # functions that call each other
            found = [s for s in self.by_name.get(name, ()) if s["kind"] in ("function", "method")]
            self._computes[name] = bool(found) and all((s["path"], s["qualname"]) in self.stored or self._result(s)[0] for s in found)
        return self._computes[name]

    def fixed(self, symbol):
        """Whether this is a number, a text or the like. Nothing can be put into it: only another value for its name alters it."""
        key = symbol["path"], symbol["qualname"]
        if key not in self._fixed:
            if not symbol["path"].endswith(".py"):
                text = "\n".join(self.texts.get(symbol["path"], "").splitlines()[symbol["line"] - 1:symbol["end_line"]])
                self._fixed[key] = _WRITTEN.match(text.partition("=")[2]) is not None
            else:
                self._fixed[key] = _is_fixed(self._node(symbol))
        return self._fixed[key]

    def _in(self, path):
        """({(line, name): the assignment or function that gives a name its meaning there}, {name: class}) for a Python file."""
        if path not in self._found:
            self._found[path] = statements, classes = {}, {}
            for n in self.nodes(path):
                for name in [n.name] if isinstance(n, pyscan._FUNCTIONS) else _targets(n):
                    statements.setdefault((n.lineno, name), n)
                if isinstance(n, ast.ClassDef):
                    classes.setdefault(n.name, n)
        return self._found[path]

    def _statement(self, symbol):
        """The assignment or function that a symbol of a Python file stands for."""
        statements, functions = self._in(symbol["path"])[0], symbol["kind"] != "variable"
        found = (statements.get((line, symbol["name"])) for line in range(symbol["line"], symbol["end_line"] + 1))
        return next((n for n in found if n is not None and isinstance(n, pyscan._FUNCTIONS) == functions), None)

    def _node(self, symbol):
        """The expression that a Python name gets."""
        if isinstance(symbol.get("value"), ast.AST) or not symbol["path"].endswith(".py"):
            return symbol.get("value")
        return getattr(self._statement(symbol), "value", None)

    def is_made(self, symbol):
        """Whether a Python constant stands for an object that a call makes, so that it has attributes of its own."""
        key = symbol["path"], symbol["qualname"], symbol["kind"]
        if key not in self._made:
            self._made[key] = symbol["kind"] == "variable" and isinstance(self._node(symbol), ast.Call) and not self.alone(symbol)
        return self._made[key]

    def given(self, symbol):
        """[(attribute, the expression that it gets)] for such an object: SETTINGS = Settings(limit=24). None stands for any attribute."""
        return list(self._given(self._node(symbol)))

    def _given(self, node):
        while isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            made = next((c for s in self.by_name.get(name, ()) if s["kind"] == "class" for c in [self._in(s["path"])[1].get(name)] if c is not None), None)
            for place, value in [*zip(self._places(name, made), node.args), *((k.arg, k.value) for k in node.keywords)]:
                if (made, place) not in self._kept:
                    self._kept[made, place] = [None] if place is None else _keeps(made, place)
                yield from ((attribute, value) for attribute in self._kept[made, place])
            node = getattr(node.func, "value", None)  # Settings(limit=24).checked()

    def given_otherwise(self, symbol, before):
        """The attributes that such an object got in another way, or not at all, before the change. ``before``: ``names_in`` the file as it was then."""
        now, before = self._node(symbol), before[0].get(symbol["name"])
        other = {(a, ast.dump(value)) for a, value in self._given(now)} ^ {(a, ast.dump(value)) for a, value in self._given(before)}
        if isinstance(before, ast.Call) and pyscan.callee(before.func)[1] != pyscan.callee(now.func)[1]:  # an object of another class
            other.add((None, ""))
        return sorted({a for a, _ in other}, key=str)

    def _places(self, name, made):
        """The names for what a class or a named tuple gets without one."""
        if made is not None:
            init = next((n for n in made.body if isinstance(n, pyscan._FUNCTIONS) and n.name == "__init__"), None)
            return [a.arg for a in init.args.args[1:]] if init else [n.target.id for n in made.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)]
        rows = next((n.args[1] for s in self.by_name.get(name, ()) for n in [self._node(s)] if isinstance(n, ast.Call) and len(n.args) > 1), None)
        if isinstance(getattr(rows, "value", None), str):  # Settings = namedtuple("Settings", "limit name")
            return rows.value.replace(",", " ").split()
        return [str(getattr(e, "value", "")) for e in getattr(rows, "elts", ())]

    def alone(self, symbol):
        """Whether the code alone decides what this stands for, whatever a test passes to it. The object of a method may take part."""
        key = symbol["path"], symbol["qualname"], symbol["kind"]
        if key not in self._alone:
            self._alone[key] = symbol["kind"] in ("attribute", "stored") or key[:2] in self.stored or symbol["kind"] in ("variable", "function", "method") and all(self._result(symbol))
        return self._alone[key]

    def _result(self, symbol):
        """(whether it only computes a value, whether nothing that is passed to it takes part)."""
        if not symbol["path"].endswith(".py"):
            return self._javascript(symbol)
        node = self._statement(symbol)
        if isinstance(node, pyscan._FUNCTIONS):
            return self._function(node)
        return getattr(node, "value", None) is not None and self.is_value(node.value), node is not None

    def _function(self, fn):
        inside = [n for part in fn.body for n in ast.walk(part)]
        given = {a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg)} - {"self", "cls"}
        values = [n.value for n in inside if isinstance(n, (ast.Return, ast.Yield, ast.Assign, ast.AnnAssign, ast.AugAssign)) and n.value is not None]
        returns = any(isinstance(n, (ast.Return, ast.Yield)) and n.value is not None for n in inside)
        used = {n.id for n in inside if isinstance(n, ast.Name)}  # what ignores its parameters is a stub, which has rules of its own
        says = any(tells(v) or any(isinstance(n, ast.Name) for n in ast.walk(v)) for v in values)  # more than yes or no
        return returns and all(map(self.is_value, values)), says and given <= used and not given & set(self._names(fn.body))

    def _names(self, nodes):
        """The names that take part in a result, without those that only choose between values: ``LIMITS[kind]``, ``if kind == "day"``."""
        for node in nodes:
            if isinstance(node, ast.Name):
                yield node.id
            elif isinstance(node, ast.Subscript):
                yield from self._names([node.value])
            elif isinstance(node, (ast.If, ast.IfExp)) and not any(isinstance(n, _MEASURES) for n in ast.walk(node.test)):
                yield from self._names(n for n in ast.iter_child_nodes(node) if n is not node.test)
            else:
                yield from self._names(ast.iter_child_nodes(node))

    def _javascript(self, symbol):
        key = symbol["path"], symbol["line"], symbol["end_line"], symbol["kind"] == "variable"
        if key not in self._read:  # packed files have thousands of symbols on one line
            self._read[key] = None
            self._read[key] = self._lines_of(*key)
        value, chooses = self._read[key] or (None, None)
        given = {p.lstrip(".") for p in symbol.get("params") or ()}
        word = r"(?<![\w$.])%s(?![\w$])"
        return value is not None, value is not None and "<destructured>" not in given and all(
            re.search(word % re.escape(p), value) and not re.search(word % re.escape(p), chooses) for p in given)

    def _lines_of(self, path, first, last, variable):
        """(what these lines of a JavaScript file compute, the same without what only chooses between values), or None when that is more than a value."""
        text = "\n".join(self.texts.get(path, "").splitlines()[first - 1:last])
        text = re.sub(r"//.*|/\*.*?\*/", "", text, flags=re.S if "/*" in text and "//" not in text else 0)
        if variable:
            value = text.partition("=")[2]
        else:
            head, arrow, value = text.partition("=>")
            if not arrow or "{" in head.partition(")")[2]:
                value = text.partition(")")[2].partition("{")[2]
            if arrow and value == "" or "return" not in value and not arrow:
                return None
        calls = set(re.findall(r"([A-Za-z_$][\w$]*)\s*\(", value)) - _JS_WORDS
        if "=>" in value or re.search(r"\b(?:function|await)\b", value) or not all(c in _VALUES or self._computed_by(c) for c in calls):
            return None
        return value, re.sub(r"\[[\w$.]+\]|\b[\w$.]+\s*[=!]==?\s*", "", value)


def tables(rel, text, nodes):
    """{name: {key: what stands there}} for the tables of a file that are written down entry by entry."""
    out = {}
    for name, found in _python_tables(nodes) if rel.endswith(".py") else _javascript_tables(rel, text):
        out[name] = {} if name in out else found  # one that is set twice cannot be read off
    for node in nodes[0].body if nodes else ():  # LIMITS["month"] = 720
        target = node.targets[0] if isinstance(node, ast.Assign) else None
        if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and isinstance(target.slice, ast.Constant):
            out.setdefault(target.value.id, {})[str(target.slice.value)] = ast.dump(node.value)
    return out


def _python_tables(nodes):
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            value, around, found = node.value, "", {}
            while isinstance(value, ast.Call) and len(value.args) == 1 and not value.keywords:  # MappingProxyType({...})
                value, around = value.args[0], around + ast.dump(value.func)
            if isinstance(value, ast.Dict) and all(isinstance(k, ast.Constant) for k in value.keys):
                found = {str(k.value): around + ast.dump(v) for k, v in zip(value.keys, value.values)}
                found = found if len(found) == len(value.keys) else {}
            elif isinstance(value, (ast.List, ast.Tuple)) and not any(isinstance(v, ast.Starred) for v in value.elts):
                found = {str(n): around + ast.dump(v) for n, v in enumerate(value.elts)}
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    yield target.id, found


def _javascript_tables(rel, text):
    toks = jsscan.tokenize(text, jsx=rel.lower().endswith(jsscan._JSX_EXTENSIONS))[0]
    partner = Brackets(toks).partner
    for i, tok in enumerate(toks[:-2]):
        if tok.type != "id" or tok.value not in ("const", "let", "var", "enum") or toks[i + 1].type != "id":
            continue
        k = i + 2
        while tok.value != "enum" and k < len(toks) and not is_token(toks[k], "punct", "=") and toks[k].value != ";":  # its type
            k = max(k, partner.get(k, k)) + 1
        first = k = k if tok.value == "enum" else k + 1
        while k < len(toks) and (toks[k].type == "id" or toks[k].value in (".", "(")):  # Object.freeze({...})
            k += 1
        yield toks[i + 1].value, _entries(toks, partner, first, k, tok.value == "enum")


def _entries(toks, partner, first, start, enum):
    """The entries between the brackets at ``start``, or {} when there is more to the value than that."""
    end = partner.get(start, 0)
    after = end + 1
    while after < len(toks) and is_token(toks[after], "punct", ")"):
        after += 1
    rest = toks[after] if after < len(toks) else None
    whole = rest is None or rest.value in (";", ",") or rest.type == "id" and (rest.value in ("as", "satisfies") or rest.line > toks[after - 1].line)
    if end <= start or toks[start].value not in ("{", "[") or not whole:
        return {}
    parts, k = [[]], start + 1
    while k < end:
        last = max(k, partner.get(k, k))
        if is_token(toks[k], "punct", ","):
            parts.append([])
        else:
            parts[-1] += toks[k:last + 1]
        k = last + 1
    around, out, before = [t.value for t in toks[first:start]], {}, ""
    for n, part in enumerate(parts if parts[-1] else parts[:-1]):
        words = [(t.type, t.value) for t in part]
        if toks[start].value == "[":
            key, value = str(n), words
        elif len(part) > 1 and part[0].type in ("id", "str", "num") and is_token(part[1], "punct", "=" if enum else ":"):
            key, value = part[0].value, words[2:]
        elif len(part) == 1 and part[0].type == "id":  # the short form, or a member that counts on from the one before
            key, value = part[0].value, before + "+1" if enum else words
        else:
            return {}
        if key in out:
            return {}
        out[key] = before = "%s%s" % ("".join(around), value)
    return out


def written_the_same(symbol, now, before):
    """Whether a function or constant means what it meant before: only comments, layout or its description changed. ``now``, ``before``: ``names_in`` the file."""
    if symbol["kind"] == "variable":
        now, before = (names[0].get(symbol["name"]) for names in (now, before))
        return now is not None and before is not None and ast.dump(now) == ast.dump(before)
    if symbol["kind"] == "function" and "." not in symbol["qualname"]:
        now, before = (names[1].get(symbol["name"]) for names in (now, before))
        return now is not None and before is not None and _means(now) == _means(before)
    return False


def _means(fn):
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    return ast.dump(fn.args), [ast.dump(n) for n in [*body, *fn.decorator_list]]
