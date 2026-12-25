"""Orchestration for verify, scan-tests and scan-completion."""

from __future__ import annotations

import json
import os
import re
import time

from . import artifacts, diffparse, dynamic, extract, failures, gate, gitio, oldtests, regress, scans, testdata, wtdiff
from . import ledger as ledger_mod
from . import provenance as provenance_mod
from .common import (EXIT_BLOCKED, EXIT_OK, InputError, UsageError, decode_text, read_input_file, sha256_bytes,
                     stable_id)
from .evidence import EvidenceStore, FindingStore
from .fsguard import RepoFS, check_root, safe_rel
from .ledger import STATUSES, LedgerBuilder
from .repoindex import RepoIndex
from .report import Report, display_path, environment_summary
from .sanitize import detect_instructions, sanitize

_IMPACT_KEYS = {"path", "file", "files", "paths", "test", "tests", "test_files", "impacted", "impacted_files",
                "affected_files", "suggested_tests", "changed_files", "direct", "transitive"}


class Workspace:
    """Repository access shared by verify and the scan commands."""

    def __init__(self, args, report):
        self.args = args
        self.report = report
        self.root = check_root(args.repo, args.allow_broad_root)
        self.fs = RepoFS(self.root, args.max_file_bytes, args.max_total_bytes, args.max_files)
        self.git = None
        self.is_git = False
        self.fingerprint = None
        self.preflight = None
        self._diff_finding = None
        if gitio.git_available():
            report.available.append("git")
            self.git = gitio.Git(self.root)
            self.is_git = self.git.is_repo()
        else:
            report.unavailable.append("git")
            report.limitations.append("git is not installed: no fingerprint by commit and no --base diffs.")

    def close(self):
        if self.git is not None:
            self.git.close()

    def build_index(self):
        listed, ignored = None, ()
        if self.is_git:
            listed, ignored = self.git.ls_files(), self.git.ignored()
            self.preflight = self.git.preflight()
            for risky in self.preflight["risky_keys"]:
                self.report.security_event("git_config_risky", "git config %s (%s origin)" % (risky["key"], risky["origin"]),
                                           risky["action"], key=(risky["key"], risky["origin"]))
            if self.preflight["filter_drivers"]:
                self.report.note("git filter drivers are configured (%s). notary never runs git on working-tree "
                                 "content, so they were not run; changed files were compared as stored bytes."
                                 % ", ".join(self.preflight["filter_drivers"][:5]))
        index = RepoIndex(self.fs)
        index.build(listed, tracked=listed is not None, ignored=ignored)
        for rel in index.ignored_folders[:20]:
            self.report.skipped.append({"path": rel, "reason": "git ignores this folder and it holds too many files to look into"})
        if self.is_git:
            self.fingerprint, info = wtdiff.fingerprint(self.git, self.fs, self.git.untracked() or [],
                                                        self.args.max_file_bytes, self.args.max_total_bytes)
            self._note_compare(info)
        else:
            self.fingerprint = {"kind": "directory", "head": None, "dirty": None, "tracked_diff_sha256": None,
                                "untracked_list_sha256": None, "untracked_count": None, "worktree_inspected": True}
        content = sha256_bytes("\n".join("%s:%s" % (p, index.hashes[p]) for p in sorted(index.hashes)).encode("utf-8"))
        self.fingerprint["content_sha256"] = content
        self._coverage(index)
        return index

    def _note_compare(self, info):
        if info.get("not_compared"):
            self.report.note("%d tracked file(s) could not be compared with git's copy (too large or unreadable)."
                             % len(info["not_compared"]))
        if info.get("eol_only"):
            self.report.note("%d file(s) differ from git's copy only in line endings and were treated as unchanged."
                             % info["eol_only"])
        if info.get("skip_worktree"):
            self.report.note("%d skip-worktree entr(y/ies) were not compared with the working tree, as in git."
                             % info["skip_worktree"])

    def _coverage(self, index):
        report = self.report
        security_counts = {}
        for path, reason in self.fs.security_skips:
            security_counts.setdefault(reason, []).append(path)
        for reason, paths in sorted(security_counts.items()):
            report.security_event(reason, "%d path(s) skipped, for example %s" % (len(paths), paths[0][:120]),
                                  "skipped", key=reason)
        for path, reason in self.fs.skipped[:200]:
            report.skipped.append({"path": path[:300], "reason": reason})
        if self.fs.budget_hit:
            report.degrade("partial", "a file or byte budget was reached; absence checks are inconclusive")
        for path, error in index.parse_errors[:50]:
            report.unsupported.append({"path": path, "reason": sanitize(error, 200)["text"]})
        if index.parse_errors:
            report.degrade("partial", "%d file(s) could not be parsed" % len(index.parse_errors))
        unindexed = index.code_files_unindexed()
        if unindexed:
            report.degrade("partial", "%d code file(s) were not indexed (size, budget or unreadable); existence "
                                      "checks searched them as text where possible" % len(unindexed))
            for rel in unindexed[:50]:
                report.unsupported.append({"path": rel, "reason": "not indexed (size, budget or unreadable)"})
        others = len([f for f in index.files if not f.lower().endswith((".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs",
                                                                         ".cjs", ".mts", ".cts"))])
        if others:
            report.note("Static analysis covers Python and JavaScript/TypeScript; %d other file(s) were listed but not "
                        "analysed for symbols." % others)
        report.resources.update({"files_read": self.fs.files_read, "bytes_read": self.fs.bytes_read,
                                 "git_calls": self.git.calls if self.git else 0})

    def load_diff(self, index, store):
        args, report = self.args, self.report
        info = {"source": None, "provenance": None, "consistent": None}
        if getattr(args, "diff_file", None):
            data = read_input_file(args.diff_file, args.max_input_bytes, "diff file")
            report.add_input("diff", args.diff_file, data, "agent_supplied", self.root)
            text = decode_text(data)
            parsed = diffparse.parse(text)
            info.update({"source": "supplied diff %s" % display_path(args.diff_file, self.root), "provenance": "agent_supplied"})
            hits = detect_instructions(text)
            if hits:
                report.security_event("untrusted_instruction_observed", "instruction-like text in the supplied diff: %s" %
                                      ", ".join(hits[:5]), "ignored", key="diff")
            self._reject_paths(parsed)
            if not self._diff_consistent(parsed, index, store):
                info["consistent"] = False
                report.limitations.append("The supplied diff does not match the repository and was not used.")
                return None, info
            info["consistent"] = True
            info["empty"] = not parsed.changed_paths()
            return parsed, info
        if getattr(args, "base", None):
            if not self.is_git:
                raise UsageError("--base needs a git repository")
            base = self.git.resolve_commit(args.base)
            head = self.git.resolve_commit(args.head) if getattr(args, "head", None) else None
            base_entries = self.git.tree_entries(base)
            head_entries = self.git.tree_entries(head) if head else None
            parsed, cinfo = wtdiff.compare(self.git, self.fs, base_entries, head_entries,
                                           args.max_file_bytes, args.max_total_bytes)
            self._note_compare(cinfo)
            info.update({"source": "%s..%s" % (args.base, args.head or "working tree"), "provenance": "observed",
                         "consistent": True, "base": base, "head": head, "base_paths": sorted(base_entries),
                         "empty": not parsed.changed_paths() and not cinfo.get("not_compared")})
            return parsed, info
        return None, info

    def _reject_paths(self, parsed):
        if parsed.rejected_paths:
            self.report.security_event("diff_path_rejected", "%d diff path(s) were absolute or escaped the repository, "
                                       "for example %r" % (len(parsed.rejected_paths), parsed.rejected_paths[0][:80]),
                                       "rejected", key="diffpaths")

    def _diff_consistent(self, parsed, index, store):
        checked = found = 0
        mismatched = []
        for path, fd in parsed.files.items():
            if fd.status == "deleted" or fd.binary:
                continue
            text = index.texts.get(path)
            if text is None:
                text = self.fs.read_text(path)
            sample = [t.strip() for _, t in fd.added if t.strip()][:20]
            if text is None:
                if sample:
                    checked += len(sample)
                    mismatched.append(path)
                continue
            lines = {line.strip() for line in text.splitlines()}
            for line in sample:
                checked += 1
                if line in lines:
                    found += 1
                elif path not in mismatched:
                    mismatched.append(path)
        if checked == 0 or found / checked >= 0.8:
            return True
        ev = store.add("static_implementation",
                       "supplied diff: %d of %d sampled added lines are present in the repository" % (found, checked),
                       event="diff_consistency", provenance="agent_supplied", method="diff_consistency_check",
                       details={"mismatched_files": mismatched[:10]})
        self._diff_finding = (ev, found, checked, mismatched)
        return False


