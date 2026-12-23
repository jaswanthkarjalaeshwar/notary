"""Shared test helpers. Tests run with: python -m unittest discover -s tests -t . -v"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "notary")
SCRIPTS = os.path.join(SKILL, "scripts")
FIXTURES = os.path.join(ROOT, "fixtures")
for path in (SCRIPTS, FIXTURES):
    if path not in sys.path:
        sys.path.insert(0, path)

from notary_lib import cli  # noqa: E402
from notary_lib.schema import load as load_schema, validate  # noqa: E402

import build as fixture_build  # noqa: E402
import scenarios as fixture_scenarios  # noqa: E402

HAVE_GIT = shutil.which("git") is not None
ISOLATION_HINTS = ("GITHUB_ACTIONS", "GITLAB_CI", "CIRCLECI", "BUILDKITE", "KUBERNETES_SERVICE_HOST", "container",
                   "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED", "CI")
REPORT_SCHEMA = load_schema("report.schema.json")


def py_command(*args):
    """A --command string that runs this interpreter (forward slashes, quoted)."""
    exe = sys.executable.replace("\\", "/")
    quoted = "'%s'" % exe if " " in exe else exe
    return " ".join([quoted] + list(args))


class NotaryTestCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="notary-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def scenario(self, name, use_git=True):
        target = os.path.join(self.tmp, name)
        suffix = 1
        while os.path.exists(target):
            suffix += 1
            target = os.path.join(self.tmp, "%s-%d" % (name, suffix))
        os.makedirs(target)
        return fixture_build.materialize(name, target, use_git=use_git and HAVE_GIT)

    def write(self, rel, content, base=None):
        path = os.path.join(base or self.tmp, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return path

    def run_cli(self, *argv, expect=None):
        """Run the CLI in-process with --format json. Returns (exit_code, report_or_None, stderr)."""
        args = list(argv)
        if args and args[0] not in ("capabilities", "manifest") and "--format" not in args:
            args += ["--format", "json"]
        out, err = io.StringIO(), io.StringIO()
        # Hermetic: isolation hints from the host (for example GITHUB_ACTIONS on CI) must not change results.
        cleared = {k: v for k, v in os.environ.items() if k not in ISOLATION_HINTS}
        with mock.patch.dict(os.environ, cleared, clear=True), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cli.main(args)
        text = out.getvalue()
        report = None
        if text.strip().startswith("{"):
            report = json.loads(text)
        if expect is not None:
            self.assertEqual(code, expect, "exit code %s, stderr: %s" % (code, err.getvalue()))
        if report is not None and report.get("schema") == "notary.report":
            errors = validate(report, REPORT_SCHEMA)
            self.assertEqual(errors, [], "report does not match schema")
        return code, report, err.getvalue()

    def verify(self, sc, *extra, expect=0, criteria=True, summary=True):
        argv = ["verify", "--repo", sc["repo"], "--deterministic"]
        if criteria and sc.get("criteria"):
            argv += ["--criteria", sc["criteria"]]
        if summary and sc.get("summary"):
            argv += ["--summary", sc["summary"]]
        argv += list(extra)
        return self.run_cli(*argv, expect=expect)

    def exec_args(self, sc, trusted=None):
        args = ["--allow-exec", "--accept-host-execution"]
        for path in trusted or []:
            args += ["--trusted-tests", path]
        for command in sc["commands"]:
            parts = command.split()
            if parts[0] == "python":
                command = py_command(*parts[1:])
            args += ["--command", command]
        if sc.get("repeat", 1) > 1:
            args += ["--repeat", str(sc["repeat"])]
        return args


def entry(report, label):
    for item in report["ledger"]:
        if item["label"] == label:
            return item
    raise AssertionError("no ledger entry %s in %s" % (label, [e["label"] for e in report["ledger"]]))


def finding_kinds(report):
    return {f["kind"] for f in report["findings"]}


def event_kinds(report):
    return {e["kind"] for e in report["security_events"]}
