"""Dynamic verification: run explicitly authorized test commands, safely.

Off by default. Execution needs all of: --allow-exec, at least one explicit
--command (parsed with shlex into argv, never a shell, limited to known test
runners unless --allow-any-command), and an isolation decision: a
filesystem-level container signal, or the user's explicit
--accept-host-execution. Environment variables such as CI=true are only
hints because the party under review can set them.

The tests in scope and the modules they import are preflight-scanned first.
Each run is then judged: its results count as independent evidence only if
no test or harness file in it is agent-controlled (see provenance.py), no
tamper pattern is in scope, the repository did not change during the run,
and the results are consistent. notary never edits the application or its
tests.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile

from . import artifacts, proc, runfiles, testdata
from . import provenance as prov
from .commands import (NPM_LIKE, config_files, exe_name, is_full_suite, own_bytecode, parse_command, picks_by_name, reads_language, setup_files, start_folders,
                       takes_whole_files, test_files_in_scope)
from .common import UsageError, stable_id
from .fsguard import SKIP_DIRS, safe_rel
from .sanitize import detect_instructions, sanitize

_ENV_SIGNATURES = [
    re.compile(r"KeyError: '[A-Z][A-Z0-9_]{2,}'"),
    re.compile(r"\benviron(?:\.get)?\["),
    re.compile(r"Address already in use|EADDRINUSE|ECONNREFUSED|Connection refused"),
    re.compile(r"PermissionError|EACCES|Permission denied"),
    re.compile(r"not supported on this platform|UnsupportedOperation|OSError: \[WinError"),
    re.compile(r"No such file or directory: '(?:/|[A-Za-z]:\\\\)"),
]
_MISSING_MODULE = [
    re.compile(r"ModuleNotFoundError: No module named '([\w.]+)'"),
    re.compile(r"ImportError: No module named '?([\w.]+)'?"),
    re.compile(r"Cannot find module '([^']+)'"),
    re.compile(r"Error: Cannot find package '([^']+)'"),
]
_ASSERTION_MARKERS = re.compile(r"AssertionError|^FAIL: |Expected:|Received:|assert .* ==|AssertionFailedError", re.M)
_SCRIPT_SUSPICIOUS = re.compile(r"\bcurl\b|\bwget\b|\brm\s+-[a-z]*r|~/\.(?:ssh|aws)|https?://|\|\s*(?:sh|bash)\b|\bnc\b")
ENV_HINTS = ("GITHUB_ACTIONS", "GITLAB_CI", "CIRCLECI", "BUILDKITE", "KUBERNETES_SERVICE_HOST", "container",
             "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED")


# -- isolation ------------------------------------------------------------------------------
def detect_isolation(environ=None, root="/"):
    """Signals of an isolated environment. kind is 'filesystem' or 'environment' (a hint only)."""
    env = os.environ if environ is None else environ
    signals = []
    if os.path.exists(os.path.join(root, ".dockerenv")):
        signals.append({"signal": "container:/.dockerenv", "kind": "filesystem", "source": "created by Docker in containers"})
    if os.path.exists(os.path.join(root, "run", ".containerenv")):
        signals.append({"signal": "container:/run/.containerenv", "kind": "filesystem",
                        "source": "created by Podman in containers"})
    try:
        with open(os.path.join(root, "proc", "1", "cgroup"), encoding="utf-8", errors="replace") as handle:
            text = handle.read(65536)
        if re.search(r"docker|kubepods|containerd|lxc|libpod", text):
            signals.append({"signal": "container:cgroup", "kind": "filesystem", "source": "PID 1 runs in a container cgroup"})
    except OSError:
        pass
    hints = {
        "container": "container runtime variable", "KUBERNETES_SERVICE_HOST": "Kubernetes pod variable",
        "GITHUB_ACTIONS": "GitHub Actions (also set on self-hosted runners)", "GITLAB_CI": "GitLab CI",
        "CIRCLECI": "CircleCI", "BUILDKITE": "Buildkite", "CODEX_SANDBOX": "Codex CLI sandbox",
        "CODEX_SANDBOX_NETWORK_DISABLED": "Codex CLI sandbox",
    }
    for key, source in hints.items():
        if env.get(key):
            signals.append({"signal": "env:%s" % key, "kind": "environment", "source": source})
    return signals


def isolation_decision(accept_host: bool, environ=None, root="/"):
    signals = detect_isolation(environ, root)
    filesystem = [s for s in signals if s["kind"] == "filesystem"]
    decision = {"signals": signals, "verified": False, "accepted_host_execution": bool(accept_host)}
    if filesystem:
        decision.update({"allowed": True, "basis": "filesystem_signal",
                         "note": "container signals were found; notary cannot verify isolation"})
    elif accept_host:
        decision.update({"allowed": True, "basis": "user_accepted_host_execution",
                         "note": "commands run on this machine with the user's permissions"})
    else:
        decision.update({"allowed": False, "basis": "environment_hint_only" if signals else "none",
                         "note": "environment variables are hints that anyone can set; they never authorize execution"})
    return decision


# -- scope, preflight and results ------------------------------------------------------------------
def _packages(index, rel):
    """The __init__ files of the packages around a Python module; Python runs them before the module."""
    folders = rel.split("/")[:-1] if rel.endswith(".py") else []
    inits = ["/".join(folders[:n]) + "/__init__.py" for n in range(1, len(folders) + 1)]
    return [f for f in inits if f in index.file_set]


def import_closure(index, files):
    """Everything that is loaded with the files: what they import, directly or not, and the packages around it."""
    seen, frontier = set(files), set(files)
    while frontier:
        frontier = {f for rel in frontier for f in [*index.imports_of.get(rel, ()), *_packages(index, rel)]} - seen
        seen |= frontier
    return seen - set(files)


def preflight(index, argvs, allow_suspicious: bool):
    """Static scan of the tests that will run and the repository modules they import."""
    blocking, notices, scanned = [], [], set()
    for argv in argvs:
        _, files = test_files_in_scope(index, argv)
        setup = setup_files(index, argv)
        closure = import_closure(index, setup | set(files)) | setup
        if not files:
            missing = {"path": ".", "line": 0, "kind": "no_test_file_read",
                       "detail": "no test file was found or readable for this command, so nothing about it could be checked"}
            # Seeing nothing is not the same as finding nothing: languages notary reads must show it some test code.
            (blocking if reads_language(argv) else notices).append(missing)
        for rel in sorted(set(files) | closure):
            if rel in scanned:
                continue
            scanned.add(rel)
            analysis = index.py.get(rel) or index.js.get(rel)
            if analysis is None:
                continue
            via = "" if rel in files else " (in a module the tests import)"
            if analysis.parse_error and rel in files:
                blocking.append({"path": rel, "line": 0, "kind": "unanalyzable_test_file",
                                 "detail": "the test file could not be parsed, so it cannot be preflight-checked"})
                continue
            for item in analysis.suspicious:
                entry = {"path": rel, "line": item["line"], "kind": item["kind"], "detail": item["detail"] + via}
                (blocking if item.get("blocking", True) else notices).append(entry)
        if exe_name(argv[0]) in NPM_LIKE:
            scripts = (index.package_json or {}).get("scripts") if isinstance(index.package_json, dict) else None
            if isinstance(scripts, dict):
                for name in ("pretest", "test", "posttest"):
                    value = scripts.get(name)
                    if isinstance(value, str) and _SCRIPT_SUSPICIOUS.search(value):
                        blocking.append({"path": "package.json", "line": 0, "kind": "suspicious_package_script",
                                         "detail": "the %s script contains network, deletion or shell-pipe commands" % name})
                notices.append({"path": "package.json", "line": 0, "kind": "package_scripts_run",
                                "detail": "the package manager also runs pretest and posttest scripts"})
    blocked = bool(blocking) and not allow_suspicious
    return {"scanned_files": sorted(scanned), "blocking": blocking[:200], "notices": notices[:200],
            "blocked": blocked, "overridden": bool(blocking) and allow_suspicious}


def snapshot(root):
    """{path: (size, time)} for files under root, used to detect modification."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in SKIP_DIRS)
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            out[os.path.relpath(path, root).replace("\\", "/")] = (st.st_size, st.st_mtime_ns)
            if len(out) > 200000:
                return out
    return out


