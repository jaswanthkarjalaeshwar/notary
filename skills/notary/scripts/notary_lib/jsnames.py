"""Which values the names in a JavaScript file stand for.

``const want = parse(x)`` is the simple case. A list can also be filled step by step, an outer name can get its value in
``beforeEach``, and the same name can mean something else in the next test. So every name belongs to the brackets that it
is declared in, and every value that it gets anywhere is kept with it. Which of them count depends on where it is used.
"""

from __future__ import annotations

import bisect
from collections import namedtuple

from .pyscan import DEEP, shorten

_OPENING = {")": "(", "]": "[", "}": "{"}
_CONTROL = {"if", "for", "while", "switch", "with", "await", "return", "typeof", "of", "in"}
_LOOPS = {"for", "while", "await"}
_SETS = {"=", "+=", "-=", "*=", "/=", "%=", "**=", "&&=", "||=", "??=", "&=", "|=", "^=", "<<=", ">>=", ">>>="}
_PASS_ON = {"forEach", "map", "flatMap", "filter", "some", "every", "find"}  # they call a function with the elements
_NOT_AN_OBJECT = {"t", "expect", "assert"}  # what follows them is a check
_FIXTURES = {"test", "it", "beforeEach", "afterEach", "beforeAll", "afterAll"}  # the names their functions take can be fixtures

# The tokens from ``first`` up to ``after``. ``put`` is None for a value of the name itself, and the methods in between when
# something goes into it: ("push",) for ``list.push(value)``. ``final``: afterwards the name stands for nothing else.
Value = namedtuple("Value", "first after put final")


def is_token(t, type_, value=None):
    return t is not None and t.type == type_ and (value is None or t.value == value)


_is = is_token


class Brackets:
    """Which brackets each token stands in."""

    def __init__(self, toks):
        self.t = toks
        self.around = []   # for each token the opening bracket of the pair it stands in, or -1
        self.block = []    # the same for braces alone
        self.partner = {}  # {bracket: the other one of the pair}
        stack, braces = [], []
        for i, tok in enumerate(toks):
            kind = tok.value if tok.type == "punct" else ""
            if kind in _OPENING:
                # A closing brace ends whatever was left open in it; the others do not reach beyond the braces around them.
                n = len(stack) - 1
                while n >= 0 and toks[stack[n]].value != _OPENING[kind] and (kind == "}" or toks[stack[n]].value != "{"):
                    n -= 1
                if n >= 0 and toks[stack[n]].value == _OPENING[kind]:
                    self.partner[stack[n]], self.partner[i] = i, stack[n]
                    del stack[n:]
                    if kind == "}":
                        braces.pop()
            self.around.append(stack[-1] if stack else -1)
            self.block.append(braces[-1] if braces else -1)
            if kind in ("(", "[", "{") and kind:
                stack.append(i)
                if kind == "{":
                    braces.append(i)

    def holds(self, bracket, i):
        """Whether token i stands in this pair; everything stands in the file, which is -1."""
        return bracket < i < self.partner.get(bracket, len(self.t)) if bracket >= 0 else True


