"""What code does to a value after it was set.

``LIMITS = {"day": 24}`` says what a limit is. ``LIMITS["day"] = 48`` in a loop, in another file or in a function that is
given the table says something else, and that is what a test gets. So every statement that puts something into an object and
runs when its file is loaded is traced back to the names that the object has: the one it is called there, the one it was made
from, the table it stands in and the ones that callers pass for a parameter. When the change touched a step on the way, the
change set the value. What functions do later on, while the program works, is not part of this.
"""

from __future__ import annotations

import ast
import re
from bisect import bisect_left
from collections import deque, namedtuple

from . import jsscan, pyscan
from .jsnames import _CONTROL, _PASS_ON, _SETS, Names, is_token

# An object, seen from a name. ``scope``: the function that the name belongs to, None for the whole file. ``path``: the entries that
# lead from there to what is meant, ("limits", "day") for name["limits"]["day"] and for name.limits.day. None stands for any entry.
# For what a call returns the name is "()", and the scope is what ``pyscan.callee`` says about the call. With the scope MODULE it is the file itself, and
# with NEW an object of the class that has this name.
Ref = namedtuple("Ref", "scope name path")
# Where an object comes from. ``at``: "" when it is the same object, COPY when it is a new one with the same entries, and (key,)
# when the refs say what stands under this key of it.
Step = namedtuple("Step", "lines at refs")
# A statement: its lines, those of the loops and conditions around it, and the function it stands in. That is None when it runs with
# the file and "" when nothing calls it by name. ``scopes``: the names that it can use, where that is not kept elsewhere.
At = namedtuple("At", "lines heads function scopes")
# An entry gets another value, or a name when the path is empty. ``into``: ENTRIES for table["day"] = 48, NAMES for rules.LIMIT = 48, which no
# table can take, or None in JavaScript, where both are the same.
Put = namedtuple("Put", "at refs into")
Call = namedtuple("Call", "at on name given named")
Import = namedtuple("Import", "path name line")  # no path: not a file of the project. No name: the whole module
# What a statement makes of a value. ``entry``: "" when the value itself is another one, None when it can be any entry. ``line``: 0 when the file is
# packed or there is too much to follow, so it may alter whatever it can use. ``touched``: whether the change had a part in it. ``part``: the lines
# that decide what the statement does. ``functions``: (path, function) for those that have the object under the name of the value.
Change = namedtuple("Change", "symbol entry path line touched part origins state functions")
# Where an object comes from. ``exact``: see _EXACT. ``states``: all of them. ``tables``: [(symbol, path from there, state)], ``spaces``: {what has names
# in it: [state]} for a class and a module, ``touched``: the states with a step on the way to them that the change touched, ``callers``: the
# (path, function) of all calls that pass it when files are loaded.
Origins = namedtuple("Origins", "start exact states tables spaces touched callers")
COPY, MODULE, NEW, ENTRIES, NAMES = "copy", "module", "new", "entries", "names"
# Paths are told apart up to this length. Beyond that they become _ANY: some object that is held there, however deep. When there are more than _EXACT
# steps to all that an object can come from, as in code that hands on objects of any kind, they become _ANY at once.
DEPTH, _EXACT = 3, 400
_ANY = (None,) * DEPTH
_WORK = 1_000_000  # so many steps are taken to follow objects, several times what the largest projects tried need when whole files changed

# Methods that change their object, and functions that change the object which they are given first.
_CHANGES = set("""update setdefault pop popitem clear append extend insert remove sort reverse add discard push unshift shift splice fill copyWithin
    set delete __setitem__ __delitem__ __setattr__ __ior__ __iadd__ __init__""".split())
_CHANGES_FIRST = set("""setattr delattr setitem delitem shuffle heappush heappop heapify insort insort_left insort_right
    assign defineProperty defineProperties deleteProperty""".split())
_AT_KEY = set("setattr delattr setitem delitem defineProperty deleteProperty".split())
_GROWS = {"append", "extend", "add", "push"}  # the entries that were there stay what they are
# Calls that give an entry, that hand on the elements of what they get, that make a new object with the same entries, and any other new object.
_ENTRIES = set("get values items entries pop setdefault at find shift".split())
_THROUGH = set("enumerate zip reversed sorted list tuple iter chain".split())
_SHALLOW = set("dict list set tuple frozenset sorted copy OrderedDict slice concat from filter toSorted toReversed Map Set Array".split())
_NEW = _SHALLOW | set("""deepcopy str int float bool len sum min max any all round abs repr range format join split keys map flat flatMap toSpliced
    structuredClone parse stringify fromEntries String Number Boolean isArray includes indexOf""".split())
_SAME = {"cast", "assign", "defineProperty", "defineProperties"}  # they return the object that they are given; for functions of the project this is looked up
_HANDS_ON = {"map", "filter", "reduce", "starmap"}
_COMMON = {name for kind in (dict, list, set, str, bytes, int, float) for name in dir(kind)} | {"push", "then", "forEach"}
_ROWS = (ast.Tuple, ast.List)
_PLAIN = (ast.Name, ast.Constant, ast.expr_context, ast.operator, ast.cmpop, ast.boolop, ast.unaryop)
_INSIDE = (ast.stmt, ast.ExceptHandler, ast.match_case)
# What may define a function in JavaScript: tune(table) { ... }, tune: (table) => ..., tune = function (table) { ... }
_FUNCTION = re.compile(r"([\w$]+)\s*(?:\([^()]*\)\s*\{|[:=]\s*(?:async\b\s*)?(?:function\b|\(|[\w$]+\s*=>))")


def _under(refs, key):
    return [r._replace(path=(*r.path, key)) for r in refs]


def _short(path):
    return path if len(path) <= DEPTH else _ANY


def _held(steps, key):
    """What the steps say about an object, said about the one that holds it under this key."""
    return [s._replace(at=(key,)) for s in steps if s.at == ""]


def _shared(scope):
    """Whether names of this scope are more than the names inside of one function."""
    return scope is None or str(scope).startswith("class ")


class _Flow:
    def __init__(self):
        self.puts, self.functions = [], set()  # functions go by their bare names, and __init__ goes by its class
        self.calls = {}  # {function: [Call]}
        self.made = {}   # {(scope, name): [Step]}
        self.sets = {}   # {(scope, name): [lines]}, where a name gets a value
        self.takes = {}  # {(scope, parameter): (function, its place, "*2" for all from the third on, "**" or None for named ones)}
        self.gives = {}  # {function: [Step]}, what it returns
        self._decided, self.work = {}, [0]

    def _note(self, key, steps):
        steps = [s for s in steps if s.refs]
        if steps:
            self.made.setdefault(key, []).extend(steps)

    def part(self, at, skip=frozenset()):
        """(the lines that decide what a statement does, the names on the way that get a value somewhere).

        That is its own lines, those around it and those that set the names in them, but for the names ``skip``.
        """
        key = at.lines, at.heads, tuple(scope for scope, _ in at.scopes or ()), skip
        if key not in self._decided:
            if skip and skip.isdisjoint(self.part(at)[1]):
                return self.part(at)
            self._decided[key] = found, followed = set(), set()
            queue = [at.lines, *at.heads]
            while queue:
                if self.work[0] > _WORK:  # what is found from here on is not used
                    return self._decided.pop(key)
                lines = queue.pop()
                if lines not in found:
                    found.add(lines)
                    for line in range(lines[0], lines[1] + 1):
                        names = [n for n in self._names(line, at) if n in self.sets and n[1] not in skip]
                        self.work[0] += 1 + len(names)
                        followed.update(n[1] for n in names)
                        queue += [other for name in names for other in self.sets[name]]
        return self._decided[key]


