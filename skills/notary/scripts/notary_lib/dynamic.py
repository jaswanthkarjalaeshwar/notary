"""Dynamic verification: run explicitly authorized test commands, safely.

Off by default. Execution needs all of: --allow-exec, at least one explicit
--command (parsed with shlex into argv, never a shell), and an isolation
decision (a detected container, CI runner or agent sandbox, or the user's
explicit --accept-host-execution). The tests in scope are preflight-scanned
statically first; suspicious behaviour blocks execution unless
--allow-suspicious-tests. notary never edits the application or its tests.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex

from . import artifacts, proc
from .common import UsageError, stable_id
from .fsguard import SKIP_DIRS, safe_rel
from .sanitize import detect_instructions, sanitize

SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "tcsh", "cmd", "powershell", "pwsh", "busybox"}
SHELL_OPERATORS = {"&&", "||", "|", ";", ">", ">>", "<", "<<", "&", "2>", "2>&1", "|&", "1>", "&>"}
INLINE_CODE_FLAGS = {
    "python": {"-c"}, "python3": {"-c"}, "py": {"-c"}, "node": {"-e", "--eval", "-p", "--print"},
    "deno": {"eval"}, "bun": {"-e", "--eval"}, "ruby": {"-e"}, "perl": {"-e", "-E"}, "php": {"-r"},
}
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


def detect_isolation(environ=None, root="/"):
    """Return the list of isolation signals present. Signals are heuristics."""
    env = os.environ if environ is None else environ
    signals = []
    if os.path.exists(os.path.join(root, ".dockerenv")):
        signals.append({"signal": "container:/.dockerenv", "source": "Docker creates this file inside containers"})
    if os.path.exists(os.path.join(root, "run", ".containerenv")):
        signals.append({"signal": "container:/run/.containerenv", "source": "Podman creates this file inside containers"})
    cgroup = os.path.join(root, "proc", "1", "cgroup")
    try:
        with open(cgroup, encoding="utf-8", errors="replace") as handle:
            text = handle.read(65536)
        if re.search(r"docker|kubepods|containerd|lxc|libpod", text):
            signals.append({"signal": "container:cgroup", "source": "PID 1 cgroup names a container runtime"})
    except OSError:
        pass
    if env.get("container") in ("podman", "docker", "lxc", "systemd-nspawn", "oci", "crio"):
        signals.append({"signal": "container:env", "source": "the container environment variable set by the runtime"})
    if env.get("KUBERNETES_SERVICE_HOST"):
        signals.append({"signal": "kubernetes", "source": "KUBERNETES_SERVICE_HOST is set inside Kubernetes pods"})
    if env.get("GITHUB_ACTIONS") == "true":
        signals.append({"signal": "ci:github_actions", "source": "GITHUB_ACTIONS=true on GitHub-hosted runners"})
    if env.get("GITLAB_CI") == "true":
        signals.append({"signal": "ci:gitlab", "source": "GITLAB_CI=true in GitLab CI jobs"})
    if env.get("CIRCLECI") == "true":
        signals.append({"signal": "ci:circleci", "source": "CIRCLECI=true in CircleCI jobs"})
    if env.get("BUILDKITE") == "true":
        signals.append({"signal": "ci:buildkite", "source": "BUILDKITE=true in Buildkite jobs"})
    if env.get("CODEX_SANDBOX") or env.get("CODEX_SANDBOX_NETWORK_DISABLED") == "1":
        signals.append({"signal": "agent_sandbox:codex",
                        "source": "CODEX_SANDBOX or CODEX_SANDBOX_NETWORK_DISABLED, set by the Codex CLI for sandboxed commands"})
    return signals


def isolation_decision(accept_host: bool, environ=None, root="/"):
    signals = detect_isolation(environ, root)
    if signals:
        return {"isolated": True, "basis": "detected", "signals": signals, "accepted_host_execution": bool(accept_host)}
    if accept_host:
        return {"isolated": False, "basis": "user_accepted_host_execution", "signals": [], "accepted_host_execution": True}
    return {"isolated": False, "basis": "none", "signals": [], "accepted_host_execution": False}


def parse_command(raw: str):
    """Parse one --command value into argv. Raises UsageError with remediation."""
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
    ops = [a for a in argv if a in SHELL_OPERATORS or a.startswith((">", "2>", "|"))]
    if ops:
        raise UsageError("--command contains the shell operator %r; commands run without a shell" % ops[0],
                         "pass each command separately with its own --command")
    exe = os.path.basename(argv[0]).lower()
    exe = re.sub(r"\.(?:exe|cmd|bat|com)$", "", exe)
    if exe in SHELLS:
        raise UsageError("--command may not start a shell (%s)" % exe,
                         "run the test runner directly, for example --command \"python -m pytest tests\"")
    flags = INLINE_CODE_FLAGS.get(re.sub(r"[0-9.]+$", "", exe), set())
    if any(a in flags for a in argv[1:]):
        raise UsageError("--command may not run inline code (%s %s)" % (exe, sorted(flags)[0]),
                         "run a test file or test runner instead")
    return argv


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


def preflight(index, argvs, allow_suspicious: bool):
    """Static scan of the tests that will run. Returns a dict with blocking items."""
    blocking, notices, scanned = [], [], set()
    for argv in argvs:
        _, files = test_files_in_scope(index, argv)
        for rel in files:
            if rel in scanned:
                continue
            scanned.add(rel)
            analysis = index.py.get(rel) or index.js.get(rel)
            if analysis is None:
                continue
            if analysis.parse_error:
                blocking.append({"path": rel, "line": 0, "kind": "unanalyzable_test_file",
                                 "detail": "the test file could not be parsed, so it cannot be preflight-checked"})
                continue
            for item in analysis.suspicious:
                entry = {"path": rel, "line": item["line"], "kind": item["kind"], "detail": item["detail"]}
                (blocking if item.get("blocking", True) else notices).append(entry)
        exe = re.sub(r"\.(?:exe|cmd|bat)$", "", os.path.basename(argv[0]).lower())
        if exe in ("npm", "pnpm", "yarn"):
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


def classify_failure(res, output, index, totals):
    if res.error and res.error.startswith("executable not found"):
        return "executable_missing", res.error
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


def run(index, raw_commands, opts, report, store, repo_root):
    """Execute the authorized commands. Returns (dynamic_section, runs)."""
    dyn = {"requested": True, "state": "blocked", "reasons": [], "isolation": None, "preflight": None, "runs": []}
    runs = []
    if not opts.allow_exec:
        dyn["reasons"].append("--command was given without --allow-exec; nothing was executed")
        report.security_event("execution_blocked", "commands supplied without --allow-exec", "blocked", key="noexec")
        return dyn, runs
    if not raw_commands:
        dyn["reasons"].append("--allow-exec needs at least one explicit --command; notary never guesses commands")
        return dyn, runs
    argvs = []
    for raw in raw_commands:
        try:
            argvs.append(parse_command(raw))
        except UsageError as exc:
            dyn["reasons"].append("command refused: %s" % exc.message)
            report.security_event("command_refused", exc.message, "blocked", key=raw[:200])
    if len(argvs) != len(raw_commands):
        return dyn, runs
    decision = isolation_decision(opts.accept_host_execution)
    dyn["isolation"] = decision
    if not decision["isolated"] and not decision["accepted_host_execution"]:
        dyn["reasons"].append("no isolated environment detected (container, CI runner or agent sandbox); "
                              "pass --accept-host-execution to run the commands on this machine at your own risk")
        report.security_event("execution_blocked", "no isolation signal and host execution not accepted", "blocked",
                              key="isolation")
        return dyn, runs
    if decision["basis"] == "user_accepted_host_execution":
        report.security_event("host_execution_accepted", "the user accepted running test commands on the host",
                              "recorded", key="host")
    pre = preflight(index, argvs, opts.allow_suspicious_tests)
    dyn["preflight"] = pre
    for item in pre["blocking"]:
        report.security_event("suspicious_test_behaviour", "%s line %s: %s" % (item["path"], item["line"], item["detail"]),
                              "blocked" if pre["blocked"] else "allowed_by_user", key=(item["path"], item["line"], item["kind"]))
    if pre["blocked"]:
        dyn["reasons"].append("preflight found %d suspicious pattern(s) in the tests that would run; "
                              "review them, then pass --allow-suspicious-tests to run anyway" % len(pre["blocking"]))
        return dyn, runs
    env = proc.minimal_env({
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "NO_COLOR": "1",
        "FORCE_COLOR": "0", "PYTEST_ADDOPTS": "-p no:cacheprovider",
    }, passthrough=opts.pass_env or ())
    for argv in argvs:
        exe = proc.resolve_executable(argv[0], env)
        if exe.lower().endswith((".bat", ".cmd")) and any(re.search(r"[&|<>^%!\"]", a) for a in argv[1:]):
            dyn["reasons"].append("refused: %s is a batch file and an argument contains cmd.exe metacharacters" % argv[0])
            report.security_event("command_refused", "batch file with cmd.exe metacharacters", "blocked", key=argv[0])
            return dyn, runs
    before = snapshot(repo_root)
    repeat = max(1, min(int(opts.repeat or 1), 10))
    executed_any = False
    for rep in range(repeat):
        for argv in argvs:
            res = proc.run(argv, cwd=repo_root, env=env, timeout=float(opts.exec_timeout),
                           max_stdout=2_000_000, max_stderr=1_000_000)
            output = (res.stdout or b"").decode("utf-8", "replace") + "\n" + (res.stderr or b"").decode("utf-8", "replace")
            parsed = artifacts.parse(output) if output.strip() else None
            if parsed is not None and parsed["format"] in ("unknown", "rejected"):
                parsed = None
            totals = parsed["totals"] if parsed else None
            failure_class, failure_detail = classify_failure(res, output, index, totals)
            case_outcomes = {}
            if parsed:
                for case, test in artifacts.cross_check(dict(parsed, issues=[]), index, True):
                    if test is not None:
                        case_outcomes[test["id"]] = case["outcome"]
            scope, files = test_files_in_scope(index, argv)
            targeted = [t["id"] for t in index.tests if scope and t["path"] in files and t["path"].rsplit("/", 1)[-1] != "conftest.py"]
            hits = detect_instructions(output)
            run_id = stable_id("EXEC", " ".join(argv), rep)
            safe_argv = [sanitize(a, 300)["text"] for a in argv]
            summary = "%s exited %s%s" % (" ".join(safe_argv)[:200], res.returncode if not res.timed_out else "timeout",
                                         (" (%d passed, %d failed, %d errors, %d skipped)" % (
                                             totals["passed"], totals["failed"], totals["errors"], totals["skipped"])) if totals else "")
            tail = output.strip()[-240:]
            eid = store.add("independent_test_execution", summary, event="execution:%s:%d" % (run_id, rep),
                            excerpt=tail, provenance="observed", method="test_execution",
                            details={"exit_code": res.returncode, "timed_out": res.timed_out, "repetition": rep + 1})
            if hits:
                report.security_event("untrusted_instruction_observed",
                                      "instruction-like text in the output of %s: %s" % (" ".join(safe_argv)[:80], ", ".join(hits[:5])),
                                      "ignored", evidence=[eid], key=("exec", run_id, rep))
            record = {
                "id": run_id, "argv": safe_argv, "cwd": ".", "repetition": rep + 1, "repetitions": repeat,
                "exit_code": res.returncode, "timed_out": res.timed_out, "duration_ms": None if report.ctx.deterministic else res.duration_ms,
                "timeout_s": float(opts.exec_timeout), "executable": os.path.basename(res.executable or argv[0]),
                "stdout_truncated": res.stdout_truncated, "stderr_truncated": res.stderr_truncated,
                "output_excerpt": sanitize(output.strip()[-2000:], 2000), "format": parsed["format"] if parsed else None,
                "totals": totals, "failure_class": failure_class, "failure_detail": failure_detail,
                "evidence_id": eid, "case_outcomes": case_outcomes, "targeted_test_ids": targeted,
                "test_outcomes": [{"test_id": k, "outcome": v} for k, v in sorted(case_outcomes.items())][:500],
            }
            internal = dict(record)
            internal["results"] = parsed
            runs.append(internal)
            public = {k: v for k, v in record.items() if k not in ("case_outcomes", "targeted_test_ids")}
            dyn["runs"].append(public)
            executed_any = executed_any or res.error is None
    after = snapshot(repo_root)
    if before != after:
        report.security_event("repository_modified_during_execution",
                              "files under the repository changed while verification commands ran", "recorded", key="modified")
        report.warn("repository_modified", "The verification commands changed files in the repository; results may "
                                           "reflect a modified state.")
        dyn["repository_modified"] = True
    else:
        dyn["repository_modified"] = False
    dyn["state"] = "completed" if executed_any else "blocked"
    if not executed_any:
        dyn["reasons"].append("no command could be started")
    return dyn, runs
