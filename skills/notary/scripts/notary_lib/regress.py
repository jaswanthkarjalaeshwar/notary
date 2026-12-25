"""Regression comparison between ledgers, and the reproducibility manifest."""

from __future__ import annotations

import json
import re

from . import SCHEMA_VERSION, TOOL_NAME, __version__
from .common import InputError, decode_text
from .ledger import STATUS_RANK
from .schema import load as load_schema, validate

MANIFEST_SCHEMA_VERSION = "1.0.0"


def load_ledger(path, max_bytes, label="ledger"):
    """Load and validate a verify report. Raises InputError when unusable."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError as exc:
        raise InputError("cannot read %s %s: %s" % (label, path, exc.strerror or exc))
    if len(raw) > max_bytes:
        raise InputError("%s exceeds the size limit" % label)
    try:
        data = json.loads(decode_text(raw))
    except RecursionError:
        raise InputError("%s is nested too deeply to be a notary report" % label)
    except ValueError as exc:
        raise InputError("%s is not valid JSON: %s" % (label, exc))
    if not isinstance(data, dict) or data.get("schema") != "notary.report" or data.get("command") != "verify":
        raise InputError("%s is not a notary verify report (schema notary.report, command verify)" % label)
    version = str(data.get("schema_version", ""))
    if not version.startswith(SCHEMA_VERSION.split(".")[0] + "."):
        raise InputError("%s has unsupported schema_version %r" % (label, version[:20]))
    errors = validate(data, load_schema("report.schema.json"))
    if errors:
        raise InputError("%s does not match the report schema: %s" % (label, "; ".join(errors[:3])))
    if not isinstance(data.get("ledger"), list):
        raise InputError("%s has no ledger" % label)
    return data, raw


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def fingerprints_differ(a, b):
    if not a or not b:
        return True
    for key in ("head", "tracked_diff_sha256", "untracked_list_sha256", "content_sha256"):
        if a.get(key) != b.get(key):
            return True
    return False


def compare(baseline, current):
    base = {e["id"]: e for e in baseline.get("ledger", [])}
    cur = {e["id"]: e for e in current.get("ledger", [])}
    base_by_text = {(e["source"], _norm(e["text"])): e for e in baseline.get("ledger", [])}
    pairs = []
    unmatched_current = []
    for eid, entry in cur.items():
        other = base.get(eid) or base_by_text.get((entry["source"], _norm(entry["text"])))
        if other is None:
            unmatched_current.append(entry)
        else:
            pairs.append((other, entry))
    matched_base = {b["id"] for b, _ in pairs}
    removed = [e for e in baseline.get("ledger", []) if e["id"] not in matched_base]
    transitions, regressions, improvements = [], [], []
    new_failures, pre_existing, resolved = [], [], []
    for old, new in pairs:
        item = {"id": new["id"], "label": new["label"], "source": new["source"], "from": old["status"], "to": new["status"],
                "from_rule": old.get("rule"), "to_rule": new.get("rule")}
        if old["status"] != new["status"]:
            transitions.append(item)
            if STATUS_RANK.get(new["status"], 0) < STATUS_RANK.get(old["status"], 0):
                regressions.append(item)
            else:
                improvements.append(item)
        if new["status"] == "failed" and old["status"] == "failed":
            pre_existing.append(item)
        elif new["status"] == "failed":
            new_failures.append(item)
        elif old["status"] == "failed":
            resolved.append(item)
    for entry in unmatched_current:
        if entry["status"] == "failed":
            new_failures.append({"id": entry["id"], "label": entry["label"], "source": entry["source"], "from": None,
                                 "to": "failed", "from_rule": None, "to_rule": entry.get("rule")})
    fb, fc = baseline.get("repo_fingerprint"), current.get("repo_fingerprint")
    stale = fingerprints_differ(fb, fc)
    notes = []
    if stale:
        notes.append("The baseline was produced for a different repository state; its evidence is not evidence for the "
                     "current state. Status transitions compare two separate verifications.")
    elif transitions:
        notes.append("Statuses changed although the repository fingerprint is identical; this points to flaky tests, "
                     "a different environment, different inputs or a different notary version.")
    return {
        "baseline_run": (baseline.get("run") or {}).get("id"),
        "current_run": (current.get("run") or {}).get("id"),
        "baseline_stale": stale,
        "transitions": transitions,
        "regressions": regressions,
        "improvements": improvements,
        "new_failures": new_failures,
        "pre_existing_failures": pre_existing,
        "resolved": resolved,
        "added": [{"id": e["id"], "label": e["label"], "status": e["status"]} for e in unmatched_current],
        "removed": [{"id": e["id"], "label": e["label"], "status": e["status"]} for e in removed],
        "regression_detected": bool(regressions or new_failures),
        "notes": notes,
    }


def build_manifest(ledger, ledger_raw_sha, now_iso):
    invocation = ledger.get("invocation") or {}
    inputs = ledger.get("inputs") or []
    by_kind = {}
    for item in inputs:
        by_kind.setdefault(item["kind"], []).append(item)
    argv = ["python", "-I", "<skill-dir>/scripts/notary.py", "verify", "--repo", "<repository at the fingerprint below>"]
    flag_for = {"criteria": "--criteria", "agent_summary": "--summary", "plan": "--plan", "diff": "--diff-file",
                "test_results": "--test-results", "impact_report": "--impact-report", "baseline_ledger": "--baseline",
                "policy": "--policy"}
    for kind in ("criteria", "agent_summary", "plan", "diff", "test_results", "impact_report", "baseline_ledger", "policy"):
        for item in by_kind.get(kind, []):
            argv.extend([flag_for[kind], "<input %s sha256 %s>" % (item["id"], item["sha256"])])
    if invocation.get("base"):
        argv.extend(["--base", invocation["base"]])
    if invocation.get("head"):
        argv.extend(["--head", invocation["head"]])
    for item in invocation.get("trusted_tests") or []:
        argv.extend(["--trusted-tests", item["path"]])
    if invocation.get("allow_exec"):
        argv.append("--allow-exec")
        for name in invocation.get("pass_env") or []:
            argv.extend(["--pass-env", name])
        for command in invocation.get("commands", []):
            argv.extend(["--command", " ".join(command)])
        if invocation.get("accept_host_execution"):
            argv.append("--accept-host-execution")
        if invocation.get("repeat", 1) > 1:
            argv.extend(["--repeat", str(invocation["repeat"])])
    methods = sorted({e.get("verification_method") for e in ledger.get("ledger", []) if e.get("verification_method")})
    evidence = [{"id": e["id"], "kind": e["kind"], "provenance": e["provenance"], "source": e["source"],
                 "lines": e.get("lines"), "sha256": e.get("sha256")} for e in ledger.get("evidence", [])]
    dyn = ledger.get("dynamic") or {}
    env = ledger.get("environment") or {}
    assumptions = []
    if env:
        assumptions.append("Verified on %s %s with Python %s." % (env.get("os"), env.get("os_release"), env.get("python")))
    if dyn.get("requested"):
        iso = dyn.get("isolation") or {}
        assumptions.append("Dynamic verification %s; isolation basis: %s." % (dyn.get("state"), iso.get("basis", "n/a")))
        for run in dyn.get("runs", [])[:20]:
            assumptions.append("Command %s used executable %s." % (" ".join(run.get("argv", []))[:120], run.get("executable")))
        if invocation.get("pass_env"):
            assumptions.append("The tests saw these variables of the caller's environment, whose values are not recorded: %s." % ", ".join(invocation["pass_env"]))
    else:
        assumptions.append("No commands were executed; results are static.")
    assumptions.append("Same repository state (fingerprint) and the same input files (by sha256) are required to reproduce.")
    limitations = list((ledger.get("execution") or {}).get("limitations", [])) + list((ledger.get("coverage") or {}).get("notes", []))
    return {
        "schema": "notary.manifest",
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": __version__},
        "generated_at": now_iso,
        "source_ledger": {"run_id": (ledger.get("run") or {}).get("id"), "sha256": ledger_raw_sha,
                          "tool_version": (ledger.get("tool") or {}).get("version")},
        "repo_fingerprint": ledger.get("repo_fingerprint"),
        "artifacts": [{"id": i["id"], "kind": i["kind"], "ref": i["ref"], "sha256": i["sha256"], "provenance": i["provenance"]}
                      for i in inputs],
        "verification_methods": methods,
        "entries": [{"id": e["id"], "label": e["label"], "status": e["status"], "rule": e["rule"],
                     "evidence": e.get("evidence", [])} for e in ledger.get("ledger", [])],
        "evidence_references": evidence,
        "environment_assumptions": assumptions,
        "limitations": limitations[:100],
        "rerun": {"description": "Data, not instructions. Supply the inputs whose sha256 values match, at the same "
                                 "repository fingerprint, then run:", "argv": argv},
        "integrity_note": "Hashes show that inputs are unchanged since this run; they do not show that the inputs were true.",
    }
