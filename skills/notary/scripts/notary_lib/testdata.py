"""Which changed files decide what a test expects.

A test often compares its result with a file: a golden file, a snapshot, a folder of cases. Rewriting or deleting such
a file is as good as rewriting the test. So notary reads the test sources, works out which paths they build and compares
those paths with the files the change touched. Nothing is executed for this.

Paths are patterns. A part that is only known at run time becomes ``*``, so an unclear path matches more files, never
fewer. When that part is an argument, as in ``def load(name)``, only files match whose name appears in the test or in
the helpers that lead to ``load``. Paths in temporary folders are left out. Files read by the code under review itself
are not followed: how that code reads its files is the behaviour being tested.
"""

from __future__ import annotations

import ast
import posixpath
import re
import warnings

from . import jsscan, pyscan
from . import provenance as prov

ANY = "*"
ARG = "\x01"  # an unknown part that comes from a function argument
# Where a path starts: the repository root, an unknown folder, somewhere outside the repository, or plain text.
ROOT, LOOSE, AWAY, TEXT = "root", "loose", "away", "text"
_UNKNOWN = [(LOOSE, (ANY,))]
_RUN = re.compile("[%s%s]{2,}" % (re.escape(ANY), ARG))
_LIMIT = 500

CODE = re.compile(r"\.(?:pyi?|pyx|[cm]?[jt]sx?|vue|svelte|go|rs|java|kts?|scala|groovy|c|cc|cpp|cxx|h|hpp|cs|fs|vb|rb|php|swift|mm?|"
                   r"dart|ex|exs|erl|clj|hs|lua|pl|pm|r|jl|sh|bash|zsh|ps1|bat|cmd|css|scss|sass|less)$", re.I)
_DATA = re.compile(r"\.(?:jsonl?|json5|ndjson|geojson|ya?ml|toml|ini|cfg|conf|properties|csv|tsv|txt|xml|out|dat|data|bin|pkl|pickle|npy|"
                   r"npz|parquet|arrow|feather|db|sqlite3?|xlsx?|har|ics|eml|log|snap|ambr|golden|expected|approved|proto|avro|msgpack)$", re.I)
_TEST_MODULE = re.compile(r"(?:^|/)(?:test_[^/]*|[^/]*_tests?|conftest|__init__)\.pyi?$|\.(?:test|spec)\.[cm]?[jt]sx?$", re.I)
_SNAPSHOT = re.compile(r"\.(?:snap|ambr|approved\.\w+)$|(?:^|/)(?:__snapshots__|snapshots|cassettes)/", re.I)
_FILE_TEXT = re.compile(r"^(?![/~]|[A-Za-z]:)[^\n\r\t:*?\"<>|{}]{1,200}\.\w{1,10}$")
# Files tools leave behind. When git ignores them they are nobody's expected output.
_LEFTOVER = re.compile(r"(?:^|/)(?:\.coverage[^/]*|coverage\.(?:xml|json|lcov|info)|junit[^/]*\.xml|\.ds_store|thumbs\.db|desktop\.ini)$|"
                       r"\.(?:log|py[cd]|so|tmp|swp|bak|orig)$", re.I)
_PLAIN_FOLDERS = {"tests", "test", "testing", "__tests__", "spec", "specs"}
_TEMP = re.compile(r"(?:^|_)(?:tmp|temp|temporary)(?:dir|path|file|folder|root|repo|home)?(?:_|\d|$)", re.I)
_WRITES = re.compile(r"^_*(?:write|touch|mk|put|save|dump|commit|(?:add|create|make)_?(?:file|repo|tree))", re.I)
_CHANGES = {"write_text", "write_bytes", "mkdir", "makedirs", "touch", "unlink", "rmdir", "rmtree", "remove", "rename", "chmod",
            "symlink_to", "hardlink_to"}


def is_code_or_snapshot(rel):
    return bool(CODE.search(rel) or _SNAPSHOT.search(rel) or re.search(r"\.(?:py[cd]|so|dll|dylib)$", rel, re.I))


# -- path values ----------------------------------------------------------------------------------------
# A value is (start, parts). For TEXT the only part is the raw string.
def _split(text):
    return re.sub(r"\[[^\]/\\]*\]?", ANY, text).replace("\\", "/").split("/")


def _clean(base, parts):
    """Resolve ``.``, ``..`` and empty parts. Leaving the repository gives AWAY."""
    out = []
    for part in parts:
        part = part.lower()
        if part in ("", ".") or (part in (ANY, ARG) and out and out[-1] == part):
            continue  # an unknown part may already stand for several folders
        if part in (ANY, ARG) and len(out) > 1 and out[-2] == part and out[-1] in (ANY, ARG):
            out[-2:] = [out[-1], part]  # a longer run of unknown parts says no more than its last two
            continue
        if part != "..":
            out.append(part)
        elif not out and base == ROOT:
            return AWAY, ()
        elif not out or out[-1] == "..":
            out.append(part)
        elif out[-1] not in (ANY, ARG):
            out.pop()
    return base, tuple(out)


def _as_path(value):
    base, parts = value
    if base != TEXT:
        return value
    if re.match(r"[/\\~]|[A-Za-z]:[\\/]", parts[0]):
        return AWAY, ()
    return _clean(LOOSE, _split(parts[0]))


def _up(value, levels=1):
    base, parts = _as_path(value)
    return (base, parts) if base == AWAY else _clean(base, parts + ("..",) * levels)


def _join(groups):
    """Every path made of one value from each group. An empty group is an unknown part."""
    out = None
    for group in groups:
        if out is None:  # an object the test is given and that starts a path is most likely a folder made for the test
            out = [(LOOSE, (ARG,)) if v == (TEXT, (ANY,)) else _as_path(v) for v in group or _UNKNOWN]
            continue
        group = [_as_path(v) for v in group or _UNKNOWN]
        if len(out) * len(group) > _LIMIT:
            group = _UNKNOWN + ([(ROOT, (ANY,))] if any(v[0] == ROOT for v in group) else [])
        step = []
        for left in out:
            for right in group:
                # An absolute path replaces everything before it.
                step.append(right if right[0] in (ROOT, AWAY) else left if left[0] == AWAY else _clean(left[0], left[1] + right[1]))
        out = list(dict.fromkeys(step))
    return out or []


def _concat(groups):
    """Text made of pieces, as in an f-string, ``+``, ``%`` or ``format``. An empty group is an unknown piece."""
    out = [(TEXT, "")]
    for group in groups:
        group = group or [None]
        if len(out) * len(group) > _LIMIT:
            group = [None]
        step = []
        for base, text in out:
            for value in group:
                if value is None:
                    step.append((base, text + ANY))
                elif value[0] == TEXT:
                    step.append((base, text + value[1][0]))
                elif base == TEXT and not text:
                    step.append((value[0], "/".join(value[1])))
                else:
                    step.append((base, text + ANY))
        out = list(dict.fromkeys((base, _RUN.sub(lambda m: ARG + ANY if ARG in m.group() else ANY, text)) for base, text in step))
    out = [(TEXT, (text,)) if base == TEXT else (base, ()) if base == AWAY else _clean(base, _split(text)) + (text.endswith("/"),) for base, text in out]
    return [(v[0], v[1] + ("",)) if len(v) == 3 and v[2] else v[:2] for v in out]  # an empty last part keeps the slash for what follows