class _Python(_Flow):
    """The statements of a Python file that matter here."""

    def __init__(self, tree):
        super().__init__()
        self._tree, self._set, self._inline, self._on = tree, set(), set(), None
        for node in tree.body:
            self._visit(node, At(None, (), None, ()))

    def _names(self, line, at):
        if self._on is None:
            self._on = {}
            for n in ast.walk(self._tree):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                    self._on.setdefault(n.lineno, set()).add(n.id)
        return [self._name(name, at.scopes)[:2] for name in self._on.get(line, ())]

    def uses(self, own, name):
        """[(None, name)] for each of the names ``own`` in the file, and [(what it is taken from, name)] for .name, with "" when that is no single name."""
        for n in ast.walk(self._tree):
            if isinstance(n, ast.Name) and n.id in own:
                yield None, n.id
            elif isinstance(n, ast.Attribute) and n.attr == name:
                yield getattr(n.value, "id", ""), name

    def _name(self, name, scopes):
        if name in ("self", "cls"):
            return Ref("self", name, ())
        return Ref(next((scope for scope, own in reversed(scopes) if name in own), None), name, ())

    def _put(self, refs, at, into=None):
        """``into``: the target, or what it is put into."""
        if refs:
            names = into is None or isinstance(into, ast.Attribute) or _is_namespace(into)
            self.puts.append(Put(at, refs, NAMES if names else ENTRIES))

    def _visit(self, node, at):
        if isinstance(node, (*pyscan._FUNCTIONS, ast.Lambda)):
            return self._function(node, at)
        inside, value, body = at, getattr(node, "value", None), getattr(node, "body", None) or getattr(node, "cases", None)
        if isinstance(node, ast.stmt):
            at = at._replace(lines=_head(node))
            inside = at._replace(heads=(*at.heads, at.lines)) if body else at
        if isinstance(node, ast.ClassDef):
            inside = inside._replace(scopes=(*at.scopes, ("class " + node.name, _stored(node.body))))
        elif isinstance(node, ast.If) and any(isinstance(n, ast.Name) and n.id == "__name__" for n in ast.walk(node.test)):
            for child in node.body:  # does not run on import
                self._visit(child, inside._replace(function=""))
            for child in node.orelse:
                self._visit(child, inside)
            return
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                self._assign(target, value, [r for t in targets if t is not target for r in self._refs(t, at)], at)
        elif isinstance(node, ast.AugAssign):
            into = self._refs(node.target, at)
            if isinstance(node.target, ast.Name):
                self.sets.setdefault(into[0][:2], []).append(at.lines)
            if isinstance(node.op, ast.BitOr):  # HOURS |= {"month": 720}
                into = [r for key in _literal_keys([value]) for r in _under(into, key)]
            elif isinstance(value, (ast.List, ast.ListComp, ast.Tuple)):  # CODES += [48]
                into = _under(into, "+")
            if not _is_own(node.target):  # rules.LIMIT += 24 is another value for the name, HOURS["day"] += 24 and CODES += [48] change the table
                table = isinstance(value, (*_ROWS, ast.ListComp, ast.Dict)) or isinstance(node.target, ast.Name)
                self._put(into, at, ast.Dict() if table else node.target)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            self._bind(node.target, [Step(at.lines, "", self._elements(node.iter, at))], at)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            self._bind(node.optional_vars, self._steps(node.context_expr, at), at)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                self._put(self._refs(target, at), at, target)
        elif isinstance(node, (ast.Return, ast.Yield)) and value is not None:
            self.gives.setdefault(at.function, []).extend(self._steps(value, at))
        elif isinstance(node, ast.Call):
            self._call(node, at)
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, _PLAIN):
                self._visit(child, inside if isinstance(child, _INSIDE) else at)

    def _function(self, node, at):
        a, name, around = node.args, getattr(node, "name", None), at.scopes[-1][0] if at.scopes else ""
        body, places = node.body if name else [node.body], [p.arg for p in [*a.posonlyargs, *a.args]]
        inside = at
        if name is None:
            name = at.function if id(node) in self._inline else ""
        else:
            at = at._replace(lines=_head(node))
            inside = At(None, (), name, ())
            if around.startswith("class "):
                name = around[len("class "):] if name in ("__init__", "__post_init__", "__new__") else name
                places = places[1:] if places[:1] in (["self"], ["cls"]) else places
        scope = _scope(node)
        if body is node.body:
            self.functions.add(name)
            self.takes.update(((scope, p), (name, n)) for n, p in enumerate(places))
            self.takes.update(((scope, p.arg), (name, None)) for p in a.kwonlyargs)
            self.takes.update(((scope, p.arg), (name, place)) for p, place in ((a.vararg, "*%d" % len(places)), (a.kwarg, "**")) if p is not None)
        for p, default in [*zip(reversed(places), reversed(a.defaults)), *((p.arg, d) for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None)]:
            self._note((scope, p), self._steps(default, at))
        for child in [*getattr(node, "decorator_list", ()), *a.defaults, *(d for d in a.kw_defaults if d is not None)]:
            self._visit(child, at)
        own = {p.arg for p in ast.walk(a) if isinstance(p, ast.arg)} | _stored(body)
        inside = inside._replace(function=name, scopes=(*(s for s in at.scopes if not s[0].startswith("class ")), (scope, own)))  # not the names of its class
        for child in body:
            self._visit(child, inside)

    def _assign(self, target, value, others, at):
        if isinstance(target, _ROWS) and isinstance(value, _ROWS) and len(target.elts) == len(value.elts):  # a, b = HOURS, WEEKS
            for t, v in zip(target.elts, value.elts):
                self._assign(t, v, [], at)
        elif isinstance(target, _ROWS):
            self._bind(target, [Step(at.lines, "", self._elements(value, at))], at)
        else:
            self._bind(target, [*self._steps(value, at), Step(at.lines, "", others)], at)

    def _bind(self, target, steps, at):
        """The target gets something else."""
        if isinstance(target, _ROWS):
            for part in target.elts:
                self._bind(part, steps, at)
        elif isinstance(target, ast.Starred):
            self._bind(target.value, steps, at)
        elif isinstance(target, ast.Name):
            ref = self._name(target.id, at.scopes)
            self.sets.setdefault(ref[:2], []).append(at.lines)
            if _shared(ref.scope) and (ref in self._set or at.scopes and ref.scope is None):  # a second time, or in a function with ``global``
                self._put([ref], at)
            self._set.add(ref)
            self._note(ref[:2], steps)
            if str(ref.scope).startswith("class "):  # elsewhere this is Config.limits or self.limits
                self._note((None, ref.scope[len("class "):]), _held(steps, ref.name))
                self._note(("self", "self"), _held(steps, ref.name))
        else:
            refs = self._refs(target, at)
            if not _is_own(target):
                self._put(refs, at, target)
            for ref in refs:
                if len(ref.path) == 1:
                    self._note(ref[:2], _held(steps, ref.path[0]))

    def _steps(self, node, at):
        """Where the object comes from that an expression gives."""
        parts = [("", node)]
        if isinstance(node, ast.Dict):
            parts = [(COPY if k is None else (_constant(k),), v) for k, v in zip(node.keys, node.values)]
        elif isinstance(node, (*_ROWS, ast.Set)):
            parts = [(COPY, v.value) if isinstance(v, ast.Starred) else ((str(n),), v) for n, v in enumerate(node.elts)]
        elif isinstance(node, ast.BinOp):  # HOURS | {"month": 720}
            parts = [(COPY, node.left), (COPY, node.right)]
        elif isinstance(node, ast.Call):
            parts += [((k.arg,), k.value) for k in node.keywords if k.arg]
            if pyscan.callee(node.func)[1] in _SHALLOW:
                parts += [(COPY, v) for v in [*node.args, getattr(node.func, "value", None)] if v is not None]
        return [Step(at.lines, where, self._refs(v, at)) for where, v in parts]

    def _refs(self, node, at):
        """What an expression can stand for, apart from new objects."""
        if isinstance(node, ast.Name):
            return [self._name(node.id, at.scopes)]
        if isinstance(node, ast.Attribute):
            return self._refs(node.value, at) if node.attr == "__dict__" else _under(self._refs(node.value, at), node.attr)
        if isinstance(node, ast.Subscript):
            if getattr(node.slice, "id", None) == "__name__" and getattr(node.value, "attr", None) == "modules":  # sys.modules[__name__]
                return [Ref(MODULE, "", ())]
            return _under(self._refs(node.value, at), _constant(node.slice))
        if isinstance(node, ast.Call):
            on, name = pyscan.callee(node.func)
            if on is None and name in ("globals", "locals", "vars"):  # globals()["LIMIT"], vars(rules)["LIMIT"]
                return self._refs(node.args[0], at) if node.args else [Ref(MODULE, "", ())]
            if isinstance(node.func, ast.Attribute) and name in _ENTRIES:
                return _under(self._refs(node.func.value, at), _constant(node.args[0]) if node.args else None)
            if name in _SAME:
                return [r for a in node.args for r in self._refs(a, at)]
            if name in ("import_module", "__import__") and node.args:
                return [Ref(None, "sys", ("modules", _constant(node.args[0])))]
            if name == "getattr" and len(node.args) > 1:
                return _under(self._refs(node.args[0], at), _constant(node.args[1]))
            if name is None or name in _NEW or name[:1].isupper() and on is not None:
                return []
            return [Ref(NEW, name, ()) if name[:1].isupper() else Ref((on, name), "()", ())]
        parts = [node.body, node.orelse] if isinstance(node, ast.IfExp) else node.values if isinstance(node, ast.BoolOp) else (
            [node.value] if isinstance(node, (ast.Await, ast.NamedExpr, ast.Starred)) else [])
        return [r for part in parts for r in self._refs(part, at)]

    def _elements(self, node, at):
        """What a loop over this expression gets."""
        if isinstance(node, (*_ROWS, ast.Set, ast.Dict)):
            parts = node.values if isinstance(node, ast.Dict) else node.elts
            return [r for part in parts for r in (self._elements(part, at) if isinstance(part, _ROWS) else self._refs(part, at))]
        if isinstance(node, ast.Call) and pyscan.callee(node.func)[1] in _THROUGH:
            return [r for part in node.args for r in self._elements(part, at)]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _ENTRIES:
            return self._elements(node.func.value, at)
        return _under(self._refs(node, at), None)

    def _call(self, node, at):
        (first, name), on, args = pyscan.callee(node.func), node.func.value if isinstance(node.func, ast.Attribute) else None, node.args
        given, named = [self._steps(a, at) for a in args], {k.arg: self._steps(k.value, at) for k in node.keywords}
        if on is not None and name in _CHANGES:
            if getattr(on, "id", None) in ("dict", "list", "set") and args:  # dict.update(HOURS, day=48)
                self._put(_under(self._refs(args[0], at), None), at, node)
            else:
                self._put([r for key in _changed_by(name, node) for r in _under(self._refs(on, at), key)], at, None if name == "__setattr__" or _is_namespace(on) else node)
        elif name in _CHANGES_FIRST and args:
            self._put(_under(self._refs(args[0], at), _constant(args[1]) if name in _AT_KEY and len(args) > 1 else None), at, None if name.endswith("attr") else node)
        if name in _HANDS_ON and len(args) > 1:  # map(tune, [HOURS])
            elements = [Step(at.lines, "", [r for a in args[1:] for r in self._elements(a, at)])]
            if isinstance(args[0], ast.Lambda):
                self._run(args[0], [elements] * len(args[0].args.args))
            elif pyscan.callee(args[0])[1]:
                self.calls.setdefault(at.function, []).append(Call(at, *pyscan.callee(args[0]), [elements] * 3, {}))
        if isinstance(node.func, ast.Lambda):
            self._run(node.func, given)
        elif name:
            self.calls.setdefault(at.function, []).append(Call(at, first, name, given, named))

    def _run(self, function, given):
        """A lambda that runs where it is written down."""
        self._inline.add(id(function))
        for p, steps in zip(function.args.args, given):
            self._note((_scope(function), p.arg), steps)