class Names:
    def __init__(self, js):
        """``js``: the analysis this belongs to; it works out the calls between two tokens."""
        self.js, self.t, self.at = js, js.t, js.brackets
        self.values = {}  # {(bracket that the name is declared in, name): {first token: Value}}
        self.bodies = set()  # the braces of functions
        self.starts = {}  # {first token of a parameter list: (bracket that the names belong to, [names])}
        self.fixtures = set()  # brackets whose names a test framework may fill in
        self._scope, self._function, self._calls, self._known = {}, {}, {}, {}
        self._busy, self._partial, self._gaps, self._read = set(), {}, 0, set()
        self._values = None  # the same as ``values`` in the order of the file, once all of it was read
        for i, tok in enumerate(self.t):
            if _is(tok, "punct", "("):
                self._parameters(i)
            elif tok.type == "id" and _is(self._tok(i + 1), "punct", "=>"):
                body = i + 2 if _is(self._tok(i + 2), "punct", "{") else None
                self._declare_function(i, i, i + 1, body)
        for i, tok in enumerate(self.t):
            if tok.type == "id" and tok.value in ("const", "let", "var") and not _is(self._tok(i - 1), "punct", "."):
                self._variables(i)
        for i, tok in enumerate(self.t):
            if tok.type == "id":
                self._changes(i)
        self._values = {key: sorted(values.values(), key=lambda v: v.first) for key, values in self.values.items()}

    def work_out(self):
        """In the order of the file nothing has to be worked out through a long line of others."""
        for value in sorted({v for values in self._values.values() for v in values}, key=lambda v: v.first):
            if not self.js._is_function(value.first):
                self._calls_of(value)

    def _tok(self, i):
        return self.t[i] if 0 <= i < len(self.t) else None

    # -- where names are declared ------------------------------------------------
    def _parameters(self, i):
        """Declares the names in the parentheses at token i when they belong to a function."""
        close, before = self.at.partner.get(i), self._tok(i - 1)
        if close is None:
            return
        k = close + 1
        if _is(self._tok(k), "punct", ":"):
            k = self._after_type(k + 1)
        if _is(self._tok(k), "punct", "=>"):
            body = k + 1 if _is(self._tok(k + 1), "punct", "{") else None
        elif _is(self._tok(k), "punct", "{") and before is not None and before.value not in _CONTROL and (
                before.type in ("id", "str") or before.value in (">", "]", "*")):
            body = k
        else:
            return
        self._declare_function(i, i + 1, close, body, before is None or before.value != "catch")

    def _declare_function(self, start, first, after, body, runs_later=True):
        if body is not None and runs_later:
            self.bodies.add(body)
        scope = body if body is not None else self.at.around[start]
        names = []
        for name, default in self._pattern(first, after):
            kept = self.values.setdefault((scope, name), {})
            if default:
                kept[default[0]] = Value(*default, None, False)
            names.append(name)
        self.starts[start] = scope, names
        word = self.at.around[start] - 1
        while _is(self._tok(word - 1), "punct", "."):
            word -= 2
        if word >= 0 and self.t[word].value in _FIXTURES:
            self.fixtures.add(scope)

    def _pattern(self, first, after):
        """The names that a parameter list or the left side of a declaration makes: [(name, tokens of its default value or None)]."""
        out, k = [], first
        while k < after:
            tok = self.t[k]
            if tok.type == "id":
                if _is(self._tok(k + 1), "punct", ":") and self.at.around[k] >= first and self.t[self.at.around[k]].value == "{":
                    k += 2  # { key: name }
                    continue
                name, k, default = tok.value, k + 1, None
                if _is(self._tok(k), "punct", "?"):
                    k += 1
                if _is(self._tok(k), "punct", ":"):
                    k = self._after_type(k + 1)
                if _is(self._tok(k), "punct", "=") and k < after:
                    default = k + 1, min(after, self.js._value_end(k + 1))
                    self._read.add(k + 1)
                    k = default[1]
                out.append((name, default))
                continue
            if _is(tok, "punct", "="):
                k = self.js._value_end(k + 1)
            elif _is(tok, "punct", ":"):
                k = self._after_type(k + 1)
            else:
                k += 1
        return out

    def _after_type(self, k):
        """The token after the type that starts at token k."""
        first, angles = k, 0
        while k < min(len(self.t), first + 400):
            tok = self.t[k]
            if tok.type == "punct":
                if tok.value in ("<", ">", ">>", ">>>"):
                    angles += {"<": 1}.get(tok.value, -len(tok.value))
                elif angles <= 0 and (tok.value in ("=>", "=", ";", ",") or tok.value in _OPENING):
                    return k
                elif tok.value in ("(", "[", "{"):
                    if tok.value == "{" and k > first and not (self.t[k - 1].type == "punct" and self.t[k - 1].value in ("|", "&", "<", ",", ":")):
                        return k
                    k = self.at.partner.get(k, k)
                    if _is(self._tok(k + 1), "punct", "=>") and _is(tok, "punct", "(") and k + 2 < len(self.t) and self.t[k + 2].value != "{":
                        k += 1  # the type of a function
            k += 1
        return k

    def _variables(self, i):
        """All that one const, let or var declares."""
        k, outer = i + 1, self.at.around[i]
        loop = outer == i - 1 and _is(self._tok(i - 1), "punct", "(") and self._tok(i - 2) is not None and self.t[i - 2].value in _LOOPS
        scopes = [self.at.block[i]]
        if loop:
            body = self.at.partner.get(outer, len(self.t)) + 1
            scopes = [body if _is(self._tok(body), "punct", "{") else self.at.block[i], outer]
        elif self.t[i].value == "var":
            scopes = [self._function_of(self.at.block[i])]
        while k < len(self.t):
            if self.t[k].type == "punct" and self.t[k].value in ("{", "[") and k in self.at.partner:
                after = self.at.partner[k] + 1
            elif self.t[k].type == "id":
                after = k + 1
            else:
                return
            kept = []
            for name, default in self._pattern(k, after):
                values = self.values.setdefault((scopes[0], name), {})
                for scope in scopes[1:]:
                    self.values[(scope, name)] = values
                if default:
                    values[default[0]] = Value(*default, None, False)
                kept.append((name, values))
            k = after + 1 if _is(self._tok(after), "punct", "!") else after
            if _is(self._tok(k), "punct", ":"):
                k = self._after_type(k + 1)
            value = None
            if loop and self._tok(k) is not None and self.t[k].type == "id" and self.t[k].value in ("of", "in"):
                value = Value(k + 1, self.at.partner.get(outer, len(self.t)), None, False)
            elif _is(self._tok(k), "punct", "="):
                value = Value(k + 1, self.js._value_end(k + 1), None, True)
                k = value.after
            if value is not None:
                self._read.add(value.first)
                imported = any(x.type == "id" and x.value in ("require", "import") for x in self.t[value.first:value.first + 3])
                for name, values in kept:
                    if imported and name in self.js.renamed and not values:
                        for scope in scopes:
                            self.values.pop((scope, name), None)  # known by the name it has in the other file
                    else:
                        values[value.first] = value
            if not _is(self._tok(k), "punct", ","):
                return
            k += 1

    # -- what they get elsewhere -------------------------------------------------
    def give(self, start, first, after):
        """The names of the function whose parameters start at token ``start`` get what stands between two tokens."""
        scope, names = self.starts.get(start, (None, ()))
        for name in names:
            self.values[(scope, name)][first] = Value(first, after, None, False)

    def _changes(self, i):
        """What the statement or expression at token i makes a name stand for or puts into it."""
        tok, before, after = self.t[i], self._tok(i - 1), self._tok(i + 1)
        if _is(before, "punct", ".") or _is(before, "punct", "?."):
            if tok.value in _PASS_ON and _is(after, "punct", "("):
                self.give(self.js._callback_start(i + 2), self.js._value_start(i - 2), i - 1)
            return
        if tok.value in ("test", "it", "describe") and _is(after, "punct", "."):
            return self.js._table_names(i, self.give)
        name, k = tok.value, i + 1
        if name == "this" and _is(after, "punct", ".") and _is(self._tok(i + 2), "id"):
            name, k = "this." + self.t[i + 2].value, i + 3
        key = self.key(i, name)
        if key is None and (name in self.js.renamed or name in _NOT_AN_OBJECT):
            return
        first, methods = k, ()
        while k < len(self.t) and self.t[k].type == "punct":
            kind = self.t[k].value
            if kind in _SETS:
                if k + 1 not in self._read:
                    whole = k == first
                    self._keep(key or (-1, name), Value(k + 1, self.js._value_end(k + 1), None if whole else (), whole and kind == "=" and self._always(i)))
                return
            if key is None or name in _NOT_AN_OBJECT or k == first and kind == "(":
                return
            if kind in (".", "?.") and _is(self._tok(k + 1), "id"):
                methods, k = (self.t[k + 1].value,), k + 2
            elif kind == "?.":
                k += 1
            elif kind == "[" and k in self.at.partner:
                k = self.at.partner[k] + 1
            elif kind == "(" and k in self.at.partner and (self.js._starts_statement(i) or _is(before, "punct", "=>")):
                if self.at.partner[k] > k + 1:
                    self._keep(key, Value(k + 1, self.at.partner[k], methods, False))
                k = self.at.partner[k] + 1
            else:
                return

    def _keep(self, key, value):
        self.values.setdefault(key, {}).setdefault(value.first, value)

    def _always(self, i):
        """The statement at token i is not the short form of a branch: ``if (x) y = 1``."""
        before = self._tok(i - 1)
        if before is None or before.type == "punct" and before.value in (";", "{", "}"):
            return True
        if before.line == self.t[i].line or before.type == "id" and before.value in ("else", "do"):
            return False
        word = self._tok(self.at.partner.get(i - 1, 0) - 1) if _is(before, "punct", ")") else None
        return word is None or word.value not in _CONTROL

    # -- what they stand for -----------------------------------------------------
    def key(self, i, name):
        """The declaration that a name at token i refers to, or None."""
        path, b = [], self.at.around[i]
        while (b, name) not in self._scope:
            path.append(b)
            if (b, name) in self.values or b < 0:
                self._scope[(b, name)] = (b, name) if (b, name) in self.values else None
                break
            b = self.at.around[b]
        found = self._scope[(b, name)]
        if found is not None or self._values is not None:
            self._scope.update(((p, name), found) for p in path)
        else:
            for p in path:
                self._scope.pop((p, name), None)  # a later statement may still make it a name of the whole file
        return found

    def _function_of(self, block):
        """The braces of the function that a block belongs to."""
        path = []
        while block >= 0 and block not in self.bodies and block not in self._function:
            path.append(block)
            block = self.at.block[block]
        found = self._function.get(block, block)
        self._function.update(dict.fromkeys(path, found))
        return found

    def _repeats(self, scope, i, k):
        """Both tokens stand in a loop or function that starts after the name was declared, so the later one can come first."""
        b = self.at.block[k]
        while b > scope:
            if self.at.holds(b, i):
                word = self._tok(self.at.partner.get(b - 1, 0) - 1) if _is(self._tok(b - 1), "punct", ")") else self._tok(b - 1)
                if b in self.bodies or word is not None and word.value in ("for", "while", "await", "do"):
                    return True
            b = self.at.block[b]
        return False

    def _live(self, key, i):
        """The values that the name can still stand for at token i."""
        values = self._values.get(key, ())
        if len(values) < 2:
            return [v for v in values if not v.first <= i < v.after]
        here, last = self._function_of(self.at.block[i]), None
        for v in values[:bisect.bisect_left(values, i, key=lambda v: v.first)]:
            if v.final and v.after <= i and self.at.holds(self.at.block[v.first], i):
                last = v
        settled = self._function_of(self.at.block[last.first]) if last else None
        out = []
        for v in values:
            home = self._function_of(self.at.block[v.first])
            if v.first <= i < v.after:
                continue  # what refers to itself adds nothing
            if v.first > i:
                counts = self._repeats(key[0], i, v.first) if home == here else last is None or settled != here
            else:
                counts = last is None or v.first >= last.first or home != settled and settled != here
            if counts:
                out.append(v)
        return out

    def _calls_of(self, value):
        if value in self._calls:
            return self._calls[value]
        if value in self._busy or value in self._partial:  # made from each other: go round once, and remember that something is missing
            self._gaps += 1
            return self._partial.get(value, [])
        if len(self._busy) > DEEP:
            self._gaps += 1
            return self.js.everything()
        before = self._gaps
        self._busy.add(value)
        found = self.js._calls(value.first, value.after)
        self._busy.discard(value)
        if not self._busy or self._gaps == before:
            self._calls[value] = found
        else:
            self._partial[value] = found
        if not self._busy:
            self._partial.clear()
        return found

    def made(self, i, name):
        """Which calls made what a name stands for at token i, or None for a name that nothing in this file explains."""
        key = self.key(i, name)
        if key is None or not self._values[key]:
            return None if key is None or key[0] in self.fixtures else []
        if self.js.too_large():
            return self.js.everything()
        self.js.work += len(self._values[key])
        live = self._live(key, i)
        known = key, tuple(v.first for v in live)
        if known not in self._known:
            plain = [c for v in live if v.put is None for c in ([(name,)] if self.js._is_function(v.first) else self._calls_of(v))]
            made_by = tuple(dict.fromkeys(n for c in plain for n in c))  # these stand in front of what goes into the object
            chains = [*plain, *((*made_by, *v.put, *c) for v in live if v.put is not None for c in self._calls_of(v))]
            self.js.work += sum(map(len, chains))
            found = shorten(chains)
            if self._busy:
                return found
            self._known[known] = found
        return self._known[known]

    def shared(self):
        """{name: its values} for the names that belong to the whole file."""
        return {name: values for (scope, name), values in self._values.items() if scope == -1 and not name.startswith("this.")}