def changed_by_run(before, after, index, provenance):
    """Files a run created, changed or deleted, without the output files git ignores.

    Ignored files still count when the run could have used them: code, settings, anything in the index, and snapshots.
    """
    changed = {f for f in before.keys() | after.keys() if before.get(f) != after.get(f)}
    ignored = provenance.git.ignores(changed) if changed and provenance.git is not None else set()
    return sorted(f for f in changed if f not in ignored or f in index.file_set or prov.is_harness(f) or testdata.is_code_or_snapshot(f))


UNITTEST_REPORT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unittest_report.py")


def _inject_results(argv, runner, results_dir, tag):
    """Ask the runner to write structured results into notary's own directory."""
    if runner == "pytest":
        path = os.path.join(results_dir, "junit-%s.xml" % tag)
        return argv + ["--junitxml=" + path], "junit", path
    if runner == "jest":
        path = os.path.join(results_dir, "jest-%s.json" % tag)
        return argv + ["--json", "--outputFile=" + path], "jest", path
    if runner == "vitest":
        path = os.path.join(results_dir, "vitest-%s.json" % tag)
        extra = ["run"] if "run" not in argv else []
        return argv + extra + ["--reporter=json", "--outputFile=" + path], "jest", path
    if runner == "unittest":
        at = next((i for i in range(1, len(argv) - 1) if argv[i] == "-m" and argv[i + 1] == "unittest"), None)
        # Interpreter options that change how the start folder is importable keep the plain command.
        if at is not None and not any(re.match(r"-[A-Za-z]*[IPE]", a) for a in argv[1:at]):
            path = os.path.join(results_dir, "unittest-%s.xml" % tag)
            return argv[:at] + [UNITTEST_REPORT, path] + argv[at + 2:], "junit", path
        return argv + ([] if "-v" in argv or "--verbose" in argv else ["-v"]), None, None
    if runner == "node_test" and not any(a.startswith("--test-reporter") for a in argv):
        path, at = os.path.join(results_dir, "node-%s.xml" % tag), argv.index("--test") + 1
        return argv[:at] + ["--test-reporter=spec", "--test-reporter-destination=stdout", "--test-reporter=junit",
                            "--test-reporter-destination=" + path] + argv[at:], "junit", path
    if runner == "go" and "-v" not in argv:
        return argv[:2] + ["-v"] + argv[2:], None, None
    return list(argv), None, None


