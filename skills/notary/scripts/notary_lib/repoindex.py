"""Repository index: files, symbols, tests, routes, imports and wiring.

Built once per run from static analysis only. Coverage is explicit: when a
budget is hit or files fail to parse, absence checks become inconclusive.
"""

from __future__ import annotations

import json
import posixpath
import re

from . import jsscan, names, pyscan
from .common import sha256_bytes, stable_id
from .fsguard import SKIP_DIRS, RepoFS, is_secret_path
from .provenance import is_harness

PY_EXT = (".py", ".pyi")
DOC_EXT = (".md", ".rst", ".txt", ".adoc", ".markdown")
CONFIG_NAMES = {
    "package.json", "pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml", "makefile", "jenkinsfile",
    ".gitlab-ci.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml", "noxfile.py",
}
_CONFIG_RE = re.compile(r"^(?:jest|vitest|vite|playwright|cypress)\.config\.[cm]?[jt]s$|^\.mocharc\.", re.I)
_JS_RESOLVE_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")


def _strip_json_comments(text: str) -> str:
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _stem(rel):
    return re.sub(r"(?:/__init__)?\.pyi?$", "", rel)


class RepoIndex:
    def __init__(self, fs: RepoFS):
        self.fs = fs
        self.files = []
        self.file_set = set()
        self.py = {}
        self.js = {}
        self.texts = {}
        self.hashes = {}
        self.docs = []
        self.configs = {}
        self.attributes = {}
        self.symbols = []
        self.by_name = {}
        self.tests = []
        self.routes = []
        self.frontend_calls = []
        self.module_map = {}
        self.importers = {}
        self.imports_of = {}
        self.name_files = {}
        self.parse_errors = []
        self.entry_files = set()
        self.aliases = []
        self.package_json = {}
        self.tamper = {}
        self.tracked_listing = False
        self.dependencies = set()
        self._mention_cache = {}
        self.ignored = {}  # files git ignores: {path: (size, time)}
        self.ignored_folders = []  # ignored folders with too many files to look into
        self.hidden = []  # ignored files a run uses anyway; they are indexed like all others
        self.shadowed = {}  # listed module: ignored file that Python loads in its place

    # -- building --------------------------------------------------------------
    def build(self, listed=None, tracked=False, ignored=()):
        fs = self.fs
        self.tracked_listing = bool(tracked)
        rels = fs.filter_listed(listed) if listed is not None else list(fs.walk())
        self.files = sorted(set(rels))
        self.file_set = set(self.files)
        for rel in self.files:
            lower = rel.lower()
            name = lower.rsplit("/", 1)[-1]
            if (lower.endswith(PY_EXT) or lower.endswith(jsscan.JS_EXTENSIONS)) and not _CONFIG_RE.match(name):
                continue
            if lower.endswith(DOC_EXT):
                self.docs.append(rel)
            if name in CONFIG_NAMES or _CONFIG_RE.match(name) or (
                    lower.startswith(".github/workflows/") and lower.endswith((".yml", ".yaml"))) or (
                    lower.startswith(".circleci/") and lower.endswith((".yml", ".yaml"))) or name in (
                    "tsconfig.json", "jsconfig.json"):
                text = fs.read_text(rel)
                if text is not None:
                    self.configs[rel] = text
            if name == ".gitattributes":
                text = fs.read_text(rel)
                if text is not None:
                    self.attributes[rel] = text
        self._aliases()
        dependency_texts = {}
        for rel in self.files:
            name = rel.rsplit("/", 1)[-1].lower()
            if re.match(r"^requirements.*\.(?:txt|in)$", name) or name in ("package.json", "pyproject.toml", "setup.cfg"):
                text = self.configs.get(rel) or fs.read_text(rel)
                if text is not None:
                    dependency_texts[rel] = text
        self.dependencies = names.parse_dependencies(dependency_texts)
        for rel in self.files:
            lower = rel.lower()
            if lower.endswith(PY_EXT):
                self._add_python(rel)
            elif lower.endswith(jsscan.JS_EXTENSIONS) and not lower.endswith(".d.ts"):
                self._add_js(rel)
        if ignored:
            self._add_ignored(ignored)
        self._entries()
        self._link()
        self._conftest_fixtures()
        return self

    def _add_ignored(self, ignored):
        """Take in files git ignores that a run uses anyway: settings beside the tests, and modules that indexed code imports."""
        for rel in ignored:
            names = [rel]
            if rel.endswith("/"):
                if rel.rstrip("/").rsplit("/", 1)[-1].lower() in SKIP_DIRS:
                    continue
                names = self.fs.below(rel.rstrip("/"), 2000)
                if names is None:
                    self.ignored_folders.append(rel)
                    continue
            for name in self.fs.filter_listed(names):
                if not is_secret_path(name) and name not in self.file_set:
                    self.ignored[name] = self.fs.stamp(name)
        modules = {}
        for rel in self.ignored:
            match = re.match(r"(.+?)(?:/__init__)?(?:\.pyi?|\.pyc|\.(?:[^./]+\.)?(?:pyd|so))$", rel)
            if match:
                modules.setdefault(match.group(1), rel)
        folders = {""}
        for rel in [r for r, a in list(self.py.items()) + list(self.js.items()) if a.is_test]:
            while "/" in rel:
                rel = rel.rpartition("/")[0]
                folders.add(rel)
        found = [f for f in self.ignored if is_harness(f) and f.rpartition("/")[0] in folders]
        queue = list(self.py) + list(self.js)
        while queue or found:
            for rel in found:
                self.hidden.append(rel)
                self.files.append(rel)
                self.file_set.add(rel)
                name = rel.rsplit("/", 1)[-1].lower()
                if name in CONFIG_NAMES or _CONFIG_RE.match(name):
                    self.configs[rel] = self.fs.read_text(rel) or ""
                if rel.endswith(PY_EXT):
                    self._add_python(rel)
                elif rel.endswith(jsscan.JS_EXTENSIONS):
                    self._add_js(rel)
            queue += found
            found = sorted({t for rel in queue for t in self._ignored_imports(rel, modules)} - self.file_set)
            queue = []
        self.files.sort()
        self.hidden.sort()

    def _ignored_imports(self, rel, modules):
        """Ignored files that the imports of ``rel`` load, also when they take the place of a listed module."""
        if rel in self.js:
            for imp in self.js[rel].imports:
                spec = imp["specifier"]
                if str(spec).startswith(".") and not self.resolve_js(rel, spec):
                    target = self._js_candidate(posixpath.normpath(posixpath.join(posixpath.dirname(rel), spec)), self.ignored)
                    if target:
                        yield target
        folder, near = rel.rpartition("/")[0], ["", "src/", "lib/", "python/"]
        while folder:
            near.append(folder + "/")
            folder = folder.rpartition("/")[0]
        for imp in self.py[rel].imports if rel in self.py and modules else ():
            if not imp["module"]:
                continue
            path = imp["module"].replace(".", "/")
            listed = self.resolve_py(imp["module"], imp["name"]) or self._resolve_near(rel, imp["module"], imp["name"])
            if listed and not listed.endswith("__init__.py") and modules.get(_stem(listed), listed) != listed:
                self.shadowed[listed] = modules[_stem(listed)]  # a package folder or a compiled module comes first
                yield self.shadowed[listed]
            targets = [listed] if listed else []
            for start in near:
                for stem in ([start + path + "/" + imp["name"]] if imp["name"] else []) + ([] if listed else [start + path]):
                    if stem in modules and not (listed and _stem(listed) == stem):
                        targets.append(modules[stem])
            for target in targets:
                if target in self.ignored:
                    yield target
                while "/" in target:  # Python runs the packages around a module first
                    target = target.rpartition("/")[0]
                    if target + "/__init__.py" in self.ignored:
                        yield target + "/__init__.py"

    def _conftest_fixtures(self):
        """Apply patches installed by conftest.py fixtures to the tests they cover."""
        for rel, analysis in self.py.items():
            if not rel.endswith("conftest.py") or not analysis.fixtures:
                continue
            folder = rel[: -len("conftest.py")]
            for test in self.tests:
                if not test["path"].startswith(folder) or test.get("language") != "python":
                    continue
                params = set(test.get("fixture_params", []))
                for name, fixture in analysis.fixtures.items():
                    if not (fixture["autouse"] or name in params):
                        continue
                    for target in fixture["targets"]:
                        if target not in test["mocked_targets"]:
                            test["mocked_targets"].append(target)
                        leaf = target.split(".")[-1]
                        if len(leaf) >= 3 and leaf in test.get("calls", []) and target not in test["mocks_unit"]:
                            test["mocks_unit"].append(target)

    def _read_code(self, rel):
        data = self.fs.read(rel)
        if data is None:
            return None
        if b"\x00" in data[:4096]:
            return None
        self.hashes[rel] = sha256_bytes(data)
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        text = data.decode("utf-8", errors="replace")
        self.texts[rel] = text
        return text

    def _add_python(self, rel):
        text = self._read_code(rel)
        if text is None:
            return
        analysis = pyscan.analyze(rel, text)
        self.py[rel] = analysis
        if analysis.parse_error:
            self.parse_errors.append((rel, analysis.parse_error))
        for name in analysis.module_names:
            self.module_map.setdefault(name, rel)
        self._collect(rel, analysis)

    def _add_js(self, rel):
        text = self._read_code(rel)
        if text is None:
            return
        analysis = jsscan.analyze(rel, text)
        self.js[rel] = analysis
        if analysis.parse_error:
            self.parse_errors.append((rel, analysis.parse_error))
        self._collect(rel, analysis)
        for call in analysis.frontend_calls:
            entry = dict(call)
            entry["file"] = rel
            self.frontend_calls.append(entry)

    def _collect(self, rel, analysis):
        is_test = analysis.is_test
        for sym in analysis.symbols:
            sym = dict(sym)
            sym.pop("_range", None)
            sym["path"] = rel
            sym["is_test_code"] = is_test
            sym["id"] = stable_id("SYM", rel, sym["qualname"], sym["line"])
            self.symbols.append(sym)
            self.by_name.setdefault(sym["name"], []).append(sym)
            if sym["qualname"] != sym["name"]:
                self.by_name.setdefault(sym["qualname"], []).append(sym)
        for test in analysis.tests:
            test = dict(test)
            test.pop("_range", None)
            test["path"] = rel
            test["id"] = stable_id("TST", rel, test["qualname"], test["line"])
            self.tests.append(test)
        for route in analysis.routes:
            route = dict(route)
            route["file"] = rel
            self.routes.append(route)
        for name in analysis.names_used:
            self.name_files.setdefault(name, set()).add(rel)
        if getattr(analysis, "tamper", None):
            self.tamper.setdefault(rel, []).extend(analysis.tamper)

    def _aliases(self):
        for rel, text in self.configs.items():
            name = rel.rsplit("/", 1)[-1].lower()
            if name in ("tsconfig.json", "jsconfig.json"):
                try:
                    data = json.loads(_strip_json_comments(text))
                except (ValueError, RecursionError):
                    continue
                opts = data.get("compilerOptions") if isinstance(data, dict) else None
                if not isinstance(opts, dict):
                    continue
                base = posixpath.normpath(posixpath.join(posixpath.dirname(rel), str(opts.get("baseUrl") or ".")))
                paths = opts.get("paths")
                if isinstance(paths, dict):
                    for pattern, targets in list(paths.items())[:50]:
                        if not isinstance(pattern, str) or not isinstance(targets, list) or not targets:
                            continue
                        target = targets[0] if isinstance(targets[0], str) else None
                        if target is None:
                            continue
                        self.aliases.append((pattern.rstrip("*"), posixpath.normpath(posixpath.join(base, target.rstrip("*"))).rstrip(".")))
            if name == "package.json" and "/" not in rel:
                try:
                    data = json.loads(text)
                except (ValueError, RecursionError):
                    data = None
                if isinstance(data, dict):
                    self.package_json = data

    def resolve_js(self, from_rel, spec):
        if not isinstance(spec, str) or not spec:
            return None
        base = None
        if spec.startswith("."):
            base = posixpath.normpath(posixpath.join(posixpath.dirname(from_rel), spec))
        else:
            for prefix, target in self.aliases:
                if prefix and spec.startswith(prefix):
                    base = posixpath.normpath(posixpath.join(target, spec[len(prefix):])) if target not in ("", ".") else spec[len(prefix):]
                    break
            if base is None and spec.startswith(("@/", "~/")):
                for root in ("src", "."):
                    candidate = posixpath.normpath(posixpath.join(root, spec[2:]))
                    if self._js_candidate(candidate):
                        return self._js_candidate(candidate)
                return None
        if base is None or base.startswith(".."):
            return None
        return self._js_candidate(base)

    def _js_candidate(self, base, files=None):
        files = self.file_set if files is None else files
        while base.startswith("./"):
            base = base[2:]
        if base in files and base.lower().endswith(jsscan.JS_EXTENSIONS):
            return base
        stem = re.sub(r"\.(?:js|jsx|mjs|cjs)$", "", base)
        for ext in _JS_RESOLVE_EXT:
            if stem + ext in files:
                return stem + ext
        for ext in _JS_RESOLVE_EXT:
            if base + "/index" + ext in files:
                return base + "/index" + ext
        return None

    def resolve_py(self, module, name=None):
        if name and (module + "." + name) in self.module_map:
            return self.module_map[module + "." + name]
        return self.module_map.get(module)

    def _entries(self):
        pkg = self.package_json
        for key in ("main", "module", "browser", "types"):
            value = pkg.get(key) if isinstance(pkg, dict) else None
            if isinstance(value, str):
                resolved = self._js_candidate(posixpath.normpath(value))
                if resolved:
                    self.entry_files.add(resolved)
        bins = pkg.get("bin") if isinstance(pkg, dict) else None
        if isinstance(bins, str):
            bins = {"bin": bins}
        if isinstance(bins, dict):
            for value in bins.values():
                if isinstance(value, str):
                    resolved = self._js_candidate(posixpath.normpath(value))
                    if resolved:
                        self.entry_files.add(resolved)
        for rel in self.files:
            lower = rel.lower()
            name = lower.rsplit("/", 1)[-1]
            if re.match(r"^(?:src/)?(?:pages|app)/", lower) and lower.endswith(jsscan.JS_EXTENSIONS):
                self.entry_files.add(rel)
            if re.match(r"^(?:src/)?(?:index|main|server|app|cli)\.[cm]?[jt]sx?$", lower):
                self.entry_files.add(rel)
            if name in ("__main__.py", "manage.py", "wsgi.py", "asgi.py", "main.py", "app.py", "cli.py", "conftest.py"):
                self.entry_files.add(rel)

    def _resolve_near(self, rel, module, name=None):
        """pytest's default import mode puts the test file's folder on sys.path: try sibling and parent folders."""
        if not module:
            return None
        parts = module.split(".")
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
        while True:
            base = (folder + "/" if folder else "") + "/".join(parts)
            for candidate in ((base + "/" + name + ".py") if name else None, base + ".py", base + "/__init__.py"):
                if candidate and candidate in self.file_set:
                    return candidate
            if not folder:
                return None
            folder = folder.rsplit("/", 1)[0] if "/" in folder else ""

    def unresolved_local_imports(self, rel):
        """Imports that look local (a repository module has that name) but cannot be resolved to a file."""
        analysis = self.py.get(rel)
        if analysis is None:
            return []
        stems = getattr(self, "_module_stems", None)
        if stems is None:
            stems = set()
            for f in self.files:
                if f.endswith(".py"):
                    stems.add(f.rsplit("/", 1)[-1][:-3])
                    if f.endswith("/__init__.py"):
                        stems.add(f.rsplit("/", 2)[-2])
            self._module_stems = stems
        out = []
        for imp in analysis.imports:
            module = imp["module"]
            if not module or self.resolve_py(module, imp["name"]) or self._resolve_near(rel, module, imp["name"]):
                continue
            if module.split(".")[0] in stems:
                out.append(module)
        return sorted(set(out))

    def _link(self):
        for rel, analysis in self.py.items():
            targets = set()
            for imp in analysis.imports:
                module = imp["module"]
                target = (self.resolve_py(module, imp["name"]) or self._resolve_near(rel, module, imp["name"])) if module else None
                if target and target != rel:
                    targets.add(target)
            self.imports_of[rel] = targets
            for target in targets:
                self.importers.setdefault(target, set()).add(rel)
        for rel, analysis in self.js.items():
            targets = set()
            for imp in analysis.imports:
                target = self.resolve_js(rel, imp["specifier"])
                imp["resolved"] = target
                if target and target != rel:
                    targets.add(target)
            self.imports_of[rel] = targets
            for target in targets:
                self.importers.setdefault(target, set()).add(rel)

    # -- queries ---------------------------------------------------------------
    def coverage_complete(self, language=None) -> bool:
        if self.fs.budget_hit or self.code_files_unindexed():
            return False
        for rel, _ in self.parse_errors:
            if language is None:
                return False
            if language == "python" and rel.endswith(PY_EXT):
                return False
            if language == "js" and rel.lower().endswith(jsscan.JS_EXTENSIONS):
                return False
        return True

    _DATA_EXT = (".sql", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".html", ".htm", ".jinja", ".j2", ".vue",
                 ".svelte", ".graphql", ".proto", ".xml", ".csv", ".env.example", ".properties", ".conf")

    def text_mentions(self, name: str, limit: int = 3):
        """Where ``name`` exists as data rather than as code: data and configuration files (as a word) and
        quoted string literals in non-test code (for example a JSON key). Identifiers used in code or tests,
        and documentation, do not count: calling or importing a name does not define it."""
        leaf = name.split(".")[-1].rstrip("()")
        if leaf in self._mention_cache:
            return self._mention_cache[leaf]
        word = re.compile(r"(?<![\w$])" + re.escape(leaf) + r"(?![\w$])")
        quoted = re.compile(r"([\"'`])" + re.escape(leaf) + r"\1")
        found = []
        for rel in self.files:
            lower = rel.lower()
            analysis = self.py.get(rel) or self.js.get(rel)
            if analysis is not None:
                if analysis.is_test:
                    continue
                text = self.texts.get(rel)
                if text and quoted.search(text):
                    found.append(rel)
            elif lower.endswith(self._DATA_EXT):
                text = self.configs.get(rel) or self.fs.read_text(rel)
                if text and word.search(text):
                    found.append(rel)
            if len(found) >= limit:
                break
        self._mention_cache[leaf] = found
        return found

    def enclosing_symbol(self, rel: str, line: int):
        """The innermost function, method or class whose lines contain ``line``."""
        best = None
        for sym in self.symbols:
            if sym["path"] != rel or sym["kind"] == "variable" or not (sym["line"] <= line <= sym["end_line"]):
                continue
            if best is None or (sym["end_line"] - sym["line"]) < (best["end_line"] - best["line"]):
                best = sym
        return best

    def code_files_unindexed(self):
        """Python or JS/TS files that are listed but were not indexed (size, budget, binary or unreadable)."""
        out = []
        for rel in self.files:
            lower = rel.lower()
            if (lower.endswith(PY_EXT) or (lower.endswith(jsscan.JS_EXTENSIONS) and not lower.endswith(".d.ts"))) \
                    and rel not in self.py and rel not in self.js:
                out.append(rel)
        return out

    def absence(self, name: str):
        """Whether a symbol is defined anywhere in the listed files.

        Returns (state, files) with state 'present' (indexed), 'present_unindexed' (found by a streaming
        text search in a file that could not be indexed), 'unknown' (some file could not be checked) or
        'absent' (every listed code file was checked).
        """
        if self.find_symbols(name):
            return "present", []
        leaf = name.split(".")[-1]
        possible = self.raw_mentions(leaf)
        if possible:
            return "unknown", possible[:5]
        unchecked = []
        for rel in self.code_files_unindexed():
            found = self.fs.contains_identifier(rel, leaf)
            if found:
                return "present_unindexed", [rel]
            if found is None:
                unchecked.append(rel)
        if unchecked or self.fs.budget_hit:
            return "unknown", unchecked[:5]
        return "absent", []

    def raw_mentions(self, name: str, paths=None):
        """Files whose raw text defines ``name`` (fallback for unparsed files)."""
        pattern = re.compile(r"(?:def|class|function|const|let|var)\s+" + re.escape(name) + r"\b")
        out = []
        for rel in paths if paths is not None else [p for p, _ in self.parse_errors]:
            text = self.texts.get(rel)
            if text and pattern.search(text):
                out.append(rel)
        return out

    def find_symbols(self, name: str):
        """Look up a (possibly qualified) symbol name."""
        name = name.strip().rstrip("()")
        if not name:
            return []
        hits = list(self.by_name.get(name, []))
        if hits:
            return _dedupe(hits)
        if "." in name:
            parts = name.split(".")
            leaf = parts[-1]
            owner = parts[-2]
            cands = [s for s in self.by_name.get(leaf, []) if s.get("class") == owner]
            if cands:
                return _dedupe(cands)
            # module.function form
            cands = [s for s in self.by_name.get(leaf, []) if owner in s["path"].replace("/", ".")]
            if cands:
                return _dedupe(cands)
            return _dedupe(self.by_name.get(leaf, []))
        return []

    def find_file(self, path: str):
        path = path.replace("\\", "/").strip().lstrip("./") if path else ""
        if not path:
            return None, []
        if path in self.file_set:
            return path, []
        if self.fs.exists(path):
            return path, []
        matches = [f for f in self.files if f.endswith("/" + path)]
        if len(matches) == 1:
            return matches[0], []
        return None, matches[:5]

    def wiring(self, sym):
        """Evidence that a symbol is reachable from somewhere other than its definition."""
        rel = sym["path"]
        name = sym["name"]
        out = []
        if sym.get("route"):
            out.append({"kind": "route", "detail": "%s %s" % ("/".join(sym["route"].get("methods", [])), sym["route"].get("path"))})
        for route in self.routes:
            if route.get("handler") == name and route.get("file") != rel:
                out.append({"kind": "route", "detail": "%s %s (%s)" % (route["method"], route["path"], route["file"])})
        analysis = self.py.get(rel) or self.js.get(rel)
        if analysis is not None:
            if name in getattr(analysis, "main_calls", set()):
                out.append({"kind": "entry_point", "detail": "called from the __main__ block of %s" % rel})
            if name in getattr(analysis, "exports", []) and rel.endswith("__init__.py"):
                out.append({"kind": "exported", "detail": "listed in __all__ of %s" % rel})
            internal_callers = [s for s in self.symbols if s["path"] == rel and s["name"] != name]
            if name in getattr(analysis, "calls_used", set()) and internal_callers:
                text = self.texts.get(rel, "")
                uses = len(re.findall(r"\b" + re.escape(name) + r"\s*\(", text))
                if uses >= 1 and (uses > 1 or not re.search(r"(?:def|function)\s+" + re.escape(name) + r"\s*\(", text)):
                    out.append({"kind": "called_in_file", "detail": "called within %s" % rel})
        importers = sorted(self.importers.get(rel, ()))
        for other in importers:
            if other == rel:
                continue
            other_names = self._names(other)
            if name in other_names or sym.get("qualname", "").split(".")[0] in other_names:
                kind = "used_by_test" if self.is_test_file(other) else "imported_by"
                out.append({"kind": kind, "detail": other})
        if rel in self.entry_files:
            out.append({"kind": "entry_file", "detail": rel})
        seen = set()
        unique = []
        for item in out:
            key = (item["kind"], item["detail"])
            if key not in seen:
                seen.add(key)
                unique.append(item)
        return unique[:8]

    def _names(self, rel):
        analysis = self.py.get(rel) or self.js.get(rel)
        return analysis.names_used if analysis is not None else set()

    def is_test_file(self, rel):
        analysis = self.py.get(rel) or self.js.get(rel)
        return bool(analysis is not None and analysis.is_test)

    def tests_for_symbol(self, sym):
        """Tests that reference ``sym`` and import (or can reach) its module."""
        name = sym["name"]
        rel = sym["path"]
        owner = sym.get("class")
        out = []
        for test in self.tests:
            names = set(test.get("names", ()))
            if name not in names:
                continue
            test_rel = test["path"]
            reach = rel in self.imports_of.get(test_rel, set()) or test_rel == rel
            if not reach:
                # Through a package __init__ or a test helper that imports the module.
                for mid in self.imports_of.get(test_rel, set()):
                    if rel in self.imports_of.get(mid, set()):
                        reach = True
                        break
            if not reach and len(self.by_name.get(name, [])) == 1:
                reach = True  # unique name in the repository
            if owner and owner not in names and owner not in self._names(test_rel):
                reach = reach and len(self.by_name.get(name, [])) == 1
            if reach:
                out.append(test)
        return out

    def summary(self):
        return {
            "files_listed": len(self.files),
            "python_files": len(self.py),
            "js_ts_files": len(self.js),
            "doc_files": len(self.docs),
            "config_files": len(self.configs),
            "symbols": len(self.symbols),
            "tests": len(self.tests),
            "routes": len(self.routes),
            "parse_errors": len(self.parse_errors),
        }


def _dedupe(items):
    seen = set()
    out = []
    for item in items:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        out.append(item)
    return out
