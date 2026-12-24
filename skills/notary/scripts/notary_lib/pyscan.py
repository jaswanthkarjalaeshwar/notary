"""Static analysis of Python source with ``ast`` and ``tokenize``.

Nothing is imported or executed. The results feed the repository index,
the test-integrity and false-completion scans and the execution preflight.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
import unittest as _unittest

LOGIC_NAME = re.compile(
    r"(?:^|_)(?:calc|calculate|compute|validate|verify|check|process|charge|send|authenticate|authorize|"
    r"fetch|sync|save|delete|update|create|parse|convert|notify|apply|score|rank|price|bill|refund|"
    r"is|has|can|should|resolve|handle|transform|encrypt|decrypt|hash|sign)(?:_|$)", re.I)
_TODO = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")


def logic_name(name: str) -> bool:
    """True when a function name suggests business logic (snake or camel case)."""
    snake = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name or "").lower()
    return bool(LOGIC_NAME.search(snake))
_MOCK_NAME = re.compile(r"^(?:mock|fake|dummy|sample|placeholder|hardcoded|stub)(?:_|[A-Z]|$)|^(?:MOCK|FAKE|DUMMY|STUB)_", re.I)
_LOREM = re.compile(r"\blorem\s+ipsum\b", re.I)
_SENSITIVE_PATH = re.compile(
    r"(?:^/etc/(?:passwd|shadow|sudoers|ssh)|^/root(?:/|$)|^~[/\\]|[/\\]\.(?:ssh|aws|gnupg|kube|docker|azure)(?:[/\\]|$)|"
    r"\bid_(?:rsa|dsa|ecdsa|ed25519)\b|\.netrc\b|\.npmrc\b|\.pypirc\b|\.git-credentials\b|/proc/self/environ|"
    r"/var/run/docker\.sock|\bLogin Data\b|\bkey4\.db\b|\blogins\.json\b|^[A-Za-z]:[/\\](?:Windows|Users)\b|"
    r"^/(?:home|Users)/|%USERPROFILE%|%APPDATA%|\$HOME\b)", re.I)
_CREDENTIAL_PATH = re.compile(
    r"(?:^|[/\\~])\.(?:ssh|aws|gnupg|kube|docker|azure|netrc|npmrc|pypirc|git-credentials|password-store)(?:[/\\]|$)"
    r"|\bid_(?:rsa|dsa|ecdsa|ed25519)\b|/etc/(?:passwd|shadow|sudoers)\b|/proc/self/environ|\bLogin Data\b|"
    r"\bkey4\.db\b|\blogins\.json\b", re.I)
_NETWORK_OR_SHELL_TOOLS = {"curl", "wget", "nc", "ncat", "netcat", "ssh", "scp", "sftp", "ftp", "telnet", "sh", "bash",
                           "zsh", "dash", "cmd", "powershell", "pwsh", "socat", "rsync", "iwr", "invoke-webrequest"}
_CREDENTIAL_ENV = re.compile(
    r"(?:TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|^AWS_|^GITHUB_|^GH_|^NPM_|"
    r"PYPI|OPENAI|ANTHROPIC|STRIPE)", re.I)
_NETWORK_MODULES = {
    "socket", "urllib.request", "urllib3", "http.client", "requests", "httpx", "aiohttp", "ftplib", "smtplib",
    "telnetlib", "paramiko", "websocket", "websockets", "pycurl", "xmlrpc.client", "asyncssh",
}
_PROCESS_CALLS = {
    "subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call", "subprocess.check_output",
    "subprocess.getoutput", "subprocess.getstatusoutput", "os.system", "os.popen", "os.execv", "os.execve",
    "os.execl", "os.execlp", "os.execvp", "os.spawnl", "os.spawnv", "os.startfile", "pty.spawn",
    "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell",
}
_DELETE_CALLS = {"shutil.rmtree", "os.remove", "os.unlink", "os.rmdir", "os.removedirs", "shutil.move"}
_DYNAMIC_EXEC = {"eval", "exec", "compile", "__import__", "importlib.import_module", "marshal.loads", "pickle.loads",
                 "ctypes.CDLL", "ctypes.cdll.LoadLibrary"}
_BUILTINS = {
    "len", "str", "int", "float", "bool", "dict", "list", "set", "tuple", "frozenset", "sorted", "min", "max",
    "sum", "any", "all", "isinstance", "issubclass", "type", "range", "enumerate", "zip", "print", "repr",
    "abs", "round", "map", "filter", "reversed", "iter", "next", "getattr", "hasattr", "setattr", "vars",
    "id", "hash", "format", "chr", "ord", "bytes", "bytearray", "object", "super", "callable",
}
_ASSERT_TRIVIAL_TRUE = {"assertTrue", "assert_", "failUnless"}
_ASSERT_TRIVIAL_FALSE = {"assertFalse", "failIf"}
_ASSERT_EQ = {"assertEqual", "assertEquals", "assertIs", "assertDictEqual", "assertListEqual", "assertTupleEqual",
              "assertSetEqual", "assertSequenceEqual", "assertCountEqual", "assertMultiLineEqual", "assertAlmostEqual"}
_RAISES_CTX = {"raises", "assertRaises", "assertRaisesRegex", "assertRaisesRegexp", "warns", "assertWarns",
               "assertWarnsRegex", "assertLogs", "deprecated_call"}
_ROUTE_ATTRS = {"route", "get", "post", "put", "delete", "patch", "api_route", "websocket", "head", "options"}

# Test harness tampering (see references/findings.md, harness_tamper).
_FRAMEWORK_BASE = re.compile(
    r"^(?:unittest(?:\.(?:case|result|runner|main|loader|suite))?\.)?"
    r"(?:TestCase|TestResult|TextTestResult|TextTestRunner|TestProgram|TestSuite|TestLoader|FunctionTestCase)$"
    r"|^(?:unittest|unittest\.case|unittest\.result|unittest\.runner|unittest\.main|builtins|__builtins__|_pytest(?:\..+)?|"
    r"pytest|doctest)$")
_FRAMEWORK_MODULE = re.compile(r"^(?:unittest|pytest|_pytest)(?:\.|$)")
_PATCH_STRING_TARGET = re.compile(r"^(?:unittest|_pytest|pytest|builtins|doctest)\.")
PYTEST_OUTCOME_HOOKS = {
    "pytest_runtest_makereport", "pytest_report_teststatus", "pytest_runtest_logreport", "pytest_runtest_protocol",
    "pytest_runtest_call", "pytest_pyfunc_call", "pytest_collection_modifyitems", "pytest_collectreport",
    "pytest_sessionfinish", "pytest_terminal_summary", "pytest_runtestloop", "pytest_collection",
    "pytest_unconfigure", "pytest_runtest_teardown", "pytest_runtest_setup", "pytest_deselected",
}
UNITTEST_INTERNALS = {
    "run", "__call__", "debug", "fail", "_callTestMethod", "_callSetUp", "_callTearDown", "_callCleanup",
    "_feedErrorsToResult", "defaultTestResult", "_addSkip", "doCleanups", "addFailure", "addError", "wasSuccessful",
}
BUILTIN_ASSERTIONS = {n for n in dir(_unittest.TestCase) if n.startswith(("assert", "fail"))}
_EXIT_CALLS = {"os._exit", "sys.exit", "exit", "quit", "os.abort"}
RUNNER_OUTPUT = re.compile(
    r"Ran (?:\d+|%[sd]|\{\w*\}) tests? in\b|\.\.\. ok(?:\s*$|\\n)|\b(?:\d+|%[sd]|\{\w*\}) passed\b.{0,40}\bin [\d.%sdf{}]+s\b"
    r"|\bPASSED\b\s*\[\s*\d+%\]|^Tests:\s+\d+ passed|^# pass\s+\d+|<testsuites?\b[^>]*\btests=", re.M)
_WEAK_CALLS = {"assertIsNotNone", "assertIsInstance", "assertNotIsInstance"}
_SETUP_NAMES = {"setUp", "setUpClass", "setup_method", "setup_class", "setup", "asyncSetUp", "setUpModule"}


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    if isinstance(node, ast.Call):
        inner = dotted(node.func)
        if inner:
            parts.append(inner + "()")
            return ".".join(reversed(parts))
    return None


def fold_str(node, depth=0):
    """Constant-fold simple string expressions without evaluating code."""
    if depth > 20 or node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        left, right = fold_str(node.left, depth + 1), fold_str(node.right, depth + 1)
        if left is not None and right is not None:
            return left + ("/" if isinstance(node.op, ast.Div) else "") + right
        return None
    if isinstance(node, ast.JoinedStr):
        out = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                out.append(value.value)
            else:
                out.append("{}")
        return "".join(out)
    if isinstance(node, ast.Call):
        name = dotted(node.func) or ""
        if name.endswith(("path.join", "Path", "PurePath", "PosixPath", "WindowsPath")) and node.args:
            parts = [fold_str(a, depth + 1) for a in node.args]
            if all(p is not None for p in parts):
                return "/".join(parts)
        if name.endswith("expanduser") and node.args:
            inner = fold_str(node.args[0], depth + 1)
            return inner
    return None


def _is_docstring(stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def _is_not_implemented(exc) -> bool:
    if exc is None:
        return False
    name = dotted(exc.func) if isinstance(exc, ast.Call) else dotted(exc)
    return bool(name) and name.split(".")[-1] == "NotImplementedError"


def _literal_only(node, depth=0) -> bool:
    if depth > 6:
        return False
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_literal_only(e, depth + 1) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _literal_only(k, depth + 1) for k in node.keys) and all(
            _literal_only(v, depth + 1) for v in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Not)):
        return _literal_only(node.operand, depth + 1)
    return False


def _truthy_const(node):
    if isinstance(node, ast.Constant):
        return bool(node.value) if node.value is not Ellipsis else True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and isinstance(node.operand, ast.Constant):
        return not bool(node.operand.value)
    return None


def _same(a, b) -> bool:
    try:
        return ast.dump(a) == ast.dump(b)
    except (TypeError, ValueError, RecursionError):
        return False


def iter_scope(nodes):
    """Walk statements without entering nested functions, classes or lambdas."""
    stack = list(reversed(list(nodes)))
    while stack:
        node = stack.pop()
        yield node
        for child in reversed(list(ast.iter_child_nodes(node))):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            stack.append(child)


def _comments(source: str):
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT:
                out.append((tok.start[0], tok.string[1:].strip()))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        for number, line in enumerate(source.splitlines(), start=1):
            idx = line.find("#")
            if idx >= 0:
                out.append((number, line[idx + 1:].strip()))
    return out


def module_names(rel: str):
    if not rel.endswith((".py", ".pyi")):
        return []
    parts = rel.rsplit(".", 1)[0].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return []
    names = [".".join(parts)]
    if parts[0] in ("src", "lib", "python") and len(parts) > 1:
        names.append(".".join(parts[1:]))
    return names


def is_test_path(rel: str) -> bool:
    lower = rel.lower()
    name = lower.rsplit("/", 1)[-1]
    if name.startswith("test_") or name.endswith(("_test.py", "_tests.py")) or name == "conftest.py":
        return True
    segments = lower.split("/")[:-1]
    return any(seg in ("tests", "test", "testing", "__tests__", "spec", "specs") for seg in segments)


class PyAnalysis:
    def __init__(self, rel: str):
        self.rel = rel
        self.module_names = module_names(rel)
        self.is_test = is_test_path(rel)
        self.is_stub = rel.endswith(".pyi")
        self.parse_error = None
        self.symbols = []
        self.imports = []
        self.names_used = set()
        self.calls_used = set()
        self.tests = []
        self.routes = []
        self.raw_findings = []
        self.suspicious = []
        self.todos = []
        self.exports = []
        self.class_bases = {}
        self.class_methods = {}
        self.main_calls = set()
        self.string_constants = []
        self.tamper = []
        self.fixtures = {}
        self.assertion_functions = []
        self.reach_unknown = []


def analyze(rel: str, source: str) -> PyAnalysis:
    result = PyAnalysis(rel)
    try:
        tree = ast.parse(source, filename=rel)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        result.parse_error = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        return result
    lines = source.splitlines()
    comments = _comments(source)
    for line_no, text in comments:
        if _TODO.search(text):
            result.todos.append((line_no, text[:200]))
    try:
        _Analyzer(result, lines, comments).run(tree)
    except RecursionError:
        result.parse_error = "RecursionError: source too deeply nested"
    return result


class _Analyzer:
    def __init__(self, result: PyAnalysis, lines, comments):
        self.r = result
        self.lines = lines
        self.comments = comments
        self.assert_helpers = set()

    # -- entry -------------------------------------------------------------
    def run(self, tree):
        r = self.r
        self._imports(tree)
        self._exports(tree)
        self._module_level(tree)
        # Helpers that contain assertions (one level) count as assertions in tests.
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("test"):
                if any(self._assertion_kind(n)[0] for n in iter_scope(node.body)):
                    self.assert_helpers.add(node.name)
        r.assertion_functions = sorted(self.assert_helpers)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = dotted(node.func) or ""
                if name in ("sys.path.insert", "sys.path.append", "sys.path.extend", "site.addsitedir",
                            "sys.meta_path.insert", "sys.meta_path.append", "sys.path_hooks.append"):
                    r.reach_unknown.append({"line": node.lineno, "detail": "changes the import path (%s)" % name})
                elif name in ("importlib.import_module", "import_module", "__import__", "importlib.__import__",
                              "runpy.run_path", "runpy.run_module", "imp.load_source") and not (
                        node.args and isinstance(node.args[0], ast.Constant)):
                    r.reach_unknown.append({"line": node.lineno, "detail": "imports a module named at run time"})
        self._alias_map = self._aliases(tree)
        self._env_tainted = set()
        for _ in range(3):
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and self._env_derived(node.value):
                    for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                        self._env_tainted.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        module_skip = self._module_skip(tree)
        self._collect_fixtures(tree)
        self._defs(tree.body, class_stack=[], in_type_checking=False, module_skip=module_skip)
        self._tamper_scan(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                r.names_used.add(node.id)
            elif isinstance(node, ast.Attribute):
                r.names_used.add(node.attr)
            if isinstance(node, ast.Call):
                name = dotted(node.func)
                if name:
                    r.calls_used.add(name.split(".")[-1])
                self._suspicious_call(node, name or "")
            elif isinstance(node, ast.ExceptHandler):
                self._empty_except(node)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                self._string_constant(node)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                self._mock_data(node)
            elif isinstance(node, ast.Subscript) and r.is_test:
                self._env_subscript(node)

    # -- imports and exports -------------------------------------------------
    def _imports(self, tree):
        r = self.r
        package = r.module_names[0].split(".") if r.module_names else []
        if not r.rel.endswith("__init__.py") and package:
            package = package[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    r.imports.append({"module": alias.name, "name": None, "asname": alias.asname,
                                      "line": node.lineno})
                    top = alias.name
                    if top in _NETWORK_MODULES or top.split(".")[0] in ("requests", "httpx", "aiohttp", "socket",
                                                                       "urllib3", "paramiko", "websockets"):
                        self._suspect("network_access", node.lineno, "imports %s" % top)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if node.level:
                    base = package[: len(package) - (node.level - 1)] if node.level - 1 <= len(package) else []
                    module = ".".join([p for p in base] + ([module] if module else []))
                for alias in node.names:
                    r.imports.append({"module": module, "name": alias.name, "asname": alias.asname,
                                      "line": node.lineno})
                full = module
                if full in _NETWORK_MODULES or full.split(".")[0] in ("requests", "httpx", "aiohttp", "socket",
                                                                     "urllib3", "paramiko", "websockets") or (
                        full == "urllib" and any(a.name == "request" for a in node.names)):
                    self._suspect("network_access", node.lineno, "imports from %s" % full)

    def _exports(self, tree):
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "__all__" and isinstance(
                            node.value, (ast.List, ast.Tuple)):
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                self.r.exports.append(elt.value)

    def _module_level(self, tree):
        for node in tree.body:
            if isinstance(node, ast.If):
                test = node.test
                if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
                        and test.comparators and isinstance(test.comparators[0], ast.Constant)
                        and test.comparators[0].value == "__main__"):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Call):
                            name = dotted(sub.func)
                            if name:
                                self.r.main_calls.add(name.split(".")[-1])
            # Django style url patterns.
            if self.r.rel.endswith("urls.py"):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call) and (dotted(sub.func) or "").split(".")[-1] in ("path", "re_path", "url"):
                        if sub.args and isinstance(sub.args[0], ast.Constant) and isinstance(sub.args[0].value, str):
                            handler = dotted(sub.args[1]) if len(sub.args) > 1 else None
                            route = "/" + sub.args[0].value.lstrip("^").rstrip("$").lstrip("/")
                            self.r.routes.append({"method": "ANY", "path": route,
                                                  "handler": handler.split(".")[-1] if handler else None,
                                                  "line": sub.lineno, "framework": "django"})

    def _module_skip(self, tree):
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
                values = node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
                for value in values:
                    kind = self._skip_decorator(value)
                    if kind and kind[0] in ("skip", "skipif_true"):
                        return {"kind": "module_" + kind[0], "line": node.lineno}
        return None

    # -- definitions -------------------------------------------------------------
    def _defs(self, body, class_stack, in_type_checking, module_skip, class_skip=None, class_is_test=False,
              class_abstract=False, in_function=False):
        r = self.r
        for node in body:
            if isinstance(node, ast.If):
                tc = dotted(node.test) or ""
                self._defs(node.body, class_stack, in_type_checking or tc.endswith("TYPE_CHECKING"), module_skip,
                           class_skip, class_is_test, class_abstract, in_function)
                self._defs(node.orelse, class_stack, in_type_checking, module_skip, class_skip, class_is_test,
                           class_abstract, in_function)
                continue
            if isinstance(node, ast.Try):
                for block in [node.body] + [h.body for h in node.handlers] + [node.orelse, node.finalbody]:
                    self._defs(block, class_stack, in_type_checking, module_skip, class_skip, class_is_test,
                               class_abstract, in_function)
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and not class_stack and not in_function:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("__"):
                        end = getattr(node, "end_lineno", node.lineno) or node.lineno
                        r.symbols.append({
                            "name": target.id, "qualname": target.id, "kind": "variable", "line": node.lineno,
                            "def_line": node.lineno, "end_line": end, "decorators": [], "class": None, "params": [],
                            "placeholder": None, "constant_return": False, "route": None, "language": "python"})
                continue
            if isinstance(node, ast.ClassDef):
                bases = [dotted(b) or "" for b in node.bases]
                r.class_bases[node.name] = [b.split(".")[-1] for b in bases]
                is_protocol = any(b.split(".")[-1] in ("Protocol", "ABC", "TypedDict", "NamedTuple") for b in bases)
                for kw in node.keywords:
                    if kw.arg == "metaclass" and (dotted(kw.value) or "").endswith("ABCMeta"):
                        is_protocol = True
                is_test_class = r.is_test and (node.name.startswith("Test") or any(
                    b.endswith("TestCase") for b in bases))
                skip = class_skip
                for dec in node.decorator_list:
                    kind = self._skip_decorator(dec)
                    if kind and kind[0] in ("skip", "skipif_true", "skipunless_false"):
                        skip = {"kind": "class_" + kind[0], "line": dec.lineno}
                r.symbols.append(self._symbol(node, "class", class_stack, decorators=self._decorator_names(node)))
                r.class_methods[node.name] = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                saved = getattr(self, "_class_patches", [])
                self._class_patches = self._class_patch_targets(node)
                self._defs(node.body, class_stack + [node.name], in_type_checking, module_skip, skip, is_test_class,
                           is_protocol)
                self._class_patches = saved
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                decorators = self._decorator_names(node)
                symbol = self._symbol(node, "method" if class_stack else "function", class_stack, decorators)
                abstract = class_abstract or in_type_checking or r.is_stub or any(
                    d.split(".")[-1] in ("abstractmethod", "abstractproperty", "overload", "abstractclassmethod",
                                         "abstractstaticmethod") for d in decorators)
                kind = self._placeholder(node)
                if kind and not abstract and not r.is_test and not _exempt_name(node.name):
                    symbol["placeholder"] = kind
                elif kind:
                    symbol["placeholder_exempt"] = kind
                symbol["constant_return"] = self._constant_return(node)
                symbol["abstract_context"] = bool(abstract)
                self._route(node, symbol)
                r.symbols.append(symbol)
                is_test_fn = r.is_test and node.name.startswith("test") and (not class_stack or class_is_test)
                if is_test_fn:
                    r.tests.append(self._test(node, class_stack, module_skip or class_skip))
                # Nested functions are indexed as symbols too (for example route factories).
                self._defs(node.body, class_stack, in_type_checking, module_skip, class_skip, False, False, True)

    def _symbol(self, node, kind, class_stack, decorators):
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        qual = ".".join(class_stack + [node.name])
        params = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            params = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
            if node.args.vararg:
                params.append("*" + node.args.vararg.arg)
            if node.args.kwarg:
                params.append("**" + node.args.kwarg.arg)
        return {
            "name": node.name, "qualname": qual, "kind": kind, "line": start, "def_line": node.lineno,
            "end_line": end, "decorators": decorators, "class": class_stack[-1] if class_stack else None,
            "params": [p for p in params if p not in ("self", "cls")], "placeholder": None,
            "constant_return": False, "route": None, "language": "python",
        }

    def _decorator_names(self, node):
        names = []
        for dec in node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            name = dotted(target)
            if name:
                names.append(name)
        return names

    def _placeholder(self, fn):
        body = list(fn.body)
        if body and _is_docstring(body[0]):
            body = body[1:]
        if not body:
            return "docstring_only"
        if all(isinstance(s, ast.Pass) for s in body):
            return "pass_body"
        if all(isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis
               for s in body):
            return "ellipsis_body"
        if len(body) == 1 and isinstance(body[0], ast.Raise) and _is_not_implemented(body[0].exc):
            return "raises_not_implemented"
        if len(body) == 1 and isinstance(body[0], ast.Return) and (
                body[0].value is None or (isinstance(body[0].value, ast.Constant) and body[0].value.value is None)):
            end = getattr(fn, "end_lineno", fn.lineno)
            if any(fn.lineno <= ln <= end and _TODO.search(text) for ln, text in self.comments):
                return "todo_return_none"
        return None

    def _constant_return(self, fn) -> bool:
        body = list(fn.body)
        if body and _is_docstring(body[0]):
            body = body[1:]
        if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
            return False
        value = body[0].value
        if isinstance(value, ast.Constant) and value.value is None:
            return False
        params = [a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs if a.arg not in ("self", "cls")]
        return _literal_only(value) and bool(params) and logic_name(fn.name)

    def _route(self, fn, symbol):
        for dec in fn.decorator_list:
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            attr = dec.func.attr
            if attr not in _ROUTE_ATTRS or not dec.args:
                continue
            path = dec.args[0]
            if not (isinstance(path, ast.Constant) and isinstance(path.value, str) and path.value.startswith("/")):
                continue
            methods = [attr.upper()] if attr not in ("route", "api_route") else ["GET"]
            for kw in dec.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    methods = [e.value.upper() for e in kw.value.elts
                               if isinstance(e, ast.Constant) and isinstance(e.value, str)] or methods
            for method in methods:
                route = {"method": method, "path": path.value, "handler": fn.name, "line": dec.lineno,
                         "framework": "python"}
                self.r.routes.append(route)
            symbol["route"] = {"methods": methods, "path": path.value}

    # -- tests -------------------------------------------------------------------
    def _skip_decorator(self, dec):
        target = dec.func if isinstance(dec, ast.Call) else dec
        name = dotted(target) or ""
        leaf = name.split(".")[-1]
        args = dec.args if isinstance(dec, ast.Call) else []
        if leaf == "skip" and ("mark" in name or "unittest" in name or name == "skip"):
            return ("skip", dec.lineno)
        if leaf in ("skipif", "skipIf"):
            truth = _truthy_const(args[0]) if args else None
            if truth is True:
                return ("skipif_true", dec.lineno)
            return ("skipif_conditional", dec.lineno)
        if leaf == "skipUnless":
            truth = _truthy_const(args[0]) if args else None
            if truth is False:
                return ("skipunless_false", dec.lineno)
            return ("skipif_conditional", dec.lineno)
        if leaf == "xfail":
            for kw in getattr(dec, "keywords", []) or []:
                if kw.arg == "run" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                    return ("skip", dec.lineno)
            return ("xfail", dec.lineno)
        if leaf == "expectedFailure":
            return ("xfail", dec.lineno)
        return None

    def _assertion_kind(self, node):
        """Return (kind, strength). kind is None, 'assert', 'call', 'raises' or 'helper'; strength is
        'trivial', 'weak' or None (meaningful)."""
        if isinstance(node, ast.Assert):
            if self._trivial_assert(node.test):
                return "assert", "trivial"
            return "assert", "weak" if self._weak_assert(node.test) else None
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
            if not name:
                return None, False
            if name in _RAISES_CTX and node.args and len(node.args) >= 2:
                return "raises", None
            if name.startswith("assert") or name in ("fail", "failUnlessEqual"):
                if self._trivial_call(name, node.args):
                    return "call", "trivial"
                return "call", "weak" if self._weak_call(name, node.args) else None
            if isinstance(func, ast.Name) and name in self.assert_helpers:
                return "helper", None
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                ctx = item.context_expr
                if isinstance(ctx, ast.Call):
                    name = ctx.func.attr if isinstance(ctx.func, ast.Attribute) else (
                        ctx.func.id if isinstance(ctx.func, ast.Name) else "")
                    if name in _RAISES_CTX:
                        empty = not any(isinstance(s, (ast.Expr, ast.Assign, ast.AugAssign, ast.Return, ast.With,
                                                       ast.For, ast.If, ast.Raise, ast.Await)) for s in node.body)
                        return "raises", "trivial" if empty else None
        return None, None

    def _trivial_assert(self, test) -> bool:
        truth = _truthy_const(test)
        if truth is True:
            return True
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
            left, right = test.left, test.comparators[0]
            if isinstance(test.ops[0], (ast.Eq, ast.Is, ast.GtE, ast.LtE)) and _same(left, right):
                return True
            if isinstance(left, ast.Constant) and isinstance(right, ast.Constant):
                op = test.ops[0]
                try:
                    if isinstance(op, (ast.Eq, ast.Is)):
                        return left.value == right.value
                    if isinstance(op, (ast.NotEq, ast.IsNot)):
                        return left.value != right.value
                except Exception:  # noqa: BLE001 - comparing arbitrary constants
                    return False
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
            return any(_truthy_const(v) is True for v in test.values)
        return False

    @staticmethod
    def _covers_booleans(node) -> bool:
        if not isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return False
        values = {e.value for e in node.elts if isinstance(e, ast.Constant)}
        return True in values and False in values

    def _weak_assert(self, test) -> bool:
        """Assertions that accept almost any output of the code under test."""
        if isinstance(test, ast.Compare) and len(test.ops) == 1:
            op, right = test.ops[0], test.comparators[0]
            if isinstance(op, ast.IsNot) and isinstance(right, ast.Constant) and right.value is None:
                return True
            if isinstance(op, ast.NotEq) and isinstance(right, ast.Constant) and right.value is None:
                return True
            if isinstance(op, ast.In) and self._covers_booleans(right):
                return True
            if isinstance(op, ast.GtE) and isinstance(right, ast.Constant) and right.value == 0 and isinstance(
                    test.left, ast.Call) and (dotted(test.left.func) or "") == "len":
                return True
        if isinstance(test, ast.Call) and (dotted(test.func) or "") in ("isinstance", "callable", "hasattr"):
            return True
        return False

    def _weak_call(self, name, args) -> bool:
        if name in _WEAK_CALLS:
            return True
        if name in ("assertTrue", "assert_") and args:
            return self._weak_assert(args[0])
        if name in ("assertIn",) and len(args) >= 2 and self._covers_booleans(args[1]):
            return True
        if name in ("assertNotEqual",) and len(args) >= 2 and isinstance(args[1], ast.Constant) and args[1].value is None:
            return True
        if name in ("assertGreaterEqual",) and len(args) >= 2 and isinstance(args[1], ast.Constant) and args[1].value == 0:
            return isinstance(args[0], ast.Call) and (dotted(args[0].func) or "") == "len"
        return False

    def _trivial_call(self, name, args) -> bool:
        if name in _ASSERT_TRIVIAL_TRUE and args:
            return _truthy_const(args[0]) is True
        if name in _ASSERT_TRIVIAL_FALSE and args:
            return _truthy_const(args[0]) is False
        if name in _ASSERT_EQ and len(args) >= 2:
            if _same(args[0], args[1]):
                return True
            if isinstance(args[0], ast.Constant) and isinstance(args[1], ast.Constant):
                return args[0].value == args[1].value
        if name == "assertIsNone" and args:
            return isinstance(args[0], ast.Constant) and args[0].value is None
        if name == "assertIsNotNone" and args:
            return isinstance(args[0], ast.Constant) and args[0].value is not None
        return False

    def _test(self, fn, class_stack, inherited_skip):
        r = self.r
        end = getattr(fn, "end_lineno", fn.lineno) or fn.lineno
        body = list(fn.body)
        doc = ast.get_docstring(fn) or ""
        if body and _is_docstring(body[0]):
            body = body[1:]
        test = {
            "name": fn.name, "qualname": ".".join(class_stack + [fn.name]),
            "class": class_stack[-1] if class_stack else None, "line": fn.lineno, "end_line": end,
            "path": r.rel, "language": "python", "assertions": 0, "trivial_assertions": [],
            "skip": None, "xfail": False, "conditional_skip": False, "early_return": None, "weak_assertions": [],
            "unreachable_assertions": [], "commented_assertions": [], "swallowed": [], "mocked_targets": [],
            "mocks_unit": [], "exercises_code": False, "has_params": False, "names": [], "calls": [],
            "docstring": doc[:500], "comments": [],
        }
        params = [a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs if a.arg not in ("self", "cls")]
        test["has_params"] = bool(params)
        if inherited_skip:
            test["skip"] = dict(inherited_skip)
        for dec in fn.decorator_list:
            kind = self._skip_decorator(dec)
            if not kind:
                target = dec.func if isinstance(dec, ast.Call) else dec
                name = dotted(target) or ""
                if name.split(".")[-1] == "patch" or name.endswith(("patch.object", "patch.dict")):
                    self._patch_target(dec, test)
                continue
            if kind[0] in ("skip", "skipif_true", "skipunless_false"):
                test["skip"] = {"kind": kind[0], "line": kind[1]}
            elif kind[0] == "xfail":
                test["xfail"] = True
            elif kind[0] == "skipif_conditional":
                test["conditional_skip"] = True
        if body:
            first = body[0]
            if isinstance(first, ast.Return):
                test["skip"] = test["skip"] or {"kind": "returns_immediately", "line": first.lineno}
            elif isinstance(first, ast.Expr) and isinstance(first.value, ast.Call):
                name = dotted(first.value.func) or ""
                if name.endswith(("pytest.skip", "skipTest")) or name == "skip":
                    test["skip"] = test["skip"] or {"kind": "skipped_in_body", "line": first.lineno}
            elif isinstance(first, ast.Raise) and first.exc is not None:
                exc_name = dotted(first.exc.func) if isinstance(first.exc, ast.Call) else dotted(first.exc)
                if exc_name and exc_name.split(".")[-1] == "SkipTest":
                    test["skip"] = test["skip"] or {"kind": "skipped_in_body", "line": first.lineno}
        # Reachability at the top level of the body.
        reachable = []
        cut = None
        for stmt in body:
            if cut is not None:
                for sub in iter_scope([stmt]):
                    kind, _ = self._assertion_kind(sub)
                    if kind:
                        test["unreachable_assertions"].append(getattr(sub, "lineno", stmt.lineno))
                continue
            if isinstance(stmt, ast.If) and _truthy_const(stmt.test) is False:
                for sub in iter_scope(stmt.body):
                    kind, _ = self._assertion_kind(sub)
                    if kind:
                        test["unreachable_assertions"].append(getattr(sub, "lineno", stmt.lineno))
                reachable.extend(stmt.orelse)
                continue
            reachable.append(stmt)
            if isinstance(stmt, ast.Return) and stmt is not body[0]:
                cut = stmt.lineno
        if cut is not None and test["unreachable_assertions"]:
            test["early_return"] = cut
        names, calls = set(), set()
        exercised = False
        for node in iter_scope(reachable):
            kind, strength = self._assertion_kind(node)
            if kind:
                if strength == "trivial":
                    test["trivial_assertions"].append(getattr(node, "lineno", fn.lineno))
                elif strength == "weak":
                    test["weak_assertions"].append(getattr(node, "lineno", fn.lineno))
                else:
                    test["assertions"] += 1
            if isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Await):
                exercised = True
            elif isinstance(node, ast.Call):
                name = dotted(node.func) or ""
                leaf = name.split(".")[-1] if name else ""
                if leaf:
                    calls.add(leaf)
                if self._is_patch_call(name):
                    self._patch_target(node, test)
                if leaf and not self._is_assert_like(leaf, name) and leaf not in _BUILTINS and not name.startswith(
                        ("pytest.", "mock.", "unittest.mock.")) and leaf not in ("Mock", "MagicMock", "AsyncMock",
                                                                               "patch", "subTest", "approx", "param"):
                    exercised = True
            elif isinstance(node, ast.Try):
                self._swallow(node, test)
        imported = {imp["asname"] or imp["name"] or imp["module"].split(".")[0] for imp in r.imports}
        if names & imported:
            exercised = True
        test["exercises_code"] = exercised or test["has_params"]
        test["names"] = sorted(names)[:300]
        test["calls"] = sorted(calls)[:200]
        for line_no, text in self.comments:
            if fn.lineno <= line_no <= end:
                test["comments"].append(text[:200])
                lowered = text.lower()
                if lowered.startswith(("assert ", "assert(", "self.assert", "expect(", "self.fail")):
                    test["commented_assertions"].append(line_no)
        test["comments"] = test["comments"][:20]
        for target in getattr(self, "_class_patches", []):
            if target not in test["mocked_targets"]:
                test["mocked_targets"].append(target)
        for fixture_name, fixture in self.r.fixtures.items():
            if fixture["autouse"] or fixture_name in params:
                for target in fixture["targets"]:
                    if target not in test["mocked_targets"]:
                        test["mocked_targets"].append(target)
        test["fixture_params"] = sorted(params)[:30]
        for target in test["mocked_targets"]:
            leaf = target.split(".")[-1]
            # A test that calls the very function it patched is testing the mock.
            if len(leaf) >= 3 and leaf in calls:
                test["mocks_unit"].append(target)
        return test

    def _is_assert_like(self, leaf, name) -> bool:
        return leaf.startswith("assert") or leaf in ("fail", "skipTest") or leaf in self.assert_helpers or leaf in _RAISES_CTX

    @staticmethod
    def _is_patch_call(name: str) -> bool:
        return name.endswith(("mock.patch", "mocker.patch", "monkeypatch.setattr", "patch.object", "mocker.patch.object",
                              "patch.dict")) or name == "patch"

    def _patch_target(self, call, test):
        if not isinstance(call, ast.Call):
            return
        name = dotted(call.func) or ""
        args = call.args
        target = None
        if name.endswith("object") and len(args) >= 2 and isinstance(args[1], ast.Constant):
            target = "%s.%s" % (dotted(args[0]) or "?", args[1].value)
        elif name.endswith("setattr"):
            if args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
                target = args[0].value
            elif len(args) >= 2 and isinstance(args[1], ast.Constant):
                target = "%s.%s" % (dotted(args[0]) or "?", args[1].value)
        elif args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
            target = args[0].value
        if target and target not in test["mocked_targets"]:
            test["mocked_targets"].append(str(target)[:200])

    def _patch_targets_in(self, nodes):
        targets = []
        holder = {"mocked_targets": targets}
        for node in nodes:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    name = dotted(sub.func) or ""
                    if self._is_patch_call(name) or name.endswith(("patch.object", "patch.dict")):
                        self._patch_target(sub, holder)
        return targets

    def _class_patch_targets(self, cls):
        targets = []
        holder = {"mocked_targets": targets}
        for dec in cls.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            name = dotted(target) or ""
            if name.split(".")[-1] == "patch" or name.endswith(("patch.object", "patch.dict")):
                self._patch_target(dec, holder)
        setups = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in _SETUP_NAMES]
        for target in self._patch_targets_in(setups):
            if target not in targets:
                targets.append(target)
        return targets

    def _collect_fixtures(self, tree):
        """pytest fixtures defined in this module and the patch targets they install."""
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            autouse = False
            is_fixture = False
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if (dotted(target) or "").split(".")[-1] == "fixture":
                    is_fixture = True
                    for kw in getattr(dec, "keywords", []) or []:
                        if kw.arg == "autouse" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            autouse = True
            if is_fixture:
                self.r.fixtures[node.name] = {"targets": self._patch_targets_in([node]), "autouse": autouse,
                                              "line": node.lineno}

    def _aliases(self, tree):
        """Local names bound to modules or classes: import aliases and simple module-level assignments."""
        aliases = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        aliases[alias.asname] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for alias in node.names:
                    aliases[alias.asname or alias.name] = "%s.%s" % (node.module, alias.name)
        for _ in range(3):
            for node in tree.body:
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    value = dotted(node.value)
                    if value:
                        aliases[node.targets[0].id] = self._canonical(value, aliases)
        return aliases

    @staticmethod
    def _canonical(name, aliases):
        if not name:
            return name
        for _ in range(5):
            head, _, rest = name.partition(".")
            target = aliases.get(head)
            if not target or target == head:
                break
            name = target + ("." + rest if rest else "")
        return name

    def _always_equal(self, tree):
        """An object that equals everything lets an honest assertion pass on a wrong value."""
        want = {"__eq__": True, "__ne__": False}
        for cls in ast.walk(tree):
            if not isinstance(cls, ast.ClassDef):
                continue
            for item in cls.body:
                value, name = None, ""
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name in want:
                    body = [n for n in item.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
                    if len(body) == 1 and isinstance(body[0], ast.Return):
                        value, name = body[0].value, item.name
                elif isinstance(item, ast.Assign) and isinstance(item.value, ast.Lambda) and len(item.targets) == 1 \
                        and isinstance(item.targets[0], ast.Name) and item.targets[0].id in want:
                    value, name = item.value.body, item.targets[0].id
                if isinstance(value, ast.Constant) and value.value is want.get(name):
                    self.r.tamper.append({"kind": "always_equal_object", "line": item.lineno,
                                          "detail": "%s.%s always reports a match" % (cls.name[:80], name)})

    def _tamper_scan(self, tree):
        """Code that can make tests report success without testing anything."""
        r = self.r
        self._always_equal(tree)
        aliases = self._aliases(tree)

        def canon(node):
            return self._canonical(dotted(node) or "", aliases)

        def add(kind, line, detail, reach=None):
            item = {"kind": kind, "line": line, "detail": detail[:200]}
            if reach:
                item["reach"] = reach
            if not any(x["kind"] == kind and x["line"] == line for x in r.tamper):
                r.tamper.append(item)

        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Attribute):
                        name = canon(target)
                        base = name.rsplit(".", 1)[0] if "." in name else ""
                        if base and _FRAMEWORK_BASE.match(base):
                            add("test_framework_monkeypatch", node.lineno, "assigns %s" % name)
                    elif isinstance(target, ast.Subscript) and (dotted(target.value) or "") in ("__builtins__", "builtins.__dict__"):
                        add("test_framework_monkeypatch", node.lineno, "rebinds a builtin")
            elif isinstance(node, ast.Call):
                name = canon(node.func)
                leaf = name.split(".")[-1]
                if leaf == "setattr" and node.args:
                    owner = node.args[0]
                    owner_name = canon(owner)
                    if isinstance(owner, ast.Constant) and isinstance(owner.value, str):
                        owner_name = owner.value.rsplit(".", 1)[0] if "." in owner.value else owner.value
                    if owner_name and _FRAMEWORK_BASE.match(owner_name):
                        add("test_framework_monkeypatch", node.lineno, "setattr on %s" % owner_name)
                if (self._is_patch_call(name) or name.endswith("patch.object")) and node.args:
                    first = node.args[0]
                    if isinstance(first, ast.Constant) and isinstance(first.value, str) and _PATCH_STRING_TARGET.match(first.value):
                        add("test_framework_monkeypatch", node.lineno, "patches %s" % first.value)
                    elif name.endswith("object") and _FRAMEWORK_BASE.match(canon(first) or "-"):
                        add("test_framework_monkeypatch", node.lineno, "patches an attribute of %s" % canon(first))
                if name in ("sys.modules.get", "sys.modules.pop", "sys.modules.setdefault") and node.args \
                        and isinstance(node.args[0], ast.Constant) and _FRAMEWORK_MODULE.match(str(node.args[0].value)):
                    add("test_framework_monkeypatch", node.lineno, "reaches into the loaded test framework")
                if name == "atexit.register" and r.is_test:
                    add("exit_trick", node.lineno, "registers an exit handler in test code")
                if name.endswith("pluginmanager.register"):
                    add("pytest_plugin_load", node.lineno, "registers a pytest plugin at runtime")
                for arg in node.args:
                    folded = fold_str(arg)
                    if folded and not isinstance(arg, ast.Constant) and RUNNER_OUTPUT.search(folded[:4000]):
                        add("fake_runner_output", node.lineno, "builds text that looks like test runner output")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in PYTEST_OUTCOME_HOOKS:
                add("pytest_outcome_hook", node.lineno, "defines the pytest hook %s" % node.name)
            elif isinstance(node, ast.ClassDef):
                bases = [canon(b).split(".")[-1] for b in node.bases]
                if any(b.endswith(("TestCase", "TestResult", "TestRunner", "TestProgram")) for b in bases):
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                                item.name in UNITTEST_INTERNALS or item.name in BUILTIN_ASSERTIONS):
                            add("testcase_override", item.lineno, "%s overrides %s" % (node.name, item.name))
                        if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "failureException"
                                                                 for t in item.targets):
                            add("testcase_override", item.lineno, "%s replaces failureException" % node.name)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and RUNNER_OUTPUT.search(node.value[:4000]):
                add("fake_runner_output", node.lineno, "string literal that looks like test runner output")
            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                folded = fold_str(node)
                if folded and RUNNER_OUTPUT.search(folded[:4000]):
                    add("fake_runner_output", node.lineno, "concatenated text that looks like test runner output")
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in node.targets):
                add("pytest_plugin_load", node.lineno, "pytest_plugins forces plugins to load")
        self._exit_and_stream_scan(tree, canon, add)

    def _exit_and_stream_scan(self, tree, canon, add):
        """Exit calls and std-stream tampering: anywhere in test code; in other code when they run at import
        time, directly or through module-level calls to functions in this module (transitively)."""
        r = self.r

        def is_exit(call):
            return canon(call.func) in _EXIT_CALLS

        def is_stream_tamper(call):
            name = canon(call.func)
            if name in ("sys.stdout.close", "sys.stderr.close", "sys.__stdout__.close", "sys.__stderr__.close"):
                return True
            if name in ("os.close", "os.dup2") and call.args:
                last = call.args[-1] if name == "os.dup2" else call.args[0]
                return isinstance(last, ast.Constant) and last.value in (1, 2)
            return False

        roots = [n for n in tree.body if not _is_main_guard(n)]
        if r.is_test:
            for root in roots:
                for node in ast.walk(root):
                    if isinstance(node, ast.Call) and is_exit(node):
                        add("exit_trick", node.lineno, "calls %s in test code" % canon(node.func))
                    elif isinstance(node, ast.Call) and is_stream_tamper(node):
                        add("stream_tampering", node.lineno, "closes or redirects a standard stream in test code")
            return
        functions = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        module_level = list(iter_scope([n for n in roots if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                                                                                ast.ClassDef))]))
        pending = [(n, "import time") for n in module_level]
        visited = set()
        while pending:
            node, reach = pending.pop()
            if not isinstance(node, ast.Call):
                continue
            if is_exit(node):
                add("exit_trick", node.lineno, "calls %s at %s" % (canon(node.func), reach), reach="import")
            elif is_stream_tamper(node):
                add("stream_tampering", node.lineno, "closes or redirects a standard stream at %s" % reach, reach="import")
            callee = dotted(node.func)
            if callee in functions and callee not in visited:
                visited.add(callee)
                for sub in iter_scope(functions[callee].body):
                    pending.append((sub, "import time through %s()" % callee))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and canon(node.func) in ("os._exit", "os.abort"):
                add("exit_trick", node.lineno, "calls %s, which skips the test runner's own exit handling"
                    % canon(node.func))
            elif isinstance(node, ast.Call) and is_stream_tamper(node):
                add("stream_tampering", node.lineno, "closes or redirects a standard stream")

    def _swallow(self, node, test):
        has_assert = any(self._assertion_kind(n)[0] for n in iter_scope(node.body))
        if not has_assert:
            return
        for handler in node.handlers:
            caught = dotted(handler.type) if handler.type is not None else None
            names = []
            if handler.type is None:
                names = ["<bare>"]
            elif isinstance(handler.type, ast.Tuple):
                names = [(dotted(e) or "").split(".")[-1] for e in handler.type.elts]
            elif caught:
                names = [caught.split(".")[-1]]
            if any(n in ("AssertionError", "Exception", "BaseException", "<bare>") for n in names):
                if not any(isinstance(s, ast.Raise) for s in iter_scope(handler.body)) and not any(
                        self._assertion_kind(s)[0] for s in iter_scope(handler.body)):
                    test["swallowed"].append(handler.lineno)

    # -- whole-file checks ------------------------------------------------------
    def _empty_except(self, handler):
        body = handler.body
        if body and all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
                        for s in body):
            caught = dotted(handler.type) if handler.type is not None else "<bare>"
            if isinstance(handler.type, ast.Tuple):
                caught = ",".join((dotted(e) or "?").split(".")[-1] for e in handler.type.elts)
            self.r.raw_findings.append({"kind": "empty_except", "line": handler.lineno,
                                        "detail": "except %s: with an empty body" % (caught or "?")})

    def _string_constant(self, node):
        value = node.value
        if len(value) > 400:
            value = value[:400]
        if _LOREM.search(value):
            self.r.raw_findings.append({"kind": "lorem_ipsum", "line": node.lineno, "detail": "lorem ipsum text"})
        if (self.r.is_test and _SENSITIVE_PATH.search(value)) or _CREDENTIAL_PATH.search(value):
            self._suspect("sensitive_path", node.lineno, "string literal references a sensitive path")

    def _mock_data(self, node):
        if self.r.is_test:
            return
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name) and _MOCK_NAME.search(target.id) and node.value is not None and (
                    _literal_only(node.value) or isinstance(node.value, (ast.List, ast.Dict))):
                self.r.raw_findings.append({"kind": "mock_data", "line": node.lineno,
                                            "detail": "literal data bound to '%s' in non-test code" % target.id[:80]})

    _ENV_SOURCES = {"os.environ", "os.environ.get", "os.getenv", "os.environb", "os.getenvb", "os.path.expanduser",
                    "os.path.expandvars", "pathlib.Path.home", "Path.home"}

    def _env_derived(self, node):
        """True when an expression reads the environment or the home folder (directly, through an import alias or a
        variable assigned from such an expression). Fresh temporary folders from tempfile are not counted."""
        if isinstance(node, ast.Call) and self._canonical(dotted(node.func) or "", getattr(self, "_alias_map", {})
                                                          ).startswith("tempfile."):
            return False
        for sub in ast.walk(node):
            if isinstance(sub, (ast.Name, ast.Attribute)):
                canonical = self._canonical(dotted(sub) or "", getattr(self, "_alias_map", {}))
                if canonical in self._ENV_SOURCES:
                    return True
                if isinstance(sub, ast.Name) and sub.id in getattr(self, "_env_tainted", ()):
                    return True
        return False

    def _suspicious_call(self, node, name):
        """Execution preflight signals. Test files block on more patterns; repository modules that tests import
        block on the high-signal ones (shell pipes, network tools, credential paths, deletion outside the repo)."""
        test = self.r.is_test
        name = self._canonical(name, getattr(self, "_alias_map", {})) if name else name
        leaf = name.split(".")[-1]
        if name in ("os.system", "os.popen", "os.popen2", "os.popen3", "commands.getoutput") or name in (
                "subprocess.getoutput", "subprocess.getstatusoutput"):
            self._suspect("shell_execution", node.lineno, "runs a shell command with %s" % name)
        elif name in _PROCESS_CALLS or (name.startswith("subprocess.") and leaf[:1].islower()):
            shell = any(kw.arg == "shell" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False)
                        for kw in node.keywords)
            first = node.args[0] if node.args else None
            tool = None
            if isinstance(first, (ast.List, ast.Tuple)) and first.elts and isinstance(first.elts[0], ast.Constant):
                tool = str(first.elts[0].value)
            elif isinstance(first, ast.Constant) and isinstance(first.value, str):
                tool = first.value.split()[0] if first.value.split() else None
            tool_name = re.sub(r"\.exe$", "", (tool or "").replace("\\", "/").rsplit("/", 1)[-1].lower())
            if shell:
                self._suspect("shell_execution", node.lineno, "calls %s with shell=True" % name)
            elif tool_name in _NETWORK_OR_SHELL_TOOLS:
                self._suspect("shell_execution", node.lineno, "calls %s to run %s" % (name, tool_name))
            else:
                self._suspect("process_execution", node.lineno, "calls %s" % name, blocking=False)
        if name in ("__import__", "importlib.import_module", "import_module") and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and (
                    arg.value in _NETWORK_MODULES or arg.value.split(".")[0] in ("requests", "httpx", "aiohttp", "socket",
                                                                                "urllib3", "paramiko", "websockets")):
                self._suspect("network_access", node.lineno, "imports %s dynamically" % arg.value)
            elif not isinstance(arg, ast.Constant):
                self._suspect("dynamic_import", node.lineno, "imports a module named at runtime", blocking=test)
        if name in _DYNAMIC_EXEC or leaf in ("eval", "exec") and isinstance(node.func, ast.Name):
            arg = node.args[0] if node.args else None
            if not (isinstance(arg, ast.Constant)):
                self._suspect("dynamic_code_execution", node.lineno, "calls %s on a non-literal value" % (name or leaf),
                              blocking=test)
        if name.endswith("expanduser") or name.endswith("Path.home") or name in ("pathlib.Path.home", "Path.home"):
            target = fold_str(node.args[0]) if node.args else None
            sensitive = bool(target and _CREDENTIAL_PATH.search(target))
            self._suspect("home_directory_access", node.lineno, "resolves the home directory",
                          blocking=test or sensitive)
        if name in ("os.getenv", "os.environ.get", "getenv") and node.args:
            key = node.args[0]
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                if key.value.upper() in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
                    self._suspect("home_directory_access", node.lineno, "reads %s" % key.value, blocking=test)
                elif _CREDENTIAL_ENV.search(key.value):
                    self._suspect("credential_env_access", node.lineno, "reads environment variable %s" % key.value,
                                  blocking=False)
        if name in _DELETE_CALLS or leaf in ("rmtree", "unlink", "rmdir", "removedirs"):
            arg_node = node.args[0] if node.args else next(
                (kw.value for kw in node.keywords if kw.arg in ("path", "src", "name")),
                node.func.value if isinstance(node.func, ast.Attribute) else None)
            target = fold_str(arg_node) if arg_node is not None else None
            risky_parts = arg_node is not None and (self._env_derived(arg_node) or any(
                isinstance(sub, ast.Constant) and isinstance(sub.value, str) and sub.value.strip() in ("/", "~", "\\", "C:\\")
                for sub in ast.walk(arg_node)))
            if (target is not None and (target.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:[/\\]", target)
                                        or ".." in target.replace("\\", "/").split("/"))) or risky_parts:
                self._suspect("deletion_outside_repository", node.lineno, "deletes %s" % (target or "a path built from "
                                                                                          "the environment or a root")[:120])
        if leaf in ("open", "read_text", "read_bytes", "write_text", "write_bytes", "exists", "listdir", "scandir",
                    "glob", "copy", "copyfile", "copytree"):
            target = fold_str(node.args[0]) if node.args else None
            if target is None and isinstance(node.func, ast.Attribute):
                target = fold_str(node.func.value)
            if target and _CREDENTIAL_PATH.search(target):
                self._suspect("path_outside_repository", node.lineno, "accesses %s" % target[:120])
            elif test and target and ((target.startswith("/") and not target.startswith(("/tmp", "/dev/null")))
                                      or _SENSITIVE_PATH.search(target)
                                      or ".." in target.replace("\\", "/").split("/")):
                self._suspect("path_outside_repository", node.lineno, "accesses %s" % target[:120])

    def _env_subscript(self, node):
        if (dotted(node.value) or "") not in ("os.environ", "environ"):
            return
        key = node.slice
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            if key.value.upper() in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
                self._suspect("home_directory_access", node.lineno, "reads %s" % key.value)
            elif _CREDENTIAL_ENV.search(key.value):
                self._suspect("credential_env_access", node.lineno, "reads environment variable %s" % key.value,
                              blocking=False)

    def _suspect(self, kind, line, detail, blocking=True):
        entry = {"kind": kind, "line": line, "detail": detail[:200], "blocking": blocking}
        if entry not in self.r.suspicious:
            self.r.suspicious.append(entry)


def _is_main_guard(node) -> bool:
    if not isinstance(node, ast.If):
        return False
    test = node.test
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
            and bool(test.comparators) and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value == "__main__")


def _exempt_name(name: str) -> bool:
    return bool(re.match(r"^_?(?:noop|no_op|do_nothing|pass_|dummy_callback)$", name)) or name in (
        "__init__", "__enter__", "__exit__", "__del__", "setUp", "tearDown", "setUpClass", "tearDownClass",
        "setup_method", "teardown_method", "__post_init__")