def _head(node):
    """The lines of a statement, and only those before the first one in it when it holds others."""
    inside = getattr(node, "body", None) or [case.pattern for case in getattr(node, "cases", ())]
    first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", ()))])
    return first, max(node.lineno, inside[0].lineno - 1) if inside else node.end_lineno


def _scope(node):
    return "%d %d" % (node.lineno, node.col_offset)


def _is_own(target):
    """Whether an object sets an attribute of its own there. That does not touch what its class or another object has."""
    return isinstance(target, ast.Attribute) and getattr(target.value, "id", None) == "self"


def _constant(node):
    return str(node.value) if isinstance(node, ast.Constant) else None


def _is_namespace(node):
    """Whether an expression stands for the names in a module or class: globals(), vars(module), module.__dict__, and an entry of one of these."""
    node = node.value if isinstance(node, ast.Subscript) else node
    return isinstance(node, ast.Call) and pyscan.callee(node.func)[1] in ("globals", "locals", "vars") or getattr(node, "attr", None) == "__dict__"


def _literal_keys(nodes):
    """The keys of tables that are written down, or [None] when some are not."""
    keys = [k for n in nodes for k in (n.keys if isinstance(n, ast.Dict) else [None])]
    return [_constant(k) for k in keys] if all(isinstance(k, ast.Constant) for k in keys) else [None]


def _changed_by(method, call):
    """The entries that a method changes. None stands for any of them."""
    if method in _GROWS:
        return ["+"]
    if method == "update" and all(k.arg for k in call.keywords):
        return [*_literal_keys(call.args), *(k.arg for k in call.keywords)]
    if method in ("setdefault", "pop", "__setitem__", "__delitem__") and call.args and isinstance(getattr(call.args[0], "value", None), str):
        return [call.args[0].value]
    return [None]


def _stored(body):
    """The names that belong to a function or class with this body. What it imports is looked up like the imports of the file."""
    out, free, queue = set(), set(), list(body)
    while queue:
        node = queue.pop()
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            free.update(node.names)
        elif isinstance(node, (*pyscan._FUNCTIONS, ast.ClassDef)):
            out.add(node.name)
        elif not isinstance(node, ast.Lambda):
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                out.add(node.id)
            queue.extend(ast.iter_child_nodes(node))
    return out - free


