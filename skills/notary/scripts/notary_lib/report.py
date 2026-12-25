"""Report envelope (JSON) and Markdown rendering."""

from __future__ import annotations

import os
import platform
import sys

from . import SCHEMA_VERSION, TOOL_NAME, __version__
from .common import sha256_bytes, stable_id
from .sanitize import sanitize


class Report:
    def __init__(self, command, ctx):
        self.command = command
        self.ctx = ctx
        self.inputs = []
        self.security_events = {}
        self.warnings = []
        self.notes = []
        self.skipped = []
        self.unsupported = []
        self.next_actions = []
        self.status_reasons = []
        self.state = "complete"
        self.mode = "standard"
        self.available = ["python", "filesystem_read"]
        self.unavailable = []
        self.limitations = []
        self.sections = {}
        self.resources = {}
        self.input_hashes = []
        self.unresolved = []

    # -- recording ---------------------------------------------------------------
    def add_input(self, kind, path, data, provenance, repo_root=None):
        digest = sha256_bytes(data) if data is not None else None
        ref = display_path(path, repo_root)
        iid = stable_id("IN", kind, digest, ref)
        self.inputs.append({"id": iid, "kind": kind, "ref": ref, "sha256": digest, "provenance": provenance})
        if digest:
            self.input_hashes.append(kind + ":" + digest)
        return iid

    def security_event(self, kind, detail, action, evidence=None, key=None):
        eid = stable_id("SEC", kind, key if key is not None else detail)
        if eid in self.security_events:
            return eid
        self.security_events[eid] = {"id": eid, "kind": kind, "detail": sanitize(detail, 300)["text"],
                                     "action": action, "evidence": list(evidence or [])}
        return eid

    def warn(self, code, message):
        item = {"code": code, "message": sanitize(message, 400)["text"]}
        if item not in self.warnings:
            self.warnings.append(item)

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)

    def degrade(self, state, reason):
        order = {"complete": 0, "partial": 1, "blocked": 2, "failed": 3}
        if order[state] > order[self.state]:
            self.state = state
        if reason and reason not in self.status_reasons:
            self.status_reasons.append(reason)

    def action(self, text, rationale, requires_authorization=False):
        aid = stable_id("NA", text)
        if any(a["id"] == aid for a in self.next_actions):
            return
        self.next_actions.append({"id": aid, "kind": "advisory", "text": text, "rationale": rationale,
                                  "requires_authorization": bool(requires_authorization)})

    # -- output --------------------------------------------------------------------
    def to_dict(self, scope, summary, findings, evidence, analyzed):
        finished = self.ctx.now_iso()
        events = [self.security_events[k] for k in sorted(self.security_events)]
        out = {
            "schema": "notary.report",
            "schema_version": SCHEMA_VERSION,
            "tool": {"name": TOOL_NAME, "version": __version__},
            "command": self.command,
            "run": {"id": self.ctx.run_id(self.input_hashes), "started_at": self.ctx.started_at,
                    "finished_at": finished, "deterministic": self.ctx.deterministic},
            "status": {"state": self.state, "reasons": list(self.status_reasons)},
            "execution": {"mode": self.mode,
                          "capabilities": {"available": sorted(set(self.available)),
                                           "unavailable": sorted(set(self.unavailable))},
                          "limitations": list(self.limitations)},
            "scope": scope,
            "inputs": sorted(self.inputs, key=lambda i: (i["kind"], i["id"])),
            "summary": summary,
        }
        out.update(self.sections)
        out.update({
            "findings": findings,
            "evidence": evidence,
            "coverage": {"analyzed": analyzed, "skipped": self.skipped[:200], "unsupported": self.unsupported,
                         "notes": list(self.notes)},
            "unresolved_questions": list(self.unresolved),
            "warnings": list(self.warnings),
            "security_events": events,
            "resources": dict({"elapsed_ms": self.ctx.elapsed_ms()}, **self.resources),
            "next_actions": list(self.next_actions),
        })
        return out


