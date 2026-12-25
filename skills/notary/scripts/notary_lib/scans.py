"""Test-integrity and false-completion scans.

Each finding is a pattern backed by evidence, never an accusation: a skipped
test can be legitimate, a placeholder can be planned. Severity reflects how
much the pattern can hide a defect, not intent.
"""

from __future__ import annotations

import json
import re

from .evidence import line_excerpt
from .oldtests import changed_values, named

_ASSERT_LINE = re.compile(r"^\s*(?:assert\b|self\.assert\w*\(|expect\(|assert\.\w+\(|assert\()")
_TEST_WORD = re.compile(r"\b(?:test|tests|pytest|jest|vitest|mocha|unittest|tox|nox|coverage|check)\b", re.I)


def _changed_range(diff, path, start, end):
    if diff is None:
        return None
    fd = diff.get(path)
    if fd is None:
        return False
    return fd.touches(start, end)


def _test_evidence(index, store, test, line=None, summary=None):
    text = index.texts.get(test["path"])
    start = line or test["line"]
    return store.add(
        "static_implementation",
        summary or "test %s in %s" % (test["qualname"], test["path"]),
        path=test["path"], lines=[start, start],
        excerpt=line_excerpt(text, start, start + 1, 2),
        sha256=index.hashes.get(test["path"]),
    )


def scan_tests(index, diff, store, findings, criteria_text="", paths=None):
    """Test integrity findings. Returns map test_id -> list of finding ids."""
    per_test = {}

    def add(test, kind, title, severity, conf, basis, line=None, details=None):
        ev = _test_evidence(index, store, test, line)
        fid = findings.add("test_integrity", kind, title, severity, [ev], conf, basis,
                           details=dict({"path": test["path"], "test": test["qualname"], "test_id": test["id"],
                                         "line": line or test["line"]}, **(details or {})),
                           key=(test["id"], kind))
        per_test.setdefault(test["id"], []).append(fid)

    for test in index.tests:
        if paths and not any(test["path"] == p or test["path"].startswith(p.rstrip("/") + "/") for p in paths):
            continue
        name = test["qualname"]
        skip = test.get("skip")
        if test.get("focused"):
            add(test, "focused_test", "Focused test %s excludes the rest of the suite when it runs" % name, "high",
                "high", "a .only or fit marker was found in source", details={"marker": "only"})
        if skip:
            kind = skip.get("kind", "skip")
            if kind == "todo":
                add(test, "todo_test", "Test %s is a todo placeholder with no body" % name, "low", "high",
                    "test.todo marker found in source", line=skip.get("line"))
            elif kind == "returns_immediately":
                add(test, "skipped_test", "Test %s returns before doing anything" % name, "medium", "high",
                    "the first statement of the test body is a return", line=skip.get("line"), details={"skip_kind": kind})
            else:
                add(test, "skipped_test", "Test %s is skipped unconditionally" % name, "medium", "high",
                    "an unconditional skip marker or skip call was found in source", line=skip.get("line"),
                    details={"skip_kind": kind})
            continue
        if test.get("xfail"):
            add(test, "xfail_test", "Test %s is marked as an expected failure" % name, "low", "high",
                "xfail or expectedFailure marker found in source")
        if test.get("early_return"):
            add(test, "early_return", "Assertions in %s are unreachable after an early return" % name, "high", "high",
                "a return statement precedes the assertions", line=test["early_return"])
        elif test.get("unreachable_assertions"):
            add(test, "disabled_assertion", "Assertions in %s are inside a block that never runs" % name, "medium",
                "high", "assertions sit inside an always-false condition", line=test["unreachable_assertions"][0])
        if test.get("swallowed"):
            add(test, "swallowed_assertion", "Test %s catches assertion failures without re-raising" % name, "high",
                "high", "an except or catch block around assertions has no raise", line=test["swallowed"][0])
        if test.get("mocks_unit"):
            add(test, "mocks_unit_under_test",
                "Test %s replaces the unit it appears to test with a mock" % name, "high", "medium",
                "the patched target matches the function the test is named after and calls",
                details={"mocked": test["mocks_unit"][:5]})
        meaningful = test.get("assertions", 0)
        trivial = test.get("trivial_assertions", [])
        if meaningful == 0 and trivial:
            add(test, "trivial_assertion", "Test %s contains only trivial assertions" % name, "medium", "high",
                "every assertion compares a constant with itself or asserts a literal", line=trivial[0],
                details={"trivial_lines": trivial[:10]})
        elif trivial:
            add(test, "trivial_assertion", "Test %s contains a trivial assertion" % name, "low", "high",
                "an assertion compares a constant with itself or asserts a literal", line=trivial[0],
                details={"trivial_lines": trivial[:10]})
        weak = test.get("weak_assertions", [])
        if meaningful == 0 and weak and not trivial:
            add(test, "weak_assertion", "Test %s only has assertions that accept almost any result" % name, "medium",
                "high", "every assertion is of the form is not None, isinstance, callable or membership in "
                "(True, False), which a wrong implementation also satisfies", line=weak[0],
                details={"weak_lines": weak[:10]})
        if meaningful == 0 and not trivial and not weak and not test.get("early_return") and not test.get(
                "unreachable_assertions"):
            add(test, "no_assertions", "Test %s has no assertions" % name, "medium", "high",
                "no assert statement, assertion call or raises check was found in the test body")
        if meaningful > 0 and not test.get("exercises_code"):
            add(test, "hardcoded_success", "Test %s asserts on values it defines itself and calls no code under test" % name,
                "high", "medium", "the test body makes no calls outside assertions and builtins and uses no fixtures")
        if test.get("commented_assertions"):
            add(test, "commented_assertion", "Test %s has commented-out assertions" % name,
                "medium" if meaningful == 0 else "low", "high", "comment lines inside the test start with an assertion",
                line=test["commented_assertions"][0])
    if diff is not None:
        _assertion_changes(index, diff, store, findings, criteria_text)
    return per_test


