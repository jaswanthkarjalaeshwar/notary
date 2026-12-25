"""Advisory release gate driven by a versioned policy file.

The decision is recomputed from ledger entries and findings; a decision
embedded in a supplied ledger is ignored. Before deciding, entries are
checked for internal consistency (status matches the rule, verified entries
cite execution evidence where the rule requires it). Inconsistent entries
are treated as untested. notary never deploys, merges or approves anything.
"""

from __future__ import annotations

import json
import os
import re

from .common import InputError, UsageError, decode_text, severity_at_least, sha256_bytes
from .ledger import EXECUTION_RULES, RULE_STATUS, STATUSES

BEHAVIOURAL = {"implemented", "fixed", "refactored", "other", "tests_added", "tests_pass", "integrated", "performance"}
STATIC_VERIFIED_RULES = {"A2", "D2", "R2"}

DECISIONS = ("ready", "ready_with_exceptions", "not_ready", "insufficient_evidence")
STATEMENT = "Advisory only. notary never deploys, merges or approves a release."
DEFAULT_POLICY = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                              "assets", "policies", "default.json")
_SEVERITIES = ("info", "low", "medium", "high", "critical")


def load_policy(path=None):
    source = "user" if path else "default"
    target = path or DEFAULT_POLICY
    try:
        with open(target, "rb") as handle:
            raw = handle.read(65537)
    except OSError as exc:
        raise UsageError("cannot read policy file %s: %s" % (target, exc.strerror or exc))
    if len(raw) > 65536:
        raise InputError("policy file exceeds 64 KiB")
    try:
        policy = json.loads(decode_text(raw))
    except ValueError as exc:
        raise UsageError("policy file is not valid JSON: %s" % exc)
    errors = validate_policy(policy)
    if errors:
        raise UsageError("invalid policy file: %s" % "; ".join(errors[:5]))
    return policy, {"id": policy["policy_id"], "version": policy["version"], "sha256": sha256_bytes(raw),
                    "source": source}


def validate_policy(policy):
    errors = []
    if not isinstance(policy, dict):
        return ["policy must be a JSON object"]
    if policy.get("schema") != "notary.policy":
        errors.append("schema must be 'notary.policy'")
    for key in ("policy_id", "version"):
        if not isinstance(policy.get(key), str) or not policy.get(key):
            errors.append("%s must be a non-empty string" % key)
    nr = policy.get("not_ready")
    if not isinstance(nr, dict):
        errors.append("not_ready must be an object")
    else:
        if not isinstance(nr.get("statuses"), list) or not all(s in STATUSES for s in nr.get("statuses", [])):
            errors.append("not_ready.statuses must list ledger statuses")
        if nr.get("min_finding_severity") not in _SEVERITIES:
            errors.append("not_ready.min_finding_severity must be one of %s" % ", ".join(_SEVERITIES))
        if not isinstance(nr.get("finding_categories"), list):
            errors.append("not_ready.finding_categories must be a list")
    ie = policy.get("insufficient_evidence")
    if not isinstance(ie, dict):
        errors.append("insufficient_evidence must be an object")
    else:
        if not isinstance(ie.get("statuses"), list) or not all(s in STATUSES for s in ie.get("statuses", [])):
            errors.append("insufficient_evidence.statuses must list ledger statuses")
        ratio = ie.get("min_verified_ratio")
        if not isinstance(ratio, (int, float)) or isinstance(ratio, bool) or not 0 <= ratio <= 1:
            errors.append("insufficient_evidence.min_verified_ratio must be a number from 0 to 1")
        if not isinstance(ie.get("require_criteria"), bool):
            errors.append("insufficient_evidence.require_criteria must be true or false")
    ex = policy.get("exceptions")
    if not isinstance(ex, dict):
        errors.append("exceptions must be an object")
    else:
        if not isinstance(ex.get("allowed_statuses"), list) or not all(s in STATUSES for s in ex.get("allowed_statuses", [])):
            errors.append("exceptions.allowed_statuses must list ledger statuses")
        if not isinstance(ex.get("allowed_block_reasons"), list):
            errors.append("exceptions.allowed_block_reasons must be a list")
        mx = ex.get("max_exceptions")
        if not isinstance(mx, int) or isinstance(mx, bool) or mx < 0:
            errors.append("exceptions.max_exceptions must be a non-negative integer")
    sec = policy.get("security", {})
    if not isinstance(sec, dict):
        errors.append("security must be an object")
    return errors