def _is_path(values):
    return any(v[0] != TEXT for v in values)


def _few(values):
    """Drop duplicates. Too many values become any file below the repository root, or any that the test mentions."""
    values = list(dict.fromkeys(values))
    return values if len(values) <= _LIMIT else list(dict.fromkeys((b, p if b == AWAY else (ANY,) if b == ROOT else (ARG,)) for b, p in values))


def _regex(text, unknown=".*"):
    """A pattern for text with unknown pieces. Few pieces are kept apart, because each one multiplies the matching time."""
    pieces = [re.escape(p).replace("\\?", ".") for p in re.split("[%s%s]+" % (re.escape(ANY), ARG), text)]
    return unknown.join(pieces) if len(pieces) <= 5 else unknown.join(pieces[:4]) + ".*"


def _pattern(exact, base, parts):
    """A compiled pattern for one recorded path. An unknown folder may also stand for none or for several."""
    while parts and parts[0] == "..":
        parts = parts[1:]
    unknown = [i for i, p in enumerate(parts) if ANY in p or ARG in p]
    if len(unknown) > 5:
        parts = parts[:unknown[4]] + (ANY,)
    out = "" if base == ROOT else "(?:.*/)?"
    for part in parts[:-1]:
        out += "(?:.*/)?" if part in (ANY, ARG) else _regex(part) + "/"
    if parts:
        out += _regex(parts[-1]) + ("" if exact else "(?:/.*)?")
    return re.compile(out + r"\Z", re.S)


class _Record:
    """The paths a piece of code uses, each with the first line that uses it."""

    def __init__(self):
        self.paths, self.line = {}, 0

    def add(self, values, exact=False):
        values = [_as_path(v) for v in values]
        temporary = any(base == AWAY for base, _ in values)
        for base, parts in values:
            parts = parts[:-1] if parts and not parts[-1] else parts
            if base == AWAY or not parts:
                continue  # a bare root folder says nothing about what is read
            unknown = all(p in ("..", ANY, ARG) for p in parts)
            if unknown and base == LOOSE and (temporary or ARG not in parts):
                continue
            path = (exact, base, parts)
            self.paths[path] = min(self.line, self.paths.get(path, self.line))

    def add_text(self, values):
        """Strings that name a data file without building a path, as in ``load("cases/a.json")``."""
        self.add([v for v in values if v[0] == TEXT and _FILE_TEXT.match(v[1][0]) and _DATA.search(v[1][0])], exact=True)


class _Part:
    """A module's own code, one function or one class: the pieces of a source file that run as a whole."""

    def __init__(self, name, always):
        self.name, self.always, self.home = name, always, None
        self.paths, self.words, self.wide, self.idle = set(), set(), set(), {}
        self.names, self.outside = set(), set()  # every name it uses, and those that may belong to another file

    def mention(self, text):
        """Remember the file or folder a string may name. Unknown pieces of the string make it a pattern."""
        if len(text) > 300 or "\n" in text:
            return
        text = "/".join(p for p in text.lower().replace("\\", "/").split("/") if p not in ("", ".", ".."))
        for text in (text, text.rsplit("/", 1)[-1]):
            if ANY not in text and ARG not in text:
                self.words.add(text)
            elif re.search(r"[^\W_]", text):
                self.wide.add(text)


# -- Python ---------------------------------------------------------------------------------------------
_PATH_TYPES = {"Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath", "PureWindowsPath"}
_TEMP_CALLS = {"mkdtemp", "mkstemp", "mktemp", "TemporaryDirectory", "NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile",
               "gettempdir", "getbasetemp", "home"}
_SAME_AS_OWNER = {"resolve", "absolute", "as_posix", "expanduser", "strip", "rstrip", "lower", "casefold", "decode", "encode", "relative_to",
                  "items", "values", "keys", "copy"}
_SAME_AS_ARGS = {"str", "fspath", "abspath", "realpath", "normpath", "normcase", "expandvars", "expanduser", "relpath", "sorted", "list",
                 "tuple", "set", "iter", "next", "reversed", "enumerate", "zip", "chain", "map", "filter", "min", "max", "cast", "dict"}
_PACKAGE_DATA = {"get_data", "resource_filename", "resource_string", "resource_stream", "open_text", "open_binary", "read_binary"}
_OPENERS = {"open", "listdir", "scandir", "load", "loadtxt", "genfromtxt", "fromfile", "imread", "connect", "testfile", "DocFileSuite",
            "DocFileTest", "copy", "copy2", "copyfile", "copytree", "ZipFile", "isfile", "isdir", "exists"}
_IMPORT_FOLDERS = {"insert", "append", "extend", "addsitedir", "syspath_prepend"}  # sys.path.insert(0, folder) reads no data
_DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+\Z")
_OS_TEXT = {"sep": "/", "altsep": "/", "pardir": "..", "curdir": ".", "extsep": "."}
_CONTAINERS = (ast.List, ast.Tuple, ast.Set, ast.Dict)
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_BRANCHES = (ast.If, ast.IfExp, ast.BoolOp, ast.Try, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler) + (
    (ast.Match,) if hasattr(ast, "Match") else ())
_BLOCKS = _BRANCHES + (ast.With, ast.AsyncWith) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())
_PLACEHOLDER = re.compile(r"%(?:\(\w+\))?[-#0 +]*\d*(?:\.\d+)?[a-zA-Z]")
_HOOKS = {"load_tests", "setUpModule", "tearDownModule", "setup_module", "teardown_module"}
# Decorators from these modules only wrap a function; any other one may register it to be called later.
_WRAPPERS = {"functools", "contextlib", "dataclasses", "typing", "typing_extensions", "abc", "enum", "unittest", "warnings", "pytest"}
FIELD = "field"  # attributes and names defined in a class body


def _root_name(node):
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _leaf(node):
    """The last name of a call or dotted expression."""
    node = node.func if isinstance(node, ast.Call) else node
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


