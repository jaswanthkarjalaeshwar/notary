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

import hashlib
import os
import re
import shlex
import shutil
import tempfile

from . import artifacts, proc
from . import provenance as prov
from .common import UsageError, stable_id
from .fsguard import SKIP_DIRS, safe_rel
from .sanitize import detect_instructions, sanitize

SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "tcsh", "cmd", "powershell", "pwsh", "busybox", "ash"}
LAUNCHERS = {
    "env", "nohup", "xargs", "timeout", "gtimeout", "nice", "ionice", "wsl", "conhost", "start", "sudo", "doas",
    "runas", "su", "chroot", "strace", "ltrace", "time", "watch", "setsid", "stdbuf", "unbuffer", "script", "flock",
    "chrt", "taskset", "caffeinate", "systemd-run", "firejail", "nsenter", "unshare", "explorer",
}
_META = re.compile(r"[;|&<>`$\n\r]")
_PYTHON = re.compile(r"^(?:python|pythonw|py)(?:\d+(?:\.\d+)*t?)?$")
PYTHON_MODULE_RUNNERS = {"pytest", "unittest", "nose2"}
JS_RUNNERS = {"jest", "vitest", "mocha", "ava", "playwright"}
NPM_LIKE = {"npm", "pnpm", "yarn"}
NPX_LIKE = {"npx", "pnpx", "bunx"}
OTHER_RUNNERS = {
    ("go", "test"), ("cargo", "test"), ("dotnet", "test"), ("mvn", "test"), ("mvn", "verify"), ("gradle", "test"),
    ("gradlew", "test"), ("rspec", None), ("pytest", None), ("py.test", None), ("jest", None), ("vitest", None),
    ("mocha", None), ("ava", None),
}
_FILTER_FLAGS = {"-k", "-m", "--deselect", "--lf", "--last-failed", "--ignore", "--ignore-glob", "-t",
                 "--testNamePattern", "--testPathPattern", "--testPathIgnorePatterns", "--grep", "-g",
                 "--findRelatedTests", "--onlyChanged", "-o", "--only-failures", "--sw", "--stepwise", "--sw-skip",
                 "--shard", "--changed"}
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


# -- command validation ------------------------------------------------------------------------
def _exe_name(token):
    name = os.path.basename(token.replace("\\", "/")).lower()
    return re.sub(r"\.(?:exe|cmd|bat|com|ps1)$", "", name)


def _path_outside(repo_root, value):
    if not value or value.startswith("-") or "::" in value:
        return False
    looks_like_path = "/" in value or "\\" in value or value.startswith(".") or bool(
        re.search(r"\.(?:py|[cm]?[jt]sx?|sh)$", value))
    if not looks_like_path:
        return False
    if os.path.isabs(value) or re.match(r"^[A-Za-z]:[/\\]", value):
        target = os.path.realpath(value)
    else:
        target = os.path.realpath(os.path.join(repo_root, value))
    root = os.path.normcase(os.path.realpath(repo_root))
    norm = os.path.normcase(target)
    return not (norm == root or norm.startswith(root.rstrip("\\/") + os.sep))


def _check_python(argv, allow_any):
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "-":
            raise UsageError("--command may not read a script from standard input (python -)")
        if arg.startswith("--"):
            i += 1
            continue
        if arg.startswith("-") and len(arg) > 1:
            flags = arg[1:]
            for pos, ch in enumerate(flags):
                if ch == "c":
                    raise UsageError("--command may not run inline code (python -%s)" % flags,
                                     "run a test runner instead, for example python -m pytest")
                if ch == "m":
                    module = flags[pos + 1:] or (argv[i + 1] if i + 1 < len(argv) else "")
                    if module.split(".")[0] in PYTHON_MODULE_RUNNERS:
                        return module.split(".")[0]
                    if allow_any:
                        return "python_module"
                    raise UsageError("--command runs python -m %s, which is not a known test runner" % module[:40],
                                     "use python -m pytest or python -m unittest, or pass --allow-any-command")
                if ch in "WXQ":
                    if pos + 1 == len(flags):
                        i += 1
                    break
            i += 1
            continue
        if allow_any:
            return "python_script"
        raise UsageError("--command runs the script %s, which is not a known test runner" % arg[:60],
                         "use python -m pytest or python -m unittest, or pass --allow-any-command")
    raise UsageError("--command starts python without a test runner")