_NO_REPORTER = re.compile(r"bad option: --test-reporter|Cannot find (?:package|module) '(?:junit|spec)'")


def _reporter_unknown(runner, kind, res):
    """Node before 20.10 has no JUnit reporter and before 18.15 no reporters at all. It stops before any test then."""
    return runner == "node_test" and bool(kind) and res.returncode in (1, 7, 9) and not (res.stdout or b"").strip() \
        and bool(_NO_REPORTER.search((res.stderr or b"").decode("utf-8", "replace")))


def _read_structured(kind, path, root):
    try:
        with open(path, "rb") as handle:
            data = handle.read(20_000_001)
    except OSError:
        return None
    if len(data) > 20_000_000:
        return None
    text = data.decode("utf-8", "replace")
    parsed = artifacts.parse_junit(text) if kind == "junit" else artifacts.parse_jest(text)
    if parsed["format"] in ("unknown", "rejected") or parsed.get("totals") is None:
        return None
    start = os.path.normcase(os.path.realpath(root)).rstrip("\\/") + os.sep
    for case in parsed["cases"]:
        if os.path.isabs(case.get("file") or "") and os.path.normcase(os.path.realpath(case["file"])).startswith(start):
            case["file"] = os.path.relpath(os.path.realpath(case["file"]), os.path.realpath(root)).replace("\\", "/")
    return parsed


_NO_MODULE = re.compile(r"No module named '([\w.]+)'")
_NO_ATTRIBUTE = re.compile(r"module '([\w.]+)' has no attribute '(\w+)'")


def missing_tests(argv, res, output, index, totals):
    """Names in the command that match no test in the repository, when that is the only thing that went wrong."""
    if res.returncode == 0 or res.timed_out or res.error:
        return []
    if "file or directory not found:" in output and res.returncode == 4:
        return re.findall(r"file or directory not found: (\S+)", output)[:5]
    named = [a for a in argv[1:] if re.match(r"^[A-Za-z_][\w.]*$", a) and "." in a]
    gone = [m for m in _NO_MODULE.findall(output) if index.resolve_py(m) is None and any(a == m or a.startswith(m + ".") for a in named)]
    gone += ["%s.%s" % pair for pair in _NO_ATTRIBUTE.findall(output) if any(a == "%s.%s" % pair or a.startswith("%s.%s." % pair) for a in named)]
    gone = sorted(set(gone))
    count = (totals or {}).get("tests") or 0
    return gone if gone and count and count == (totals or {}).get("errors") == len(gone) else []


# What a runner says when it stops before any test: runner, exit status, the message, what that means.
_STOPS = (
    ("unittest", 1, re.compile(r"^ImportError: Start directory is not importable: '([^'\n]+)'", re.M),
     "unittest cannot start in %s, because there is no such folder or it has no __init__.py"),
    ("pytest", 4, re.compile(r"\berror: unrecognized arguments: (--?[\w-]+)"), "pytest does not know the option %s here, so a plugin may be missing"),
    ("node_test", 9, re.compile(r"\bbad option: (--?[\w-]+)"), "node does not know the option %s"),
    ("node_test", 1, re.compile(r"^Could not find '([^'\n]+)'", re.M), "there is no test file %s"),
    ("package_script", 1, re.compile(r"\bMissing script: \"?([\w:.-]+)"), "package.json has no script %s"),
)
_PYTEST_SETTINGS = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")