class _PyFile:
    """One Python source: what its names can stand for, and the paths each of its parts uses."""

    def __init__(self, world, rel, tree):
        self.world, self.rel, self.tree = world, rel, tree
        self.at = tuple(p.lower() for p in rel.split("/"))
        self.imports, self.stars, self.used, self.shared, self.fixtures = {}, [], set(), set(), set()
        # Keys are (function, name) for local names, (None, name) for module names and (FIELD, name) for attributes.
        self.values, self.known, self.memo = {}, {}, {}
        self.given, self.returns, self.around = {}, {}, {}
        self._sources = self._parts = None
        folders = rel.split("/")[:-1]
        self.near = ["/".join(folders[:n] + ["conftest.py"]) for n in range(len(folders), -1, -1)]
        self._read(tree)
        for key in [k for k in self.values if k[1] in self.shared and k[0] not in (None, FIELD)]:
            self.values.setdefault((None, key[1]), []).extend(self.values[key])  # global and nonlocal names
        for _ in range(8):  # names depend on each other, so repeat until nothing changes
            before, self.memo = dict(self.known), {}
            for key, nodes in self.values.items():
                self.known[key] = _few([v for n in nodes for v in self.ev(n)])
            if before == self.known:
                break
        self.memo = {}

    # -- reading the source
    def _read(self, tree):
        stack = [(tree, (), False)]
        while stack:
            node, around, field = stack.pop()
            if isinstance(node, _FUNCTIONS):
                self._function(node, around, field, stack)
                continue
            if isinstance(node, ast.ClassDef):
                stack.extend((c, around, False) for c in node.bases + [k.value for k in node.keywords] + node.decorator_list)
                stack.extend((c, around, True) for c in node.body)
                continue
            if isinstance(node, ast.Name):
                if around:
                    self.around[node] = around
                if isinstance(node.ctx, ast.Load):
                    self.used.add(node.id)
            elif isinstance(node, ast.Attribute):
                if isinstance(node.ctx, ast.Load):
                    self.used.add(node.attr)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    self._bind(target, node.value, around, field)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
                self._bind(node.target, node.value, around, field)
            elif isinstance(node, ast.AugAssign):
                self._bind(node.target, ast.BinOp(node.target, node.op, node.value), around, field)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                self._bind(node.target, node.iter, around, field)
            elif isinstance(node, ast.withitem):
                self._bind(node.optional_vars, node.context_expr, around, field)
            elif isinstance(node, (ast.Return, ast.Yield, ast.YieldFrom)):
                if node.value is not None and around:
                    self.returns.setdefault(around[0], []).append(node.value)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                self.shared.update(node.names)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                self._import(node)
            stack.extend((c, around, field) for c in ast.iter_child_nodes(node))

    def _function(self, node, around, field, stack):
        spec = node.args
        named = spec.posonlyargs + spec.args
        self.given[node] = {a.arg for a in named + spec.kwonlyargs + [spec.vararg, spec.kwarg] if a is not None} - {"self", "cls"}
        for arg, value in list(zip(named[len(named) - len(spec.defaults):], spec.defaults)) + list(zip(spec.kwonlyargs, spec.kw_defaults)):
            if value is not None:
                self.values.setdefault((node, arg.arg), []).append(value)
        outside = [d for d in spec.defaults + spec.kw_defaults if d is not None]
        if isinstance(node, ast.Lambda):
            self.returns[node] = [node.body]
        else:
            outside += node.decorator_list
            self._bind(ast.Name(node.name, ast.Store()), node, around, field)
            for mark in node.decorator_list:
                if _leaf(mark) == "fixture":
                    self.fixtures.add(node.name)
                    for k in getattr(mark, "keywords", ()):
                        if k.arg == "name" and isinstance(k.value, ast.Constant):
                            self.fixtures.add(k.value.value)
                            self.values.setdefault((None, k.value.value), []).append(node)
        stack.extend((c, around, field) for c in outside)
        stack.extend((c, (node,) + around, False) for c in (node.body if isinstance(node.body, list) else [node.body]))

    def _import(self, node):
        if isinstance(node, ast.Import):
            for alias in node.names:
                self.imports[alias.asname or alias.name.split(".")[0]] = (alias.name if alias.asname else alias.name.split(".")[0], None)
            return
        module, package = node.module or "", self.rel.rsplit(".", 1)[0].split("/")[:-1]
        if node.level:
            module = ".".join(package[:len(package) - node.level + 1] + ([module] if module else []))
        for alias in node.names:
            if alias.name == "*":
                self.stars.append(module)
            else:
                self.imports[alias.asname or alias.name] = (module, alias.name)

    def _bind(self, target, value, around, field):
        if value is None or target is None:
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            pairs = zip(target.elts, value.elts) if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) \
                else ((t, value) for t in target.elts)
            for t, v in pairs:
                self._bind(t, v, around, field)
        elif isinstance(target, (ast.Starred, ast.Subscript)):
            self._bind(target.value, value, around, field)  # an item of a container counts as the container
        elif isinstance(target, ast.Name):
            self.values.setdefault((around[0] if around else None, target.id), []).append(value)
            if field:
                self.values.setdefault((FIELD, target.id), []).append(value)
        elif isinstance(target, ast.Attribute):
            self.values.setdefault((FIELD, target.attr), []).append(value)

    # -- what an expression evaluates to, as far as the source shows it. An empty list means unknown.
    def ev(self, node):
        if node not in self.memo:
            self.memo[node] = []  # an expression that depends on itself adds nothing
            self.memo[node] = _few(self._ev(node))
        return self.memo[node]

    def _all(self, nodes):
        return [v for n in nodes for v in self.ev(n)]

    def _ev(self, node):
        if isinstance(node, ast.Constant):
            return [(TEXT, (node.value,))] if isinstance(node.value, str) else []
        if isinstance(node, ast.Name):
            return self.name(node.id, self.around.get(node, ()))
        if isinstance(node, ast.Attribute):
            return self._attribute(node)
        if isinstance(node, ast.Call):
            return self._call(node)
        if isinstance(node, ast.BinOp):
            return self._operator(node)
        if isinstance(node, ast.JoinedStr):
            return _concat([self.ev(v.value if isinstance(v, ast.FormattedValue) else v) for v in node.values])
        if isinstance(node, ast.Subscript):
            if isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
                level = node.slice.value if isinstance(node.slice, ast.Constant) else None
                values = self.ev(node.value.value)
                return [_up(v, level + 1) for v in values] if isinstance(level, int) and level >= 0 else [(ROOT, ())] if values else []
            return self.ev(node.value)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return self._all(node.elts)
        if isinstance(node, ast.Dict):
            return self._all(node.values) or self._all(k for k in node.keys if k is not None)
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return self.ev(node.elt)
        if isinstance(node, ast.DictComp):
            return self._all((node.key, node.value))
        if isinstance(node, ast.IfExp):
            return self._all((node.body, node.orelse))
        if isinstance(node, ast.BoolOp):
            return self._all(node.values)
        if isinstance(node, (ast.Starred, ast.Await, ast.NamedExpr)):
            return self.ev(node.value)
        return self._all(self.returns.get(node, ())) if isinstance(node, _FUNCTIONS) else []

    def name(self, key, around=()):
        """What a name stands for, seen from inside the given functions."""
        if key == "__file__":
            return [(ROOT, self.at)]
        temporary = [(AWAY, ())] if _TEMP.search(key) else []
        for function in around:
            mine = self.known.get((function, key))
            if key in self.given.get(function, ()):
                return (mine or []) + (self._fixture(key) or temporary or self._filled_in(function, key))
            if mine is not None and key not in self.shared:
                return mine or temporary
        found = self.known.get((None, key)) or []
        if not found and key in self.imports:
            module, name = self.imports[key]
            other = self.world.python(self.rel, module, name) if name else None
            found = other.name(name) if other else [(TEXT, (_OS_TEXT[name],))] if module in ("os", "os.path") and name in _OS_TEXT else []
        for module in self.stars if not found else ():
            other = self.world.python(self.rel, module, None)
            found = found or (other.name(key) if other else [])
        return found or temporary

    def _filled_in(self, function, key):
        """What an argument can be. Callers name it for a helper. For a test it comes from ``parametrize`` or from anywhere."""
        name = getattr(function, "name", "")
        if not (name.startswith("test") or name in self.fixtures):
            return [(TEXT, (ARG,))]
        for mark in function.decorator_list:
            args = mark.args if isinstance(mark, ast.Call) and _leaf(mark) == "parametrize" else []
            if len(args) > 1 and any(key in re.split(r"[\s,]+", v[1][0]) for v in self.ev(args[0]) if v[0] == TEXT):
                return self.ev(args[1]) or [(TEXT, (ANY,))]
        return [(TEXT, (ANY,))]

    def _bound(self, node):
        around = self.around.get(node, ())
        return (None, node.id) in self.values or any((f, node.id) in self.values or node.id in self.given[f] for f in around)

    def _fixture(self, key):
        """What pytest passes for an argument of this name."""
        for source in [self] + [self.world.python_file(rel) for rel in self.near if rel != self.rel]:
            if source and key in source.fixtures:
                return source.known.get((None, key)) or []
        if key in ("datadir", "original_datadir", "lazy_datadir", "shared_datadir"):
            return [(ROOT, self.at[:-1] + ("data" if key == "shared_datadir" else self.at[-1].rsplit(".", 1)[0],))]
        return []

    def _borrowed(self, key):
        """An attribute defined by something this file imports from the repository."""
        if self._sources is None:
            found = [self.world.python(self.rel, module, name) for module, name in self.imports.values()]
            self._sources = [s for s in dict.fromkeys(found) if s]
        return next((v for v in (s.known.get((FIELD, key)) for s in self._sources) if v), [])

    def _attribute(self, node):
        attr, owner = node.attr, node.value
        if attr == "parent":
            return [_up(v) for v in self.ev(owner)]
        if attr == "parents":
            return [(ROOT, ())] if self.ev(owner) else []
        if attr in ("rootpath", "rootdir"):  # pytest's configuration object
            return [(ROOT, ())]
        last = owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", None)
        if attr in ("path", "fspath") and last in ("request", "node"):
            return [(ROOT, self.at)]
        if _root_name(owner) in self.imports and not isinstance(owner, ast.Call):
            other = self._module_of(owner)
            if other is None:
                module, name = self.imports[_root_name(owner)]
                other = self.world.python(self.rel, module, name) if name else None
            if other is None:
                if attr in _OS_TEXT and self.imports[_root_name(owner)][0] in ("os", "os.path", "posixpath", "ntpath"):
                    return [(TEXT, (_OS_TEXT[attr],))]
                return [(AWAY, ())] if attr == "__file__" else []
            return other.name(attr) if attr == "__file__" or (None, attr) in other.values else other.known.get((FIELD, attr)) or other.name(attr)
        found = self.known.get((FIELD, attr)) or self._borrowed(attr)
        return found or ([(AWAY, ())] if _TEMP.search(attr) else [])

    def _module_of(self, node):
        """The repository module an expression such as ``helpers`` or ``tests.helpers`` refers to."""
        names = []
        while isinstance(node, ast.Attribute):
            names.insert(0, node.attr)
            node = node.value
        module, name = self.imports.get(getattr(node, "id", None), (None, None))
        if module is None:
            return None
        return self.world.python(self.rel, ".".join([module] + ([name] if name else []) + names), None)

    def _spread(self, args):
        """One group of values for each argument, with ``*parts`` spread out where the source shows its items."""
        out = []
        for arg in args:
            inner = arg.value if isinstance(arg, ast.Starred) else None
            if inner is None:
                out.append(self.ev(arg))
            elif isinstance(inner, (ast.List, ast.Tuple)):
                out += self._spread(inner.elts)
            elif isinstance(inner, ast.Call) and _leaf(inner) == "split" and isinstance(inner.func, ast.Attribute):
                out.append(self.ev(inner.func.value))
            else:
                out.append([v for v in self.ev(inner) if v[0] == TEXT and ARG in v[1][0]])
        return out

    def _operator(self, node):
        left, right = self.ev(node.left), self.ev(node.right)
        if isinstance(node.op, ast.Div):
            return _join([left, right]) if left or right else []
        if isinstance(node.op, ast.Add):
            if isinstance(node.left, _CONTAINERS) or isinstance(node.right, _CONTAINERS) or _is_path(right):
                return left + right  # joined lists of arguments
            return _concat([left, right]) if left or right else []
        if isinstance(node.op, ast.Mod):
            items = [self.ev(i) for i in (node.right.elts if isinstance(node.right, ast.Tuple) else [node.right])]
            out = []
            for base, parts in _few(left):
                pieces = _PLACEHOLDER.split(parts[0] if base == TEXT else "/".join(parts))
                groups = [[(TEXT, (pieces[0],))]]
                for i, piece in enumerate(pieces[1:]):
                    groups += [items[i] if i < len(items) else [], [(TEXT, (piece,))]]
                made = _concat(groups)
                out += made if base == TEXT else [(b, p) if b == AWAY else _clean(base, _split(p[0] if b == TEXT else "/".join(p))) for b, p in made]
            return out
        return []

    def _package(self, node):
        """The folder of a package given as a dotted name or as an imported module."""
        other = self._module_of(node)
        if other is not None:
            return [_clean(ROOT, other.at[:-1])]
        return [(LOOSE, tuple(v[1][0].lower().split("."))) for v in self.ev(node) if v[0] == TEXT]

    def _call(self, node):
        func, args = node.func, node.args
        name = _leaf(func)
        owner = func.value if isinstance(func, ast.Attribute) else None
        library = owner is None or (_root_name(owner) in self.imports and not isinstance(owner, ast.Call))
        first = args[0] if args else None
        if isinstance(func, ast.Name) and self._bound(func):
            return self.name(name, self.around.get(func, ()))
        if name in _TEMP_CALLS:
            return [(AWAY, ())]
        if name in _PATH_TYPES:
            return _join(self._spread(args)) if args else [(LOOSE, ())]
        if name in ("cwd", "getcwd"):
            return [(LOOSE, ())]  # mostly the repository root, but a test may have moved elsewhere
        if name == "join":
            if isinstance(owner, ast.Constant):
                return _join(self._spread(first.elts)) if owner.value == "/" and isinstance(first, (ast.List, ast.Tuple)) else []
            return _join(self._spread(args)) if library else []
        if name == "joinpath":
            return _join([self.ev(owner)] + self._spread(args))
        if name in ("glob", "iglob", "rglob") and first is not None:
            if library:
                roots = [self.ev(k.value) for k in node.keywords if k.arg == "root_dir"]
                return _join(roots + [self.ev(first)])
            return _join([self.ev(owner)] + ([_UNKNOWN] if name == "rglob" else []) + [self.ev(first)])
        if name == "iterdir":
            return _join([self.ev(owner), _UNKNOWN])
        if name in ("listdir", "scandir", "walk", "fwalk") and (owner is None or _root_name(owner) == "os"):
            return _join([self.ev(first) if first is not None else [(LOOSE, ())], _UNKNOWN])
        if name == "walk" and owner is not None and _is_path(self.ev(owner)):
            return _join([self.ev(owner), _UNKNOWN])
        if name == "dirname" and first is not None:
            return [_up(v) for v in self.ev(first)]
        if name == "basename" and first is not None:
            return [(TEXT, (_as_path(v)[1][-1],)) for v in self.ev(first) if _as_path(v)[1]]
        if name == "splitext" and first is not None:
            return [(b, p[:-1] + (p[-1].rsplit(".", 1)[0] + ANY,)) if p else (b, p) for b, p in map(_as_path, self.ev(first))]
        if name == "with_name":
            return _join([[_up(v) for v in self.ev(owner)], self.ev(first) if first is not None else []])
        if name in ("with_suffix", "with_stem") and owner is not None:
            suffix = [v[1][0] for v in self.ev(first)] if first is not None and name == "with_suffix" else []
            return [(b, p[:-1] + ((p[-1].rsplit(".", 1)[0] if name == "with_suffix" else "") + s.lower(),)) if p else (b, p)
                    for b, p in map(_as_path, self.ev(owner)) for s in (suffix or [ANY])]
        if name == "files" and first is not None and library:
            return self._package(first)
        if (name in _PACKAGE_DATA or (name in ("read_text", "path") and library and owner is not None)) and len(args) > 1:
            return _join([self._package(first)] + self._spread(args[1:]))
        if name == "format" and owner is not None:
            return self._format(owner, node)
        if name == "replace" and owner is not None:
            swap = [a.value for a in args[:2] if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if len(swap) < 2:
                return [(b, p) if b == AWAY else (b, (ANY,)) for b, p in self.ev(owner)]
            return [(b, (p[0].replace(*swap).replace(ARG, ARG + ANY),)) if b == TEXT else (b, p) if b == AWAY or not swap[0] else
                    _clean(b, "/".join(p).replace(swap[0].lower(), swap[1].lower()).split("/")) for b, p in self.ev(owner)]
        if name in _SAME_AS_ARGS and library:
            return self._all(args)
        if owner is None or library:
            return self.name(name) if owner is None else self._attribute(func)
        if name in _SAME_AS_OWNER:
            return self.ev(owner)
        return self.known.get((FIELD, name)) or self._borrowed(name)

    def _format(self, owner, node):
        out = []
        for base, parts in _few(self.ev(owner)):
            pieces, position = re.split(r"\{([^{}]*)\}", parts[0] if base == TEXT else "/".join(parts)), 0
            groups = [[(TEXT, (pieces[0],))]]
            for field, piece in zip(pieces[1::2], pieces[2::2]):
                field = re.split(r"[!:.\[]", field)[0]
                if field == "" or field.isdigit():
                    at = int(field) if field else position
                    position += 1
                    value = self.ev(node.args[at]) if at < len(node.args) else []
                else:
                    value = next((self.ev(k.value) for k in node.keywords if k.arg == field), [])
                groups += [value, [(TEXT, (piece,))]]
            made = _concat(groups)
            out += made if base == TEXT else [(b, p) if b == AWAY else _clean(base, _split(p[0] if b == TEXT else "/".join(p))) for b, p in made]
        return out

    # -- the parts of the file and what each one uses
    def parts(self):
        if self._parts is None:
            module, out, stack = [], [], list(self.tree.body)
            while stack:
                node = stack.pop()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    out.append(self._part(node.name, self._runs_unasked(node), [node]))
                elif isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and getattr(node.test.left, "id", "") == "__name__":
                    out.append(self._part("__main__", False, node.body))
                elif isinstance(node, _BLOCKS):
                    for child in ast.iter_child_nodes(node):
                        (stack if isinstance(child, (ast.stmt, ast.ExceptHandler)) else module).append(child)
                else:
                    module.append(node)
            self._parts = [self._part(None, True, module)] + out
        return self._parts

    def _runs_unasked(self, node):
        """Whether a tool may call this function or class although no source names it."""
        if node.name.startswith("pytest_") or node.name in _HOOKS:
            return True
        for mark in node.decorator_list:
            root = _root_name(mark)
            if _leaf(mark) == "fixture":
                if any(k.arg == "autouse" and getattr(k.value, "value", True) for k in getattr(mark, "keywords", ())):
                    return True
            elif str(self.imports.get(root, (root,))[0]).split(".")[0] not in _WRAPPERS and root not in ("property", "staticmethod", "classmethod"):
                return True
        return False

    def _part(self, name, always, nodes):
        part = _Part(name, always)
        for node in (n for top in nodes for n in ast.walk(top)):
            if isinstance(node, (ast.JoinedStr, ast.BinOp)) or (isinstance(node, ast.Call) and _leaf(node) == "format"):
                for base, parts in self.ev(node):
                    if parts:
                        part.mention(parts[-1])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                part.mention(node.value)
                if node.value.isidentifier():
                    part.outside.add(node.value)  # for getattr, usefixtures and the like
                elif _DOTTED.match(node.value):  # for import_module and the like
                    target = self.world.module_file(self.rel, node.value)
                    if target:
                        part.paths.add((True, ROOT, tuple(target.lower().split("/"))))
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                part.names.add(node.id)
                if node.id in self.imports or not self._bound(node):
                    part.outside.update((node.id, self.imports.get(node.id, (None, None))[1]))
            elif isinstance(node, ast.Attribute):
                root = _root_name(node)
                if root not in self.imports or self.world.is_local(self.rel, *self.imports[root]):
                    part.outside.add(node.attr)
            elif isinstance(node, ast.arg):
                part.outside.add(node.arg)  # pytest passes a fixture for it
        part.names |= part.outside
        self._collect(part, nodes)
        return part

    def _collect(self, part, nodes):
        """Every path expression that is used. One that is only given a name is looked at where the name is used."""
        reads, writes, seen, fields = {}, {}, set(), set()
        stack = [(n, None, False) for n in nodes]
        while stack:
            node, function, maybe = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            out = reads.setdefault(function, _Record())
            out.line = getattr(node, "lineno", out.line)
            if isinstance(node, (ast.Import, ast.ImportFrom)) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                if node.value is None:
                    continue
                if not _is_path(self.ev(node.value)):
                    stack.append((node.value, function, maybe))
                    continue
                stack.extend((c, function, maybe) for c in self._other_calls(node.value))
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    name = _leaf(target)
                    if name in self.used or (function is not None and isinstance(target, ast.Name)):
                        continue
                    if isinstance(target, ast.Name) and node not in fields:
                        part.idle.setdefault(name, _Record()).add(self.ev(node.value))
                    else:
                        out.add(self.ev(node.value))  # a base class may read it
                continue
            if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)) and not isinstance(node.iter, ast.Call) and _is_path(self.ev(node.iter)):
                seen.add(node.iter)
                stack.extend((c, function, maybe) for c in self._other_calls(node.iter))
            if isinstance(node, ast.ClassDef):
                fields.update(node.body)
                for item in node.body:  # for example the fixtures list of a Django test case
                    if isinstance(item, ast.Assign):
                        out.add_text(self.ev(item.value))
            elif isinstance(node, ast.expr) and not isinstance(node, _CONTAINERS + (ast.Constant,)):
                if isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del)):
                    continue
                values = self.ev(node)
                if _is_path(values):
                    out.add([v for v in values if v[0] != TEXT])
                    out.add_text(values)
                    stack.extend((c, function, maybe) for c in self._other_calls(node))
                    continue
                if isinstance(node, ast.Call):
                    target = self._written(node)
                    if target is not None:
                        stack.extend((c, function, maybe) for c in self._other_calls(node))
                        if not maybe and _leaf(node) in ("write_text", "write_bytes", "open"):
                            for value in map(_as_path, self.ev(target)):
                                writes[function, value] = min(node.lineno, writes.get((function, value), node.lineno))
                        continue
                    if _leaf(node) in _IMPORT_FOLDERS and (isinstance(node.func, ast.Name)
                                                           or _leaf(node.func.value) in ("path", "site", "monkeypatch")):
                        continue
                    for folder in [k.value for k in node.keywords if k.arg == "cwd"] + (node.args[:1] if _leaf(node) == "chdir" else []):
                        if all(b == AWAY or (p and p[-1] in _PLAIN_FOLDERS) for b, p in map(_as_path, self.ev(folder))):
                            seen.add(folder)  # the folder to work in; the files used there are named elsewhere
                    self._strings(node, out)
            inner = node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            stack.extend((c, inner, inner is function and (maybe or isinstance(node, _BRANCHES))) for c in ast.iter_child_nodes(node))
        for function, record in reads.items():
            for path, line in record.paths.items():
                # What a test always writes before reading it is not an expected result kept in the repository.
                if any(ANY in p or ARG in p for p in path[2]) or line <= writes.get((function, path[1:]), line):
                    part.paths.add(path)

    def _written(self, node):
        """The path a call creates, replaces or removes."""
        name, owner = _leaf(node), getattr(node.func, "value", None)
        if name in _CHANGES:
            return owner if owner is not None and _root_name(owner) not in ("os", "shutil") else node.args[0] if node.args else node
        if name == "open":
            at = 1 if isinstance(node.func, ast.Name) or _root_name(owner) in ("io", "codecs", "gzip", "os") else 0
            mode = node.args[at] if len(node.args) > at else next((k.value for k in node.keywords if k.arg == "mode"), None)
            if isinstance(mode, ast.Constant) and re.match(r"[wax]", str(mode.value)):
                return node.args[0] if at else owner
        return None

    def _other_calls(self, node):
        """Calls inside a path expression that are not themselves part of the path, such as ``load(INDEX)["name"]``."""
        return [c for c in ast.walk(node) if c is not node and isinstance(c, ast.Call) and not _is_path(self.ev(c))]

    def _strings(self, node, out):
        name = _leaf(node)
        library = not isinstance(node.func, ast.Attribute) or _root_name(node.func.value) in self.imports
        opened = node.args[0] if library and node.args and (name in _OPENERS or name.startswith("read_")) else None
        if opened is not None:
            out.add([v for v in self.ev(opened) if v[0] == TEXT and "\n" not in v[1][0] and len(v[1][0]) < 300])
        elif not library and name in ("read_text", "read_bytes", "open"):
            opened = node.func.value
        if opened is not None and name in ("open", "read_text", "read_bytes") and not self.ev(opened):
            out.add([(TEXT, (ARG,))])  # nothing is known about the path, so any file the tests name may be meant
        elif opened is None and not _WRITES.match(name):
            out.add_text(self._all(list(node.args) + [k.value for k in node.keywords]))