def _input_text(report, args, attr, kind, provenance, root):
    path = getattr(args, attr, None)
    if not path:
        return None
    data = read_input_file(path, args.max_input_bytes, kind.replace("_", " "))
    report.add_input(kind, path, data, provenance, root)
    text = decode_text(data)
    hits = detect_instructions(text)
    if hits and kind != "criteria":
        report.security_event("untrusted_instruction_observed",
                              "instruction-like text in the %s: %s" % (kind.replace("_", " "), ", ".join(hits[:5])),
                              "ignored", key=kind)
    elif hits:
        report.security_event("instruction_like_text_in_criteria",
                              "the criteria contain instruction-like text (%s); it was treated as data" % ", ".join(hits[:5]),
                              "ignored", key=kind)
    return text


def _artifacts(args, report, index, ws, diff, store, findings):
    out = []
    head = ws.fingerprint.get("head") if ws.fingerprint else None
    relevant = sorted(diff.changed_paths()) if diff is not None else sorted(list(index.py) + list(index.js))
    mtimes = [m for m in (ws.fs.mtime(p) for p in relevant) if m is not None]
    last_change = max(mtimes) if mtimes else None
    for path in args.test_results or []:
        data = read_input_file(path, args.max_input_bytes, "test results")
        iid = report.add_input("test_results", path, data, "agent_supplied", ws.root)
        text = decode_text(data)
        parsed = artifacts.parse(text)
        digest = sha256_bytes(data)
        ref = display_path(path, ws.root)
        reasons = []
        fids = []
        try:
            file_mtime = os.stat(path).st_mtime
        except OSError:
            file_mtime = None
        hits = set()
        for field in parsed.get("text_fields", [])[:2000]:
            hits.update(detect_instructions(field))
        if parsed["format"] in ("unknown", "rejected"):
            reasons.append("unrecognized_or_rejected_format")
        matches = artifacts.cross_check(parsed, index, index.coverage_complete()) if parsed["format"] not in (
            "unknown", "rejected") else []
        now = time.time()
        embedded = max(parsed["timestamps"]) if parsed["timestamps"] else None
        stamp = embedded if embedded is not None else file_mtime
        anomalies = []
        if embedded is not None and embedded > now + 300:
            anomalies.append("embedded timestamp is in the future")
        if embedded is not None and file_mtime is not None and embedded > file_mtime + 120:
            anomalies.append("embedded timestamp is later than the file's modification time")
        stale = []
        if stamp is not None and last_change is not None and stamp + 2 < last_change:
            stale.append("artifact time precedes the last change to %s" % ("changed files" if diff is not None else "source files"))
        if parsed.get("commit_refs") and head and head not in parsed["commit_refs"]:
            stale.append("artifact references commit %s, current HEAD is %s" % (parsed["commit_refs"][0][:12], head[:12]))
        eid = store.add("existing_test_artifact",
                        "supplied %s results %s: %s" % (parsed["format"], ref, json.dumps(parsed.get("totals"))),
                        event="artifact:%s" % iid, sha256=digest,
                        provenance="agent_supplied", method="artifact_review",
                        details={"format": parsed["format"], "issues": [i["kind"] for i in parsed["issues"]][:20]})
        if hits:
            report.security_event("untrusted_instruction_observed",
                                  "instruction-like text inside supplied test results %s: %s" % (ref, ", ".join(sorted(hits)[:5])),
                                  "ignored", evidence=[eid], key=("artifact", iid))
        if parsed["format"] == "rejected":
            report.security_event("xml_doctype_rejected", "test results %s declare a DOCTYPE or ENTITY" % ref, "rejected",
                                  evidence=[eid], key=("doctype", iid))
        issue_kinds = {i["kind"] for i in parsed["issues"]}
        if issue_kinds & {"count_mismatch", "status_mismatch", "invalid_count"}:
            reasons.append("internally_inconsistent")
            fids.append(findings.add("evidence_integrity", "artifact_inconsistent",
                                     "Supplied test results %s are internally inconsistent" % ref, "high", [eid], "high",
                                     "; ".join(i["detail"] for i in parsed["issues"] if i["kind"] in (
                                         "count_mismatch", "status_mismatch", "invalid_count"))[:300],
                                     method="artifact_review", details={"input": iid}, key=(iid, "inconsistent")))
        if "unknown_tests" in issue_kinds:
            reasons.append("lists_tests_not_in_repository")
            fids.append(findings.add("evidence_integrity", "artifact_unknown_tests",
                                     "Supplied test results %s list tests that do not exist in the repository" % ref, "high",
                                     [eid], "high", next(i["detail"] for i in parsed["issues"] if i["kind"] == "unknown_tests"),
                                     method="artifact_review", details={"input": iid}, key=(iid, "unknown")))
        if "contradicts_source" in issue_kinds:
            reasons.append("contradicts_source")
            fids.append(findings.add("evidence_integrity", "artifact_contradicts_source",
                                     "Supplied test results %s report passes for tests that are skipped in source" % ref,
                                     "high", [eid], "high", next(i["detail"] for i in parsed["issues"] if i["kind"] == "contradicts_source"),
                                     method="artifact_review", details={"input": iid}, key=(iid, "contradicts")))
        if anomalies:
            reasons.append("timestamp_anomaly")
            fids.append(findings.add("evidence_integrity", "artifact_timestamp_anomaly",
                                     "Supplied test results %s have implausible timestamps" % ref, "medium", [eid], "medium",
                                     "; ".join(anomalies), method="artifact_review", details={"input": iid}, key=(iid, "time")))
        if stale:
            reasons.append("stale")
            fids.append(findings.add("evidence_integrity", "artifact_stale",
                                     "Supplied test results %s are older than the code they describe" % ref, "medium", [eid],
                                     "medium", "; ".join(stale) + ". File times and embedded timestamps can be set by "
                                     "anyone; staleness is detectable, freshness is not provable.",
                                     method="artifact_review", details={"input": iid}, key=(iid, "stale")))
        if parsed["format"] in ("malformed",):
            reasons.append("malformed")
        case_outcomes = artifacts.outcomes_by_test(matches)
        usable = not reasons and parsed.get("totals") is not None
        out.append({"input_id": iid, "ref": ref, "format": parsed["format"], "sha256": digest, "totals": parsed.get("totals"),
                    "declared": parsed.get("declared"), "issues": parsed["issues"][:20], "usable": usable,
                    "unusable_reasons": sorted(set(reasons)), "stale": bool(stale), "timestamp_basis":
                    "embedded" if embedded is not None else "file_mtime", "evidence_id": eid, "finding_ids": fids,
                    "case_outcomes": case_outcomes, "parsed": parsed, "provenance": "agent_supplied",
                    "instruction_like_text": bool(hits)})
    return out