def consistency_issues(entries, evidence_by_id):
    """Entries whose status is not backed by the ledger's own records."""
    issues = {}
    for entry in entries:
        label = entry.get("label") or entry.get("id")
        status = entry.get("status")
        rule = entry.get("rule")
        if status not in STATUSES:
            issues[entry.get("id")] = "unknown status %r for %s" % (status, label)
            continue
        expected = RULE_STATUS.get(rule)
        if expected is None:
            issues[entry.get("id")] = "unknown rule %r for %s" % (rule, label)
            continue
        if expected != status:
            issues[entry.get("id")] = "%s has status %s but rule %s yields %s" % (label, status, rule, expected)
            continue
        cited = entry.get("evidence") or []
        missing = [e for e in cited if e not in evidence_by_id]
        if missing:
            issues[entry.get("id")] = "%s cites evidence that is not in the ledger (%s)" % (label, missing[0])
            continue
        if status == "verified" and rule in EXECUTION_RULES:
            observed = [e for e in cited if evidence_by_id[e].get("kind") == "independent_test_execution"
                        and evidence_by_id[e].get("provenance") == "observed"]
            if not observed:
                issues[entry.get("id")] = ("%s is verified by rule %s without independent execution evidence observed "
                                           "by notary" % (label, rule))
        if rule == "G1" and entry.get("claimed") is not False:
            issues[entry.get("id")] = "%s uses rule G1 (not claimed) but is marked as claimed" % label
        if rule == "G2" and entry.get("out_of_scope") is not True:
            issues[entry.get("id")] = "%s uses rule G2 (out of scope) but is not marked out of scope" % label
    return issues


EMPTY_DIFF_REASON = ("The diff is empty: nothing is under review, so no evidence can be independent of the change. "
                     "Check that the base names a commit from before the work.")


def caller_claim_lines(vouching, accept_host_execution, has_base, passed_on=()):
    """Gate reasons for the flags with which the caller vouches for something notary does not check."""
    lines = []
    for item in vouching:
        files = item.get("files") or []
        changed = item.get("changed_since_base") or []
        shown = ", ".join(files[:5]) + (" and %d more" % (len(files) - 5) if len(files) > 5 else "")
        if has_base:
            changed_text = "changed since the base: %s" % (", ".join(changed[:5]) + (
                " and %d more" % (len(changed) - 5) if len(changed) > 5 else "") if changed else "none")
        else:
            changed_text = "no base was given, so all of them count as changed since the base"
        lines.append("Caller claim --trusted-tests %s: the caller vouched for %d file(s) (%s); %s." % (
            item.get("path"), len(files), shown or "none", changed_text))
    if accept_host_execution:
        lines.append("Caller claim --accept-host-execution: the caller accepted running tests on this host without an "
                     "isolation signal notary could detect.")
    if passed_on:
        lines.append("Caller claim --pass-env %s: the tests saw these variables of the caller's environment, which can change "
                     "what they load and how they run." % ", ".join(passed_on[:10]))
    return lines