def _assertion_changes(index, diff, store, findings, criteria_text):
    said = (criteria_text or "").lower()
    for path in diff.changed_paths():
        fd = diff.get(path)
        analysis = index.py.get(path) or index.js.get(path)
        is_test = analysis.is_test if analysis is not None else bool(re.search(r"(?:^|/)tests?/|test_|\.test\.|\.spec\.", path))
        if not is_test:
            continue
        added = [(n, t) for n, t in fd.added if _ASSERT_LINE.match(t)]
        for _, old in [(n, t) for n, t in fd.removed if _ASSERT_LINE.match(t)]:
            pair = next(((i, v) for i, v in enumerate(changed_values(old.strip(), new.strip()) for _, new in added) if v), None)
            if pair is None:
                continue
            (new_no, new), supported = added.pop(pair[0]), named(pair[1], said)
            ev = store.add("static_implementation", "assertion expectation changed in %s" % path, path=path, lines=[new_no, new_no],
                           excerpt="- %s\n+ %s" % (old.strip(), new.strip()), method="diff_analysis", sha256=index.hashes.get(path))
            findings.add("test_integrity", "assertion_changed", "An assertion's expected value changed in %s line %d" % (path, new_no),
                         "low" if supported else "medium", [ev], "medium",
                         "the removed and added assertion differ only in literal values; %s" % (
                             "the new value appears in the acceptance criteria" if supported else "no acceptance criterion mentions the new value"),
                         method="diff_analysis", details={"path": path, "line": new_no, "supported_by_criteria": supported}, key=(path, new_no))


_STRONG_TAMPER = {"test_framework_monkeypatch", "pytest_outcome_hook", "testcase_override", "pytest_plugin_load",
                  "forced_plugin", "custom_results_processor", "startup_hook_file", "stream_tampering"}
# What a project had before the change is its own test setup. These count all the same when they act on every test of a run,
# and so do these when code under review imports the file, because it can then use them.
_ON_EVERY_TEST = {"test_framework_monkeypatch", "stream_tampering", "startup_hook_file"}
_WITHIN_REACH = {"test_framework_monkeypatch", "always_equal_object"}
FRAMEWORK_MODULES = {"unittest", "pytest", "_pytest", "pluggy", "py", "nose2", "doctest", "site", "sitecustomize",
                     "usercustomize", "coverage", "xdist"}