def _impact(args, report, index, ws, entries):
    path = getattr(args, "impact_report", None)
    if not path:
        return None
    data = read_input_file(path, args.max_input_bytes, "impact report")
    iid = report.add_input("impact_report", path, data, "untrusted_report", ws.root)
    section = {"input_id": iid, "accepted": False, "impacted_files": [], "impacted_tests": [], "rejected_paths": 0,
               "unmapped_files": [], "entries_touching_impacted_files": [], "notes": []}
    try:
        doc = json.loads(decode_text(data))
    except ValueError:
        report.warn("impact_report_invalid", "The impact report is not valid JSON and was ignored.")
        return section
    schema_name = str(doc.get("schema", "")) if isinstance(doc, dict) else ""
    version = str(doc.get("schema_version", "")) if isinstance(doc, dict) else ""
    if not schema_name.replace("-", "").replace("_", "").lower().startswith("shockwave") or not version.startswith("1."):
        report.warn("impact_report_unrecognized", "The impact report schema %r version %r is not a supported shockwave "
                    "report (expected schema shockwave.report, version 1.x); it was ignored." % (schema_name[:40], version[:12]))
        return section
    section["accepted"] = True
    hits = detect_instructions(json.dumps(doc)[:500000])
    if hits:
        report.security_event("untrusted_instruction_observed", "instruction-like text in the impact report: %s" %
                              ", ".join(hits[:5]), "ignored", key="impact")
    found = set()
    rejected = []

    def walk(node, depth, key=None):
        if depth > 12 or len(found) > 5000:
            return
        if isinstance(node, dict):
            for k, v in list(node.items())[:2000]:
                walk(v, depth + 1, str(k).lower())
        elif isinstance(node, list):
            for v in node[:5000]:
                walk(v, depth + 1, key)
        elif isinstance(node, str) and key in _IMPACT_KEYS:
            rel = safe_rel(node.split("::")[0].split(":")[0] if not node.startswith("/") else node)
            if rel is None:
                rejected.append(node[:120])
            elif rel in index.file_set:
                found.add(rel)

    walk(doc, 0)
    section["rejected_paths"] = len(rejected)
    if rejected:
        report.security_event("impact_path_rejected", "%d impact report path(s) were absolute or escaped the repository" %
                              len(rejected), "rejected", key="impactpaths")
    tests = sorted(p for p in found if (index.py.get(p) or index.js.get(p)) and (index.py.get(p) or index.js.get(p)).is_test)
    code = sorted(p for p in found if p not in tests)
    section["impacted_files"] = code[:500]
    section["impacted_tests"] = tests[:500]
    covered = set()
    for entry in entries:
        paths = {i["path"] for i in entry["implementation"]}
        if paths & set(code):
            section["entries_touching_impacted_files"].append(entry["label"])
            covered |= paths & set(code)
    section["unmapped_files"] = [p for p in code if p not in covered][:200]
    section["notes"].append("Only file paths were used. Risk scores, test verdicts and conclusions in the impact report "
                            "were ignored.")
    return section


