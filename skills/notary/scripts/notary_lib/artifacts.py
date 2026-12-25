"""Test result parsing (JUnit XML, pytest, unittest, jest/vitest JSON, TAP).

Supplied artifacts are agent_supplied evidence. notary checks their internal
consistency, cross-checks them with the repository and checks freshness.
Freshness can only ever be "not detectably stale": file times and embedded
timestamps are under the producer's control. Hashes show the integrity of
what was supplied, not its truthfulness.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

from .common import parse_iso

_PYTEST_SUMMARY = re.compile(r"^=+\s*(?P<body>.*?)\s+in\s+[\d.]+s(?:\s*\([^)]*\))?\s*=+\s*$", re.M)
_PYTEST_COUNT = re.compile(r"(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun)")
_PYTEST_VERBOSE = re.compile(r"^(?P<node>[^\s:][^\s]*?::[^\s]+)\s+(?P<outcome>PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b", re.M)
_PYTEST_SHORT = re.compile(r"^(?P<outcome>FAILED|ERROR)\s+(?P<node>[^\s]+::[^\s]+)", re.M)
_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in [\d.]+s", re.M)
_UNITTEST_RESULT = re.compile(r"^(OK|FAILED)(?:\s*\((?P<detail>[^)]*)\))?\s*$", re.M)
_UNITTEST_LINE = re.compile(r"^(?P<name>\w+) \((?P<where>[\w.]+)\)(?P<rest>.*)$")
_UNITTEST_OUTCOME = re.compile(r"\.\.\.\s*(ok|FAIL|ERROR|skipped\b.*|expected failure|unexpected success)\s*$")
_TAP_PLAN = re.compile(r"^\s*1\.\.(\d+)", re.M)
_TAP_LINE = re.compile(r"^\s*(not ok|ok)\b(?:\s+(\d+))?\s*-?\s*(?P<desc>.*?)(?:\s+#\s*(?P<dir>SKIP|TODO)\b.*)?$", re.I)
_SHA = re.compile(r"\b[0-9a-f]{40}\b")

OUTCOMES = ("passed", "failed", "error", "skipped", "xfail", "xpass")


def _new(fmt):
    return {"format": fmt, "totals": None, "declared": None, "cases": [], "timestamps": [], "issues": [],
            "text_fields": [], "commit_refs": []}


def _totals(cases):
    totals = {"tests": len(cases), "passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    for case in cases:
        outcome = case["outcome"]
        if outcome in ("passed", "xpass"):
            totals["passed"] += 1
        elif outcome == "failed":
            totals["failed"] += 1
        elif outcome == "error":
            totals["errors"] += 1
        else:
            totals["skipped"] += 1
    return totals


def parse(text: str):
    """Detect the format and parse. Returns a result dict (format may be 'unknown')."""
    stripped = text.lstrip("﻿ \t\r\n")
    if stripped.startswith("{"):
        return parse_jest(stripped)
    if stripped.startswith("<"):
        return parse_junit(stripped)
    if re.search(r"^TAP version \d+", stripped, re.M) or (_TAP_PLAN.search(stripped) and re.search(r"^\s*(?:not )?ok\b", stripped, re.M)):
        return parse_tap(stripped)
    if _UNITTEST_RAN.search(stripped):
        return parse_unittest(stripped)
    if _PYTEST_SUMMARY.search(stripped) or _PYTEST_VERBOSE.search(stripped):
        return parse_pytest(stripped)
    result = _new("unknown")
    result["issues"].append({"kind": "unrecognized_format", "detail": "not JUnit XML, pytest, unittest, jest JSON or TAP"})
    result["text_fields"].append(stripped[:20000])
    return result


def parse_junit(text: str):
    result = _new("junit")
    head = text[:4096].lower()
    if "<!doctype" in head or "<!entity" in text.lower():
        result["format"] = "rejected"
        result["issues"].append({"kind": "xml_doctype_rejected",
                                 "detail": "XML with a DOCTYPE or ENTITY declaration is not parsed"})
        return result
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        result["format"] = "unknown"
        result["issues"].append({"kind": "malformed_xml", "detail": str(exc)[:200]})
        return result
    suites = [root] if root.tag == "testsuite" else [s for s in root.iter("testsuite")]
    if root.tag == "testsuites" and root.find("testcase") is not None:
        suites.insert(0, root)  # Node lists tests outside any describe block here
    if root.tag not in ("testsuite", "testsuites"):
        result["issues"].append({"kind": "unexpected_root", "detail": "root element is <%s>" % root.tag[:40]})
    declared = {"tests": 0, "failed": 0, "errors": 0, "skipped": 0}
    have_declared = False
    for suite in suites:
        counted = {"tests": 0, "failed": 0, "errors": 0, "skipped": 0}
        for case in suite.findall("testcase"):
            outcome = "passed"
            if case.find("failure") is not None:
                outcome = "failed"
            elif case.find("error") is not None:
                outcome = "error"
            elif case.find("skipped") is not None:
                outcome = "skipped"
            name = case.get("name", "")
            classname = case.get("classname", "") or case.get("class", "")
            result["cases"].append({"name": name[:300], "classname": classname[:300], "file": case.get("file", "")[:300],
                                    "outcome": outcome})
            counted["tests"] += 1
            counted[{"failed": "failed", "error": "errors", "skipped": "skipped"}.get(outcome, "tests")] += (
                0 if outcome == "passed" else 1)
            for child in case:
                if child.text:
                    result["text_fields"].append(child.text[:20000])
                if child.get("message"):
                    result["text_fields"].append(child.get("message")[:2000])
        for tag in ("system-out", "system-err"):
            for node in suite.findall(tag):
                if node.text:
                    result["text_fields"].append(node.text[:20000])
        stamp = suite.get("timestamp")
        if stamp:
            epoch = parse_iso(stamp)
            if epoch is not None:
                result["timestamps"].append(epoch)
        attrs = {"tests": suite.get("tests"), "failed": suite.get("failures"), "errors": suite.get("errors"),
                 "skipped": suite.get("skipped") if suite.get("skipped") is not None else suite.get("disabled")}
        inner = suite.findall("testsuite")
        for key, value in attrs.items():
            if value is None or suite is root and root.tag == "testsuites":
                continue
            try:
                number = int(float(value))
            except ValueError:
                result["issues"].append({"kind": "invalid_count", "detail": "%s=%r" % (key, value[:20])})
                continue
            have_declared = True
            declared[key] += number
            # Suites inside a suite: some tools count them as one entry, others count the tests in them.
            if number != counted[key] and not (inner and counted[key] <= number <= counted[key] + len(inner) + len(list(suite.iter("testcase")))):
                result["issues"].append({
                    "kind": "count_mismatch",
                    "detail": "testsuite %r declares %s=%d but lists %d" % ((suite.get("name") or "")[:60], key, number, counted[key]),
                })
    if root.tag == "testsuites" and root.get("tests") is not None:
        try:
            top = int(float(root.get("tests")))
            listed = len(result["cases"])
            if top != listed:
                result["issues"].append({"kind": "count_mismatch",
                                         "detail": "testsuites declares tests=%d but lists %d test cases" % (top, listed)})
        except ValueError:
            result["issues"].append({"kind": "invalid_count", "detail": "testsuites tests attribute is not a number"})
        for key, attr in (("failed", "failures"), ("errors", "errors")):
            if root.get(attr) is not None:
                try:
                    top = int(float(root.get(attr)))
                except ValueError:
                    continue
                counted_total = sum(1 for c in result["cases"] if c["outcome"] == ("failed" if key == "failed" else "error"))
                if top != counted_total:
                    result["issues"].append({"kind": "count_mismatch",
                                             "detail": "testsuites declares %s=%d but lists %d" % (attr, top, counted_total)})
    result["declared"] = declared if have_declared else None
    result["totals"] = _totals(result["cases"])
    result["commit_refs"] = sorted(set(_SHA.findall(text)))[:10]
    return result


def parse_pytest(text: str):
    result = _new("pytest")
    summary = None
    for m in _PYTEST_SUMMARY.finditer(text):
        summary = m.group("body")
    declared = None
    if summary:
        declared = {"tests": 0, "failed": 0, "errors": 0, "skipped": 0, "passed": 0}
        for count, word in _PYTEST_COUNT.findall(summary):
            n = int(count)
            if word == "passed":
                declared["passed"] += n
            elif word == "failed":
                declared["failed"] += n
            elif word.startswith("error"):
                declared["errors"] += n
            elif word in ("skipped", "xfailed"):
                declared["skipped"] += n
            elif word == "xpassed":
                declared["passed"] += n
        declared["tests"] = declared["passed"] + declared["failed"] + declared["errors"] + declared["skipped"]
    seen = {}
    for m in _PYTEST_VERBOSE.finditer(text):
        node = m.group("node")
        outcome = {"PASSED": "passed", "FAILED": "failed", "ERROR": "error", "SKIPPED": "skipped",
                   "XFAIL": "xfail", "XPASS": "xpass"}[m.group("outcome")]
        seen[node] = outcome
    if not seen:
        for m in _PYTEST_SHORT.finditer(text):
            seen[m.group("node")] = "failed" if m.group("outcome") == "FAILED" else "error"
    for node, outcome in seen.items():
        path, _, rest = node.partition("::")
        parts = rest.split("::")
        result["cases"].append({"name": parts[-1][:300], "classname": "::".join(parts[:-1])[:300], "file": path[:300],
                                "outcome": outcome})
    result["declared"] = declared
    verbose = bool(_PYTEST_VERBOSE.search(text))
    if declared is not None and verbose:
        totals = _totals(result["cases"])
        for key in ("tests", "failed", "errors"):
            if totals[key] != declared[key]:
                result["issues"].append({"kind": "count_mismatch",
                                         "detail": "summary says %s=%d but %d result lines were listed" % (key, declared[key], totals[key])})
    result["totals"] = _totals(result["cases"]) if verbose or declared is None else {
        k: declared[k] for k in ("tests", "passed", "failed", "errors", "skipped")}
    if declared is None and not verbose:
        result["issues"].append({"kind": "no_summary", "detail": "no pytest summary line found"})
    result["text_fields"].append(text[:50000])
    result["commit_refs"] = sorted(set(_SHA.findall(text)))[:10]
    return result


def parse_unittest(text: str):
    result = _new("unittest")
    ran = None
    for m in _UNITTEST_RAN.finditer(text):
        ran = int(m.group(1))
    status = None
    detail = {}
    for m in _UNITTEST_RESULT.finditer(text):
        status = m.group(1)
        detail = {}
        for part in (m.group("detail") or "").split(","):
            key, _, value = part.strip().partition("=")
            if value.strip().isdigit():
                detail[key.strip()] = int(value.strip())
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = _UNITTEST_LINE.match(line)
        if m:
            outcome_text = None
            om = _UNITTEST_OUTCOME.search(m.group("rest"))
            if om:
                outcome_text = om.group(1)
            elif i + 1 < len(lines):
                om = _UNITTEST_OUTCOME.search(lines[i + 1])
                if om:
                    outcome_text = om.group(1)
                    i += 1
            if outcome_text is not None:
                where = m.group("where")
                parts = where.split(".")
                if parts and parts[-1] == m.group("name"):
                    parts = parts[:-1]
                outcome = ("passed" if outcome_text == "ok" else "failed" if outcome_text == "FAIL" else
                           "error" if outcome_text == "ERROR" else "xfail" if outcome_text == "expected failure" else
                           "failed" if outcome_text == "unexpected success" else "skipped")
                result["cases"].append({"name": m.group("name")[:300], "classname": ".".join(parts)[:300], "file": "",
                                        "outcome": outcome})
        i += 1
    declared = None
    if ran is not None:
        # A test that was expected to fail and passed makes the run fail, so it counts as a failure.
        declared = {"tests": ran, "failed": detail.get("failures", 0) + detail.get("unexpected successes", 0), "errors": detail.get("errors", 0),
                    "skipped": detail.get("skipped", 0) + detail.get("expected failures", 0)}
        declared["passed"] = ran - declared["failed"] - declared["errors"] - declared["skipped"]
        if status == "OK" and (declared["failed"] or declared["errors"]):
            result["issues"].append({"kind": "status_mismatch", "detail": "OK status with failures or errors"})
        if status == "FAILED" and not (declared["failed"] or declared["errors"]):
            result["issues"].append({"kind": "status_mismatch", "detail": "FAILED status without failure counts"})
    if result["cases"] and declared is not None:
        totals = _totals(result["cases"])
        if totals["tests"] != declared["tests"]:
            result["issues"].append({"kind": "count_mismatch",
                                     "detail": "Ran %d tests but %d result lines were listed" % (declared["tests"], totals["tests"])})
        if totals["failed"] != declared["failed"] or totals["errors"] != declared["errors"]:
            result["issues"].append({"kind": "count_mismatch", "detail": "failure counts differ from listed results"})
    result["declared"] = declared
    result["totals"] = _totals(result["cases"]) if result["cases"] else (
        {k: declared[k] for k in ("tests", "passed", "failed", "errors", "skipped")} if declared else None)
    if status is None:
        result["issues"].append({"kind": "incomplete_output", "detail": "no OK or FAILED line found"})
    result["text_fields"].append(text[:50000])
    result["commit_refs"] = sorted(set(_SHA.findall(text)))[:10]
    return result


def parse_jest(text: str):
    result = _new("jest")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        result["format"] = "unknown"
        result["issues"].append({"kind": "malformed_json", "detail": str(exc)[:200]})
        return result
    if not isinstance(data, dict) or "testResults" not in data:
        result["format"] = "unknown"
        result["issues"].append({"kind": "unrecognized_format", "detail": "JSON without testResults"})
        result["text_fields"].append(text[:20000])
        return result
    for file_result in data.get("testResults") or []:
        if not isinstance(file_result, dict):
            continue
        file_name = str(file_result.get("name") or file_result.get("testFilePath") or "")[:300]
        if file_result.get("message"):
            result["text_fields"].append(str(file_result.get("message"))[:20000])
        for case in file_result.get("assertionResults") or []:
            if not isinstance(case, dict):
                continue
            status = str(case.get("status") or "")
            outcome = {"passed": "passed", "failed": "failed", "pending": "skipped", "skipped": "skipped",
                       "todo": "skipped", "disabled": "skipped"}.get(status, "error")
            result["cases"].append({"name": str(case.get("title") or case.get("fullName") or "")[:300],
                                    "classname": " ".join(str(a) for a in case.get("ancestorTitles") or [])[:300],
                                    "file": file_name, "outcome": outcome})
            for message in case.get("failureMessages") or []:
                result["text_fields"].append(str(message)[:20000])
    declared = {}
    for key, name in (("tests", "numTotalTests"), ("passed", "numPassedTests"), ("failed", "numFailedTests"),
                      ("skipped", "numPendingTests")):
        value = data.get(name)
        if isinstance(value, int):
            declared[key] = value
    if isinstance(data.get("numTodoTests"), int) and "skipped" in declared:
        declared["skipped"] += data["numTodoTests"]
    totals = _totals(result["cases"])
    for key in ("tests", "passed", "failed"):
        if key in declared and declared[key] != totals[key]:
            result["issues"].append({"kind": "count_mismatch",
                                     "detail": "%s declares %d but %d results were listed" % (key, declared[key], totals[key])})
    if data.get("success") is True and totals["failed"]:
        result["issues"].append({"kind": "status_mismatch", "detail": "success is true but failures are listed"})
    if isinstance(data.get("startTime"), (int, float)) and data["startTime"] > 0:
        result["timestamps"].append(data["startTime"] / 1000.0)
    result["declared"] = declared or None
    result["totals"] = totals
    result["commit_refs"] = sorted(set(_SHA.findall(text)))[:10]
    return result


def parse_tap(text: str):
    result = _new("tap")
    plan = None
    for m in _TAP_PLAN.finditer(text):
        plan = int(m.group(1))
    for line in text.splitlines():
        if line.strip().lower().startswith("bail out!"):
            result["issues"].append({"kind": "bailed_out", "detail": line.strip()[:200]})
        m = _TAP_LINE.match(line)
        if not m:
            continue
        directive = (m.group("dir") or "").upper()
        ok = m.group(1).lower() == "ok"
        outcome = "skipped" if directive in ("SKIP", "TODO") else ("passed" if ok else "failed")
        result["cases"].append({"name": m.group("desc").strip()[:300], "classname": "", "file": "", "outcome": outcome})
    totals = _totals(result["cases"])
    if plan is not None and plan != totals["tests"]:
        result["issues"].append({"kind": "count_mismatch", "detail": "plan 1..%d but %d test lines" % (plan, totals["tests"])})
    if plan is None:
        result["issues"].append({"kind": "no_plan", "detail": "TAP output has no plan line"})
    result["declared"] = {"tests": plan} if plan is not None else None
    result["totals"] = totals
    result["text_fields"].append(text[:50000])
    return result


def case_key(case):
    """Normalized (path_hint, name) for matching artifact cases to repository tests."""
    name = re.sub(r"\[.*\]$", "", case.get("name", "")).strip()
    hint = (case.get("file") or case.get("classname") or "").replace("::", ".")
    return hint, name


_HOLE = re.compile(r"\$\{[^}]*\}|%[sdifjop#$]|\$[A-Za-z_][\w.]*")
_WORST = {"error": 0, "failed": 1, "passed": 2, "xpass": 3, "xfail": 4, "skipped": 5}


def outcomes_by_test(matches):
    """{test id: outcome} when several cases belong to one test, as with parameters: the worst one, and skips only when nothing ran."""
    out = {}
    for case, test in matches:
        if test is not None:
            out[test["id"]] = min(out.get(test["id"], "skipped"), case["outcome"], key=lambda o: _WORST.get(o, 0))
    return out


def _written_as(index, name):
    """Tests whose name in the source is only a part of the reported one: titles with values filled in and numbered cases."""
    found = []
    for test in index.tests:
        if test.get("language") == "js":
            if _HOLE.search(test["name"]) and len(_HOLE.sub("", test["name"]).strip()) > 2 and re.fullmatch(".*".join(re.escape(p) for p in _HOLE.split(test["name"])), name, re.S):
                found.append(test)
        elif test.get("has_params") and re.fullmatch(re.escape(test["name"]) + r"_\d+(?:_.*)?", name):
            found.append(test)
    return found


def _family(index, rel, name):
    """A class and the classes of the same file it inherits from, nearest first."""
    bases, out, todo = getattr(index.py.get(rel), "class_bases", {}), [], [name]
    while todo:
        name = todo.pop(0)
        if name not in out:
            out.append(name)
            todo += bases.get(name, ())
    return out


def match_case(index, case):
    """Find the repository test for an artifact case, or None."""
    hint, name = case_key(case)
    if not name:
        return None
    candidates = [t for t in index.tests if t["name"] == name or t["qualname"] == name] or _written_as(index, name)
    if len(candidates) < 2:
        return candidates[0] if candidates else None
    file = re.sub(r"\.(?:py|[cm]?[jt]sx?)$", "", hint)
    place = file.replace("/", ".").replace("\\", ".")
    best = {}
    for test in candidates:
        module = re.sub(r"\.(?:py|[cm]?[jt]sx?)$", "", test["path"]).replace("/", ".")
        if not place or not (place == module or module.endswith("." + place) or place.startswith(module + ".")
                             or file == hint and "." in place and module.endswith("." + place.rsplit(".", 1)[0])):
            continue
        # The class is named by the case, or it is one that the named class inherits the test from.
        family = _family(index, test["path"], place.rsplit(".", 1)[-1])
        owner = test.get("class")
        best.setdefault(family.index(owner) if owner in family else 90 if owner is None else 99, []).append(test)
    return best[min(best)][0] if best and len(best[min(best)]) == 1 else None


def _is_doctest(index, name):
    """Examples in documentation are reported under the name of the function or the file that holds them."""
    parts = name.split(".")
    return name in index.file_set or any(index.resolve_py(".".join(parts[:n])) for n in range(1, len(parts)))


def _alike(index, matches, files):
    """Tests that share a title, when the results do not say which is which: certain as soon as there is one result
    for each of them and all these results agree. ``files`` are the test files of the run, if known."""
    taken, unclear = {test["id"] for _, test in matches if test is not None}, {}
    for at, (case, test) in enumerate(matches):
        if test is None:
            unclear.setdefault(case_key(case)[1], []).append(at)
    for name, places in unclear.items():
        tests = [t for t in index.tests if t["name"] == name and t["id"] not in taken and not t.get("skip") and (files is None or t["path"] in files)]
        if len(tests) == len(places) and len({matches[at][0]["outcome"] for at in places}) == 1:
            for at, test in zip(places, tests):
                matches[at] = (matches[at][0], test)


def cross_check(result, index, coverage_complete: bool, files=None):
    """Repository cross-checks. Adds issues to ``result`` and returns per-case matches."""
    matches = []
    unknown = []
    contradicts = []
    for case in result.get("cases", []):
        test = match_case(index, case)
        matches.append((case, test))
        if test is None:
            if index.tests and coverage_complete:
                _, name = case_key(case)
                if not any(t["name"] == name or t["qualname"] == name for t in index.tests) and not _written_as(index, name) and not _is_doctest(index, name):
                    unknown.append(name)
            continue
        skip = test.get("skip")
        if case["outcome"] == "passed" and skip and skip.get("kind") not in ("todo",):
            contradicts.append(test["qualname"])
    if unknown:
        result["issues"].append({"kind": "unknown_tests",
                                 "detail": "%d listed test(s) do not exist in the repository, for example %r" % (
                                     len(unknown), unknown[0][:80])})
    if contradicts:
        result["issues"].append({"kind": "contradicts_source",
                                 "detail": "%d test(s) reported as passed are skipped in the source, for example %r" % (
                                     len(contradicts), contradicts[0][:80])})
    _alike(index, matches, files)
    return matches