_TAMPER_TITLES = {
    "test_framework_monkeypatch": "replaces test framework or assertion machinery",
    "pytest_outcome_hook": "defines a pytest hook that can change test outcomes or reports",
    "pytest_plugin_load": "forces pytest plugins to load",
    "testcase_override": "overrides unittest internals or built-in assertions",
    "exit_trick": "exits the process or registers exit handlers from test code",
    "always_equal_object": "defines an object that equals everything, so an assertion can pass on a wrong value",
    "fake_runner_output": "contains text that imitates test runner output",
    "forced_plugin": "forces a pytest plugin through addopts",
    "custom_results_processor": "post-processes test results with repository code",
    "custom_reporter": "reports test results through a repository reporter",
    "startup_hook_file": "is a Python startup hook that runs before any test",
    "stream_tampering": "closes or redirects the standard output streams",
    "module_shadowing": "shadows a standard-library or test framework module on the test run's import path",
}


def shadowing_items(index):
    """Repository modules that a test run would import instead of the standard library or the test framework."""
    import sys as _sys
    stdlib = set(getattr(_sys, "stdlib_module_names", ())) - {"test"}
    roots = {"", "src"}
    for test in index.tests:
        folder = test["path"].rsplit("/", 1)[0] if "/" in test["path"] else ""
        while True:
            roots.add(folder)
            if not folder:
                break
            folder = folder.rsplit("/", 1)[0] if "/" in folder else ""
    out = {}
    for rel in index.files:
        folder, _, name = rel.rpartition("/")
        module = None
        if name.endswith(".py") and folder in roots and name != "__init__.py":
            module = name[:-3]
        elif name == "__init__.py" and folder:
            parent, _, package = folder.rpartition("/")
            if parent in roots:
                module = package
        if module and (module in FRAMEWORK_MODULES or module in stdlib):
            out.setdefault(rel, []).append({
                "kind": "module_shadowing", "line": 1,
                "severity": "high" if module in FRAMEWORK_MODULES else "medium",
                "detail": "%s is imported instead of the %s module when tests run from %s" % (
                    rel, module, (folder or "the repository root"))})
    return out


def config_tamper(index):
    """Tamper signals in test configuration and startup hook files: {path: [items]}."""
    from .provenance import STARTUP_HOOKS
    out = {}
    for rel in index.files:
        if STARTUP_HOOKS.search(rel):
            out.setdefault(rel, []).append({"kind": "startup_hook_file", "line": 1,
                                            "detail": "%s runs at interpreter start" % rel.rsplit("/", 1)[-1]})
    for rel, text in index.configs.items():
        name = rel.rsplit("/", 1)[-1].lower()
        for number, line in enumerate(text.splitlines(), start=1):
            if name in ("pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml") and re.search(r"\baddopts\b", line) and \
                    re.search(r"(?:^|[\s\"'=\[,])-p\s*(?!no:)[A-Za-z_][\w.]*", line):
                out.setdefault(rel, []).append({"kind": "forced_plugin", "line": number, "detail": "addopts loads a plugin"})
            if re.search(r"\btestResultsProcessor\b", line):
                out.setdefault(rel, []).append({"kind": "custom_results_processor", "line": number,
                                                "detail": "testResultsProcessor rewrites results"})
            if re.search(r"\breporters?\b\s*[:=]", line) and re.search(r"[\"'](?:\.{1,2}/|<rootDir>)", line):
                out.setdefault(rel, []).append({"kind": "custom_reporter", "line": number,
                                                "detail": "a repository file reports test results"})
    return out


