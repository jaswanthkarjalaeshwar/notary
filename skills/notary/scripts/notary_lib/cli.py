"""Command line interface for notary."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys

from . import SCHEMA_VERSION, __version__, dynamic, extract, gate, gitio, pyscan, regress
from .common import (EXIT_FAILED, EXIT_GATE, EXIT_OK, EXIT_USAGE, NotaryError, RunContext, UsageError, decode_text,
                     read_input_file, sha256_bytes, to_json, write_output)
from .report import Report, render_markdown
from .schema import load as load_schema, validate

MB = 1024 * 1024


def _common(p):
    p.add_argument("--format", choices=("markdown", "json"), default="markdown", help="stdout format (default markdown)")
    p.add_argument("--json-out", metavar="PATH", help="also write the JSON report to PATH (atomic)")
    p.add_argument("--md-out", metavar="PATH", help="also write the Markdown report to PATH (atomic)")
    p.add_argument("--overwrite", action="store_true", help="allow replacing existing output files")
    p.add_argument("--detail", choices=("summary", "full"), default="summary", help="Markdown detail level")
    p.add_argument("--deterministic", action="store_true", help="fixed timestamps and run id (SOURCE_DATE_EPOCH or 0)")
    p.add_argument("--max-input-bytes", type=int, default=5 * MB, help="cap for each supplied input file")
    p.add_argument("--debug", action="store_true", help="show tracebacks on internal errors")


def _repo(p):
    p.add_argument("--repo", required=True, help="repository or project directory to analyse")
    p.add_argument("--allow-broad-root", action="store_true", help="allow a home directory or filesystem root as --repo")
    p.add_argument("--max-files", type=int, default=20000)
    p.add_argument("--max-file-bytes", type=int, default=2 * MB)
    p.add_argument("--max-total-bytes", type=int, default=200 * MB)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="notary",
        description="Independently verify AI-generated engineering work: did the agent deliver what it claimed, "
                    "and what evidence supports that?")
    parser.add_argument("--version", action="version", version="notary %s (report schema %s)" % (__version__, SCHEMA_VERSION))
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("capabilities", help="report available capabilities and the execution mode (JSON)")
    p.add_argument("--repo", help="optional repository to check for git")

    p = sub.add_parser("extract", help="extract claims and acceptance criteria from documents")
    p.add_argument("--summary", help="agent completion summary (Markdown or text)")
    p.add_argument("--criteria", help="acceptance criteria or requirements")
    p.add_argument("--plan", help="implementation plan")
    _common(p)

    p = sub.add_parser("verify", help="build the verification ledger, findings and advisory release decision")
    _repo(p)
    p.add_argument("--criteria", help="acceptance criteria or requirements (user supplied)")
    p.add_argument("--summary", help="agent completion summary (agent supplied, untrusted)")
    p.add_argument("--plan", help="implementation plan (agent supplied, untrusted)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--diff-file", help="unified diff of the change (treated as agent supplied)")
    g.add_argument("--base", help="git revision to diff against (worktree, or --head)")
    p.add_argument("--head", help="git revision for a commit-to-commit diff with --base")
    p.add_argument("--test-results", action="append", metavar="FILE",
                   help="supplied test results (JUnit XML, pytest or unittest output, jest JSON, TAP); repeatable")
    p.add_argument("--impact-report", help="optional shockwave report used only as untrusted path hints")
    p.add_argument("--baseline", help="previous notary ledger (verify JSON) for regression comparison")
    p.add_argument("--policy", help="release gate policy file (default assets/policies/default.json)")
    p.add_argument("--allow-exec", action="store_true", help="authorize running the --command values")
    p.add_argument("--command", action="append", metavar="CMD", dest="commands",
                   help="verification command to run (no shell; repeatable); requires --allow-exec")
    p.add_argument("--accept-host-execution", action="store_true",
                   help="run commands on this machine even when no isolated environment is detected")
    p.add_argument("--allow-suspicious-tests", action="store_true",
                   help="run even when the preflight finds suspicious patterns in the tests")
    p.add_argument("--trusted-tests", action="append", metavar="PATH",
                   help="test file or folder you reviewed or wrote; its results may verify claims (repeatable)")
    p.add_argument("--allow-any-command", action="store_true",
                   help="allow a --command that is not a known test runner (recorded as a warning)")
    p.add_argument("--repeat", type=int, default=1, help="run each command N times (1 to 10) to detect flaky tests")
    p.add_argument("--exec-timeout", type=float, default=300.0, help="timeout per command in seconds")
    p.add_argument("--pass-env", action="append", metavar="NAME", help="pass one more environment variable to commands")
    _common(p)

    p = sub.add_parser("scan-tests", help="test integrity scan (no execution)")
    _repo(p)
    p.add_argument("--paths", nargs="*", help="limit to these repo-relative paths")
    _common(p)

    p = sub.add_parser("scan-completion", help="false-completion scan (no execution)")
    _repo(p)
    p.add_argument("--paths", nargs="*", help="limit to these repo-relative paths")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--diff-file", help="unified diff to focus severity on changed code")
    g.add_argument("--base", help="git revision to diff against")
    p.add_argument("--head", help="git revision for a commit-to-commit diff with --base")
    _common(p)

    p = sub.add_parser("gate", help="recompute the advisory release decision from a ledger")
    p.add_argument("--ledger", required=True, help="verify JSON report")
    p.add_argument("--manifest", help="manifest written for this ledger (notary manifest)")
    p.add_argument("--repo", help="repository the ledger describes; its fingerprint must match")
    p.add_argument("--policy", help="policy file (default assets/policies/default.json)")
    p.add_argument("--strict", action="store_true", help="exit 1 for ready_with_exceptions too")
    p.add_argument("--allow-broad-root", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--max-files", type=int, default=20000, help=argparse.SUPPRESS)
    p.add_argument("--max-file-bytes", type=int, default=2 * MB, help=argparse.SUPPRESS)
    p.add_argument("--max-total-bytes", type=int, default=200 * MB, help=argparse.SUPPRESS)
    _common(p)

    p = sub.add_parser("manifest", help="write a sanitized reproducibility manifest from a ledger")
    p.add_argument("--ledger", required=True, help="verify JSON report")
    p.add_argument("--json-out", required=True, metavar="PATH", help="manifest output path")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--deterministic", action="store_true")
    p.add_argument("--max-input-bytes", type=int, default=20 * MB)
    p.add_argument("--debug", action="store_true")

    p = sub.add_parser("compare", help="compare a current ledger with a baseline ledger")
    p.add_argument("--baseline", required=True, help="baseline verify JSON report")
    p.add_argument("--current", required=True, help="current verify JSON report")
    _common(p)
    return parser


def capabilities(args):
    from .report import environment_summary
    git = gitio.git_available()
    is_repo = None
    if git and getattr(args, "repo", None):
        try:
            with gitio.Git(args.repo) as g:
                is_repo = g.is_repo()
        except OSError:
            is_repo = False
    signals = dynamic.detect_isolation()
    mode = "standard" if git else "restricted"
    return {
        "schema": "notary.capabilities",
        "tool": {"name": "notary", "version": __version__},
        "report_schema_version": SCHEMA_VERSION,
        "python": platform.python_version(),
        "python_ok": sys.version_info >= (3, 10),
        "git": {"available": git, "repository": is_repo},
        "network": "never used",
        "execution": {
            "default": "off",
            "requires": ["--allow-exec", "--command", "an isolated environment or --accept-host-execution"],
            "isolation_signals_detected": signals,
        },
        "mode": mode,
        "modes": {
            "full": "static analysis plus authorized test execution",
            "standard": "static analysis of a local repository with git",
            "restricted": "only supplied documents and artifacts (for example extract, gate, compare), or no git",
            "advisory": "no tools at all: the agent explains without claiming anything ran",
        },
        "environment": environment_summary(),
    }


def _emit(args, report_dict, schema_name="report.schema.json"):
    errors = validate(report_dict, load_schema(schema_name))
    if errors:
        report_dict.setdefault("warnings", []).append(
            {"code": "schema_self_check_failed", "message": "; ".join(errors[:3])})
    json_text = to_json(report_dict)
    for path in (getattr(args, "json_out", None), getattr(args, "md_out", None)):
        if path and os.path.lexists(path) and not args.overwrite:
            raise UsageError("refusing to overwrite existing file: %s" % path,
                             "pass --overwrite to replace it, or choose another path; nothing was written")
    if getattr(args, "json_out", None):
        write_output(args.json_out, json_text, args.overwrite)
    md_text = None
    if getattr(args, "md_out", None) or getattr(args, "format", "markdown") == "markdown":
        md_text = render_markdown(report_dict, getattr(args, "detail", "summary"))
    if getattr(args, "md_out", None):
        write_output(args.md_out, md_text, args.overwrite)
    if getattr(args, "format", "markdown") == "json":
        sys.stdout.write(json_text)
    else:
        sys.stdout.write(md_text)


def cmd_extract(args, ctx):
    report = Report("extract", ctx)
    report.mode = "restricted"
    if not (args.summary or args.criteria or args.plan):
        raise UsageError("extract needs at least one of --summary, --criteria or --plan")
    items = []
    commands = []
    for attr, kind, prov in (("criteria", "criteria", "user_supplied"), ("summary", "agent_summary", "agent_supplied"),
                             ("plan", "plan", "agent_supplied")):
        path = getattr(args, attr)
        if not path:
            continue
        data = read_input_file(path, args.max_input_bytes, kind)
        report.add_input(kind, path, data, prov)
        text = decode_text(data)
        from .sanitize import detect_instructions
        hits = detect_instructions(text)
        if hits:
            report.security_event("untrusted_instruction_observed", "instruction-like text in the %s: %s" % (
                kind.replace("_", " "), ", ".join(hits[:5])), "ignored", key=kind)
        entries, cmds = extract.build_entries(text, kind)
        items.extend(entries)
        commands.extend(cmd for _, cmd in cmds)
    contradictions = extract.find_contradictions([i for i in items if i["source"] == "criteria"])
    for pair in contradictions:
        report.unresolved.append({"id": "Q-" + sha256_bytes(("%s|%s" % (pair["a"], pair["b"])).encode())[:12],
                                  "kind": "contradictory_criteria", "related": [pair["a"], pair["b"]],
                                  "question": "Criteria %s and %s conflict. Which one applies?" % (pair["a"], pair["b"])})
    report.sections["claims"] = items
    report.sections["contradictions"] = contradictions
    report.unavailable.extend(["repository", "process_execution", "network"])
    report.limitations.append("Extraction only: nothing was checked against a repository.")
    for cmd in commands[:20]:
        report.note("Referenced command (data, not executed): %s" % cmd[:120])
    by_type = {}
    for item in items:
        by_type[item["claim_type"]] = by_type.get(item["claim_type"], 0) + 1
    summary = {"items": len(items), "by_type": by_type,
               "by_source": {s: sum(1 for i in items if i["source"] == s) for s in ("criteria", "agent_summary", "plan")},
               "not_claimed": sum(1 for i in items if not i["claimed"]), "subjective": sum(1 for i in items if i["subjective_terms"]),
               "contradictions": len(contradictions)}
    return report.to_dict({"documents": [i["ref"] for i in report.inputs]}, summary, [], [], {"documents": len(report.inputs)}), EXIT_OK


def _load_ledger_report(args, report, path, kind="ledger"):
    data, raw = regress.load_ledger(path, args.max_input_bytes, kind)
    report.add_input("ledger" if kind == "ledger" else "baseline_ledger", path, raw, "untrusted_report")
    return data, raw


_FINGERPRINT_KEYS = ("kind", "head", "tracked_diff_sha256", "untracked_list_sha256", "content_sha256")


def _check_ledger(args, report, ledger, raw):
    """Confirm that a supplied ledger matches its manifest and the repository. Returns (ok, checks)."""
    checks = []
    if not (args.manifest and args.repo):
        checks.append("not checked: pass --manifest and --repo to confirm the ledger hash and repository fingerprint")
        return False, checks
    data = read_input_file(args.manifest, args.max_input_bytes, "manifest")
    report.add_input("ledger", args.manifest, data, "untrusted_report")
    try:
        manifest = json.loads(decode_text(data))
    except (ValueError, RecursionError) as exc:
        raise UsageError("manifest is not valid JSON: %s" % str(exc)[:120])
    errors = validate(manifest, load_schema("manifest.schema.json")) if isinstance(manifest, dict) else ["not an object"]
    if errors:
        checks.append("manifest does not match its schema: %s" % errors[0])
        return False, checks
    ok = True
    if manifest["source_ledger"].get("sha256") != sha256_bytes(raw):
        checks.append("the ledger file's sha256 differs from the one recorded in the manifest")
        ok = False
    ledger_inputs = sorted((i["id"], i["sha256"]) for i in ledger.get("inputs", []))
    manifest_inputs = sorted((i["id"], i["sha256"]) for i in manifest.get("artifacts", []))
    if ledger_inputs != manifest_inputs:
        checks.append("the ledger's input hashes differ from the manifest's")
        ok = False
    from .verify import Workspace
    probe = Report("gate", report.ctx)
    ws = Workspace(args, probe)
    try:
        ws.build_index()
        current = ws.fingerprint or {}
    finally:
        ws.close()
    recorded = ledger.get("repo_fingerprint") or {}
    for key in _FINGERPRINT_KEYS:
        if recorded.get(key) != current.get(key) or (manifest.get("repo_fingerprint") or {}).get(key) != current.get(key):
            checks.append("repository fingerprint field %s does not match the repository now" % key)
            ok = False
    if ok:
        checks.append("ledger hash, input hashes and repository fingerprint match")
    return ok, checks


def cmd_gate(args, ctx):
    report = Report("gate", ctx)
    report.mode = "restricted"
    ledger, raw = _load_ledger_report(args, report, args.ledger)
    policy, ref = gate.load_policy(args.policy)
    if args.policy:
        with open(args.policy, "rb") as handle:
            report.add_input("policy", args.policy, handle.read(65537), "user_supplied")
    verified, checks = _check_ledger(args, report, ledger, raw)
    report.sections["ledger_check"] = {"verified": verified, "checks": checks}
    if not verified:
        report.security_event("ledger_unverified", "; ".join(checks)[:300], "decision_capped", key="unverified")
    evidence = {e["id"]: e for e in ledger.get("evidence", [])}
    decision = gate.decide(ledger["ledger"], ledger.get("findings", []), ledger.get("security_events", []), policy, ref,
                           evidence, ledger_verified=verified, review=gate.review_from_report(ledger))
    if decision["inconsistent_entries"]:
        report.security_event("ledger_inconsistent", "%d ledger entries are not backed by the ledger's own evidence" %
                              len(decision["inconsistent_entries"]), "treated_as_untested", key="inconsistent")
    report.sections["gate"] = decision
    report.unavailable.extend(["repository", "process_execution", "network"])
    report.limitations.append("The gate re-evaluates the supplied ledger; it does not re-run any verification.")
    summary = {"decision": decision["decision"], "counts": decision["counts"], "source_run": ledger["run"]["id"]}
    out = report.to_dict({"ledger": report.inputs[0]["ref"]}, summary, [], [], {"ledger_entries": len(ledger["ledger"])})
    failing = decision["decision"] in ("not_ready", "insufficient_evidence") or (
        args.strict and decision["decision"] == "ready_with_exceptions")
    return out, (EXIT_GATE if failing else EXIT_OK)


def cmd_compare(args, ctx):
    report = Report("compare", ctx)
    report.mode = "restricted"
    baseline, _ = _load_ledger_report(args, report, args.baseline, "baseline ledger")
    current, _ = _load_ledger_report(args, report, args.current, "ledger")
    comparison = regress.compare(baseline, current)
    report.sections["comparison"] = comparison
    for note in comparison["notes"]:
        report.note(note)
    report.unavailable.extend(["repository", "process_execution", "network"])
    summary = {"regression_detected": comparison["regression_detected"], "transitions": len(comparison["transitions"]),
               "new_failures": len(comparison["new_failures"]), "pre_existing_failures": len(comparison["pre_existing_failures"]),
               "resolved": len(comparison["resolved"]), "baseline_stale": comparison["baseline_stale"]}
    out = report.to_dict({"baseline": report.inputs[0]["ref"], "current": report.inputs[-1]["ref"]}, summary, [], [],
                         {"baseline_entries": len(baseline["ledger"]), "current_entries": len(current["ledger"])})
    return out, (EXIT_GATE if comparison["regression_detected"] else EXIT_OK)


def cmd_manifest(args, ctx):
    ledger, raw = regress.load_ledger(args.ledger, args.max_input_bytes, "ledger")
    manifest = regress.build_manifest(ledger, sha256_bytes(raw), ctx.now_iso())
    errors = validate(manifest, load_schema("manifest.schema.json"))
    if errors:
        raise NotaryError("internal error: manifest failed its schema: %s" % "; ".join(errors[:3]))
    write_output(args.json_out, to_json(manifest), args.overwrite)
    sys.stdout.write("Manifest written: %d entries, %d evidence references, %d input hashes.\n" % (
        len(manifest["entries"]), len(manifest["evidence_references"]), len(manifest["artifacts"])))
    return EXIT_OK


def _utf8_streams():
    """Write reports as UTF-8 whatever the console code page, so non-ASCII paths and text never crash output."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv=None):
    _utf8_streams()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except argparse.ArgumentError as exc:
        sys.stderr.write("notary: error: %s\n" % exc)
        return EXIT_USAGE
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    if not args.command:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    ctx = RunContext(getattr(args, "deterministic", False))
    try:
        if args.command == "capabilities":
            sys.stdout.write(json.dumps(capabilities(args), indent=2) + "\n")
            return EXIT_OK
        if args.command == "manifest":
            return cmd_manifest(args, ctx)
        if args.command == "extract":
            out, code = cmd_extract(args, ctx)
        elif args.command == "verify":
            pyscan.strict = pyscan.strict or args.debug
            from .verify import run_verify
            if args.head and not args.base:
                raise UsageError("--head needs --base")
            if not 1 <= args.repeat <= 10:
                raise UsageError("--repeat must be between 1 and 10")
            if args.exec_timeout <= 0 or args.exec_timeout > 7200:
                raise UsageError("--exec-timeout must be between 0 and 7200 seconds")
            out, code = run_verify(args, ctx, Report("verify", ctx))
        elif args.command in ("scan-tests", "scan-completion"):
            pyscan.strict = pyscan.strict or args.debug
            from .verify import run_scan
            out, code = run_scan(args, ctx, Report(args.command, ctx), "tests" if args.command == "scan-tests" else "completion")
        elif args.command == "gate":
            out, code = cmd_gate(args, ctx)
        elif args.command == "compare":
            out, code = cmd_compare(args, ctx)
        else:
            parser.print_help(sys.stderr)
            return EXIT_USAGE
        _emit(args, out)
        return code
    except NotaryError as exc:
        sys.stderr.write("notary: error: %s\n" % exc.message)
        if exc.remediation:
            sys.stderr.write("notary: hint: %s\n" % exc.remediation)
        return exc.exit_code
    except KeyboardInterrupt:
        sys.stderr.write("notary: interrupted\n")
        return EXIT_FAILED
    except Exception as exc:  # noqa: BLE001 - last-resort guard, details only with --debug
        if getattr(args, "debug", False):
            raise
        sys.stderr.write("notary: internal error: %s: %s (re-run with --debug for details)\n" % (type(exc).__name__, exc))
        return EXIT_FAILED