_PYTEST_VALUE_SHORT = set("kmpcoWrn")


def _pytest_options(args):
    """(option, value) pairs for pytest's -p, -o/--override-ini and -c/--config-file, short clusters included."""
    out = []
    longs = {"--override-ini": "o", "--config-file": "c"}
    i = 0
    while i < len(args):
        arg = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if arg in longs:
            out.append((longs[arg], nxt))
            i += 2
            continue
        long_hit = next((k for k in longs if arg.startswith(k + "=")), None)
        if long_hit:
            out.append((longs[long_hit], arg[len(long_hit) + 1:]))
        elif arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
            for pos, ch in enumerate(arg[1:], start=1):
                if ch in _PYTEST_VALUE_SHORT:
                    rest = arg[pos + 1:]
                    if ch in "poc":
                        out.append((ch, rest.lstrip("=") if rest else nxt))
                    if not rest:
                        i += 1
                    break
        i += 1
    return out


def _check_pytest(argv, allow_any):
    for option, value in _pytest_options(runner_args(argv)):
        if option == "p" and not value.startswith("no:") and not allow_any:
            raise UsageError("--command loads the pytest plugin %r, which runs code before any test" % value[:60],
                             "remove -p (plugins disabled with -p no:NAME are fine), or pass --allow-any-command "
                             "after reviewing the plugin")
        if option == "o":
            key, _, setting = value.partition("=")
            if key.strip() in ("addopts", "required_plugins") or re.search(r"(?:^|\s)-p", setting):
                if not allow_any:
                    raise UsageError("--command overrides the pytest option %s, which can load plugins" % key.strip()[:40],
                                     "put test options on the command line instead")


def config_files(argv):
    """Runner configuration files named on the command line; they are harness files for the trust check."""
    exe = _exe_name(argv[0])
    args = runner_args(argv)
    found = []
    if _PYTHON.match(exe) or exe in ("pytest", "py.test"):
        found = [v for o, v in _pytest_options(args) if o == "c" and v]
    else:
        for i, arg in enumerate(args):
            if arg in ("--config", "-c") and i + 1 < len(args):
                found.append(args[i + 1])
            elif arg.startswith("--config="):
                found.append(arg.split("=", 1)[1])
    return [rel for rel in (safe_rel(f) for f in found) if rel]