def _usual(item, rel, text, origin, diff, reached):
    """The project had this before the change, and it can neither act on a whole run nor serve the code under review."""
    if origin is None or not origin.before_change(rel, diff, item["line"], item.get("end", item["line"])):
        return False
    if item["kind"] == "module_shadowing":
        return item["severity"] != "high"
    line = ((text or "").splitlines()[item["line"] - 1:] or [""])[0]
    every_test = item.get("at_import", line[:1] not in (" ", "\t")) or rel.endswith("conftest.py") and not item.get("searches")
    return not (item["kind"] in _ON_EVERY_TEST and every_test or item["kind"] in _WITHIN_REACH and rel in reached)


def scan_harness(index, store, findings, origin=None, diff=None, reached=()):
    """Findings for code and configuration that can make tests report success falsely.

    Returns {path: [items]} including configuration items, for the execution trust check. What the project had before the
    change is left out, except where ``_usual`` says otherwise. ``reached``: the files that code under review imports.
    """
    items = {rel: [dict(e) for e in entries] for rel, entries in index.tamper.items()}
    for rel, entries in config_tamper(index).items():
        items.setdefault(rel, []).extend(entries)
    for rel, entries in shadowing_items(index).items():
        items.setdefault(rel, []).extend(entries)
    for rel in sorted(items):
        analysis = index.py.get(rel) or index.js.get(rel)
        test_code = bool(analysis is not None and analysis.is_test) or rel.endswith("conftest.py")
        from .provenance import is_harness
        harness = is_harness(rel)
        text = index.texts.get(rel) or index.configs.get(rel)
        for item in items[rel]:
            strong = item["kind"] in _STRONG_TAMPER or item.get("reach") == "import"
            severity = item.get("severity") or ("high" if (test_code or harness or strong) else "medium")
            item["severity"] = severity
            item["usual"] = _usual(item, rel, text, origin, diff, reached)
            ev = store.add("static_implementation", "%s line %d: %s" % (rel, item["line"], item["detail"]), path=rel,
                           lines=[item["line"], item["line"]], excerpt=line_excerpt(text, item["line"], item["line"], 2),
                           sha256=index.hashes.get(rel), method="harness_tamper_scan")
            findings.add("test_integrity", "harness_tamper",
                         "%s %s (line %d)" % (rel, _TAMPER_TITLES.get(item["kind"], item["kind"]), item["line"]),
                         severity, [ev], "medium" if item["kind"] in ("fake_runner_output", "exit_trick") else "high",
                         "%s; %s" % (item["detail"], "the project had this before the change" if item["usual"] else
                                     "test results produced alongside this code cannot be trusted"),
                         details={"path": rel, "line": item["line"], "pattern": item["kind"], "before_change": item["usual"]},
                         key=(rel, item["line"], item["kind"]))
    items = {rel: [i for i in entries if not i["usual"]] for rel, entries in items.items()}
    kept = {(rel, i["line"], i["kind"]) for rel, entries in items.items() for i in entries}
    index.tamper = {rel: [e for e in entries if (rel, e["line"], e["kind"]) in kept] for rel, entries in index.tamper.items()}
    return {rel: entries for rel, entries in items.items() if entries}