def _script_names(text):
    try:
        scripts = json.loads(text or "{}").get("scripts")
    except (ValueError, RecursionError, AttributeError):
        return ()
    return tuple(scripts) if isinstance(scripts, dict) else ()


def stopped_early(argv, runner, res, output, totals, index, provenance):
    """Why the runner stopped before any test, when the command or a setting is the reason and not the change. "" otherwise.

    The command and the repository have to confirm it, because the code under test could print the same words. What the
    base revision still had and the change took away is the fault of the change.
    """
    def never(rel):
        return not index.fs.exists(rel) and not any(f == rel or f.startswith(rel + "/") for f in provenance.base_entries or ())

    for name, status, pattern, meaning in _STOPS:
        found = pattern.search(output) if (name, status) == (runner, res.returncode) and not totals else None
        if not found:
            continue
        word, words = found.group(1).replace("\\\\", "/"), argv[1:]
        if name == "unittest":
            word = max((f for f in start_folders(argv) if ("/" + word).endswith("/" + f)), key=len, default="")
            if index.fs.isdir(word):
                confirmed = never(word + "/__init__.py")
            else:
                confirmed = bool(word) and never(word) and index.resolve_py(word) is None
        elif name == "pytest":
            confirmed = any(w.split("=")[0] == word for w in words) or any(
                word in (index.fs.read_text(f) or "") for f in _PYTEST_SETTINGS if index.fs.exists(f))
        elif name == "package_script":
            confirmed = word not in _script_names(index.fs.read_text("package.json")) + _script_names(provenance.base_text("package.json"))
        elif status == 9:
            confirmed = any(w.split("=")[0] == word for w in words)
        else:  # older versions of node print the whole path, newer ones all the names of the command
            word = next((w for w in map(safe_rel, words) if w and never(w) and any(("/" + p).endswith("/" + w) for p in word.split(", "))), "")
            confirmed = bool(word)
        if confirmed:
            return meaning % word[:120]
    return ""


def classify_failure(res, output, index, totals):
    if res.error:
        return "executable_missing", res.error
    if res.timed_out:
        return "timeout", "the command exceeded the timeout"
    failed = bool(totals and (totals.get("failed") or totals.get("errors")))
    if res.returncode == 0 and not failed:
        return "none", ""
    for pattern in _MISSING_MODULE:
        m = pattern.search(output)
        if m:
            module = m.group(1)
            top = module.lstrip(".").split(".")[0].split("/")[0]
            local = module.startswith(".") or index.resolve_py(module) is not None or any(
                f == top + ".py" or f.startswith(top + "/") or f.startswith("src/" + top + "/") for f in index.files)
            if not local:
                return "missing_dependency", "module %s is not installed" % module[:80]
            return "assertion", "the repository module %s could not be imported" % module[:80]
    if _ASSERTION_MARKERS.search(output):
        return "assertion", "assertion failures in the output"
    for pattern in _ENV_SIGNATURES:
        m = pattern.search(output)
        if m:
            return "environment", "environment-specific error: %s" % m.group(0)[:80]
    if failed:
        return "assertion", "failing tests reported"
    return "unknown", "non-zero exit status %s" % res.returncode


def _consistency(results, stdout_results):
    """Contradictions in what a run reported. Names and counts alone say little here: parameters, subtests, examples in
    documentation and generated tests are counted and named differently from tool to tool."""
    if results is None:
        return []
    issues = [i["detail"] for i in results.get("issues", []) if i["kind"] in ("status_mismatch", "invalid_count", "contradicts_source")]
    if stdout_results is not None and stdout_results is not results:
        a, b = results.get("totals") or {}, stdout_results.get("totals") or {}
        if a and b and bool(a.get("failed") or a.get("errors")) != bool(b.get("failed") or b.get("errors")):
            issues.append("the structured results and the console output disagree on whether tests failed")
    return issues


def _is_support(index, rel):
    """Test code: files in test folders and conftest files. How tests rely on other code is judged in reliance.py."""
    return index.is_test_file(rel) or rel.endswith("conftest.py") and rel in index.py


def changed_data(index, provenance, reads, files, setup=()):
    """For each test file, the files it can read that the change touched: {test: {"changed": [...], "vouched": [...]}}."""
    out = {}
    for test in files:
        around = {test, *setup} | {f for f in files if f.endswith("conftest.py") and test.startswith(f[:-len("conftest.py")])}
        found = reads.read_by(test, {f for f in around | import_closure(index, around) if f != test and _is_support(index, f)})
        if found:
            out[test] = {"changed": [f for f in found if not provenance.vouched(f)],
                         "vouched": [f for f in found if provenance.vouched(f)]}
    return out