class _JavaScript(_Flow):
    """The same for a JavaScript or TypeScript file."""

    def __init__(self, rel, text):
        super().__init__()
        toks, comments, _ = jsscan.tokenize(text, jsx=rel.lower().endswith(jsscan._JSX_EXTENSIONS))
        self.js = js = jsscan._Js(jsscan.JsAnalysis(rel), toks, comments)
        js._imports()
        js.rename()
        self.names = js.names = Names(js)
        self.t, self.partner, self._on = toks, js.brackets.partner, None
        self.static = set()  # methods that belong to the class itself
        self.function = self._functions()
        for (scope, name), values in self.names._values.items():
            scope = scope if scope >= 0 else None
            for v in values:
                if v.put is None and v.first < v.after:
                    lines = self._lines(v.first, v.after)
                    self.sets.setdefault((scope, name), []).append(lines)
                    if not js._is_function(v.first):
                        loop = is_token(js.tok(v.first - 1), "id", "of") or js.tok(v.after + 1) is not None and toks[v.after + 1].value in _PASS_ON
                        steps = [Step(lines, "", self._elements(v.first, v.after))] if loop else self._steps(v.first, v.after)
                        if name.startswith("this."):
                            self._note(("self", "self"), _held(steps, name[len("this."):]))
                        else:
                            self._note((scope, name), steps)
        for i, tok in enumerate(toks):
            before = js.tok(i - 1)
            if tok.type == "id" and not (is_token(before, "punct", ".") or is_token(before, "punct", "?.")):
                self._statement(i, before)
                if tok.value == "return" and self.function[i]:
                    self.gives.setdefault(self.function[i], []).extend(self._steps(i + 1, js._value_end(i + 1)))
            elif is_token(tok, "punct", "(") and before is not None and before.type == "id" and i in self.partner and i not in self.names.starts:
                if before.value not in _CONTROL:
                    given = [self._steps(*part) for part in self._parts(i)]
                    self.calls.setdefault(self.function[i], []).append(Call(self._at(i - 1, self.partner[i]), *js.callee(i - 1), given, {}))

    def _names(self, line, at):
        if self._on is None:
            self._on = {}
            for i, tok in enumerate(self.t):
                if tok.type == "id" and not is_token(self.js.tok(i - 1), "punct", "."):
                    key = self.names.key(i, tok.value)
                    self._on.setdefault(tok.line, set()).add((key[0] if key and key[0] >= 0 else None, tok.value))
        return self._on.get(line, ())

    def uses(self, own, name):
        for i, tok in enumerate(self.t):
            if tok.type == "id" and is_token(self.js.tok(i - 1), "punct", ".") or is_token(self.js.tok(i - 1), "punct", "?."):
                if tok.value == name:
                    alone = self.t[i - 2].type == "id" and not is_token(self.js.tok(i - 3), "punct", ".")
                    yield self.t[i - 2].value if alone else "", name
            elif tok.type == "id" and tok.value in own:
                yield None, tok.value

    def _lines(self, first, after):
        return self.t[first].line, self.t[max(first, min(after, len(self.t)) - 1)].line

    def _at(self, i, after):
        """The statement with token i, up to the token ``after``."""
        heads, outer = [], self.js.brackets.around[i]
        while outer >= 0 and self.function[outer] == self.function[i]:
            if self.t[outer].value == "{":
                heads.append(self._lines(self._first(outer), outer + 1))
            outer = self.js.brackets.around[outer]
        return At(self._lines(self._first(i), after), tuple(heads), self.function[i], None)

    def _first(self, i):
        """The first token of the statement that token i stands in. A loop or condition without braces belongs to it."""
        t, k = self.t, i
        while k > 0:
            before, opening = t[k - 1], self.partner.get(k - 1, k - 1) if t[k - 1].type == "punct" and t[k - 1].value in (")", "]") else k - 1
            if before.type == "punct" and before.value in (";", "{", "}", "(", "[", ","):
                break
            if before.line < t[k].line and t[k].type == "id" and (before.type != "punct" or opening < k - 1 and t[max(0, opening - 1)].value not in _CONTROL):
                break
            k = opening
        return k

    def _parts(self, i):
        """The arguments or elements between the brackets at token i, as (first token, the one after it)."""
        first = k = i + 1
        while k < self.partner[i]:
            if is_token(self.t[k], "punct", ","):
                yield first, k
                first = k + 1
            k = max(k, self.partner.get(k, k)) + 1
        if first < self.partner[i]:
            yield first, self.partner[i]

    def _literal(self, i):
        """The entries of the object or list that starts at token i: ((key,), first token, the one after it), with COPY for a spread."""
        t = self.t
        for n, (first, after) in enumerate(self._parts(i)) if i in self.partner else ():
            if is_token(t[first], "punct", "..."):
                yield COPY, first + 1, after
            elif t[i].value == "[":
                yield (str(n),), first, after
            elif after == first + 1:  # { HOURS }
                yield (t[first].value,), first, after
            elif after > first and is_token(t[first + 1], "punct", ":"):
                yield (t[first].value,), first + 2, after

    # -- functions ---------------------------------------------------------------
    def _functions(self):
        """For each token the function it stands in, see ``At``."""
        around, found = [None] * (len(self.t) + 1), []
        for start, (scope, params) in self.names.starts.items():
            body, name = scope, self._called(start)
            if body not in self.names.bodies or body < start:  # (table) => table.push(48)
                body = next((k for k in range(start, min(len(self.t), start + 200)) if is_token(self.t[k], "punct", "=>")), None)
                if body is None:
                    continue
                found.append((body, self.js._value_end(body + 1), name))
                if name:
                    self.gives.setdefault(name, []).extend(self._steps(body + 1, found[-1][1]))
            else:
                found.append((body, self.partner.get(body, body), name))
            if name:
                self.functions.add(name)
                for n, p in enumerate(params):
                    self.takes[(scope if scope >= 0 else None, p)] = name, n
        for first, after, name in sorted(found, key=lambda f: (f[0], -f[1])):
            if name is not None:
                around[first:after] = [name] * (after - first)
        return around

    def _called(self, start):
        """The name of the function whose parameters start here. None: it runs on the spot. "": it has no name."""
        t, tok, k = self.t, self.js.tok, start - 1
        if is_token(tok(k), "punct", ">"):  # function tune<T>(table: T)
            k = next((j - 1 for j in range(k, max(0, k - 40), -1) if is_token(t[j], "punct", "<")), k)
        star = is_token(tok(k), "punct", "*")
        k -= star
        if k >= 0 and t[k].type == "id" and t[k].value not in jsscan._JS_WORDS:
            if is_token(tok(k - 1), "id", "function") or is_token(tok(k - 1), "punct", "*"):
                return t[k].value
            if t[k].value == "constructor":
                return self._class_of(self.js.brackets.block[k]) or ""
            if any(is_token(tok(j), "id", "static") for j in (k - 1, k - 2)):
                self.static.add(t[k].value)
            return t[k].value
        while k >= 0 and t[k].type == "id" and t[k].value in ("function", "async"):
            k -= 1
        if k < 1 or t[k].type != "punct":
            return ""
        if t[k].value == "=":
            first = self._first(k)
            first += is_token(t[first], "id", "export")
            named = t[first + 1] if t[first].value in ("const", "let", "var") else t[k - 1]
            return named.value if named.type == "id" else ""
        if t[k].value == ":":
            return t[k - 1].value
        if t[k].value == "(":  # [HOURS].forEach((table) => ...) and (() => { ... })()
            return None if t[k - 1].value in _PASS_ON or is_token(tok(self.partner.get(k, k) + 1), "punct", "(") else ""
        return ""

    def _class_of(self, block):
        """The name of the class whose body starts with this brace, "" when it has none, or None when that is no class."""
        for j in range(block - 1, max(-1, block - 40), -1):
            if is_token(self.t[j], "id", "class"):
                return self.t[j + 1].value if self.t[j + 1].type == "id" and self.t[j + 1].value != "extends" else ""
            if self.t[j].type == "punct" and self.t[j].value in (";", "{", "}", "(", ")", "=", "=>"):
                return None
        return None

    # -- objects -----------------------------------------------------------------
    def _chain(self, i):
        """(the keys after the name at token i, the token after them): ``.name`` or what stands in brackets, None when it is worked out."""
        t, k, keys, around = self.t, i + 1, [], self.js.brackets.around[i]
        cast = around >= 0 and around == i - 1 and t[around].value == "(" and not (around and (t[around - 1].type == "id" and t[around - 1].value not in jsscan._JS_WORDS))
        while k < len(t):
            kind = t[k].value if t[k].type == "punct" else ""
            if kind in (".", "?.") and k + 1 < len(t) and t[k + 1].type == "id":
                keys.append(t[k + 1].value)
                k += 2
            elif kind == "[" and k in self.partner:
                keys.append(self._fixed(k + 1, self.partner[k]))
                k = self.partner[k] + 1
            elif kind in ("?.", "!"):
                k += 1
            elif cast and (kind == ")" or is_token(t[k], "id", "as")) and around in self.partner:  # (HOURS as any).day
                k, cast = self.partner[around] + 1, False
                if not (is_token(self.js.tok(k), "punct", ".") or is_token(self.js.tok(k), "punct", "[")):
                    return keys, self.partner[around]
            else:
                break
        return keys, k

    def _fixed(self, first, after):
        return self.t[first].value if after == first + 1 and self.t[first].type in ("str", "num") else None

    def _object(self, i, keys):
        name, path = self.t[i].value, tuple(keys)
        if name == "this":  # in a method that belongs to the class itself it is the class
            return [Ref("self", "cls" if self.function[i] is None or self.function[i] in self.static else "self", path)]
        if name in ("module", "exports"):  # module.exports.HOURS.day
            return [Ref(MODULE, "", path[1:] if name == "module" else path)]
        key = self.names.key(i, name)
        return [Ref(key[0] if key and key[0] >= 0 else None, name, path)]

    def _steps(self, first, after):
        """Where the object comes from that an expression gives."""
        after = min(after, len(self.t))
        if first >= after:
            return []
        lines, parts = self._lines(first, after), [("", first, after)]
        if self.t[first].type == "punct" and self.t[first].value in ("{", "["):
            parts = list(self._literal(first))
        elif self.t[first].type == "id":
            keys, end = self._chain(first + (self.t[first].value == "new"))
            if is_token(self.js.tok(end), "punct", "(") and self.partner.get(end) == after - 1:
                called, given = keys[-1] if keys else self.t[end - 1].value, list(self._parts(end))
                if called in ("freeze", "seal") and given:
                    return self._steps(*given[0])
                if called in _SHALLOW or called == "assign":
                    parts += [(COPY, *part) for part in given[called == "assign":]]
                    if keys and self.t[first].value not in ("Object", "Array"):  # CODES.slice()
                        return [Step(lines, COPY, self._object(first, keys[:-1])), *(Step(lines, at, self._refs(a, b)) for at, a, b in parts)]
        return [Step(lines, at, self._refs(a, b)) for at, a, b in parts]

    def _refs(self, first, after):
        """What an expression can stand for, apart from new objects."""
        t, out, k, after = self.t, [], first, min(after, len(self.t))
        if first >= after or self.js._is_function(first) or t[first].type == "punct" and t[first].value in ("{", "["):
            return out
        while k < after:
            if t[k].type != "id" or t[k].value in jsscan._JS_WORDS - {"this"}:
                k += 1
                continue
            keys, end = self._chain(k)
            if end < after and is_token(t[end], "punct", "(") and end in self.partner:
                called, parts = (keys[-1] if keys else t[k].value) or "", list(self._parts(end))
                if called in _ENTRIES and keys:
                    into = [r for part in parts for r in self._refs(*part)] if t[k].value == "Object" else self._object(k, keys[:-1])
                    out += _under(into, self._fixed(*parts[0]) if parts and t[k].value != "Object" else None)
                elif called in _SAME:
                    out += self._refs(*parts[0]) if parts else []
                elif called not in _NEW and not (called[:1].isupper() and keys):
                    out.append(Ref(NEW, called, ()) if called[:1].isupper() else Ref((t[k].value if keys else None, called), "()", ()))
                k = self.partner[end] + 1
                if k < after and is_token(t[k], "punct", "."):
                    return out  # a call on the result
            else:
                out += self._object(k, keys)
                k = max(end, k + 1)
        return out

    def _elements(self, first, after):
        """What a loop over this expression gets."""
        if is_token(self.t[first], "punct", "[") and self.partner.get(first) == after - 1:
            return [r for _, a, b in self._literal(first) for r in (self._elements(a, b) if is_token(self.t[a], "punct", "[") else self._refs(a, b))]
        return _under(self._refs(first, after), None)

    # -- statements --------------------------------------------------------------
    def _put(self, refs, i, after):
        """The expression at token i changes these."""
        if refs:
            self.puts.append(Put(self._at(i, after), refs, None))

    def _statement(self, i, before):
        """Notes when the expression at token i puts something into an object."""
        t, tok, (keys, k) = self.t, self.t[i], self._chain(i)
        after = self.js.tok(k)
        word = before.value if before is not None and before.type == "id" else ""
        kind = after.value if after is not None and after.type == "punct" else ""
        if kind in _SETS or kind in ("++", "--") or is_token(before, "punct", "++") or is_token(before, "punct", "--") or word == "delete":
            of = self._class_of(self.js.brackets.around[i]) if not keys else None
            if of is not None:  # static table = HOURS
                for key in ((None, of), ("self", "self")):
                    self._note(key, _held(self._steps(k + 1, self.js._value_end(k + 1)), tok.value))
            elif keys or word not in ("const", "let", "var") and self._is_set(i):
                end, refs = self.js._value_end(k + 1) if kind in _SETS else k + 1, self._object(i, keys)
                if len(keys) != 1 or refs[:1] != [Ref("self", "self", tuple(keys))]:  # see _is_own
                    self._put(refs, i, end)
                for ref in refs if kind == "=" else ():
                    if len(ref.path) == 1:
                        self._note(ref[:2], _held(self._steps(k + 1, end), ref.path[0]))
        elif kind == "(" and keys and k in self.partner:
            called, given, changed = keys[-1], list(self._parts(k)), [None]
            if called in _CHANGES_FIRST or tok.value == "Reflect" and called == "set":
                into = self._refs(*given[0]) if given else []
                if called in _AT_KEY or tok.value == "Reflect":
                    changed = [self._fixed(*given[1]) if len(given) > 1 else None]
                elif called == "assign" and all(is_token(t[a], "punct", "{") for a, _ in given[1:]):  # Object.assign(HOURS, { month: 720 })
                    changed = [at[0] if at != COPY else None for a, _ in given[1:] for at, *_ in self._literal(a)]
            elif called in _CHANGES:
                into = self._object(i, keys[:-1])
                if called in _GROWS or called in ("set", "delete") and given:
                    changed = ["+" if called in _GROWS else self._fixed(*given[0])]
            else:
                return
            self._put([r for key in changed for r in _under(into, key)], i, self.partner[k])

    def _is_set(self, i):
        """The name at token i gets a value there, and it is no parameter with a default value and no attribute in JSX."""
        around = self.js.brackets.around[i]
        return around < 0 or around not in self.names.starts and self.t[around].value == "{"