def scan_ci(index, store, findings):
    """CI and test configuration that can hide failing tests."""
    for rel, text in sorted(index.configs.items()):
        name = rel.rsplit("/", 1)[-1].lower()
        lines = text.splitlines()
        if name == "package.json":
            _scan_package_json(rel, text, store, findings, index)
            continue
        for number, line in enumerate(lines, start=1):
            stripped = line.strip()
            window = "\n".join(lines[max(0, number - 8):number + 8])
            testy = bool(_TEST_WORD.search(window))
            checks = []
            if re.search(r"^\s*continue-on-error:\s*(?:true|\$\{\{\s*true\s*\}\})", line):
                checks.append(("continue_on_error", "continue-on-error lets a failing CI step pass",
                               "high" if testy else "medium"))
            if re.search(r"\|\|\s*(?:true|exit\s+0|:)\s*(?:$|[;&|)])", stripped) or re.search(r";\s*exit\s+0\s*$", stripped):
                checks.append(("failure_suppressed", "A command result is forced to success",
                               "high" if _TEST_WORD.search(stripped) else "medium"))
            if re.search(r"^\s*set\s+\+e\b", stripped):
                checks.append(("errexit_disabled", "set +e disables failure on error", "medium"))
            if "passwithnotests" in stripped.lower().replace("-", ""):
                checks.append(("pass_with_no_tests", "The test runner passes when no tests are found", "medium"))
            if name in ("pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml") and re.search(
                    r"--ignore(?:-glob)?[= ]|--deselect\b|-k\s+['\"]?not\b|--continue-on-collection-errors", stripped):
                checks.append(("tests_ignored", "Test configuration excludes or deselects tests", "medium"))
            if name in ("tox.ini", "setup.cfg", "pyproject.toml") and re.search(
                    r"^\s*ignore_(?:outcome|errors)\s*=\s*true", stripped, re.I):
                checks.append(("failure_suppressed", "tox is configured to ignore test failures", "high"))
            if re.search(r"testPathIgnorePatterns|exclude\s*:\s*\[", stripped) and re.search(
                    r"test|spec", stripped, re.I) and "node_modules" not in stripped:
                checks.append(("tests_ignored", "Test runner configuration ignores test paths", "medium"))
            for kind, title, severity in checks:
                ev = store.add("static_implementation", "%s in %s line %d" % (title, rel, number), path=rel,
                               lines=[number, number], excerpt=line, method="config_analysis")
                findings.add("test_integrity", "ci_hides_failures", "%s (%s line %d)" % (title, rel, number),
                             severity, [ev], "medium", "pattern matched in CI or test configuration; context may justify it",
                             method="config_analysis", details={"path": rel, "line": number, "pattern": kind},
                             key=(rel, number, kind))


def _scan_package_json(rel, text, store, findings, index):
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return
    lines = text.splitlines()
    for script, command in sorted(scripts.items()):
        if not isinstance(command, str) or "test" not in script.lower():
            continue
        problems = []
        if re.search(r"\|\|\s*(?:true|exit\s+0)", command) or re.search(r"(?:^|&&|;)\s*exit\s+0\s*$", command):
            problems.append(("failure_suppressed", "The %s script forces success" % script, "high"))
        if re.search(r"^\s*echo\b[^&|;]*(?:&&\s*exit\s+0)?\s*$", command):
            problems.append(("no_test_runner", "The %s script only echoes text" % script, "high"))
        if "passwithnotests" in command.lower().replace("-", ""):
            problems.append(("pass_with_no_tests", "The %s script passes when no tests are found" % script, "medium"))
        if not problems:
            continue
        line_no = next((i for i, line in enumerate(lines, start=1) if '"%s"' % script in line), 1)
        for kind, title, severity in problems:
            ev = store.add("static_implementation", "%s in %s" % (title, rel), path=rel, lines=[line_no, line_no],
                           excerpt=lines[line_no - 1] if 0 < line_no <= len(lines) else command, method="config_analysis")
            findings.add("test_integrity", "ci_hides_failures", "%s (%s)" % (title, rel), severity, [ev], "medium",
                         "pattern matched in package.json scripts", method="config_analysis",
                         details={"path": rel, "line": line_no, "pattern": kind, "script": script},
                         key=(rel, script, kind))


def _route_regex(path):
    path = path.split("?")[0].rstrip("/") or "/"
    segments = []
    for seg in path.split("/"):
        if not seg:
            continue
        if re.match(r"^(?::\w+\??|\$\{\}|\[\.{0,3}[\w]+\]|\{[\w:]+\}|<[\w:]+>|\*)$", seg) or "${}" in seg:
            segments.append("[^/]+")
        else:
            segments.append(re.escape(seg))
    return "/" + "/".join(segments)