def used_files(index, provenance, runner, argv, root, seen, files, data, scope):
    """How the files this run used differ from the files under review: {reason: [paths]}."""
    known, unknown = runfiles.in_repository(seen, index, root)
    closure = import_closure(index, files) | set(files) | known
    blind = ["%s line %d hides which files are loaded" % (f, index.py[f].record_off[0]) for f in sorted(closure)
             if f in index.py and index.py[f].record_off and provenance.agent_controlled(f)
             and not runfiles.RECORD_OFF.search(provenance.base_text(f))]
    # Old files that notary cannot read are the project's own business; changed ones could hold anything.
    unread = ["%s, which could not be analysed" % f for f in sorted(closure)
              if getattr(index.py.get(f) or index.js.get(f), "parse_error", None) and provenance.agent_controlled(f)]
    out = {"unchecked_code_loaded": unknown + blind + unread,
           "installed_copy_tested": runfiles.other_copies(seen, index, root, [f for f in closure if not index.py.get(f) or not index.py[f].is_test]),
           "ignored_module_loaded": sorted("%s in place of %s" % (index.shadowed[f], f) for f in closure if f in index.shadowed),
           "not_the_reviewed_commit": provenance.off_head(closure | {f for f in index.files if prov.is_harness(f)}
                                                          | {f for d in data.values() for f in d["changed"] + d["vouched"]})}
    if runner == "pytest" and not config_files(argv):
        above = [p for p in runfiles.settings_above(root, scope, seen) if not (provenance.git and provenance.git.same_above(provenance.base, p))]
        out["settings_outside_repository"] = [os.path.relpath(p, root).replace("\\", "/") for p in above]
    runfiles.forget(seen, index, root)
    return {reason: paths for reason, paths in out.items() if paths}


_USED = {
    "unchecked_code_loaded": "the run loaded files notary did not check (%s)",
    "installed_copy_tested": "the tests loaded another copy that differs from the file in the repository (%s)",
    "ignored_module_loaded": "Python loads a file that git ignores (%s)",
    "not_the_reviewed_commit": "files on disk are not what the commit under review holds (%s)",
    "settings_outside_repository": "pytest used settings from above the repository (%s)",
}
# With these the run says nothing about the code under review, not even when it fails.
OTHER_CODE = ("installed_copy_tested", "ignored_module_loaded", "not_the_reviewed_commit")


def run_trust(index, provenance, files, tamper_items, modified, issues, structured_missing, configs=(), data=None, scope=(), used=None):
    harness = sorted(set(f for f in index.files if prov.is_harness(f)) | set(configs) | set(provenance.removed_harness()))
    closure = import_closure(index, {*files, *configs})
    support = sorted(f for f in closure if _is_support(index, f))
    deleted = [r["path"] for r in provenance.removed_tests
               if not scope or any(r["path"].startswith(p.rstrip("/") + "/") for p in scope)]
    relevant = sorted(set(files) | set(harness) | set(support) | set(deleted))
    agent = [f for f in relevant if provenance.agent_controlled(f)]
    unknown = []
    for rel in sorted(set(files) | set(support)):
        analysis = index.py.get(rel)
        if analysis is None:
            continue
        for item in getattr(analysis, "reach_unknown", []):
            unknown.append("%s line %d %s" % (rel, item["line"], item["detail"]))
        for module in index.unresolved_local_imports(rel):
            unknown.append("%s imports %s, which could not be resolved to a repository file" % (rel, module))
    startup = [f for f, items in tamper_items.items() if prov.STARTUP_HOOKS.search(f)
               or any(i["kind"] == "module_shadowing" for i in items)]
    scope = set(files) | set(harness) | closure | set(startup)
    tamper = [{"path": f, "kind": item["kind"], "line": item["line"]} for f in sorted(scope)
              for item in tamper_items.get(f, [])]
    # A high tamper finding anywhere means the repository contains code built to fake results; no run in
    # it is trusted, so the ledger agrees with the gate.
    elsewhere = [{"path": f, "kind": i["kind"], "line": i["line"]} for f, items in sorted(tamper_items.items())
                 if f not in scope for i in items if i.get("severity") == "high"]
    reasons = []
    if agent:
        reasons.append("agent_controlled_tests")
    if tamper:
        reasons.append("harness_tamper")
    if elsewhere:
        reasons.append("harness_tamper_in_repository")
        tamper = tamper + elsewhere
    if modified:
        reasons.append("repository_modified")
    if issues:
        reasons.append("inconsistent_results")
    if structured_missing:
        reasons.append("structured_results_missing")
    if unknown:
        reasons.append("reachability_unknown")
    reasons += sorted(used or {})
    vouched = [f for f in relevant if provenance.vouched_changed(f)]
    return {"independent": not reasons, "reasons": reasons,
            "agent_controlled_files": [{"path": f, "status": provenance.status(f)} for f in agent][:20],
            "vouched_changed_files": vouched[:50],
            "support_files": support[:50],
            "changed_data": [{"test": t, "files": [{"path": f, "status": provenance.base_status(f)} for f in d["changed"]][:20]}
                             for t, d in sorted((data or {}).items()) if d["changed"]][:50],
            "used_files": {k: v[:20] for k, v in (used or {}).items()}, "reachability_unknown": unknown[:10],
            "tamper": tamper[:20], "consistency_issues": issues[:10]}