class Later:
    """One version of the project: the one under review, or the one before it."""

    def __init__(self, index, by_name, values, loaded, touched, texts, trees, analyses=None, now=None):
        """``values``: see ``SetValues``. ``loaded``: the files that tests load. ``touched``: {changed file: lines that the change added, or for the version before it those it removed}.

        ``texts``: {path: text}. ``trees(path)``: a Python file parsed. ``analyses``: {path: what the scan found} where the index does not have it.
        ``now``: the version under review, for the one before it. It knows all files that the change left alone.
        """
        self.index, self.by_name, self.values, self.loaded, self.touched, self.texts, self.trees, self.now = index, by_name, values, loaded, touched, texts, trees, now
        self.analyses, self.special, self.around, self.work = analyses or {}, set(), set(), now.work if now else [0]
        self._lines = {rel: sorted(lines) for rel, lines in touched.items()}
        self._flows, self._imports, self._near, self._meant, self._known, self._running, self._outer, self._inner, self._sure = {}, {}, {}, {}, {}, None, {}, {}, {}
        self._came_from, self._functions, self._first_calls, self._packed, self._hot, self._traced = {}, {}, {}, {}, {}, {}
        self._steps, self._ways, self._late, self._named, self.steps = {}, {}, {}, {}, 0
        self._stands, self._spaces, self._all = {}, {}, []

    def puts(self, special):
        """What code makes of values after they were set, as [Change]. ``special``: the changed files and those that use something the change set."""
        self.work[0], entered = 0, self.called(special)
        self.special, self.around = special, special | {path for path, _ in entered}
        self._came_from, self._hot, self._traced, self._steps, self._ways, self._late, self._named = {}, {}, {}, {}, {}, {}, {}
        found, files = [], sorted(special & self.loaded)
        for rel in sorted(self.around & self.loaded):
            flow = self._flow(rel)
            for put in [*flow.puts, *self._given_away(rel, flow)] if flow else ():
                at = rel, put.at.function
                if at not in entered if rel not in special else at[1] is not None and at not in self.running():
                    continue
                for ref in put.refs:
                    for symbol, entry, origins, state in self._changed(rel, ref, put.into) if self.work[0] <= _WORK else ():
                        functions = self._running_holders(origins, state, at)
                        if functions:
                            part = flow.part(put.at, frozenset([symbol["name"], *(r.name for r in put.refs)]))[0]
                            touched = origins is not None and state in origins.touched or self._is_touched(rel, part) or (
                                any(self._comes_to_run_differently(f, symbol["name"]) for f in functions if f[1]) if origins is None or origins.exact
                                else self._any_comes_to_run_differently(origins))
                            found.append(Change(symbol, entry, rel, put.at.lines[0], touched, part, origins, state, functions))
        self.steps, self.work[0] = self.work[0], float("-inf")  # nothing is cut off when ``places`` looks something up
        much = self.steps > _WORK
        return [Change(symbol, None, rel, 0, True, (), None, None, ()) for rel in files if much or self.touched.get(rel) and self.packed(rel)
                for symbol in self._within_reach(rel)] + ([] if much else found)

    def _any_comes_to_run_differently(self, origins):
        if origins.start not in self._late:
            self._late[origins.start] = any(self._comes_to_run_differently(f, None) for f in origins.callers)
        return self._late[origins.start]

    def places(self, changes):
        """What takes part in these changes, as {(path, first line, last line)}, as far as it stands in files that matter: ``special`` of ``puts``."""
        out, states, starts = set(), {}, set()
        for c in changes:
            out.update((c.path, *lines) for lines in c.part)
            starts.update((f, c.symbol["name"]) for f in c.functions if f[1])
            if c.origins:
                states.setdefault(c.origins.start, (c.origins, set()))[1].add(c.state)
        for origins, queue in states.values():
            came, seen, queue = self._came(origins), set(queue), list(queue)
            while queue:
                for before, part, _ in came.get(queue.pop(), ()):
                    out.update(part)
                    if before not in seen:
                        seen.add(before)
                        queue.append(before)
        for name in {name for _, name in starts}:  # and how the functions come to run
            seen, skip = {f for f, n in starts if n == name}, frozenset([name])
            queue = list(seen)
            while queue:
                for f, call in self._callers(queue.pop(), everywhere=False):
                    if f in self.special:
                        out.update((f, *lines) for lines in self._flow(f).part(call.at, skip)[0])
                    if call.at.function and (f, call.at.function) not in seen:
                        seen.add((f, call.at.function))
                        queue.append((f, call.at.function))
        return {p for p in out if p[0] in self.special}

    def packed(self, rel):
        """Whether a build step packed a file into a few lines. Then its statements are not looked at one by one."""
        if self.now is not None and rel not in self.touched:
            return self.now.packed(rel)
        if rel not in self._packed:
            self._packed[rel] = not rel.endswith(".py") and any(len(line) > 4000 and line.count("(") > 200 for line in self.texts.get(rel, "").splitlines())
        return self._packed[rel]

    def _within_reach(self, rel):
        """The values of a file and those that it imports."""
        names, stars, files = self.imported(rel)
        found = [self.where(rel, name) for name in names] + [(f, None) for f in sorted({rel, *stars, *files})]
        return [s for at in found if at for s in ([x for x in self._defined(at[0]).values()] if at[1] is None else self.by_name.get(at[1], ()))
                if s["kind"] in ("variable", "attribute") and s.get("path", at[0]) == at[0] for s in self._values(s["name"]) if s["path"] == at[0]]

    def _given_away(self, rel, flow):
        """The objects that a file passes to functions of a packed one, as if they were altered there."""
        packed = {f for f in self.imported(rel)[2] if self.packed(f)}
        for call in [c for calls in flow.calls.values() for c in calls] if packed else ():
            if any(f in packed for f, _ in self._means(rel, call.on, call.name)):
                refs = [r for steps in [*call.given, *call.named.values()] for s in steps if s.at == "" for r in _under(s.refs, None)]
                if refs:
                    yield Put(call.at, refs, None)

    # -- files -------------------------------------------------------------------
    def analysis(self, rel):
        return self.analyses.get(rel) or self.index.py.get(rel) or self.index.js.get(rel)

    def _flow(self, rel):
        if self.now is not None and rel not in self.touched:
            return self.now._flow(rel)
        if rel not in self._flows:
            self._flows[rel] = None
            if not rel.endswith(".py"):
                self._flows[rel] = None if self.packed(rel) else _JavaScript(rel, self.texts.get(rel, ""))
            elif self.trees(rel):
                try:
                    self._flows[rel] = _Python(self.trees(rel)[0])
                except RecursionError:  # the scan could not read it either, so a run that loads it is not trusted
                    pass
            if self._flows[rel]:
                self._flows[rel].work = self.work
        return self._flows[rel]

    def _is_touched(self, rel, places):
        lines = self._lines.get(rel)
        return bool(lines) and any(n < len(lines) and lines[n] <= last for first, last in places for n in (bisect_left(lines, first),))

    def imported(self, rel):
        """({name: Import} for what a file imports, [the files whose names it takes over], {all files that it imports})"""
        if self.now is not None and rel not in self.touched:
            return self.now.imported(rel)
        if rel not in self._imports:
            index, names, stars, files = self.index, {}, [], set()
            for i in getattr(self.analysis(rel), "imports", ()):
                if "specifier" in i:
                    path = index.resolve_js(rel, i["specifier"])
                    if path and i["kind"] == "reexport":
                        stars += [path for name, _ in i["names"] if name == "*"]
                    pairs = [(local, None if name == "*" else self._default(path) or local if name == "default" else name) for name, local in i["names"]]
                else:
                    module, name = i["module"], i["name"]
                    path = (index.resolve_py(module, name) or index._resolve_near(rel, module, name)) if module else None
                    if name == "*":
                        stars, pairs = [*stars, path] if path else stars, []
                    else:
                        whole = name is None or path is not None and path not in (index.resolve_py(module), index._resolve_near(rel, module))
                        pairs = [(i["asname"] or name or module.split(".")[0], None if whole else name)]
                names.update((local, Import(path, name, i["line"])) for local, name in pairs if local)
                files |= {path} - {None, rel}
            self._imports[rel] = names, stars, files
        return self._imports[rel]

    def _default(self, rel):
        return getattr(self.analysis(rel), "default_export", None)

    def reach(self, rel):
        """The files whose names a file can use: itself and all that it imports, directly or not."""
        if self.now is not None and rel not in self.touched:
            return self.now.reach(rel)
        if rel not in self._near:
            from .dynamic import import_closure
            files = self.imported(rel)[2]
            self._near[rel] = {rel} | files | import_closure(self.index, files)
        return self._near[rel]

    def _defined(self, rel):
        """{name: symbol} for what a file defines itself, without what belongs to its classes."""
        if self.now is not None and rel not in self.touched:
            return self.now._defined(rel)
        if rel not in self._known:
            analysis = self.analysis(rel)
            found = [*getattr(analysis, "symbols", ()), *getattr(analysis, "attributes", ())]
            self._known[rel] = {s["name"]: s for s in reversed(found) if not s.get("class")}
        return self._known[rel]

    def where(self, rel, name, seen=None):
        """(path, name there) of what a name in this file stands for, past the files that only pass it on. No name: a whole module.
        ``seen``: takes the names that it has on the way."""
        queue, seen = deque([(rel, name)]), set() if seen is None else seen
        while queue:
            at = queue.popleft()
            if at[0] is not None and at not in seen:
                seen.add(at)
                names, stars, _ = self.imported(at[0])
                here = self._defined(at[0]).get(at[1])
                if at[1] is None or here and not (at[1] in names and names[at[1]].line == here["line"]):  # const rules = require("./rules") is no definition
                    return at
                there = getattr(self.analysis(at[0]), "exported_as", {}).get(at[1])  # export { tune as put }
                queue += [(at[0], there)] if there else [names[at[1]][:2]] if at[1] in names else [(f, at[1]) for f in stars]
        return None

    def meant(self, rel, name):
        """What a name stands for wherever a file has it, as {(path, qualified name)}, or None when that cannot be told."""
        flow = self._flow(rel)
        if flow is None or name in self._defined(rel):
            return None
        own, out = {local for local, i in self.imported(rel)[0].items() if i.name == name} | {name}, set()
        for on, there in set(flow.uses(own, name)):
            way = set()
            at = self.where(rel, on or there, way)
            if at and on is not None:  # rules.LIMIT, Config.limit
                at = self.where(at[0], name, way) if at[1] is None else (at[0], "%s.%s" % (at[1], name)) if any(
                    s["path"] == at[0] and s.get("class") == at[1] for s in self.by_name.get(name, ())) else None
            if at is None or at[1] is None:
                return None
            out |= {at} | way
        return out or None

    def written(self, rel, name):
        """The lines that define this."""
        s = self._defined(rel)[name]
        texts = self.texts if self.now is None or rel in self.touched else self.now.texts
        return "\n".join(texts.get(rel, "").splitlines()[s["line"] - 1:s["end_line"]]).strip()

    # -- which functions run when files are loaded ---------------------------------
    def _means(self, rel, on, name):
        """The functions that a call in this file can run, as {(path, function)}. ``on`` and ``name``: see ``pyscan.callee``."""
        key = rel, on, name
        if key not in self._meant:
            names = self.imported(rel)[0]
            if on is None:
                path, there = self.where(rel, name) or (rel, name)
                self._meant[key] = {(path, there or self._default(path) or "exports")}  # const tune = require("./tune")
            elif on in names and names[on].path is None:  # json.load(...)
                self._meant[key] = set()
            else:
                self._meant[key] = {(rel, name)} | {(s["path"], name) for s in self.by_name.get(name, ()) if (
                    s["kind"] == "method" and name not in _COMMON or s["kind"] in ("function", "class") and on in names) and s["path"] in self.reach(rel)}
        return self._meant[key]

    def _defines(self, rel, name):
        """Whether a file has a function of this name."""
        if rel in self.touched or rel in (self.now or self)._flows:
            flow = self._flow(rel)
            return flow is not None and name in flow.functions
        if any(s["path"] == rel and s["kind"] in ("function", "method", "class") for s in self.by_name.get(name, ())):
            return True
        if rel not in self._functions:
            found = _FUNCTION.finditer(self.index.texts.get(rel, "")) if not rel.endswith(".py") else ()
            self._functions[rel] = {m.group(1) for m in found}
        return name in self._functions[rel]

    def _calls(self, rel, function):
        flow = self._flow(rel)
        return flow.calls.get(function, ()) if flow else ()

    def running(self):
        """What can run when files are loaded, directly or through others, as {(path, function)}. The names alone decide, so this can be more than what does."""
        if self._running is None:
            self._running, queue = set(), deque()
            for f in sorted(self.loaded):
                for on, name in sorted(getattr(self.analysis(f), "on_import", ()), key=str):
                    for at in sorted(self._means(f, on, name)):
                        self._outer.setdefault(at, set()).add(f)
                        queue.append(at)
            while queue:
                at = queue.popleft()
                if at not in self._running and self._defines(*at):
                    self._running.add(at)
                    for call in self._calls(*at):
                        for other in sorted(self._means(at[0], call.on, call.name)):
                            self._inner.setdefault(other, []).append((at[0], call))
                            queue.append(other)
        return self._running

    def _callers(self, at, everywhere=True):
        """[(path, call)] for the calls that can run a function when files are loaded. Not ``everywhere``: only those in files that matter for the change."""
        self.running()
        for f in sorted(self._outer.get(at, ())):
            if everywhere or f in self.around:
                if f not in self._first_calls:
                    self._first_calls[f] = meant = {}
                    for call in self._calls(f, None):
                        for other in self._means(f, call.on, call.name):
                            meant.setdefault(other, []).append(call)
                for call in self._first_calls[f].get(at, ()):
                    yield f, call
        for f, call in self._inner.get(at, ()):
            if everywhere or f in self.around:
                yield f, call

    def runs(self, rel, function):
        """Whether this function runs when files are loaded, directly or through others."""
        start = rel, function
        if start not in self._sure:
            self._sure[start], seen, queue = False, {start}, deque([start] if start in self.running() else [])
            self._sure[start] = bool(queue) and any(map(self.packed, self._outer.get(start, ())))
            while queue and not self._sure[start]:
                for f, call in self._callers(queue.popleft()):
                    self._sure[start] = self._sure[start] or call.at.function is None
                    if self._sure[start]:
                        break
                    if call.at.function and (f, call.at.function) not in seen:
                        seen.add((f, call.at.function))
                        queue.append((f, call.at.function))
        return self._sure[start]

    def called(self, files):
        """The functions that run for these files when they are loaded, as {(path, function)}."""
        running, seen = self.running(), set()
        queue = [(f, call) for f in sorted(files & self.loaded) if self._flow(f) for function, calls in self._flow(f).calls.items()
                 if function is None or (f, function) in running for call in calls]
        while queue:
            f, call = queue.pop()
            for at in self._means(f, call.on, call.name) & running - seen:
                seen.add(at)
                queue += [(at[0], c) for c in self._calls(*at)]
        return seen

    def _comes_to_run_differently(self, start, name):
        """Whether the change touched how a function comes to run when files are loaded. ``name``: the value that this is about, which says nothing here."""
        for skip in (frozenset(), frozenset([name])):
            if skip not in self._hot:
                running, hot, followed, queue = self.running(), set(), set(), []
                for f in sorted(self._lines):
                    for function, calls in self._flow(f).calls.items() if f in self.loaded and self._flow(f) else ():
                        for call in calls if function is None or function and self.runs(f, function) else ():
                            lines, names = self._flow(f).part(call.at, skip)
                            if self._is_touched(f, lines):
                                followed |= names
                                queue.append((f, call))
                while queue:
                    f, call = queue.pop()
                    self.work[0] += 1
                    for at in self._means(f, call.on, call.name) & running - hot:
                        hot.add(at)
                        queue += [(at[0], c) for c in self._calls(*at)]
                self._hot[skip] = hot, followed
            hot, followed = self._hot[skip]
            if start not in hot or name not in followed:
                break
        return start in hot

    # -- which values an object can be ---------------------------------------------
    def _changed(self, rel, ref, into):
        """[(symbol, entry, origins, state)] for all that a statement can change when it puts something there. No origins: the name gets another value."""
        if not ref.path:  # the object that the name had is left alone
            return [(symbol, "", None, None) for symbol, _ in self._stands_for(rel, ref)[0]]
        origins, key = self._origins(rel, ref._replace(path=_short(ref.path[:-1]))), ref.path[-1]
        return [(symbol, path[0] if path else key, origins, state) for symbol, path, state in origins.tables if into != NAMES or self.values.is_made(symbol)] + [
            (symbol, "", origins, state) for space, states in origins.spaces.items() if into != ENTRIES for symbol in self._in(space, key) for state in states]

    def _origins(self, rel, ref):
        """All that an object can come from. A state is (path, ref, whether the callers in all files count)."""
        start = rel, ref, rel in self.special
        if start not in self._traced:
            self._traced[start] = self._trace(start, True) or self._trace(start, False)
        return self._traced[start]

    def _trace(self, start, exact):
        seen, states, hot, steps, callers = {start}, [start], [], 0, set()
        for state in states if self.work[0] <= _WORK else ():  # grows on the way
            for new, _, touched, caller in self._before(state, exact):
                steps += 1
                callers.add(caller)
                if touched:
                    hot.append(new)
                if new not in seen:
                    seen.add(new)
                    states.append(new)
            if exact and steps > _EXACT:
                return None
            if self.work[0] > _WORK:
                break
        self.work[0] += steps // 8
        touched, tables, spaces = set(), [], {}
        while hot:
            state = hot.pop()
            if state not in touched:
                touched.add(state)
                hot += [new for new, *_ in self._before(state, exact)]
        for state in states:
            found, space = self._stands_for(*state[:2])
            tables += [(symbol, path, state) for symbol, path in found if not self.values.fixed(symbol)]
            if space and space[0] != "self":  # what one object gets does not alter its class
                spaces.setdefault(space, []).append(state)
        return Origins(start, exact, states, tables, spaces, touched, sorted(c for c in callers if c and self.runs(*c)))

    def _before(self, state, exact):
        """What the object of a state can come from in one step, as [(state, places, whether the change touched them, (path, function) of a call that passes it)]."""
        if (state, exact) not in self._steps:
            rel, ref, everywhere = state
            self._steps[state, exact] = out = []
            for step, f, part, touched, caller in self._back(rel, ref[:2], everywhere):
                if step.at == "" or ref.path == _ANY:
                    rest = ref.path
                elif ref.path and (step.at == COPY or step.at[0] is None or ref.path[0] in (None, step.at[0])):
                    rest = ref.path if step.at == COPY else ref.path[1:]
                else:
                    continue
                for r in step.refs:
                    self.work[0] += 1
                    path = (*r.path, *rest)
                    path = _short(path) if exact or not path else _ANY
                    out.append(((f, Ref(r.scope, r.name, path), everywhere or f in self.special), part, touched, caller))
        return self._steps[state, exact]

    def _holders(self, origins, state):
        """The functions that have the object under the name of the value, as (path, function), and None for the one with the statement."""
        if not origins.exact:
            return {None, *origins.callers}  # any of them
        came, out, near, queue = self._came(origins), set(), {state}, [state]
        while queue:
            at = queue.pop()
            if at == origins.start:
                out.add(None)
            for before, _, caller in came.get(at, ()):
                if caller:
                    out.add(caller)
                elif before not in near:
                    near.add(before)
                    queue.append(before)
        return out

    def _running_holders(self, origins, state, at):
        """Those of them that run when files are loaded. ``at``: the (path, function) with the statement."""
        key = at, origins and origins.start, state if origins and origins.exact else None
        if key not in self._named:
            found = {f or at for f in self._holders(origins, state)} if origins else {at}
            self._named[key] = [f for f in sorted(found, key=str) if f[1] is None or self.runs(*f)]
        return self._named[key]

    def _came(self, origins):
        """{state: [(the one after it on the way to the statement, places, the call)]}"""
        if origins.start not in self._ways:
            self._ways[origins.start] = came = {}
            for state in origins.states:
                for new, part, _, caller in self._before(state, origins.exact):
                    came.setdefault(new, []).append((state, part, caller))
        return self._ways[origins.start]

    def _back(self, rel, name, everywhere):
        """[(step, its path, its places, whether the change touched it, (path, function) when a call there passes it for a parameter)] for where an object can come from."""
        key = rel, name, everywhere
        if key not in self._came_from:
            self._came_from[key] = out = []
            for step, f, call in self._sources(rel, name, everywhere):
                if step.refs:
                    part = self._flow(f).part(call.at, frozenset(r.name for r in step.refs))[0] if call else [step.lines]
                    out.append((step, f, [(f, *lines) for lines in part], self._is_touched(f, part), (f, call.at.function) if call else None))
                    self.work[0] += 1
        return self._came_from[key]

    def _sources(self, rel, name, everywhere):
        """[(step, its path, the call that passes it for a parameter, or None)]"""
        flow = self._flow(rel)
        if flow is None:
            return
        for step in flow.made.get(name if name != ("self", "cls") else ("self", "self"), ()):
            yield step, rel, None
        if name[1] == "()":
            for f, function in sorted(self._means(rel, *name[0])):
                there = self._flow(f) if self._defines(f, function) else None
                for step in there.gives.get(function, ()) if there else ():
                    yield step, f, None
        elif name[0] == NEW:
            f, _ = self.where(rel, name[1]) or (None, None)
            for step in self._flow(f).made.get(("self", "self"), ()) if f and self._flow(f) else ():
                yield step, f, None
        elif name[0] is None:
            f, there = self.where(rel, name[1]) or (rel, None)
            for step in self._flow(f).made.get((None, there), ()) if f != rel and there and self._flow(f) else ():  # what the other file made it from
                yield step, f, None
        if name in flow.takes:
            function, place = flow.takes[name]
            for f, call in self._callers((rel, function), everywhere):
                if place == "**":
                    steps = [s for key, given in call.named.items() for s in _held(given, key)]
                elif isinstance(place, str):
                    steps = [s for n, given in enumerate(call.given[int(place[1:]):]) for s in _held(given, str(n))]
                else:
                    steps = [*(call.given[place] if place is not None and place < len(call.given) else ()), *call.named.get(name[1], ())]
                for step in steps:
                    yield step, f, call

    def _stands_for(self, rel, ref):
        """(the constants, tables and class attributes that this means as [(symbol, path from there)], the space that it means, or None)."""
        if (rel, ref) not in self._stands:
            scope, name, path = ref
            found, space = [], None
            if scope == "self":  # what the objects of a class share
                space = name, rel, ""
            elif scope == MODULE:
                space = "file", rel, ""
            elif scope == NEW:
                at = self.where(rel, name)
                space = ("self", at[0], "") if at and at[1] else None
            elif scope is not None and name != "()":
                found = [(s, path) for s in self._values(name) if s["path"] == rel and "class %s" % s.get("class") == scope]
            elif name != "()":
                at, imported = self.where(rel, name), self.imported(rel)[0].get(name)
                if at and at[1]:
                    found = [(s, path) for s in self._values(at[1]) if s["path"] == at[0] and not s.get("class")]
                    space = ("class", *at)
                elif at or imported and imported.path:
                    space = "near", rel, name
                elif path[:1] == ("modules",) and len(path) > 1:  # sys.modules["shop.rules"]
                    file, path = path[1] and self.index.resolve_py(path[1]), path[2:]
                    space = ("file", file, "") if file else ("any", "", "")
            while path and path != _ANY and space and not found:  # rules.LIMIT, rules.Config.limit, Config.limit
                found = [(s, path[1:]) for s in self._in(space, path[0])]
                space, path = ("near" if space[0] == "file" else space[0], space[1], path[0] or "") if space[0] in ("near", "any", "file") else None, path[1:]
            self._stands[rel, ref] = found, None if found or path else space
        return self._stands[rel, ref]

    def _in(self, space, key):
        """The constants, tables and class attributes that have this name in a space, or all of them when it is not known."""
        if (space, key) not in self._spaces:
            kind, rel, name = space
            if key is None and not self._all:
                self._all.extend(s for symbols in self.by_name.values() for s in symbols if s["kind"] in ("variable", "attribute"))
            found = self._values(key) if key is not None else self._all if kind != "any" else ()
            if kind in ("self", "cls"):
                found = [s for s in found if s["path"] == rel and s.get("class") and not s.get("own")]
            elif kind in ("class", "file"):
                found = [s for s in found if s["path"] == rel and (s.get("class") or "") == name]
            elif key is not None:
                found = [s for s in found if s.get("class") in (None, name) and (kind == "any" or s["path"] in self.reach(rel))]
            else:  # a module or a class of this name
                found = [s for s in found if s.get("class") == name or not s.get("class") and name in re.split(r"[/.]", s["path"]) and s["path"] in self.reach(rel)]
            self._spaces[space, key] = found
        return self._spaces[space, key]

    def _values(self, name):
        return [s for s in self.by_name.get(name, ()) if s["kind"] in ("variable", "attribute")]