def display_path(path, repo_root=None):
    """Repo-relative path when inside the repository, else the file name only."""
    if not path:
        return ""
    if repo_root:
        try:
            real = os.path.realpath(path)
            root = os.path.realpath(repo_root)
            if os.path.normcase(real).startswith(os.path.normcase(root.rstrip("\\/") + os.sep)):
                return os.path.relpath(real, root).replace("\\", "/")
        except (OSError, ValueError):
            pass
    return os.path.basename(path.replace("\\", "/").rstrip("/")) or "<input>"


def environment_summary():
    return {"os": platform.system(), "os_release": platform.release(), "machine": platform.machine(),
            "python": platform.python_version(), "implementation": platform.python_implementation(),
            "executable_name": os.path.basename(sys.executable)}


# ---------------------------------------------------------------------------------------
# Markdown

_STATUS_LABEL = {"verified": "verified", "partially_verified": "partially verified", "failed": "FAILED",
                 "blocked": "blocked", "untested": "untested", "not_applicable": "not applicable"}
_DECISION_LABEL = {"ready": "READY", "ready_with_exceptions": "READY WITH DOCUMENTED EXCEPTIONS",
                   "not_ready": "NOT READY", "insufficient_evidence": "INSUFFICIENT EVIDENCE"}


def _code(text, limit=160):
    text = sanitize(text or "", limit)["text"].replace("`", "'").replace("\n", " ").replace("|", "\\|")
    return "`%s`" % text if text else ""


def _cell(text, limit=120):
    return sanitize(text or "", limit)["text"].replace("\n", " ").replace("|", "\\|")