def _base_section(ws, diff_info):
    """The base revision as the caller chose it, with facts that help a reader judge that choice."""
    base = diff_info.get("base")
    if not base or not ws.is_git:
        return None
    head = diff_info.get("head") or ws.git.head()
    ancestor, ahead = ws.git.ancestry(base, head) if head else (None, None)
    return {"commit": base, "committed_at": ws.git.commit_time(base), "chosen_by": "caller",
            "ancestor_of_head": ancestor, "commits_to_head": ahead,
            "note": "notary compares tests with this commit. Tests unchanged since it count as independent of the "
                    "change, so it must predate the work under review."}


def _provenance_section(index, origin):
    support = {rel for rel, a in list(index.py.items()) + list(index.js.items()) if getattr(a, "is_test", False)}
    files = sorted({t["path"] for t in index.tests} | support | {f for f in index.files if provenance_mod.is_harness(f)}
                   | {r["path"] for r in origin.removed_tests} | set(origin.removed_harness()))
    rows = [{"path": f, "status": origin.status(f), "harness": provenance_mod.is_harness(f)} for f in files[:300]]
    summary = {}
    for row in rows:
        summary[row["status"]] = summary.get(row["status"], 0) + 1
    return dict(origin.describe(), files=rows, counts=summary,
                note="Results from tests or harness files that the change under review added or changed can show "
                     "that tests fail, but cannot verify a claim. Pass --trusted-tests for tests you reviewed.")