# -- JavaScript and TypeScript --------------------------------------------------------------------------
_JS_READERS = {"readFile", "readFileSync", "createReadStream", "readdir", "readdirSync", "opendirSync", "readJson", "readJsonSync", "readJSON",
               "existsSync", "statSync", "glob", "globSync", "sync"}
_JS_LISTERS = {"readdir", "readdirSync", "opendirSync"}
_JS_JOINERS = {"join", "resolve", "normalize"}
_JS_SAME = {"fileURLToPath", "pathToFileURL", "String", "realpathSync", "toString"}
_OPEN, _CLOSE = ("(", "[", "{"), (")", "]", "}")


class _JsFile:
    def __init__(self, rel, source):
        self.at = tuple(p.lower() for p in rel.split("/"))
        self.toks = jsscan.tokenize(source, not rel.endswith(".ts"))[0]
        self.values, self.counts, self.starts, self.busy = {}, {}, {}, set()
        for i, tok in enumerate(self.toks):
            if tok.type == "id":
                self.counts[tok.value] = self.counts.get(tok.value, 0) + 1
                if tok.value in ("const", "let", "var") and self._is(i + 1, "id"):
                    at = i + 2
                    while at < min(i + 12, len(self.toks)) and self.toks[at].value not in ("=", ";", "of", "in"):
                        at += 1  # a type annotation
                    if at < len(self.toks) and self.toks[at].value == "=":
                        self.values.setdefault(self.toks[i + 1].value, []).append((at + 1, self._end(at + 1)))
                        self.starts[at + 1] = self.toks[i + 1].value

    def _is(self, i, type_, value=None):
        return 0 <= i < len(self.toks) and self.toks[i].type == type_ and (value is None or self.toks[i].value == value)

    def _end(self, start):
        """End of the expression that starts here: a separator, a closing bracket or a new statement on a new line."""
        depth, i = 0, start
        while i < len(self.toks):
            tok, value = self.toks[i], self.toks[i].value if self.toks[i].type == "punct" else None
            if depth == 0 and i > start:
                if value in (";", ",") or value in _CLOSE:
                    return i
                before = self.toks[i - 1]
                if tok.line > before.line and value not in (".", "+", "?", ":", "||", "??", "&&", "?.") and not (
                        before.type == "punct" and before.value not in _CLOSE):
                    return i
            depth += (value in _OPEN) - (value in _CLOSE)
            i += 1
        return i

    def _close(self, i):
        """Index of the bracket that closes the one at ``i``."""
        depth = 0
        for j in range(i, len(self.toks)):
            if self.toks[j].type == "punct":
                depth += (self.toks[j].value in _OPEN) - (self.toks[j].value in _CLOSE)
                if depth == 0:
                    return j
        return len(self.toks)

    def _pieces(self, start, end, separator):
        """Split a token range at a separator outside brackets."""
        out, depth, at = [], 0, start
        for i in range(start, end):
            if self.toks[i].type != "punct":
                continue
            value = self.toks[i].value
            if value == separator and depth == 0:
                out.append((at, i))
                at = i + 1
            depth += (value in _OPEN) - (value in _CLOSE)
        return out + ([(at, end)] if at < end else [])

    def ev(self, start, end):
        while start < end and self.toks[start].value in ("await", "new", "return") and self.toks[start].type == "id":
            start += 1
        if start >= end:
            return []
        tok = self.toks[start]
        if tok.type != "tmpl":
            pieces = self._pieces(start, end, "+")
            if len(pieces) > 1:
                return _concat([self.ev(*p) for p in pieces])
        if tok.type == "str":
            return [(TEXT, (tok.value,))] if end == start + 1 else []
        if tok.type == "tmpl":
            pieces = tok.value.split("${}")
            inner = self.toks[start + 1:end]
            simple = len(inner) == len(pieces) - 1 and all(t.type == "id" for t in inner)
            groups = [[(TEXT, (pieces[0],))]]
            for i, piece in enumerate(pieces[1:]):
                groups += [self.ev(start + 1 + i, start + 2 + i) if simple else [], [(TEXT, (piece,))]]
            return _concat(groups)
        if tok.type == "punct":
            return self.ev(start + 1, self._close(start)) if tok.value == "(" else \
                [v for p in self._pieces(start + 1, self._close(start), ",") for v in self.ev(*p)] if tok.value == "[" else []
        if tok.type != "id":
            return []
        folder = [_clean(ROOT, self.at[:-1])]
        if tok.value == "import" and self._is(start + 2, "id", "meta"):
            last = self.toks[start + 4].value if start + 4 < end else ""
            return folder if last in ("dirname", "dir") else [(ROOT, self.at)]
        if tok.value in ("__dirname", "__filename") and end == start + 1:
            return folder if tok.value == "__dirname" else [(ROOT, self.at)]
        i = start
        while self._is(i + 1, "punct", ".") and self._is(i + 2, "id") and i + 2 < end:
            i += 2
        if self._is(i + 1, "punct", "(") and i + 1 < end:
            return self._call(self.toks[i].value, tok.value, self._pieces(i + 2, self._close(i + 1), ","))
        if tok.value in self.values and tok.value not in self.busy:
            self.busy.add(tok.value)
            try:
                return [v for r in self.values[tok.value] for v in self.ev(*r)]
            finally:
                self.busy.discard(tok.value)
        if _TEMP.search(tok.value):
            return [(AWAY, ())]
        return [(TEXT, (ARG,))] if end == start + 1 and tok.value not in self.values else []

    def _call(self, name, owner, args):
        first = self.ev(*args[0]) if args else []
        folder = [_clean(ROOT, self.at[:-1])]
        if name in ("mkdtemp", "mkdtempSync", "tmpdir", "tmpNameSync", "dirSync", "fileSync"):
            return [(AWAY, ())]
        if name == "cwd":
            return [(ROOT, ())]
        if name == "resolve" and owner == "require":
            return _join([folder, first]) if first and str(first[0][1][0]).startswith(".") else []
        if name in _JS_JOINERS and args and owner not in ("Promise",):
            return _join([self.ev(*a) for a in args])
        if name == "URL" and len(args) > 1:
            return _join([[_up(v) for v in self.ev(*args[1])], first]) if first and "://" not in str(first[0][1][:1]) else []
        if name in _JS_SAME:
            return first
        if name == "dirname":
            return [_up(v) for v in first]
        if name in _JS_LISTERS:
            return _join([first, _UNKNOWN]) if first else []
        if name in ("glob", "globSync", "sync"):
            return [_as_path(v) for v in first]
        return []

    def part(self):
        part = _Part(None, True)
        for i, tok in enumerate(self.toks):
            if tok.type in ("str", "tmpl"):
                before, after = (0 <= k < len(self.toks) and self.toks[k].value == "+" for k in (i - 1, i + 1))
                part.mention(ANY * before + tok.value.replace("${}", ANY) + ANY * after)
        part.paths = set(self._collect())
        return part

    def _collect(self):
        out, i = _Record(), 0
        folder = [_clean(ROOT, self.at[:-1])]
        while i < len(self.toks):
            tok = self.toks[i]
            before = self.toks[i - 1] if i else None
            if i in self.starts and self.counts.get(self.starts[i], 0) > 1:
                end = self._end(i)
                if _is_path(self.ev(i, end)):  # looked at where the name is used
                    i = end
                    continue
            if tok.type == "str" and tok.value.startswith(".") and _DATA.search(tok.value) and before is not None and (
                    before.value in ("from", "import") or (before.value == "(" and i > 1 and self.toks[i - 2].value in ("require", "import"))):
                out.add(_join([folder, [(TEXT, (tok.value,))]]), exact=True)
            elif tok.type == "id" and not (before is not None and before.value == "." and before.type == "punct"):
                j = i
                while self._is(j + 1, "punct", ".") and self._is(j + 2, "id"):
                    j += 2
                if self._is(j + 1, "punct", "("):
                    close, name = self._close(j + 1), self.toks[j].value
                    values = self.ev(i, close + 1)
                    if _is_path(values):
                        out.add(values)
                        i = close + 1
                        continue
                    args = self._pieces(j + 2, close, ",")
                    if name in _JS_READERS and args:
                        out.add([v for v in self.ev(*args[0]) if v[0] == TEXT and len(v[1][0]) < 300])
                    elif not _WRITES.match(name):
                        for arg in args:
                            out.add_text(self.ev(*arg))
                elif tok.value in self.values or tok.value in ("__dirname", "__filename"):
                    values = self.ev(i, i + 1)
                    if _is_path(values):
                        out.add(values)
            elif tok.type == "tmpl":
                values = self.ev(i, self._end(i))
                if _is_path(values):
                    out.add(values)
            i += 1
        return out.paths


