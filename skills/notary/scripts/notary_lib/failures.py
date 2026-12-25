"""Failures in the runs that no claim or criterion speaks about.

A test that breaks matters whoever asked for what. Failures that already make a ledger entry fail are not repeated.
"""

from __future__ import annotations

import re

from . import artifacts, dynamic
from .ledger import ENV_CLASSES
from .provenance import CHANGED, is_harness
from .sanitize import sanitize

_DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_NOT_LOADED = "unittest.loader._FailedTest."
_NO_CODE = re.compile(r"\.(?:md|rst)$|(?:^|/)(?:\.gitignore|LICENSE)$|^\.github/", re.I)
# Test code with one of these can use files that no import statement names.
_OPAQUE = re.compile(r"\b(?:subprocess|runpy|importlib|child_process|execa|Popen)\b|__import__|\bos\.(?:system|popen|exec|spawn)"
                     r"|\b(?:require|import)\(\s*[^'\"\s]")


def _test_file(index, case):
    """The file of a failing case that is no test notary knows: a class or module that could not be set up or loaded."""
    for raw in (case.get("file"), case.get("name")):
        if raw and raw.replace("\\", "/") in index.file_set:
            return raw.replace("\\", "/")
    for name in _DOTTED.findall(_label(case)):
        parts = name.split(".")
        for n in range(len(parts), 0, -1):
            path = index.resolve_py(".".join(parts[:n]))
            near = [path] if path else [f for f in index.py if index.is_test_file(f) and f.endswith("/%s.py" % "/".join(parts[:n]))]
            if len(near) == 1:
                return near[0]
    return None


def _label(case):
    return ("%s.%s" % (case.get("classname") or "", case.get("name") or "")).strip(".").replace(_NOT_LOADED, "")


class _Links:
    """Can the change have to do with a failing test? Yes, unless notary sees everything the test and the change touch."""

    def __init__(self, index, origin, diff):
        self.index, self.origin = index, origin
        changed = [f for f in diff.changed_paths() if not _NO_CODE.search(f)] if diff is not None else []
        self.blind = origin.base is None or any(not (f in index.py or f in index.js) or diff.get(f).status == "renamed" for f in changed)
        self.harness = any(is_harness(f) and origin.base_status(f) in CHANGED for f in index.files) or bool(origin.removed_harness())

    def to_change(self, run, path):
        if self.blind or self.harness or path not in self.index.file_set:
            return True
        data = (run.get("test_data") or {}).get(path) or {}
        files = {path} | dynamic.import_closure(self.index, {path})
        return (any(self.origin.base_status(f) != "unchanged_from_base" for f in files) or bool(data.get("changed") or data.get("vouched"))
                or any(_OPAQUE.search(self.index.fs.read_text(f) or "") for f in files if self.index.is_test_file(f)))


def _clean(text, limit):
    return " ".join(sanitize(text, limit)["text"].split())


def _names(labels):
    shown = ", ".join(_clean(x, 100) for x in labels[:5])
    return shown + (" and %d more" % (len(labels) - 5) if len(labels) > 5 else "")


def report(index, origin, diff, runs, arts, entries, findings):
    """Add a finding for every command whose failure would otherwise go unnoticed."""
    known = {t["id"] for e in entries if e["status"] == "failed" for t in e["related_tests"]}
    told = any(e["rule"] == "T2" for e in entries)  # "tests pass" already failed because of them
    links, groups = _Links(index, origin, diff), {}
    for run in runs:
        groups.setdefault(" ".join(run["argv"]), []).append(run)
    for art in arts:
        if art["usable"]:
            groups["the supplied results %s" % art["ref"]] = [dict(art, results=art["parsed"], failure_class="assertion", exit_code=0)]
    for name, group in groups.items():
        def add(kind, title, severity, basis, labels=()):
            findings.add("execution", kind, title, severity, [r["evidence_id"] for r in group], "high", basis, method="test_execution",
                         details={"command": name[:300], "tests": list(labels)[:50]}, key=(kind, name, severity))
        shown, times, failing, bad = _clean(name, 80), {}, {}, []
        for run in group:
            totals = (run.get("results") or {}).get("totals") or {}
            count = totals.get("failed", 0) + totals.get("errors", 0)
            if count or run["exit_code"] != 0 or run.get("timed_out"):
                bad.append((run, totals, count))
            for case in (run.get("results") or {}).get("cases") or ():
                if case["outcome"] in ("failed", "error"):
                    test = artifacts.match_case(index, case)
                    label = test["qualname"] if test else _label(case)
                    failing[label] = (test["id"] if test else None, links.to_change(run, test["path"] if test else _test_file(index, case)))
                    times.setdefault(label, set()).add(id(run))
        if not bad:
            continue
        run, totals, count = bad[0]
        kind, detail = run["failure_class"], run.get("failure_detail") or ""
        if kind in ENV_CLASSES:
            if kind in ("test_not_found", "not_started", "other_code_tested") or failing and not any(linked for _, linked in failing.values()):
                add("command_failed", "%s did not run cleanly: %s" % (shown, _clean(detail, 160)), "medium",
                    "the failure says nothing about the change", failing)
            else:
                add("results_missing", "%s could not run here: %s" % (shown, _clean(detail, 160)), "medium",
                    "nobody knows whether the tests it selects pass with the change", failing)
        elif told:
            continue
        elif failing or count:
            new = {label: linked for label, (test_id, linked) in failing.items() if test_id not in known}
            steady = [x for x in new if new[x] and len(times[x]) == len(group)]
            if steady or not failing:
                add("tests_failed", "%s failed: %s (%s)" % (_count(len(steady) or count), _names(steady) or "the output does not name them", shown),
                    "high", "the change touches code or files they can use, and no claim or criterion mentions them", steady)
            rest = [x for x in new if x not in steady]
            if rest:
                add("tests_failed", "%s failed: %s (%s)" % (_count(len(rest)), _names(rest), shown), "medium",
                    "they passed in another repetition, or notary found no link between them and the change, so they may have failed before", rest)
        elif totals:
            add("command_failed", "%s ended with exit status %s although no test failed" % (shown, run["exit_code"]), "medium",
                "a coverage limit or another step of the command can cause this")
        elif kind == "assertion":
            add("tests_failed", "Tests failed, and notary could not read which (%s)" % shown, "high", detail or "failures in the output")
        else:
            add("results_missing", "%s ended with exit status %s and notary could not read any results" % (shown, run["exit_code"]), "medium",
                "nobody knows whether the tests it selects pass with the change")


def _count(n):
    return "%d test%s" % (n, "" if n == 1 else "s")