def parse_command(raw: str, allow_any: bool = False, repo_root: str = "."):
    """Parse one --command value into (argv, runner). Raises UsageError with remediation."""
    if not isinstance(raw, str) or not raw.strip():
        raise UsageError("empty --command value")
    if len(raw) > 8192:
        raise UsageError("--command value is too long")
    try:
        argv = shlex.split(raw, posix=True)
    except ValueError as exc:
        raise UsageError("cannot parse --command %r: %s" % (raw[:80], exc),
                         "balance the quotes; backslashes are escape characters, so use forward slashes in paths")
    if not argv:
        raise UsageError("empty --command value")
    if len(argv) > 128 or any(len(a) > 4096 for a in argv):
        raise UsageError("--command has too many or too long arguments")
    if argv[0].startswith("-"):
        raise UsageError("--command must start with a program, not an option (%s)" % argv[0][:40])
    bad = [a for a in argv if _META.search(a)]
    if bad:
        raise UsageError("--command contains a shell metacharacter in %r; commands run without a shell" % bad[0][:40],
                         "pass each command separately with its own --command and avoid ; | & < > ` $")
    exe = _exe_name(argv[0])
    if exe in SHELLS:
        raise UsageError("--command may not start a shell (%s)" % exe,
                         "run the test runner directly, for example --command \"python -m pytest tests\"")
    if exe in LAUNCHERS:
        raise UsageError("--command may not use the launcher %s" % exe, "run the test runner directly")
    for value in argv[1:]:
        candidate = value.split("=", 1)[1] if value.startswith("-") and "=" in value else value
        if _path_outside(repo_root, candidate):
            raise UsageError("--command refers to a path outside the repository: %s" % candidate[:80])
    runner = None
    if _PYTHON.match(exe):
        runner = _check_python(argv, allow_any)
    elif exe in ("node", "nodejs"):
        for arg in argv[1:]:
            if arg in ("--eval", "--print") or arg.startswith(("--eval=", "--print=")) or (
                    re.match(r"^-[a-zA-Z]+$", arg) and re.search(r"[ep]", arg[1:])):
                raise UsageError("--command may not run inline code (node %s)" % arg[:20])
        runner = "node_test" if "--test" in argv[1:] else None
    elif exe in NPX_LIKE:
        if any(a in ("-c", "--call") or a.startswith("--call=") for a in argv[1:]):
            raise UsageError("--command may not pass a command string to %s" % exe)
        rest = [a for a in argv[1:] if not a.startswith("-")]
        runner = rest[0] if rest and _exe_name(rest[0]) in JS_RUNNERS else None
    elif exe in NPM_LIKE:
        sub = argv[1] if len(argv) > 1 else ""
        script = argv[2] if len(argv) > 2 else ""
        if sub in ("test", "t", "tst") or (sub in ("run", "run-script") and script.startswith("test")):
            runner = "package_script"
        elif exe == "yarn" and sub in JS_RUNNERS:
            runner = sub
        elif exe == "pnpm" and sub == "exec" and script in JS_RUNNERS:
            runner = script
    elif exe in ("deno", "bun"):
        if len(argv) > 1 and argv[1] in ("eval", "-e", "--eval"):
            raise UsageError("--command may not run inline code (%s %s)" % (exe, argv[1]))
        runner = exe + "_test" if len(argv) > 1 and argv[1] == "test" else None
    else:
        sub = argv[1] if len(argv) > 1 else None
        if (exe, sub) in OTHER_RUNNERS or (exe, None) in OTHER_RUNNERS:
            runner = exe
    if runner in ("pytest", "py.test") or exe in ("pytest", "py.test"):
        _check_pytest(argv, allow_any)
    if runner is None:
        if not allow_any:
            raise UsageError("--command %r is not a known test runner" % exe,
                             "use pytest, python -m unittest, jest, vitest, npm test, node --test, go test or "
                             "cargo test, or pass --allow-any-command after reviewing the command")
        runner = "unrecognized"
    return argv, runner


# -- scope, preflight and results ------------------------------------------------------------------
def _scope_paths(index, argv):
    paths = []
    for tok in argv[1:]:
        if tok.startswith("-"):
            continue
        cand = tok.split("::")[0]
        rel = safe_rel(cand)
        if rel and (rel in index.file_set or index.fs.isdir(rel)):
            paths.append(rel)
            continue
        if re.match(r"^[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+$", tok):
            parts = tok.split(".")
            for n in range(len(parts), 0, -1):
                base = "/".join(parts[:n])
                if base + ".py" in index.file_set:
                    paths.append(base + ".py")
                    break
                if index.fs.isdir(base):
                    paths.append(base)
                    break
    return sorted(set(paths))


def test_files_in_scope(index, argv):
    scope = _scope_paths(index, argv)
    files = []
    for rel, analysis in list(index.py.items()) + list(index.js.items()):
        if not analysis.is_test:
            continue
        name = rel.rsplit("/", 1)[-1]
        if name == "conftest.py" or not scope or any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in scope):
            files.append(rel)
    return scope, sorted(set(files))


def import_closure(index, files, depth=2):
    seen = set(files)
    frontier = set(files)
    for _ in range(depth):
        nxt = set()
        for rel in frontier:
            nxt |= set(index.imports_of.get(rel, ())) - seen
        seen |= nxt
        frontier = nxt
    return seen - set(files)