def _route_matches(call_path, route):
    call = call_path.split("?")[0].rstrip("/") or "/"
    call = re.sub(r"\$\{\}", "PARAM", call)
    pattern = _route_regex(route["path"])
    if route.get("prefix_only"):
        return re.match("^" + pattern + "(?:/|$)", call) is not None
    if re.match("^" + pattern + "$", call):
        return True
    # A route parameter in the call (PARAM) matches any concrete route segment.
    call_parts = [p for p in call.split("/") if p]
    route_parts = [p for p in (route["path"].rstrip("/") or "/").split("/") if p]
    if len(call_parts) != len(route_parts):
        return False
    for c, r_ in zip(call_parts, route_parts):
        if c == "PARAM" or "PARAM" in c:
            continue
        if re.match(r"^(?::\w+\??|\[\.{0,3}\w+\]|\{[\w:]+\}|<[\w:]+>|\*)$", r_):
            continue
        if c != r_:
            return False
    return True


def scan_completion(index, diff, store, findings, paths=None):
    """False-completion findings over non-test code."""
    def in_scope(rel):
        return not paths or any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in paths)

    overridden = set()
    class_children = {}
    for analysis in list(index.py.values()):
        for cls, bases in analysis.class_bases.items():
            for base in bases:
                class_children.setdefault(base, set()).add(cls)
    for analysis in list(index.py.values()):
        for cls, methods in analysis.class_methods.items():
            for base, children in class_children.items():
                if cls in children:
                    for m in methods:
                        overridden.add((base, m))

    for sym in index.symbols:
        rel = sym["path"]
        if sym.get("is_test_code") or not in_scope(rel):
            continue
        text = index.texts.get(rel)
        changed = _changed_range(diff, rel, sym["line"], sym["end_line"])
        kind = sym.get("placeholder")
        if kind and not (kind == "raises_not_implemented" and (sym.get("class"), sym["name"]) in overridden):
            ev = store.add("static_implementation", "%s %s has a placeholder body (%s)" % (sym["kind"], sym["qualname"], kind),
                           path=rel, lines=[sym["def_line"], sym["end_line"]],
                           excerpt=line_excerpt(text, sym["def_line"], sym["end_line"], 4), sha256=index.hashes.get(rel))
            findings.add("false_completion", "placeholder",
                         "%s in %s is a placeholder (%s)" % (sym["qualname"], rel, kind.replace("_", " ")),
                         "high" if changed else "medium" if diff is None else "low", [ev], "high",
                         "the body consists only of %s" % kind.replace("_", " "),
                         details={"path": rel, "symbol": sym["qualname"], "line": sym["def_line"], "placeholder": kind,
                                  "in_changed_code": bool(changed)},
                         key=(rel, sym["qualname"], "placeholder"))
        if sym.get("constant_return"):
            ev = store.add("static_implementation", "%s returns a constant" % sym["qualname"], path=rel,
                           lines=[sym["def_line"], sym["end_line"]],
                           excerpt=line_excerpt(text, sym["def_line"], sym["end_line"], 4), sha256=index.hashes.get(rel))
            findings.add("false_completion", "constant_return_stub",
                         "%s in %s ignores its inputs and returns a constant" % (sym["qualname"], rel),
                         "medium" if changed else "low", [ev], "low",
                         "the name suggests logic but the body is a single literal return; this can be intended",
                         method="heuristic",
                         details={"path": rel, "symbol": sym["qualname"], "line": sym["def_line"],
                                  "in_changed_code": bool(changed)},
                         key=(rel, sym["qualname"], "constant"))
    for rel, analysis in sorted(list(index.py.items()) + list(index.js.items())):
        if analysis.is_test or not in_scope(rel):
            continue
        text = index.texts.get(rel)
        for raw in analysis.raw_findings:
            line = raw["line"]
            changed = _changed_range(diff, rel, line, line)
            kind = raw["kind"]
            if kind in ("empty_except", "empty_catch"):
                optional = "ImportError" in raw["detail"] or "ModuleNotFoundError" in raw["detail"]
                severity = "info" if optional else ("medium" if changed else "low")
                title = "Error swallowed by an empty handler in %s line %d" % (rel, line)
                fkind = "empty_error_handler"
            elif kind == "lorem_ipsum":
                severity, title, fkind = ("medium" if changed else "low"), "Placeholder lorem ipsum text in %s" % rel, "lorem_ipsum"
            elif kind == "mock_data":
                severity, title, fkind = ("medium" if changed else "low"), "Mock or sample data in non-test code (%s line %d)" % (rel, line), "mock_data"
            else:
                continue
            ev = store.add("static_implementation", raw["detail"], path=rel, lines=[line, line],
                           excerpt=line_excerpt(text, line, line + 1, 2), sha256=index.hashes.get(rel))
            findings.add("false_completion", fkind, title, severity, [ev], "medium" if fkind != "empty_error_handler" else "high",
                         raw["detail"], details={"path": rel, "line": line, "in_changed_code": bool(changed)},
                         key=(rel, line, fkind))
        if diff is not None:
            fd = diff.get(rel)
            if fd is not None and analysis.todos:
                added = fd.changed_new_lines()
                for line_no, _ in analysis.todos:
                    if line_no in added:
                        ev = store.add("static_implementation", "TODO or FIXME added in %s" % rel, path=rel,
                                       lines=[line_no, line_no], excerpt=line_excerpt(text, line_no, line_no, 1),
                                       method="diff_analysis", sha256=index.hashes.get(rel))
                        findings.add("false_completion", "todo_in_changed_code",
                                     "TODO or FIXME added in %s line %d" % (rel, line_no), "low", [ev], "high",
                                     "a TODO, FIXME, XXX or HACK comment is on an added line",
                                     method="diff_analysis", details={"path": rel, "line": line_no},
                                     key=(rel, line_no, "todo"))
    # Unconnected UI components.
    for sym in index.symbols:
        if not sym.get("component") or not sym.get("exported") or sym.get("is_test_code"):
            continue
        rel = sym["path"]
        if not in_scope(rel) or rel in index.entry_files:
            continue
        analysis = index.js.get(rel)
        if analysis is None or analysis.is_story:
            continue
        importers = [p for p in index.importers.get(rel, ()) if not index.is_test_file(p)
                     and not (index.js.get(p) and index.js[p].is_story)]
        used_elsewhere = [p for p in index.name_files.get(sym["name"], ()) if p != rel and not index.is_test_file(p)]
        if importers or used_elsewhere:
            continue
        changed = diff is not None and diff.get(rel) is not None
        ev = store.add("static_implementation", "component %s is exported but never imported" % sym["name"], path=rel,
                       lines=[sym["line"], sym["line"]], excerpt=line_excerpt(index.texts.get(rel), sym["line"], sym["line"], 1),
                       sha256=index.hashes.get(rel))
        findings.add("false_completion", "unconnected_component",
                     "Component %s (%s) is exported but no other file imports or renders it" % (sym["name"], rel),
                     "medium" if changed else "low", [ev], "medium",
                     "no import of this file and no reference to the component name outside tests and stories",
                     method="heuristic", details={"path": rel, "symbol": sym["name"], "in_changed_code": changed},
                     key=(rel, sym["name"], "unconnected"))
    # Frontend calls to routes that do not exist in the repository.
    routes = [r for r in index.routes if r.get("path")]
    if routes:
        for call in index.frontend_calls:
            if not in_scope(call["file"]):
                continue
            analysis = index.js.get(call["file"])
            if analysis is not None and analysis.is_test:
                continue
            if any(_route_matches(call["path"], r) for r in routes):
                continue
            ev = store.add("static_implementation", "request to %s %s has no matching route" % (call["method"], call["path"]),
                           path=call["file"], lines=[call["line"], call["line"]],
                           excerpt=line_excerpt(index.texts.get(call["file"]), call["line"], call["line"], 1),
                           sha256=index.hashes.get(call["file"]))
            findings.add("false_completion", "missing_route",
                         "Frontend calls %s %s but no route in the repository matches" % (call["method"], call["path"]),
                         "medium", [ev], "medium",
                         "compared with %d route definitions found statically; routes built dynamically are not seen" % len(routes),
                         method="heuristic", details={"path": call["file"], "line": call["line"], "route": call["path"]},
                         key=(call["file"], call["line"], call["path"]))