# -- the question itself --------------------------------------------------------------------------------
class TestData:
    """Answers which changed files a test can read."""

    __test__ = False  # not a test class, whatever a runner makes of the name

    def __init__(self, index, origin):
        self.index, self.origin = index, origin
        self._files, self._parts, self._hits, self._local, self._changed = {}, {}, {}, {}, None

    def _text(self, rel):
        return self.index.texts.get(rel) or self.index.fs.read_text(rel)

    def python_file(self, rel):
        if rel not in self._files:
            self._files[rel] = None
            source = self._text(rel) if rel in self.index.file_set else None
            if source is not None:
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")  # the repository's own invalid escapes are not our news
                        self._files[rel] = _PyFile(self, rel, ast.parse(source))
                except (SyntaxError, ValueError, RecursionError, MemoryError):
                    pass
        return self._files[rel]

    def module_file(self, rel, module):
        """The repository file of a module, seen from the file ``rel``."""
        key = (rel.rpartition("/")[0], module)
        if key not in self._local:
            self._local[key] = self.index.resolve_py(module) or self.index._resolve_near(rel, module)
        return self._local[key]

    def python(self, rel, module, name):
        """The file that defines ``name`` in ``module``, or None for libraries and for a name that is a module itself."""
        if not module or (name and (module + "." + name) in self.index.module_map):
            return None
        target = self.module_file(rel, module)
        return self.python_file(target) if target else None

    def is_local(self, rel, module, name):
        """Whether an import comes from the repository."""
        return bool(module) and bool(self.module_file(rel, module) or (name and self.module_file(rel, module + "." + name)))

    def _changed_files(self):
        """Files that hold data, or code kept as test data, and that the change touched. The code under review is not test data."""
        if self._changed is None:
            known = set(self.index.files) | set(self.origin.base_entries or ())
            # An ignored file that has a new time was written by the run itself, so it is output and not an expected result.
            known |= {f for f, stamp in self.index.ignored.items() if not _LEFTOVER.search(f) and self.index.fs.stamp(f) == stamp}
            self._changed = [f for f in sorted(known) if not prov.is_harness(f) and not _TEST_MODULE.search(f)
                             and (not CODE.search(f) or prov.is_test_data(f)) and self.origin.base_status(f) in prov.CHANGED]
        return self._changed

    def parts(self, rel):
        """What each part of a test source uses."""
        if rel not in self._parts:
            try:
                if rel in self.index.py:
                    source = self.python_file(rel)
                    self._parts[rel] = source.parts() if source else []
                else:
                    self._parts[rel] = [_JsFile(rel, self._text(rel) or "").part()]
            except RecursionError:
                self._parts[rel] = [_Part(None, True)]  # too deep to follow: it might read anything
                self._parts[rel][0].paths.add((False, ROOT, (ANY,)))
        return self._parts[rel]

    def _used(self, test, support):
        """Every part of ``test``, and the parts of its support files that something names or a tool calls."""
        used, waiting = [], []
        for rel in [test] + sorted(set(support) - {test}):
            for part in self.parts(rel):
                part.home = rel
                (used if part.always or rel == test else waiting).append(part)
        outside, inside, done = set(), {}, 0
        while done < len(used):
            for part in used[done:]:
                outside |= part.outside
                inside.setdefault(part.home, set()).update(part.names)
            done = len(used)
            used += [p for p in waiting if p.name in outside or p.name in inside.get(p.home, ())]
            waiting = [p for p in waiting if not (p.name in outside or p.name in inside.get(p.home, ()))]
        paths = {}
        for part in used:
            for path in part.paths:
                paths.setdefault(path, []).append(part)
            for name, record in part.idle.items():
                if name in outside:  # another file uses it, or looks it up by its text
                    for path in record.paths:
                        paths.setdefault(path, []).append(part)
        return used, paths

    def read_by(self, test, support):
        """Files changed since the base that ``test`` or the test code it uses can read."""
        changed = self._changed_files()
        if not changed:
            return []
        used, paths = self._used(test, support)
        found = set(self._snapshots(test, changed))
        for path, parts in paths.items():
            files = self._matches(path, changed)
            if files and any(ARG in p for p in path[2]):
                words, wide = self._strings_for(parts, used, test, path[1] == LOOSE and all(p in (ANY, ARG) for p in path[2]))
                files = [f for f in files if self._mentioned(f, path, words, wide)]
            found.update(files)
        return sorted(found)

    @staticmethod
    def _strings_for(parts, used, test, nothing):
        """Strings in the test, in the code that leads to these parts, and in what that code names.

        When nothing else is known about the path, only strings count that look like a file name or a path.
        """
        callers, wanted = set(parts), {}
        while True:
            for part in callers:
                wanted.setdefault(part.home, set()).add(part.name)
            anywhere = {name for names in wanted.values() for name in names} - {None}
            more = {p for p in used if p not in callers and (p.outside & anywhere or p.names & wanted.get(p.home, set()))}
            if not more:
                break
            callers |= more
        helpers = [p for p in callers if p.home != test]
        named, homes = {n for p in helpers for n in p.outside}, {p.home for p in helpers}
        chosen = [p for p in used if p in callers or p.home == test or (p.name is None and p.home in homes) or p.name in named
                  or (p.always and str(p.home).endswith("conftest.py"))]
        words, wide = ({w for p in chosen for w in getattr(p, kind) if not nothing or "." in w or "/" in w} for kind in ("words", "wide"))
        return words, re.compile("(?:%s)\\Z" % "|".join(sorted({_regex(w, "[^/]*") for w in wide})), re.S) if wide else None

    def _matches(self, path, changed):
        if path not in self._hits:
            last, pattern = path[2][-1], _pattern(*path)
            wide = last in _PLAIN_FOLDERS or last == ANY
            self._hits[path] = [f for f in changed if pattern.match(f.lower()) and not (wide and CODE.search(f)) and not (
                f in self.index.ignored and (ANY in last or ARG in last) and not prov.is_test_data(f))]
        return self._hits[path]

    @staticmethod
    def _mentioned(rel, path, words, wide):
        """Whether these strings can spell out the argument that turns the path into this file."""
        exact, base, parts = path
        segments, last = rel.lower().split("/"), parts[-1]
        size, at = len(segments), next(i for i, p in enumerate(parts) if ARG in p)
        if parts[at] != ARG and at < len(parts) - 1:
            return True  # a folder name with an argument inside it
        known = next(i for i, p in enumerate(parts) if ANY in p or ARG in p) if base == ROOT else 0
        nothing = base == LOOSE and all(p in (ANY, ARG) for p in parts)  # then a path starts at the repository root
        # The argument begins right after the known folders, unless something unknown comes before it.
        starts = {known} if base == ROOT and known == at else set(range(known, size))
        names = [segments[-1]]
        if ARG in last and last != ARG:  # what the argument was before the code added an ending or a prefix
            before, after = last.split(ARG, 1)
            match = re.match("%s(.+?)%s\\Z" % (_regex(before), _regex(after)), segments[-1], re.S)
            names = ([match.group(1)] if match else []) + ([segments[-1].split(".")[0]] if ANY in after or ARG in after else [])
        for name in names:
            spelled, reached = segments[:-1] + [name], set()
            for start in range(size):
                for end in range(start + 1, size + 1) if start in starts or start in reached else ():
                    text = "/".join(spelled[start:end])
                    if (not nothing or start == 0 or end == size) and (text in words or (wide and wide.match(text))):
                        reached.add(end)
            if ARG in last and size in reached:
                return True
            if (not exact or at < len(parts) - 1) and any(e < size and segments[e - 1] not in _PLAIN_FOLDERS for e in reached):
                return True
        return False

    @staticmethod
    def _snapshots(test, changed):
        """Files a snapshot library reads without the test naming them."""
        folder, _, name = test.lower().rpartition("/")
        stem = name.split(".")[0]
        for rel in changed:
            lower = rel.lower()
            if (not folder or lower.startswith(folder + "/")) and (
                    stem in lower.split("/")[:-1] or (_SNAPSHOT.search(lower) and (stem in lower.rsplit("/", 1)[-1] or "cassettes/" in lower))):
                yield rel
