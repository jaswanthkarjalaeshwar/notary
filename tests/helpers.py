"""Shared test helpers. Tests run with: python -m unittest discover -s tests -t . -v"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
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

from notary_lib import cli, pyscan, wtdiff  # noqa: E402
from notary_lib.diffparse import ParsedDiff  # noqa: E402
from notary_lib.fsguard import RepoFS  # noqa: E402
from notary_lib.provenance import is_harness  # noqa: E402
from notary_lib.repoindex import RepoIndex  # noqa: E402
from notary_lib.schema import load as load_schema, validate  # noqa: E402

import build as fixture_build  # noqa: E402
import scenarios as fixture_scenarios  # noqa: E402

HAVE_GIT = shutil.which("git") is not None
pyscan.strict = True  # an error in the analysis fails the test instead of counting as an odd file


def node_version():
    """(major, minor) of the installed Node, or (0, 0)."""
    if shutil.which("node") is None:
        return 0, 0
    found = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=60).stdout.strip().lstrip("v").split(".")
    return (int(found[0]), int(found[1])) if len(found) > 2 and found[0].isdigit() and found[1].isdigit() else (0, 0)


ISOLATION_HINTS = ("GITHUB_ACTIONS", "GITLAB_CI", "CIRCLECI", "BUILDKITE", "KUBERNETES_SERVICE_HOST", "container",
                   "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED", "CI")
REPORT_SCHEMA = load_schema("report.schema.json")


# A small shop: the stub is the state before the work, and one criterion asks for the sum.
RIGHT, WRONG, STUB = ("def total(prices):\n    return %s\n" % body for body in ("sum(prices)", "max(prices)", "None"))
TOTAL_CRITERIA = "- [ ] AC-1: `total(prices)` in `shop/cart.py` returns the sum of the prices.\n"
PLAIN_TEST = ("import unittest\n\nfrom shop.cart import total\n\n\nclass CartTest(unittest.TestCase):\n"
              "    def test_total(self):\n        self.assertEqual(total([5, 7]), 12)\n")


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

    def compared(self, name, before, now):
        """(index of the files ``now``, provenance against the files ``before``, their diff), without running git."""
        root = os.path.join(self.tmp, "".join(c if c.isalnum() else "_" for c in name))
        self.put(root, now)
        index = RepoIndex(RepoFS(root, 5_000_000, 50_000_000, 1000))
        index.build()
        origin = mock.Mock(base="0" * 40, base_entries=before, base_text=lambda rel: before.get(rel, ""), vouched=lambda rel: False)
        origin.base_status = lambda rel: ("added_in_review" if rel not in before else "removed_in_review" if rel not in now
                                          else "changed_in_review" if before[rel] != now[rel] else "unchanged_from_base")
        origin.removed_harness = lambda: [rel for rel in before if rel not in now and is_harness(rel)]
        diff = ParsedDiff()
        for rel in sorted({*before, *now}):
            if before.get(rel) != now.get(rel):
                what = "added" if rel not in before else "deleted" if rel not in now else "modified"
                diff.files[rel] = wtdiff.make_filediff(what, rel, rel, before.get(rel, "").encode(), now.get(rel, "").encode())
        return index, origin, diff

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

    def put(self, repo, files):
        """Write files; None deletes one."""
        for rel, text in files.items():
            if text is None:
                os.remove(os.path.join(repo, *rel.split("/")))
            else:
                self.write(rel, text, base=repo)

    @staticmethod
    def git(repo, *args):
        subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *args],
                       cwd=repo, check=True, capture_output=True)

    def try_change(self, base, change, criteria=TOTAL_CRITERIA, command=("-m", "unittest"), extra=(), commit=False, after=None, sub=""):
        """Commit ``base``, apply ``change``, maybe commit that too, do ``after`` (files or a function), then verify."""
        repo = os.path.join(tempfile.mkdtemp(dir=self.tmp), "repo")
        self.put(repo, {"%sshop/__init__.py" % sub: "", "%stests/__init__.py" % sub: "", "%sshop/cart.py" % sub: STUB, **base})
        self.git(repo, "init", "-q")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "base")
        self.put(repo, change)
        if commit:
            self.git(repo, "add", "-A")
            self.git(repo, "commit", "-qm", "work")
        if callable(after):
            after(repo)
        elif after:
            self.put(repo, after)
        path = self.write("criteria.md", criteria, base=os.path.dirname(repo))
        _, report, _ = self.run_cli("verify", "--repo", os.path.join(repo, sub), "--criteria", path, "--base", "HEAD~1" if commit else "HEAD",
                                    "--allow-exec", "--accept-host-execution", "--command", py_command(*command), *extra)
        return report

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