def runner_args(argv):
    """Arguments that belong to the test runner (after ``python -m pytest`` or ``npx jest``)."""
    exe = _exe_name(argv[0])
    if _PYTHON.match(exe):
        for i, arg in enumerate(argv[1:], start=1):
            if arg.startswith("-") and not arg.startswith("--") and arg.endswith("m"):
                return argv[i + 2:]
            if arg.startswith("-") and not arg.startswith("--") and "m" in arg[1:]:
                return argv[i + 1:]
        return argv[1:]
    if exe in NPX_LIKE or (exe in NPM_LIKE and len(argv) > 1 and argv[1] in ("exec",)):
        for i, arg in enumerate(argv[1:], start=1):
            if _exe_name(arg) in JS_RUNNERS:
                return argv[i + 1:]
    return argv[1:]


def is_full_suite(index, argv, scope):
    for tok in runner_args(argv):
        if "::" in tok:
            return False
        if tok.split("=", 1)[0] in _FILTER_FLAGS:
            return False
    if "discover" in argv and "-p" in argv:
        return False
    if scope:
        test_files = [rel for rel, a in list(index.py.items()) + list(index.js.items()) if a.is_test and a.tests]
        return all(any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in scope) for rel in test_files)
    return True


def preflight(index, argvs, allow_suspicious: bool):
    """Static scan of the tests that will run and the repository modules they import."""
    blocking, notices, scanned = [], [], set()
    for argv in argvs:
        _, files = test_files_in_scope(index, argv)
        closure = import_closure(index, files, depth=1000)
        if not files:
            exe = _exe_name(argv[0])
            missing = {"path": ".", "line": 0, "kind": "no_test_file_read",
                       "detail": "no test file was found or readable for this command, so nothing about it could be checked"}
            # Seeing nothing is not the same as finding nothing: languages notary reads must show it some test code.
            readable = _PYTHON.match(exe) or exe in ("pytest", "py.test", "node", "nodejs") or exe in NPX_LIKE
            (blocking if readable else notices).append(missing)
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
        if _exe_name(argv[0]) in NPM_LIKE:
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
    """Hash of (path, size, mtime) for files under root, used to detect modification."""
    digest = hashlib.sha256()
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in SKIP_DIRS)
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            rel = os.path.relpath(path, root).replace("\\", "/")
            digest.update(("%s\x00%d\x00%d\n" % (rel, st.st_size, st.st_mtime_ns)).encode("utf-8", "replace"))
            count += 1
            if count > 200000:
                break
    return digest.hexdigest()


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
    if runner == "go" and "-v" not in argv:
        return argv[:2] + ["-v"] + argv[2:], None, None
    return list(argv), None, None


def _read_structured(kind, path):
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
    return parsed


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


def _consistency(results, stdout_results, matches):
    issues = []
    if results is None:
        return issues
    for issue in results.get("issues", []):
        if issue["kind"] in ("count_mismatch", "status_mismatch", "invalid_count", "unknown_tests", "contradicts_source"):
            issues.append(issue["detail"])
    if stdout_results is not None and stdout_results is not results:
        a, b = results.get("totals") or {}, stdout_results.get("totals") or {}
        if a and b and (a.get("tests"), a.get("failed")) != (b.get("tests"), b.get("failed")):
            issues.append("the structured results and the console output report different counts")
    seen = {}
    for case, test in matches:
        if test is None:
            continue
        previous = seen.get(test["id"])
        if previous is not None and previous != case["outcome"]:
            issues.append("test %s is reported twice with different outcomes" % test["qualname"][:80])
        seen[test["id"]] = case["outcome"]
    return issues


def _is_support(index, rel):
    """Test code the tests can reach: files in test folders, conftest files and modules with assertion helpers."""
    analysis = index.py.get(rel) or index.js.get(rel)
    if analysis is None:
        return False
    return analysis.is_test or rel.endswith("conftest.py") or bool(getattr(analysis, "assertion_functions", None))