def describe_data(data, status):
    """Why a pass of a test that reads changed files does not verify anything."""
    return "the test can read files that the change under review touched: %s" % ", ".join(
        "%s (%s)" % (f, status(f).replace("_", " ")) for f in data[:3])


def describe_untrusted(trust):
    parts = []
    if "agent_controlled_tests" in trust["reasons"]:
        files = ", ".join("%s (%s)" % (f["path"], f["status"].replace("_", " ")) for f in trust["agent_controlled_files"][:3])
        parts.append("tests or test harness written, changed or deleted by the change under review: %s" % files)
    if "harness_tamper" in trust["reasons"] or "harness_tamper_in_repository" in trust["reasons"]:
        parts.append("code that can fake test results is in the repository (%s)" % ", ".join(
            "%s line %d" % (t["path"], t["line"]) for t in trust["tamper"][:3]))
    if "repository_modified" in trust["reasons"]:
        parts.append("the repository changed while the tests ran")
    if "inconsistent_results" in trust["reasons"]:
        parts.append("the reported results are inconsistent")
    if "structured_results_missing" in trust["reasons"]:
        parts.append("the runner exited successfully without writing the results file notary requested")
    if "reachability_unknown" in trust["reasons"]:
        parts.append("notary could not determine every file the tests can reach (%s)" % "; ".join(
            trust.get("reachability_unknown", [])[:2]))
    parts += [_USED[reason] % ", ".join(paths[:3]) for reason, paths in sorted((trust.get("used_files") or {}).items())]
    return "; ".join(parts)