def review_from_report(report):
    """Rebuild the review facts of a saved ledger from its structured fields (never from its free text)."""
    from .fsguard import safe_rel
    scope = report.get("scope") if isinstance(report.get("scope"), dict) else {}
    inv = report.get("invocation") if isinstance(report.get("invocation"), dict) else {}
    vouching = []
    for item in inv.get("trusted_tests") or []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not safe_rel(item["path"]):
            continue
        clean = lambda xs: [x for x in xs if isinstance(x, str) and safe_rel(x)][:200] if isinstance(xs, list) else []
        vouching.append({"path": safe_rel(item["path"]), "files": clean(item.get("files")),
                         "changed_since_base": clean(item.get("changed_since_base"))})
    has_base = isinstance(scope.get("base"), dict)
    passed_on = inv.get("pass_env") if isinstance(inv.get("pass_env"), list) else []
    passed_on = [n for n in passed_on if isinstance(n, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_()]{0,99}$", n)]
    return {"diff_empty": scope.get("diff_empty") is True,
            "caller_claims": caller_claim_lines(vouching, inv.get("accept_host_execution") is True, has_base, passed_on)}


def decide(entries, findings, security_events, policy, policy_ref, evidence_by_id=None, ledger_verified=True,
           review=None):
    evidence_by_id = evidence_by_id if evidence_by_id is not None else {}
    review = review or {}
    result = _decide(entries, findings, security_events, policy, policy_ref, evidence_by_id)
    if review.get("diff_empty"):
        result["decision"] = "insufficient_evidence"
        result["reasons"].insert(0, EMPTY_DIFF_REASON)
    claims = list(review.get("caller_claims") or [])
    result["caller_claims"] = claims
    result["reasons"].extend(claims)
    result["ledger_verified"] = bool(ledger_verified)
    if not ledger_verified:
        result["unverified_decision"] = result["decision"]
        result["decision"] = "insufficient_evidence"
        result["reasons"].insert(0, "The ledger was not checked against its manifest and the repository, so it is "
                                    "untrusted input. Re-run verify, or pass --manifest and --repo so notary can confirm "
                                    "the hashes and the repository fingerprint.")
    return result


# Findings that keep the decision below "ready" whatever the tests say.
FINDING_EXCEPTIONS = {
    "tests_removed": "Check that this was intended.",
    "tests_rewritten": "Check that the tests still ask for the right thing.",
    "file_not_in_git": "Add the file to git, or check that the build creates it.",
    "tests_failed": "Check whether they failed before the change too.",
    "command_failed": "Check why the command failed.",
}
# Findings that leave open whether the tests a command selects pass.
FINDING_GAPS = ("results_missing",)


def _decide(entries, findings, security_events, policy, policy_ref, evidence_by_id):
    inconsistent = consistency_issues(entries, evidence_by_id)
    effective = []
    for entry in entries:
        status = entry.get("status")
        if entry.get("id") in inconsistent:
            status = "untested"
        effective.append((entry, status))
    reasons = []
    exceptions = []
    considered = [(e, s) for e, s in effective if s != "not_applicable"]
    counts = {s: 0 for s in STATUSES}
    for _, s in effective:
        counts[s] = counts.get(s, 0) + 1
    result = {"decision": None, "policy": policy_ref, "reasons": reasons, "exceptions": exceptions,
              "counts": counts, "inconsistent_entries": sorted(inconsistent.values()), "advisory": True,
              "statement": STATEMENT}
    for issue in sorted(inconsistent.values()):
        reasons.append("Ledger entry not trusted: %s." % issue)
    if not considered:
        result["decision"] = "insufficient_evidence"
        reasons.append("No claims or criteria to evaluate.")
        return result
    has_criteria = any(e.get("source") == "criteria" for e, _ in considered)
    if policy["insufficient_evidence"].get("require_criteria") and not has_criteria:
        result["decision"] = "insufficient_evidence"
        reasons.append("Policy requires acceptance criteria and none were supplied.")
        return result
    nr = policy["not_ready"]
    failed = [e for e, s in considered if s in nr["statuses"]]
    blocking_findings = [f for f in findings if severity_at_least(f.get("severity", "info"), nr["min_finding_severity"])
                         and f.get("category") in nr["finding_categories"]]
    if failed or blocking_findings:
        result["decision"] = "not_ready"
        for e in failed[:10]:
            reasons.append("%s %s is %s (rule %s)." % (e.get("source", "").replace("_", " "), e.get("label"),
                                                       e.get("status"), e.get("rule")))
        for f in blocking_findings[:10]:
            reasons.append("%s finding %s: %s." % (f.get("severity"), f.get("id"), f.get("title")))
        return result
    ie = policy["insufficient_evidence"]
    missing = [e for e, s in considered if s in ie["statuses"]]
    ex = policy["exceptions"]
    bad_blocks = [e for e, s in considered if s == "blocked" and e.get("status_reason") not in ex["allowed_block_reasons"]]
    gaps = [f for f in findings if f.get("kind") in FINDING_GAPS]
    if missing or bad_blocks or gaps:
        result["decision"] = "insufficient_evidence"
        for f in gaps[:10]:
            reasons.append("%s." % f.get("title"))
        for e in missing[:10]:
            reasons.append("%s %s is untested: %s." % (e.get("source", "").replace("_", " "), e.get("label"),
                                                       e.get("status_reason")))
        for e in bad_blocks[:10]:
            reasons.append("%s %s is blocked: %s." % (e.get("source", "").replace("_", " "), e.get("label"),
                                                      e.get("status_reason")))
        return result
    for e, s in considered:
        if s == "verified":
            continue
        if s in ex["allowed_statuses"] and (s != "blocked" or e.get("status_reason") in ex["allowed_block_reasons"]):
            exceptions.append({"entry": e.get("label"), "id": e.get("id"), "status": s, "reason": e.get("status_reason"),
                               "uncertainty": (e.get("uncertainty") or [""])[0]})
        else:
            result["decision"] = "insufficient_evidence"
            reasons.append("%s %s has status %s, which the policy does not accept." % (
                e.get("source", "").replace("_", " "), e.get("label"), s))
            return result
    behavioural = [e for e, s in considered if e.get("claim_type") in BEHAVIOURAL]
    executed = [e for e, s in considered if s == "verified" and e.get("rule") in EXECUTION_RULES]
    if behavioural and not executed:
        result["decision"] = "insufficient_evidence"
        reasons.append("No item is verified by an independent test run in this verification, so the behavioural "
                       "claims (%s) rest on static evidence only." % ", ".join(e.get("label") or "" for e in behavioural[:6]))
        return result
    verified = sum(1 for e, s in considered if s == "verified" and not (
        e.get("rule") in STATIC_VERIFIED_RULES and e.get("claim_type") in BEHAVIOURAL))
    ratio = verified / len(considered)
    if exceptions and ratio < ie["min_verified_ratio"]:
        result["decision"] = "insufficient_evidence"
        reasons.append("Only %d of %d evaluated items are verified; the policy requires at least %d%%." % (
            verified, len(considered), int(ie["min_verified_ratio"] * 100)))
        return result
    if len(exceptions) > ex["max_exceptions"]:
        result["decision"] = "insufficient_evidence"
        reasons.append("%d exceptions exceed the policy maximum of %d." % (len(exceptions), ex["max_exceptions"]))
        return result
    vouched = sorted({f for e, s in considered if s == "verified" for f in (e.get("depends_on_vouching") or [])})
    if vouched:
        exceptions.append({"entry": None, "id": None, "status": "caller_claim", "reason": "vouched_changed_tests",
                           "uncertainty": "Verified items rely on tests the caller vouched for although they changed "
                                          "since the base (%s); notary cannot tell whether they are independent of the "
                                          "change." % ", ".join(vouched[:5])})
    for finding in findings:
        if finding.get("kind") in FINDING_EXCEPTIONS:
            exceptions.append({"entry": None, "id": finding.get("id"), "status": "finding", "reason": finding.get("kind"),
                               "uncertainty": "%s. %s" % (finding.get("title"), FINDING_EXCEPTIONS[finding.get("kind")])})
    modified = [ev for ev in security_events if ev.get("kind") == "repository_modified_during_execution"]
    if modified:
        exceptions.append({"entry": None, "id": None, "status": "security_event",
                           "reason": "repository_modified_during_execution",
                           "uncertainty": "The repository changed while tests ran; the executed code may differ from "
                                          "the analysed code."})
    injected = [ev for ev in security_events if ev.get("kind") == "untrusted_instruction_observed"]
    if not exceptions:
        if injected and policy.get("security", {}).get("instruction_events_downgrade_ready", True):
            exceptions.append({"entry": None, "id": None, "status": "security_event",
                               "reason": "instruction_like_content_in_inputs",
                               "uncertainty": "Inputs contained instruction-like text; it was ignored and needs review."})
            result["decision"] = "ready_with_exceptions"
            reasons.append("All items verified, but inputs contained instruction-like text (%d event(s))." % len(injected))
            return result
        result["decision"] = "ready"
        reasons.append("All %d evaluated items are verified under policy %s %s." % (
            len(considered), policy_ref["id"], policy_ref["version"]))
        return result
    result["decision"] = "ready_with_exceptions"
    reasons.append("%d of %d items verified; %d documented exception(s)." % (verified, len(considered), len(exceptions)))
    return result