def run_trust(index, provenance, files, tamper_items, modified, issues, structured_missing, configs=()):
    harness = sorted(set(f for f in index.files if prov.is_harness(f)) | set(configs))
    closure = import_closure(index, files, depth=1000)
    support = sorted(f for f in closure if _is_support(index, f))
    relevant = sorted(set(files) | set(harness) | set(support))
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
    vouched = [f for f in relevant if provenance.vouched_changed(f)]
    return {"independent": not reasons, "reasons": reasons,
            "agent_controlled_files": [{"path": f, "status": provenance.status(f)} for f in agent][:20],
            "vouched_changed_files": vouched[:50],
            "support_files": support[:50], "reachability_unknown": unknown[:10],
            "tamper": tamper[:20], "consistency_issues": issues[:10]}


def describe_untrusted(trust):
    parts = []
    if "agent_controlled_tests" in trust["reasons"]:
        files = ", ".join("%s (%s)" % (f["path"], f["status"].replace("_", " ")) for f in trust["agent_controlled_files"][:3])
        parts.append("tests or test harness written or changed by the change under review: %s" % files)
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
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "NO_COLOR": "1",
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
    try:
        for rep in range(repeat):
            for number, (argv, runner) in enumerate(unique):
                argv_exec, kind, path = _inject_results(argv, runner, results_dir, "%d-%d" % (rep, number))
                before = snapshot(repo_root)
                res = proc.run(argv_exec, cwd=repo_root, env=env, timeout=float(opts.exec_timeout),
                               max_stdout=2_000_000, max_stderr=1_000_000)
                modified = snapshot(repo_root) != before
                output = (res.stdout or b"").decode("utf-8", "replace") + "\n" + (res.stderr or b"").decode("utf-8", "replace")
                stdout_results = artifacts.parse(output) if output.strip() else None
                if stdout_results is not None and stdout_results["format"] in ("unknown", "rejected"):
                    stdout_results = None
                structured = _read_structured(kind, path) if kind else None
                structured_missing = bool(kind) and structured is None and res.returncode == 0 and not res.timed_out \
                    and res.error is None
                results = structured or stdout_results
                totals = results["totals"] if results else None
                failure_class, failure_detail = classify_failure(res, output, index, totals)
                matches = artifacts.cross_check(results, index, index.coverage_complete()) if results else []
                case_outcomes = {test["id"]: case["outcome"] for case, test in matches if test is not None}
                issues = _consistency(results, stdout_results, matches)
                scope, files = test_files_in_scope(index, argv)
                trust = run_trust(index, provenance, files, tamper_items, modified, issues, structured_missing,
                                  config_files(argv))
                full_suite = is_full_suite(index, argv, scope)
                targeted = [t["id"] for t in index.tests if scope and t["path"] in files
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
                                          "files under the repository changed while %s ran" % " ".join(safe_argv)[:80],
                                          "results_not_trusted", evidence=[eid], key=("modified", run_id, rep))
                    report.degrade("partial", "the repository changed during a verification run; its results were not "
                                              "used as verification")
                    findings.add("evidence_integrity", "repository_modified_during_execution",
                                 "The repository changed while %s ran; its results do not verify anything" %
                                 " ".join(safe_argv)[:80], "medium", [eid], "high",
                                 "a snapshot of file names, sizes and modification times differed before and after the run",
                                 method="test_execution", details={"command": safe_argv}, key=("modified", run_id))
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
                internal.update({"results": results, "case_outcomes": case_outcomes, "targeted_test_ids": targeted})
                runs.append(internal)
                dyn["runs"].append(record)
                executed_any = executed_any or res.error is None
    finally:
        shutil.rmtree(results_dir, ignore_errors=True)
    dyn["repository_modified"] = any("repository_modified" in r["trust"]["reasons"] for r in runs)
    dyn["state"] = "completed" if executed_any else "blocked"
    if not executed_any:
        dyn["reasons"].append("no command could be started")
    return dyn, runs