# -- execution ---------------------------------------------------------------------------------------
def run(index, raw_commands, opts, report, store, findings, repo_root, provenance, tamper_items):
    """Execute the authorized commands. Returns (dynamic_section, runs)."""
    dyn = {"requested": True, "state": "blocked", "reasons": [], "isolation": None, "preflight": None, "runs": [],
           "provenance": provenance.describe()}
    runs = []
    if not opts.allow_exec:
        dyn["reasons"].append("--command was given without --allow-exec; nothing was executed")
        report.security_event("execution_blocked", "commands supplied without --allow-exec", "blocked", key="noexec")
        return dyn, runs
    if not raw_commands:
        dyn["reasons"].append("--allow-exec needs at least one explicit --command; notary never guesses commands")
        return dyn, runs
    parsed = []
    for raw in raw_commands:
        try:
            parsed.append(parse_command(raw, getattr(opts, "allow_any_command", False), repo_root))
        except UsageError as exc:
            dyn["reasons"].append("command refused: %s" % exc.message)
            report.security_event("command_refused", exc.message, "blocked", key=raw[:200])
    if len(parsed) != len(raw_commands):
        return dyn, runs
    unique, seen = [], set()
    for argv, runner in parsed:
        key = tuple(argv)
        if key in seen:
            report.warn("duplicate_command", "The command %r was given more than once and runs once." % " ".join(argv)[:120])
            continue
        seen.add(key)
        unique.append((argv, runner))
        if runner == "unrecognized":
            report.warn("unrecognized_runner", "%r is not a known test runner; it ran because --allow-any-command was "
                                               "given." % argv[0][:60])
    decision = isolation_decision(opts.accept_host_execution)
    dyn["isolation"] = decision
    if not decision["allowed"]:
        dyn["reasons"].append("no isolated environment was detected from filesystem signals and host execution was not "
                              "accepted; environment variables such as CI=true are hints only. Pass "
                              "--accept-host-execution to run the commands on this machine at your own risk")
        report.security_event("execution_blocked", "no filesystem isolation signal and host execution not accepted (%s)"
                              % decision["basis"], "blocked", key="isolation")
        return dyn, runs
    report.security_event("execution_allowed", "commands allowed by %s%s; isolation is never verified by notary" % (
        decision["basis"], " (%s)" % ", ".join(s["signal"] for s in decision["signals"][:4]) if decision["signals"] else ""),
        "recorded", key="allowed")
    pre = preflight(index, [a for a, _ in unique], opts.allow_suspicious_tests)
    dyn["preflight"] = pre
    for item in pre["blocking"]:
        report.security_event("suspicious_test_behaviour", "%s line %s: %s" % (item["path"], item["line"], item["detail"]),
                              "blocked" if pre["blocked"] else "allowed_by_user",
                              key=(item["path"], item["line"], item["kind"]))
    if pre["blocked"]:
        dyn["reasons"].append("preflight found %d suspicious pattern(s) in the tests that would run or the modules they "
                              "import; review them, then pass --allow-suspicious-tests to run anyway" % len(pre["blocking"]))
        return dyn, runs
    env = proc.minimal_env({
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "NO_COLOR": "1",
        "FORCE_COLOR": "0", "PYTEST_ADDOPTS": "-p no:cacheprovider",
    }, passthrough=opts.pass_env or ())
    for argv, _ in unique:
        exe = proc.resolve_executable(argv[0], env)
        if exe.lower().endswith((".bat", ".cmd")) and any(re.search(r"[&|<>^%!\"]", a) for a in argv[1:]):
            dyn["reasons"].append("refused: %s is a batch file and an argument contains cmd.exe metacharacters" % argv[0])
            report.security_event("command_refused", "batch file with cmd.exe metacharacters", "blocked", key=argv[0])
            return dyn, runs
    repeat = max(1, min(int(opts.repeat or 1), 10))
    executed_any = False
    results_dir = tempfile.mkdtemp(prefix="notary-results-")
    compiled = env["PYTHONPYCACHEPREFIX"] = tempfile.mkdtemp(prefix="notary-pyc-")  # see runfiles
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    reads, data_for = testdata.TestData(index, provenance), {}
    try:
        for rep in range(repeat):
            for number, (argv, runner) in enumerate(unique):
                argv_exec, kind, path = _inject_results(argv, runner, results_dir, "%d-%d" % (rep, number))
                argv_exec = own_bytecode(argv_exec, compiled)
                before = snapshot(repo_root)
                limits = {"timeout": float(opts.exec_timeout), "max_stdout": 2_000_000, "max_stderr": 1_000_000}
                res = proc.run(argv_exec, cwd=repo_root, env=env, **limits)
                if _reporter_unknown(runner, kind, res):
                    argv_exec, kind, path = list(argv), None, None  # as the user wrote it; these versions print TAP
                    res = proc.run(argv_exec, cwd=repo_root, env=env, **limits)
                modified = changed_by_run(before, snapshot(repo_root), index, provenance)
                output = (res.stdout or b"").decode("utf-8", "replace") + "\n" + (res.stderr or b"").decode("utf-8", "replace")
                stdout_results = artifacts.parse(output) if output.strip() else None
                if stdout_results is not None and stdout_results["format"] in ("unknown", "rejected"):
                    stdout_results = None
                structured = _read_structured(kind, path, repo_root) if kind else None
                structured_missing = bool(kind) and structured is None and res.returncode == 0 and not res.timed_out \
                    and res.error is None
                results = structured or stdout_results
                totals = results["totals"] if results else None
                failure_class, failure_detail = classify_failure(res, output, index, totals)
                absent = missing_tests(argv, res, output, index, totals)
                if absent:
                    failure_class, failure_detail = "test_not_found", "the command names tests that do not exist: %s" % ", ".join(absent)[:200]
                stopped = stopped_early(argv, runner, res, output, totals, index, provenance)
                if stopped:
                    failure_class, failure_detail = "not_started", stopped
                scope, named = test_files_in_scope(index, argv)
                matches = artifacts.cross_check(results, index, index.coverage_complete(), named) if results else []
                case_outcomes = artifacts.outcomes_by_test(matches)
                issues = _consistency(results, stdout_results)
                setup, seen = setup_files(index, argv), runfiles.loaded(compiled)
                # What the command seems to run, what it loaded and what it reported all have to be judged.
                files = sorted({*named, *(t["path"] for _, t in matches if t is not None),
                                *(f for f in runfiles.in_repository(seen, index, repo_root)[0] if _is_support(index, f))})
                if (*files, *sorted(setup)) not in data_for:
                    data_for[(*files, *sorted(setup))] = changed_data(index, provenance, reads, files, setup)
                data = data_for[(*files, *sorted(setup))]
                used = used_files(index, provenance, runner, argv, repo_root, seen, {*files, *setup}, data, scope)
                if failure_class in ("assertion", "unknown") and any(r in used for r in OTHER_CODE):
                    failure_class, failure_detail = "other_code_tested", describe_untrusted({"reasons": [], "used_files": used})
                trust = run_trust(index, provenance, files, tamper_items, modified, issues, structured_missing,
                                  setup, data, scope, used)
                full_suite = is_full_suite(index, argv, scope)
                targeted = [] if absent or stopped else [t["id"] for t in index.tests if scope and t["path"] in named
                            and t["path"].rsplit("/", 1)[-1] != "conftest.py"]
                run_id = stable_id("EXEC", " ".join(argv), rep)
                safe_argv = [sanitize(a, 300)["text"] for a in argv]
                summary = "%s exited %s%s" % (" ".join(safe_argv)[:200], res.returncode if not res.timed_out else "timeout",
                                             (" (%d passed, %d failed, %d errors, %d skipped)" % (
                                                 totals["passed"], totals["failed"], totals["errors"], totals["skipped"]))
                                             if totals else "")
                if not trust["independent"]:
                    summary += "; not independent: %s" % ", ".join(trust["reasons"])
                eid = store.add("independent_test_execution", summary, event="execution:%s:%d" % (run_id, rep),
                                excerpt=output.strip()[-240:],
                                provenance="observed" if trust["independent"] else "agent_controlled",
                                method="test_execution",
                                details={"exit_code": res.returncode, "timed_out": res.timed_out, "repetition": rep + 1,
                                         "results_source": ("structured:" + kind) if structured else "console",
                                         "trust": trust["reasons"]})
                hits = detect_instructions(output)
                if hits:
                    report.security_event("untrusted_instruction_observed",
                                          "instruction-like text in the output of %s: %s" % (" ".join(safe_argv)[:80],
                                                                                             ", ".join(hits[:5])),
                                          "ignored", evidence=[eid], key=("exec", run_id, rep))
                if modified:
                    report.security_event("repository_modified_during_execution",
                                          "%s changed while %s ran" % (
                                              ", ".join(modified[:3]) + (" and %d more" % (len(modified) - 3) if len(modified) > 3 else ""),
                                              " ".join(safe_argv)[:80]),
                                          "results_not_trusted", evidence=[eid], key=("modified", run_id, rep))
                    report.degrade("partial", "the repository changed during a verification run; its results were not "
                                              "used as verification")
                    findings.add("evidence_integrity", "repository_modified_during_execution",
                                 "The repository changed while %s ran; its results do not verify anything" %
                                 " ".join(safe_argv)[:80], "medium", [eid], "high",
                                 "a snapshot of file names, sizes and modification times differed before and after the run",
                                 method="test_execution", details={"command": safe_argv, "paths": modified[:20]}, key=("modified", run_id))
                if structured_missing:
                    findings.add("evidence_integrity", "execution_results_untrusted",
                                 "%s exited successfully without writing the results file notary requested" %
                                 " ".join(safe_argv)[:80], "high", [eid], "high",
                                 "an early exit after printing a passing summary looks like this; the console output "
                                 "was not trusted", method="test_execution", details={"command": safe_argv},
                                 key=("structured", run_id))
                record = {
                    "id": run_id, "argv": safe_argv, "argv_executed": [sanitize(a, 300)["text"] for a in argv_exec],
                    "runner": runner, "cwd": ".", "repetition": rep + 1, "repetitions": repeat,
                    "exit_code": res.returncode, "timed_out": res.timed_out,
                    "duration_ms": None if report.ctx.deterministic else res.duration_ms,
                    "timeout_s": float(opts.exec_timeout), "executable": os.path.basename(res.executable or argv[0]),
                    "stdout_truncated": res.stdout_truncated, "stderr_truncated": res.stderr_truncated,
                    "output_excerpt": sanitize(output.strip()[-2000:], 2000),
                    "format": results["format"] if results else None,
                    "results_source": ("structured:" + kind) if structured else ("console" if results else None),
                    "totals": totals, "failure_class": failure_class, "failure_detail": failure_detail,
                    "full_suite": full_suite, "trust": trust, "evidence_id": eid,
                    "test_outcomes": [{"test_id": k, "outcome": v} for k, v in sorted(case_outcomes.items())][:500],
                }
                internal = dict(record)
                internal.update({"results": results, "case_outcomes": case_outcomes, "targeted_test_ids": targeted,
                                 # The files whose tests were all left to the runner: one without a result is not collected in this
                                 # project, or it has a result that could not be matched.
                                 "whole_files": set(named) if not picks_by_name(index, argv) and (any(t is None for _, t in matches) or (
                                     res.returncode == 0 and not res.timed_out and takes_whole_files(index, argv))) else set(),
                                 "test_data": data, "data_status": provenance.base_status})
                runs.append(internal)
                dyn["runs"].append(record)
                executed_any = executed_any or res.error is None
    finally:
        shutil.rmtree(results_dir, ignore_errors=True)
        shutil.rmtree(compiled, ignore_errors=True)
    dyn["repository_modified"] = any("repository_modified" in r["trust"]["reasons"] for r in runs)
    dyn["state"] = "completed" if executed_any else "blocked"
    if not executed_any:
        dyn["reasons"].append("no command could be started")
    return dyn, runs