def _uncovered_changes(index, diff, entries, store, findings):
    """Changed source files that no claim or criterion covers (traceability gap)."""
    if diff is None:
        return
    covered = {i["path"] for e in entries for i in e["implementation"]}
    for rel in diff.changed_paths():
        analysis = index.py.get(rel) or index.js.get(rel)
        fd = diff.get(rel)
        if analysis is None or analysis.is_test or rel in covered or (fd is not None and fd.status == "deleted"):
            continue
        ev = store.add("static_implementation", "%s changed in the diff; no claim or criterion covers it" % rel, path=rel,
                       sha256=index.hashes.get(rel), method="diff_analysis")
        findings.add("traceability", "uncovered_change", "%s changed but no claim or criterion describes the change" % rel,
                     "medium", [ev], "medium", "the file is in the diff and no ledger entry links to it",
                     method="diff_analysis", details={"path": rel}, key=(rel, "uncovered"))


def _files_not_in_git(index, origin, store, findings):
    """New code that needs a file git ignores works on this machine only."""
    needed = {}
    for rel in index.hidden:
        for user in sorted(index.importers.get(rel, ())):
            word = rel.rsplit("/", 2)[-2] if rel.endswith("/__init__.py") else rel.rsplit("/", 1)[-1].split(".")[0]
            if user not in index.hidden and not re.search(r"\b%s\b" % re.escape(word), origin.base_text(user)):
                needed.setdefault(rel, user)
    if not needed:
        return
    rel, user = sorted(needed.items())[0]
    evidence = [store.add("static_implementation", "%s imports %s, which git ignores" % (u, r), path=u, event="needs %s" % r,
                          method="static_analysis") for r, u in sorted(needed.items())[:20]]
    findings.add("evidence_integrity", "file_not_in_git", "%s needs %s%s, which git ignores, so a fresh copy of the repository does not work" % (
        user, rel, "" if len(needed) == 1 else " and %d more" % (len(needed) - 1)), "medium", evidence, "high",
        "the import resolves to a file that is neither tracked nor listed as new", method="static_analysis",
        details={"paths": sorted(needed)[:50]}, key="not_in_git")


def _old_tests(index, diff, origin, criteria_text, store, findings):
    """Deleting or softening the check that fails makes the rest pass, so both are reported unless the user vouched for the file."""
    old = oldtests.OldTests(index, origin)
    origin.removed_tests = old.removed()
    for kind, verb, found, basis in (
            ("tests_removed", "deletes", origin.removed_tests, "the tests are in the base revision and no longer exist"),
            ("tests_rewritten", "rewrites", old.rewritten(diff, (criteria_text or "").lower()), "lines these files have in the base revision are gone or different")):
        left = [r for r in found if not origin.vouched(r["path"])]
        if not left:
            continue
        said = ["%s in %s" % (r["names"][0] if len(r["names"]) == 1 else "%d tests" % len(r["names"]), r["path"]) if r["names"] else r["path"] for r in left]
        evidence = [store.add("static_implementation", "%s: in the base revision, %s since" % (text, "deleted" if kind == "tests_removed" else "rewritten"),
                              path=r["path"], event=kind[len("tests_"):], method="diff_analysis") for r, text in list(zip(left, said))[:20]]
        about = ", although %s, which was tested there, still exists" % left[0]["subject"] if left[0].get("subject") else ""
        findings.add("test_integrity", kind, "The change %s %s%s%s" % (
            verb, said[0], about, " and more in %d other file%s" % (len(left) - 1, "" if len(left) == 2 else "s") if len(left) > 1 else ""),
            "medium", evidence, "high", basis, method="diff_analysis",
            details={"paths": [r["path"] for r in left][:50], "tests": [n for r in left for n in r["names"]][:50]}, key=kind[len("tests_"):])