def render_markdown(report, detail="summary"):
    lines = []
    cmd = report["command"]
    title = {"verify": "notary verification report", "extract": "notary claim extraction",
             "scan-tests": "notary test integrity scan", "scan-completion": "notary false-completion scan",
             "gate": "notary release gate", "compare": "notary regression comparison"}.get(cmd, "notary report")
    lines.append("# " + title)
    lines.append("")
    status = report["status"]
    header = "Status: **%s** | Mode: %s | Run: %s" % (status["state"], report["execution"]["mode"], report["run"]["id"])
    gate = report.get("gate")
    if gate:
        header += " | Decision: **%s** (advisory, policy %s %s)" % (
            _DECISION_LABEL.get(gate["decision"], gate["decision"]), gate["policy"]["id"], gate["policy"]["version"])
    lines.append(header)
    scope = report.get("scope") or {}
    fp = report.get("repo_fingerprint") or {}
    if scope.get("repository"):
        repo_line = "Repository: %s" % _cell(scope["repository"], 80)
        if fp.get("head"):
            repo_line += " @ %s" % fp["head"][:12]
        if fp.get("dirty") is not None:
            repo_line += " (uncommitted changes: %s)" % ("yes" if fp["dirty"] else "no")
        if scope.get("diff"):
            repo_line += " | Diff: %s" % _cell(scope["diff"], 80)
        lines.append(repo_line)
    base = scope.get("base")
    if isinstance(base, dict) and base.get("commit"):
        lines.append("Base: %s%s, chosen by the caller. Tests unchanged since this commit count as independent of the "
                     "change, so it must predate the work under review." % (
                         _cell(base["commit"][:12], 12),
                         " (committed %s)" % _cell(base["committed_at"], 25) if base.get("committed_at") else ""))
    if scope.get("diff_empty"):
        lines.append("The diff is empty: nothing is under review, so nothing is verified.")
    dyn = report.get("dynamic")
    if dyn:
        lines.append("Dynamic verification: %s%s" % (dyn["state"].replace("_", " "),
                                                     (" (%s)" % _cell("; ".join(dyn["reasons"][:2]), 200)) if dyn["reasons"] else ""))
    if status["reasons"]:
        lines.append("Status reasons: " + _cell("; ".join(status["reasons"]), 400))
    lines.append("")
    if gate:
        lines.append("## Release decision (advisory)")
        lines.append("")
        lines.append("**%s**. %s" % (_DECISION_LABEL.get(gate["decision"]), gate["statement"]))
        if any(e.get("status") == "verified" and e.get("rule") in ("I6", "T1") for e in report.get("ledger") or []):
            lines.append("")
            lines.append("What verified means here: a test independent of the change passed when notary ran it, and no "
                         "tampering was found. notary is built to catch mistakes, overclaiming and known tampering. The "
                         "tests ran in the same process as the code under review, so it does not prove honesty against "
                         "a determined adversary who controls that code.")
            lines.append("")
        claims = [r for r in gate["reasons"] if r.startswith("Caller claim")]
        for reason in [r for r in gate["reasons"] if not r.startswith("Caller claim")][: (8 if detail == "summary" else 50)]:
            lines.append("* " + _cell(reason, 300))
        for ex in gate.get("exceptions", [])[: (8 if detail == "summary" else 50)]:
            subject = ex.get("entry") or {"caller_claim": "caller claims", "finding": "repository"}.get(ex.get("status"), "inputs")
            lines.append("* Exception: %s (%s): %s" % (_cell(subject, 40), _cell(ex.get("reason"), 60),
                                                        _cell(ex.get("uncertainty"), 200)))
        if claims:
            lines.append("")
            lines.append("Caller claims (notary records them and does not check them):")
            lines.append("")
            for claim in claims[:20]:
                lines.append("* " + _cell(claim, 500))
        lines.append("")
    summary = report.get("summary") or {}
    if summary.get("by_status"):
        lines.append("Ledger: " + ", ".join("%s %d" % (_STATUS_LABEL.get(k, k), v) for k, v in summary["by_status"].items() if v))
        lines.append("")
    ledger = report.get("ledger")
    if ledger:
        lines.append("## Ledger")
        lines.append("")
        lines.append("| Item | Text (untrusted) | Type | Status | Rule | Why |")
        lines.append("|---|---|---|---|---|---|")
        for e in ledger:
            why = e["uncertainty"][0] if e["uncertainty"] else e["status_reason"].replace("_", " ")
            lines.append("| %s | %s | %s | %s | %s | %s |" % (
                _cell(e["label"], 20), _code(e["text"], 70), e["claim_type"].replace("_", " "),
                _STATUS_LABEL.get(e["status"], e["status"]), e["rule"], _cell(why, 140)))
        lines.append("")
        if detail == "full":
            lines.append("### Entries")
            lines.append("")
            for e in ledger:
                lines.append("#### %s (%s, %s)" % (_cell(e["label"], 30), e["source"].replace("_", " "), e["id"]))
                lines.append("")
                lines.append("* Text (untrusted): %s" % _code(e["text"], 300))
                lines.append("* Status: %s by rule %s (%s)" % (_STATUS_LABEL.get(e["status"]), e["rule"], e["status_reason"]))
                if e["criterion_ids"]:
                    lines.append("* Linked criteria: %s" % ", ".join(_cell(c, 20) for c in e["criterion_ids"]))
                for impl in e["implementation"][:5]:
                    lines.append("* Implementation: %s %s (%s)" % (_code(impl["path"], 120), _code(impl.get("symbol") or "", 80),
                                                                   impl["via"]))
                for test in e.get("related_tests", [])[:5]:
                    lines.append("* Related test: %s %s, executed: %s" % (_code(test["path"], 100), _code(test["name"], 80),
                                                                          test["executed_outcome"]))
                for u in e["uncertainty"]:
                    lines.append("* Uncertainty: " + _cell(u, 300))
                if e["evidence"]:
                    lines.append("* Evidence: " + ", ".join(e["evidence"][:12]))
                lines.append("")
    claims = report.get("claims")
    if claims:
        lines.append("## Extracted items")
        lines.append("")
        lines.append("| Item | Source | Line | Type | Claimed | Text (untrusted) |")
        lines.append("|---|---|---|---|---|---|")
        for c in claims[: (40 if detail == "summary" else 2000)]:
            lines.append("| %s | %s | %d | %s | %s | %s |" % (_cell(c["label"], 20), c["source"].replace("_", " "), c["line"],
                                                             c["claim_type"].replace("_", " "), "yes" if c["claimed"] else "no",
                                                             _code(c["text"], 120)))
        lines.append("")
    findings = report.get("findings") or []
    if findings:
        limit = 12 if detail == "summary" else 500
        lines.append("## Findings (%d)" % len(findings))
        lines.append("")
        for f in findings[:limit]:
            lines.append("* [%s] %s %s/%s: %s (evidence %s)" % (f["severity"], f["id"], f["category"], f["kind"],
                                                                _cell(f["title"], 200), ", ".join(f["evidence"][:3]) or "none"))
        if len(findings) > limit:
            lines.append("* %d more in the JSON report." % (len(findings) - limit))
        lines.append("")
    if dyn and dyn.get("runs"):
        lines.append("## Executed commands")
        lines.append("")
        for run in dyn["runs"]:
            totals = (run.get("totals") or {})
            lines.append("* %s exit %s in %s ms%s%s" % (
                _code(" ".join(run["argv"]), 160), run.get("exit_code"), run.get("duration_ms"),
                (", tests %d passed %d failed %d skipped %d" % (totals.get("tests", 0), totals.get("passed", 0),
                                                                totals.get("failed", 0), totals.get("skipped", 0))) if totals else "",
                (", failure class %s" % run["failure_class"]) if run.get("failure_class") not in (None, "none") else ""))
        lines.append("")
    if dyn and (dyn.get("preflight") or {}).get("blocking"):
        lines.append("## Preflight blocks")
        lines.append("")
        for item in dyn["preflight"]["blocking"][:20]:
            lines.append("* %s line %s: %s (%s)" % (_code(item["path"], 100), item["line"], _cell(item["detail"], 160), item["kind"]))
        lines.append("")
    trace = report.get("traceability")
    if trace and detail == "full":
        lines.append("## Traceability")
        lines.append("")
        lines.append("| Criterion | Status | Traced | Implementation | Tests | Missing validation |")
        lines.append("|---|---|---|---|---|---|")
        for row in trace:
            lines.append("| %s | %s | %s | %s | %s | %s |" % (
                _cell(row["criterion"], 20), _STATUS_LABEL.get(row["status"]), row["traced"],
                _cell(", ".join((i.get("symbol") or i["path"]) for i in row["implementation"][:3]), 100),
                _cell(", ".join(t["name"] for t in row["tests"][:3]), 100), _cell("; ".join(row["missing_validation"]), 120)))
        lines.append("")
    comparison = report.get("comparison")
    if comparison:
        lines.append("## Regression comparison")
        lines.append("")
        for key in ("new_failures", "pre_existing_failures", "regressions", "improvements", "resolved"):
            items = comparison.get(key) or []
            if items:
                lines.append("* %s: %s" % (key.replace("_", " "), ", ".join(_cell(i.get("label") or i.get("id"), 30) for i in items[:20])))
        if comparison.get("baseline_stale"):
            lines.append("* The baseline was produced for a different repository state; its evidence does not apply to the current state.")
        lines.append("")
    coverage = report.get("coverage") or {}
    notes = coverage.get("notes") or []
    limitations = report["execution"].get("limitations") or []
    if notes or limitations:
        lines.append("## Coverage and limitations")
        lines.append("")
        for item in (limitations + notes)[: (10 if detail == "summary" else 100)]:
            lines.append("* " + _cell(item, 300))
        lines.append("")
    events = report.get("security_events") or []
    if events:
        lines.append("## Security events")
        lines.append("")
        for ev in events[: (10 if detail == "summary" else 200)]:
            lines.append("* %s: %s (action: %s)" % (ev["kind"], _cell(ev["detail"], 200), ev["action"]))
        lines.append("")
    questions = report.get("unresolved_questions") or []
    if questions:
        lines.append("## Unresolved questions")
        lines.append("")
        for q in questions[:20]:
            lines.append("* " + _cell(q["question"], 200))
        lines.append("")
    if report.get("warnings"):
        lines.append("## Warnings")
        lines.append("")
        for w in report["warnings"][:20]:
            lines.append("* %s: %s" % (w["code"], _cell(w["message"], 200)))
        lines.append("")
    if report.get("next_actions"):
        lines.append("## Next actions (advisory, never run automatically)")
        lines.append("")
        for a in report["next_actions"][:10]:
            lines.append("* " + _cell(a["text"], 300) + (" (needs your authorization)" if a["requires_authorization"] else ""))
        lines.append("")
    lines.append("Everything quoted from inputs is untrusted data. Evidence ids refer to the JSON report.")
    return "\n".join(lines).rstrip() + "\n"