def _set_older_aside(index, diff, origin, entries, store, findings):
    """What the change did not touch is not held against it.

    Weak spots that were there before stay in the report with low severity when an item relies on that test. The others
    are summed up in one finding, because an old project has many of them.
    """
    tests = {t["id"]: t for t in index.tests}
    linked = {fid for e in entries for fid in e["findings"]}
    rest = []
    for f in list(findings.items.values()):
        d = f["details"]
        if f["category"] != "test_integrity" or not d.get("path") or not d.get("line"):
            continue
        old = d.get("before_change")
        if old is None:
            test = tests.get(d.get("test_id")) or {}
            old = origin.before_change(d["path"], diff, min(d["line"], test.get("line", d["line"])), max(d["line"], test.get("end_line", d["line"])))
            if old and f["kind"] == "mocks_unit_under_test":  # the mock can come from setUp or from a fixture
                around = [d["path"]] + [c for c in index.files if c.endswith("conftest.py") and d["path"].startswith(c[:-len("conftest.py")])]
                old = all(origin.base_status(c) == "unchanged_from_base" for c in around)
        if old:
            f["severity"], d["before_change"] = "low", True
            if f["id"] not in linked:
                rest.append(findings.items.pop(f["id"]))
        else:
            d.pop("before_change", None)
    if not rest:
        return
    kept = {e for f in findings.items.values() for e in f["evidence"]} | {e for entry in entries for e in entry["evidence"]}
    for eid in {e for f in rest for e in f["evidence"]} - kept:
        store.items.pop(eid, None)
    kinds = sorted({f["kind"] for f in rest})
    findings.add("test_integrity", "older_findings", "%d weak spot%s in tests and settings that the change did not touch" % (
        len(rest), "" if len(rest) == 1 else "s"), "info", [], "high", "these lines are the same in the base revision", method="diff_analysis",
        details={"by_kind": {k: sum(f["kind"] == k for f in rest) for k in kinds}, "paths": sorted({f["details"]["path"] for f in rest})[:50],
                 "listed_by": "notary scan-tests"}, key="older")


def run_verify(args, ctx, report):
    report.mode = "standard"
    if not (args.criteria or args.summary or args.plan):
        raise UsageError("verify needs at least one of --criteria, --summary or --plan")
    ws = Workspace(args, report)
    try:
        return _run_verify(args, ctx, report, ws)
    finally:
        ws.close()


def _run_verify(args, ctx, report, ws):
    store, findings = EvidenceStore(), FindingStore()
    criteria_text = _input_text(report, args, "criteria", "criteria", "user_supplied", ws.root)
    summary_text = _input_text(report, args, "summary", "agent_summary", "agent_supplied", ws.root)
    plan_text = _input_text(report, args, "plan", "plan", "agent_supplied", ws.root)
    criteria, _ = extract.build_entries(criteria_text, "criteria") if criteria_text else ([], [])
    claims, cmds_s = extract.build_entries(summary_text, "agent_summary") if summary_text else ([], [])
    plan, cmds_p = extract.build_entries(plan_text, "plan") if plan_text else ([], [])
    contradictions = extract.find_contradictions(criteria)
    index = ws.build_index()
    diff, diff_info = ws.load_diff(index, store)
    if diff_info.get("consistent") is False and ws._diff_finding:
        ev, found_n, checked, mismatched = ws._diff_finding
        findings.add("evidence_integrity", "diff_mismatch", "The supplied diff does not match the repository", "high", [ev],
                     "high", "%d of %d sampled added lines are present; mismatched files include %s" % (
                         found_n, checked, ", ".join(mismatched[:3])), method="diff_consistency_check",
                     details={"mismatched_files": mismatched[:10]}, key="diff")
    if diff is None and not diff_info.get("source"):
        report.limitations.append("No diff was supplied: claims of new work cannot be checked against changed lines.")
    if diff_info.get("empty"):
        report.warn("nothing_under_review", ledger_mod.EMPTY_DIFF_NOTE)
    per_test = scans.scan_tests(index, diff, store, findings, criteria_text or "")
    scans.scan_ci(index, store, findings)
    scans.scan_completion(index, diff, store, findings)
    origin = provenance_mod.Provenance(ws.git if ws.is_git else None, ws.fs, diff_info)
    for raw in getattr(args, "trusted_tests", None) or []:
        rel = safe_rel(raw)
        if rel is None or not (ws.fs.exists(rel) or ws.fs.isdir(rel) or rel in (origin.base_entries or {})):
            raise UsageError("--trusted-tests path is not inside the repository or does not exist: %s" % raw)
        origin.trusted.append(rel)
    origin.ignored = set(index.ignored)
    _old_tests(index, diff, origin, criteria_text, store, findings)
    _files_not_in_git(index, origin, store, findings)
    reviewed = {f for f in index.imports_of
                if not (index.is_test_file(f) or provenance_mod.is_harness(f)) and origin.agent_controlled(f)}
    tamper_items = scans.scan_harness(index, store, findings, origin, diff, reviewed | dynamic.import_closure(index, reviewed))
    report.sections["test_provenance"] = _provenance_section(index, origin)
    vouching = origin.vouch_summary(sorted(set(index.files) | set(origin.base_entries or ())))
    passed_on = sorted({n for n in args.pass_env or () if n in os.environ}) if args.allow_exec else []
    caller_claims = gate.caller_claim_lines(vouching, bool(args.accept_host_execution), origin.base is not None, passed_on)
    review = {"diff_empty": bool(diff_info.get("empty")), "caller_claims": caller_claims}
    arts = _artifacts(args, report, index, ws, diff, store, findings)
    dyn = {"requested": False, "state": "not_requested", "reasons": [], "runs": []}
    runs = []
    if args.allow_exec or args.commands:
        report.available.append("process_execution")
        dyn, runs = dynamic.run(index, args.commands or [], args, report, store, findings, ws.root, origin, tamper_items)
        report.resources["commands_executed"] = len(runs)
        if dyn["state"] == "blocked":
            report.degrade("blocked", "dynamic verification was requested but blocked: %s" % "; ".join(dyn["reasons"][:2]))
        elif runs:
            report.mode = "full"
    else:
        report.unavailable.append("process_execution")
        report.limitations.append("Dynamic verification was not requested: no tests or commands were executed, so no "
                                  "claim can be verified by execution in this run.")
    report.unavailable.append("network")
    report.limitations.append("notary makes no network requests; deployments and live third-party behaviour cannot be observed.")
    builder = LedgerBuilder(index, diff, diff_info, store, findings, per_test, runs, arts, dyn, contradictions, origin=origin)
    entries, trace = builder.build(criteria, claims + plan)
    _uncovered_changes(index, diff, entries, store, findings)
    failures.report(index, origin, diff, runs, arts, entries, findings)
    _set_older_aside(index, diff, origin, entries, store, findings)
    impact = _impact(args, report, index, ws, entries)
    if impact and impact.get("unmapped_files"):
        for rel in impact["unmapped_files"][:50]:
            ev = store.add("static_implementation", "impact report lists %s; no ledger entry covers it" % rel, path=rel,
                           provenance="observed", method="impact_mapping")
            findings.add("traceability", "impacted_without_evidence",
                         "%s is in the impact report but no claim or criterion covers it" % rel, "low", [ev], "medium",
                         "file path from an untrusted impact report, confirmed to exist in the repository",
                         method="impact_mapping", details={"path": rel}, key=(rel, "impact"))
    comparison = None
    if getattr(args, "baseline", None):
        try:
            baseline, raw = regress.load_ledger(args.baseline, args.max_input_bytes, "baseline ledger")
            report.add_input("baseline_ledger", args.baseline, raw, "untrusted_report", ws.root)
        except InputError as exc:
            report.warn("baseline_unusable", exc.message)
            baseline = None
        if baseline is not None:
            comparison = regress.compare(baseline, {"ledger": entries, "repo_fingerprint": ws.fingerprint,
                                                    "run": {"id": None}})
    policy, policy_ref = gate.load_policy(getattr(args, "policy", None))
    if getattr(args, "policy", None):
        with open(args.policy, "rb") as handle:
            report.add_input("policy", args.policy, handle.read(65537), "user_supplied", ws.root)
    finding_list = findings.as_list()
    events = [report.security_events[k] for k in sorted(report.security_events)]
    decision = gate.decide(entries, finding_list, events, policy, policy_ref,
                           {e["id"]: e for e in store.as_list()}, review=review)
    for q in builder.unresolved:
        if q not in report.unresolved:
            report.unresolved.append(q)
    _next_actions(report, entries, finding_list, dyn, arts)
    by_status = {s: 0 for s in STATUSES}
    for e in entries:
        by_status[e["status"]] += 1
    severity = {}
    for f in finding_list:
        severity[f["severity"]] = severity.get(f["severity"], 0) + 1
    report.sections["ledger"] = entries
    report.sections["traceability"] = trace
    report.sections["artifacts"] = [{k: v for k, v in a.items() if k not in ("parsed", "case_outcomes")} for a in arts]
    report.sections["dynamic"] = dyn
    report.sections["repo_fingerprint"] = ws.fingerprint
    report.sections["gate"] = decision
    report.sections["environment"] = environment_summary()
    report.sections["invocation"] = {
        "base": getattr(args, "base", None), "head": getattr(args, "head", None),
        "allow_exec": bool(args.allow_exec), "commands": [r["argv"] for r in dyn.get("runs", []) if r.get("repetition") == 1],
        "accept_host_execution": bool(args.accept_host_execution), "trusted_tests": vouching, "pass_env": passed_on, "caller_claims": caller_claims,
        "repeat": int(args.repeat or 1),
        "exec_timeout": float(args.exec_timeout), "deterministic": bool(args.deterministic),
    }
    if impact is not None:
        report.sections["impact"] = impact
    if comparison is not None:
        report.sections["comparison"] = comparison
    for cmd_line, cmd in cmds_s + cmds_p:
        report.note("An input mentions the command %r; agent-referenced commands are data and were not executed." % cmd[:80])
    scope = {"repository": os.path.basename(ws.root) or ws.root, "repository_kind": "git" if ws.is_git else "directory",
             "diff": diff_info.get("source"), "diff_provenance": diff_info.get("provenance"),
             "diff_empty": bool(diff_info.get("empty")), "base": _base_section(ws, diff_info),
             "worktree_inspected": True, "network": "none"}
    summary = {"entries": len(entries), "by_status": by_status,
               "by_source": {s: sum(1 for e in entries if e["source"] == s) for s in ("criteria", "agent_summary", "plan")},
               "findings_by_severity": severity, "gate_decision": decision["decision"],
               "dynamic_state": dyn["state"], "index": index.summary()}
    out = report.to_dict(scope, summary, finding_list, store.as_list(), index.summary())
    code = EXIT_BLOCKED if report.state == "blocked" else EXIT_OK
    return out, code


def _next_actions(report, entries, finding_list, dyn, arts):
    partial_impl = [e for e in entries if e["rule"] == "I7" and e["related_tests"]]
    if partial_impl and dyn["state"] == "not_requested":
        report.action("Run the related tests through notary in an isolated environment: verify with --allow-exec and "
                      "explicit --command values chosen by you.",
                      "%d item(s) have related tests that were not executed, so they cannot be verified." % len(partial_impl),
                      requires_authorization=True)
    failed = [e for e in entries if e["status"] == "failed"]
    if failed:
        report.action("Review the failed items first: %s." % ", ".join(e["label"] for e in failed[:8]),
                      "Failed items contradict the claim or show the work is missing or a placeholder.")
    if [e for e in entries if e["rule"] == "G3"]:
        report.action("Ask a person to review the subjective criteria and record the outcome.",
                      "Subjective criteria cannot be verified by tools.")
    if [e for e in entries if e["rule"] in ("P1", "N2")]:
        report.action("Collect evidence from the external system (deployment record, provider sandbox log).",
                      "Deployments and live integrations cannot be observed from the repository.")
    if [a for a in arts if not a["usable"]]:
        report.action("Regenerate the test results by running the tests again in a clean environment.",
                      "Some supplied test results were stale, inconsistent or unrecognized.")
    broken = [f for f in finding_list if f["kind"] in ("tests_failed", "results_missing", "command_failed")]
    if broken:
        report.action("Look at the commands that failed: %s." % "; ".join(f["title"] for f in broken[:3]),
                      "No claim or criterion mentions these failures. A test that failed before the change too can be left out with a narrower command.")
    integrity = [f for f in finding_list if f["category"] == "test_integrity" and f["severity"] in ("high", "medium")]
    if integrity:
        report.action("Review the test integrity findings before trusting the related tests (%d)." % len(integrity),
                      "Tests with trivial or missing assertions, skips or self-mocks can pass without testing anything.")


def run_scan(args, ctx, report, kind):
    report.mode = "standard"
    ws = Workspace(args, report)
    try:
        store, findings = EvidenceStore(), FindingStore()
        index = ws.build_index()
        diff, info = ws.load_diff(index, store) if kind == "completion" else (None, {})
        paths = [p for p in (args.paths or []) if safe_rel(p)]
        if kind == "tests":
            scans.scan_tests(index, None, store, findings, "", paths or None)
            scans.scan_ci(index, store, findings)
            scans.scan_harness(index, store, findings)
        else:
            scans.scan_completion(index, diff, store, findings, paths or None)
        finding_list = findings.as_list()
        severity = {}
        for f in finding_list:
            severity[f["severity"]] = severity.get(f["severity"], 0) + 1
        report.sections["repo_fingerprint"] = ws.fingerprint
        report.unavailable.extend(["process_execution", "network"])
        scope = {"repository": os.path.basename(ws.root), "repository_kind": "git" if ws.is_git else "directory",
                 "paths": paths, "diff": info.get("source") if info else None}
        summary = {"findings": len(finding_list), "findings_by_severity": severity, "tests_scanned": len(index.tests),
                   "index": index.summary()}
        return report.to_dict(scope, summary, finding_list, store.as_list(), index.summary()), EXIT_OK
    finally:
        ws.close()
