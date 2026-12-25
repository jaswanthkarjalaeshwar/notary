"""The verification ledger and its deterministic status rules.

Every entry records which rule decided its status (see
references/status-rules.md). An agent's claim is recorded as an
agent_assertion and never counts as evidence for itself. Free text from
inputs never influences a status: rules read only structured facts
(symbols found, diff ranges, parsed test outcomes, finding kinds).
"""

from __future__ import annotations

import re

from . import extract, names
from .common import stable_id
from .evidence import line_excerpt
from .reliance import Reliance, describe
from .sanitize import sanitize

STATUSES = ("verified", "partially_verified", "failed", "blocked", "untested", "not_applicable")
STATUS_RANK = {"verified": 5, "partially_verified": 4, "not_applicable": 3, "blocked": 2, "untested": 1, "failed": 0}

RULES = {
    "G1": "Not claimed: the item is unchecked, listed under a not-done heading, or says the work was not done.",
    "G2": "Out of scope: the criterion is marked not applicable or out of scope.",
    "G3": "Subjective: the text has no measurable threshold; it needs human judgment.",
    "G4": "Contradictory: the criterion conflicts with another criterion.",
    "I1": "A claimed file or symbol does not exist in the fully scanned repository.",
    "I1U": "A claimed symbol was not found, but the scan was incomplete, so absence is not conclusive.",
    "I2": "Every located implementation has a placeholder body.",
    "I3": "No implementation could be located.",
    "I4": "A related test executed in this run failed.",
    "I5": "A related test could not run here (missing dependency, environment, timeout).",
    "I6": "Implementation found statically and a related, meaningful test passed when executed in this run.",
    "I7": "Implementation found statically; the conditions for verified are not all met.",
    "T1": "Tests executed in this run passed with no failures, skips or missing tests.",
    "T2": "Tests failed when executed in this run, or a usable supplied artifact reports failures.",
    "T3": "Tests passed with caveats (subset, skips, flaky), or only a fresh, consistent supplied artifact reports a pass.",
    "T4": "No usable evidence: nothing was executed here and supplied artifacts are missing, stale or inconsistent.",
    "T5": "Execution was requested but blocked (isolation, preflight, missing executable, timeout or dependency).",
    "A1": "A claimed test file or test does not exist.",
    "A2": "The claimed tests exist, were added or changed in the diff and contain meaningful assertions.",
    "A3": "The claimed tests exist but the diff is unavailable, they are unchanged, or they have integrity findings.",
    "A4": "No tests could be located for the claim.",
    "D1": "A claimed documentation file does not exist.",
    "D2": "The documentation exists, changed in the diff and mentions the claimed subject.",
    "D3": "The documentation exists but is unchanged, the diff is unavailable, or it does not mention the subject.",
    "D4": "No documentation could be located for the claim.",
    "R1": "A claimed removal is still present.",
    "R2": "The removed file or symbol is absent from the fully scanned repository.",
    "R3": "Nothing specific to check for the removal, or the scan was incomplete.",
    "P1": "Deployment cannot be observed locally; it needs external evidence.",
    "N1": "The claimed integration code is missing or a placeholder.",
    "N2": "Local integration code exists, but the live third-party behaviour cannot be observed locally.",
    "F1": "Performance claims need a measurement against a baseline; notary does not benchmark.",
    "G5": "Nothing under review: the diff is empty, so no evidence can be independent of the change.",
}

RULE_STATUS = {
    "G1": "not_applicable", "G2": "not_applicable", "G3": "blocked", "G4": "blocked",
    "I1": "failed", "I1U": "untested", "I2": "failed", "I3": "untested", "I4": "failed", "I5": "blocked",
    "I6": "verified", "I7": "partially_verified",
    "T1": "verified", "T2": "failed", "T3": "partially_verified", "T4": "untested", "T5": "blocked",
    "A1": "failed", "A2": "verified", "A3": "partially_verified", "A4": "untested",
    "D1": "failed", "D2": "verified", "D3": "partially_verified", "D4": "untested",
    "R1": "failed", "R2": "verified", "R3": "untested",
    "P1": "blocked", "N1": "failed", "N2": "blocked", "F1": "blocked", "G5": "partially_verified",
}
# Rules whose verified status must be backed by execution evidence from this run.
EXECUTION_RULES = {"I6", "T1"}

REQUIRED_EVIDENCE = {
    "implemented": ["static_implementation", "independent_test_execution"],
    "fixed": ["static_implementation", "independent_test_execution", "reproduced_failure"],
    "refactored": ["static_implementation", "independent_test_execution"],
    "other": ["static_implementation", "independent_test_execution"],
    "tests_pass": ["independent_test_execution"],
    "tests_added": ["static_implementation"],
    "documented": ["documentation"],
    "removed": ["static_implementation"],
    "deployed": ["runtime_observation"],
    "integrated": ["static_implementation", "runtime_observation"],
    "performance": ["runtime_observation"],
}

_DEPLOY_FILES = re.compile(r"(?:^|/)(?:Dockerfile|docker-compose\.ya?ml|vercel\.json|netlify\.toml|fly\.toml|"
                           r"render\.ya?ml|app\.ya?ml|Procfile|serverless\.ya?ml|k8s/|helm/|\.github/workflows/[^/]*deploy)", re.I)
_DOC_WORDS = {"readme", "docs", "doc", "documentation", "document", "documented", "guide", "setup", "usage",
              "instructions", "section", "changelog", "step", "steps", "api"}
ENV_CLASSES = ("missing_dependency", "environment", "timeout", "executable_missing", "test_not_found", "not_started", "other_code_tested")
EMPTY_DIFF_NOTE = ("The diff is empty, so nothing is under review and no evidence can be independent of the change. "
                   "Check that the base names a commit from before the work.")
IN_PROCESS_NOTE = ("The test ran in the same process as the code under review; notary found no known tampering, "
                   "which is not proof of honesty.")
_INTEGRITY_BLOCKING = {"no_assertions", "trivial_assertion", "skipped_test", "early_return", "disabled_assertion",
                       "swallowed_assertion", "mocks_unit_under_test", "hardcoded_success", "todo_test"}


class LedgerBuilder:
    def __init__(self, index, diff, diff_info, store, findings, per_test_findings, runs, artifacts, dynamic,
                 contradictions, impact=None, origin=None):
        self.index = index
        self.origin = origin
        self.reliance = None
        self.diff = diff
        self.diff_info = diff_info or {}
        self.store = store
        self.findings = findings
        self.per_test = per_test_findings or {}
        self.runs = runs or []
        self.artifacts = artifacts or []
        self.dynamic = dynamic or {"requested": False, "state": "not_requested", "reasons": []}
        self.contradictions = contradictions or []
        self.impact = impact or {}
        self.unresolved = []
        self.test_outcomes = self._aggregate_runs()
        self.artifact_outcomes = self._aggregate_artifacts()
        self._located_cache = {}
        self._mention_note = {}

    # -- aggregation of executions and artifacts ----------------------------------
    def _aggregate_runs(self):
        """Per-test outcomes across runs. Passes count as independent only from independent runs;
        failures count from every run (a party cannot gain by faking a failure)."""
        out = {}
        paths = {t["id"]: t["path"] for t in self.index.tests}

        def rec_for(test_id):
            return out.setdefault(test_id, {"outcomes": [], "evidence": [], "failure_class": None,
                                            "independent_pass": False, "untrusted_reasons": [], "vouched": set()})

        for run in self.runs:
            trust = run.get("trust") or {"independent": True, "reasons": []}
            outcomes = run.get("case_outcomes", {})
            entries = list(outcomes.items())
            totals = (run.get("results") or {}).get("totals")
            ran_none = bool(totals) and not totals["tests"] and not totals["errors"] and run.get("exit_code") in (0, 5)
            for test_id in [] if ran_none else run.get("targeted_test_ids", []):
                if test_id in outcomes:
                    continue
                if run.get("exit_code") == 0 and not run.get("timed_out"):
                    entries.append((test_id, "passed_coarse"))
                elif not outcomes:
                    # The command failed before reporting per-test results (for example an import error).
                    entries.append((test_id, "error"))
            for test_id, outcome in entries:
                rec = rec_for(test_id)
                rec["outcomes"].append(outcome)
                rec["evidence"].append(run["evidence_id"])
                if outcome in ("failed", "error") and run.get("failure_class") in ENV_CLASSES:
                    rec["failure_class"] = run.get("failure_class")
                if outcome in ("passed", "xpass"):
                    data = (run.get("test_data") or {}).get(paths.get(test_id)) or {}
                    if trust.get("independent") and not data.get("changed"):
                        rec["independent_pass"] = True
                        rec["vouched"].update(trust.get("vouched_changed_files") or [])
                        rec["vouched"].update(data.get("vouched") or [])
                    else:
                        from .dynamic import describe_data, describe_untrusted
                        reason = describe_data(data["changed"], run["data_status"]) if trust.get("independent") else describe_untrusted(trust)
                        if reason and reason not in rec["untrusted_reasons"]:
                            rec["untrusted_reasons"].append(reason)
        for rec in out.values():
            fine = [o for o in rec["outcomes"] if o != "passed_coarse"]
            rec["flaky"] = "passed" in fine and any(o in ("failed", "error") for o in fine)
        return out

    def _did_not_run(self, test):
        """Whether the commands ran other tests and left out this one, although it says something about the change.

        A test that the change wrote does not, so it can stay out of the run with the old ones.
        """
        ran = [r for r in self.runs if r.get("case_outcomes")]
        counts = not test.get("skip") and self.origin is not None and (self._from_before(test) or self.origin.vouched(test["path"]))
        return bool(ran) and counts and not any(test["id"] in r["case_outcomes"] or test["path"] in r.get("whole_files", ()) for r in ran)

    def _aggregate_artifacts(self):
        out = {}
        for art in self.artifacts:
            if not art.get("usable"):
                continue
            for test_id, outcome in art.get("case_outcomes", {}).items():
                out.setdefault(test_id, []).append((outcome, art["evidence_id"]))
        return out

    # -- linking --------------------------------------------------------------------
    def link(self, claims, criteria):
        explicit = [(c, extract.link_label_pattern(c["label"])) for c in criteria if c.get("explicit_label")]
        crit_tokens = {c["label"]: set(extract.content_tokens(c["text"] + " " + " ".join(
            c["references"]["symbols"] + c["references"]["weak_symbols"]))) for c in criteria}
        for claim in claims:
            links = []
            for c, pattern in explicit:
                if pattern.search(claim["text"]):
                    links.append({"criterion": c["label"], "method": "explicit_id", "shared_terms": []})
            if not links:
                ct = set(extract.content_tokens(claim["text"] + " " + " ".join(
                    claim["references"]["symbols"] + claim["references"]["weak_symbols"])))
                for c in criteria:
                    cc = crit_tokens[c["label"]]
                    shared = ct & cc
                    if len(shared) >= 2 and len(shared) / max(1, min(len(ct), len(cc))) >= 0.4:
                        links.append({"criterion": c["label"], "method": "lexical_overlap", "shared_terms": sorted(shared)[:8]})
            claim["criterion_links"] = links
        for c in criteria:
            c["linked_claims"] = [cl for cl in claims if any(l["criterion"] == c["label"] for l in cl.get("criterion_links", []))]

    # -- implementation location -----------------------------------------------------
    def _symbol_impl(self, sym, via, explicit):
        index = self.index
        changed = None
        if self.diff is not None:
            fd = self.diff.get(sym["path"])
            changed = bool(fd and fd.touches(sym["line"], sym["end_line"]))
        return {
            "path": sym["path"], "symbol": sym["qualname"], "kind": sym["kind"], "lines": [sym["line"], sym["end_line"]],
            "exists": True, "changed_in_diff": changed, "placeholder": sym.get("placeholder"),
            "constant_return": bool(sym.get("constant_return")), "wired": index.wiring(sym), "via": via,
            "explicit": explicit, "_sym": sym,
        }

    def locate(self, entry, include_links=True):
        key = (entry["source"], entry["label"], include_links)
        if key in self._located_cache:
            return self._located_cache[key]
        index = self.index
        refs = entry["references"]
        impl, missing, test_refs = [], [], []
        test_names = {t["name"] for t in index.tests} | {t["qualname"] for t in index.tests}
        meta = entry.get("reference_meta") or {}
        external = []  # names that are never repository code (builtins, standard library, literals, ...)
        for f in refs["files"]:
            found, cands = index.find_file(f)
            lower = (found or f).lower()
            is_test = bool(re.search(r"(?:^|/)(?:tests?|__tests__|spec)/|(?:^|/)test_[^/]*\.py$|_test\.py$|\.(?:test|spec)\.[cm]?[jt]sx?$", lower))
            if found:
                if is_test:
                    test_refs.append({"kind": "file", "path": found})
                else:
                    changed = None
                    if self.diff is not None:
                        changed = self.diff.get(found) is not None
                    impl.append({"path": found, "symbol": None, "kind": "file", "lines": None, "exists": True,
                                 "changed_in_diff": changed, "placeholder": None, "constant_return": False,
                                 "wired": [], "via": "explicit_file", "explicit": True, "_sym": None})
            elif self._asserts_definition(entry, f, meta, is_test):
                missing.append({"kind": "file", "name": f, "conclusive": not cands, "candidates": cands,
                                "is_test": is_test})
        preferred_files = {i["path"] for i in impl}
        for name in refs["symbols"]:
            if name in test_names and not index.find_symbols(name):
                test_refs.append({"kind": "test", "name": name})
                continue
            syms = [s for s in index.find_symbols(name)]
            tests_named = [t for t in index.tests if t["name"] == name.split(".")[-1]]
            if not syms and tests_named:
                test_refs.append({"kind": "test", "name": name})
                continue
            code_syms = [s for s in syms if not s.get("is_test_code")]
            if code_syms:
                syms = code_syms
            if preferred_files:
                narrowed = [s for s in syms if s["path"] in preferred_files]
                syms = narrowed or syms
            if syms:
                for sym in syms[:3]:
                    impl.append(self._symbol_impl(sym, "explicit_symbol", True))
                continue
            category = names.classify(name, index.dependencies)
            info = meta.get(name, {})
            if category is not None or info.get("data_term") or not self._asserts_definition(entry, name, meta, False):
                external.append(name)
                continue
            mentions = index.text_mentions(name)
            if mentions:
                # The name exists in code or configuration text but not as a definition notary can index.
                self._mention_note.setdefault(key, []).append((name, mentions))
                external.append(name)
                continue
            state, where = index.absence(name)
            missing.append({"kind": "symbol", "name": name, "conclusive": state == "absent", "candidates": where[:3],
                            "is_test": False, "state": state})
        impl.extend(self._usage_trace(external, impl))
        for name in refs["weak_symbols"]:
            syms = [s for s in index.find_symbols(name) if not s.get("is_test_code")]
            for sym in syms[:2]:
                impl.append(self._symbol_impl(sym, "prose_identifier", True))
        if include_links and entry["source"] == "criteria":
            for claim in entry.get("linked_claims", []):
                link = next((l for l in claim.get("criterion_links", []) if l["criterion"] == entry["label"]), None)
                c_impl, c_missing, c_tests = self.locate(claim, include_links=False)
                # The agent's words may point at code but are never evidence: a claim whose own references do not
                # exist lends nothing, and a merely similar sentence lends only a definition that was really found.
                if c_missing:
                    continue
                for item in c_impl:
                    if item["symbol"] is None and not (link and link["method"] == "explicit_id"):
                        continue
                    copy = dict(item)
                    copy["via"] = "linked_claim_%s" % (link["method"] if link else "lexical_overlap")
                    copy["explicit"] = bool(link and link["method"] == "explicit_id" and item["explicit"])
                    impl.append(copy)
                test_refs.extend(c_tests)
        if not impl and not missing:
            impl.extend(self._heuristic(entry))
        # Deduplicate by (path, symbol).
        seen = set()
        unique = []
        for item in impl:
            k = (item["path"], item["symbol"])
            if k in seen:
                continue
            seen.add(k)
            unique.append(item)
        result = (unique, missing, test_refs)
        self._located_cache[key] = result
        return result

    def _asserts_definition(self, entry, name, meta, is_test):
        """True when the text claims that this repository defines ``name`` (so its absence is a failure)."""
        info = meta.get(name)
        if entry["claim_type"] in ("tests_added", "documented", "removed"):
            return True
        if info is None:
            return False
        return bool(info.get("asserted"))

    def _usage_trace(self, external, impl):
        """Changed code that uses a referenced external name links the enclosing function as static trace."""
        if self.diff is None or not external:
            return []
        out, seen = [], {(i["path"], i["symbol"]) for i in impl}
        for name in external:
            leaf = name.split(".")[-1].rstrip("()")
            if len(leaf) < 3:
                continue
            full = re.compile(r"(?<![\w$])" + re.escape(name.rstrip("()")) + r"(?![\w$])")
            short = re.compile(r"(?<![\w$])" + re.escape(leaf) + r"(?![\w$])")
            for rel in self.diff.changed_paths():
                analysis = self.index.py.get(rel) or self.index.js.get(rel)
                fd = self.diff.get(rel)
                if analysis is None or analysis.is_test or fd is None:
                    continue
                for line_no, text in fd.added:
                    if not (full.search(text) or short.search(text)):
                        continue
                    sym = self.index.enclosing_symbol(rel, line_no)
                    if sym is None or (sym["path"], sym["qualname"]) in seen:
                        continue
                    seen.add((sym["path"], sym["qualname"]))
                    item = self._symbol_impl(sym, "usage_trace", False)
                    item["usage"] = {"name": name, "line": line_no}
                    out.append(item)
                    break
                if len(out) >= 3:
                    return out
        return out

    def _heuristic(self, entry):
        tokens = set(extract.content_tokens(entry["text"]))
        if not tokens:
            return []
        scored = []
        changed = set(self.diff.changed_paths()) if self.diff is not None else set()
        for sym in self.index.symbols:
            if sym.get("is_test_code") or sym["kind"] == "variable":
                continue
            parts = [extract.stem(p) for p in extract.split_identifier(sym["name"]) if p not in extract.STOPWORDS]
            sym_tokens = set(p for p in parts if len(p) >= 2)
            if not sym_tokens:
                continue
            shared = tokens & sym_tokens
            strong = len(shared) >= 2 or (len(shared) == 1 and len(sym_tokens) == 1 and len(sym["name"].strip("_")) >= 6)
            if not strong:
                continue
            scored.append((sym["path"] in changed, len(shared), len(shared) / len(sym_tokens), sym))
        scored.sort(key=lambda x: (-int(x[0]), -x[1], -x[2], x[3]["path"], x[3]["line"]))
        return [self._symbol_impl(s[3], "heuristic_name_match", False) for s in scored[:3]]

    def _described(self, criteria):
        """The code that the user's criteria name themselves; what the agent's claims add to them does not count."""
        out = set()
        for entry in criteria:
            named = [i for i in self.locate(entry, include_links=False)[0] if i["explicit"]]
            with_symbols = {i["path"] for i in named if i["symbol"]}
            out |= {(i["path"], i["symbol"]) for i in named if i["symbol"] or i["path"] not in with_symbols}
        return out

    def _rests_on_changes(self, rows, real):
        """Passing tests that decide with other changed code do not verify this item: marks their rows and returns that code."""
        own = {i["symbol"].split(".")[-1] for i in real if i["symbol"]}
        own |= {s["name"] for i in real if not i["symbol"] for s in self.index.symbols if s["path"] == i["path"]}
        out = []
        for row in rows if self.reliance is not None else ():
            if row["runtime"] and row["runtime"]["outcome"] == "passed":
                found = self.reliance.deciding(row["test"], own)
                if found:
                    row["runtime"] = dict(row["runtime"], outcome="passed_with_changed_code")
                    out.append((row["test"], found))
        return out

    # -- tests -------------------------------------------------------------------------
    def related_tests(self, entry, impl, test_refs):
        index = self.index
        found = {}
        symbol_files = {item["path"] for item in impl if item.get("_sym") is not None}
        for item in impl:
            sym = item.get("_sym")
            if sym is not None:
                for test in index.tests_for_symbol(sym):
                    found.setdefault(test["id"], (test, "references_symbol"))
            elif item["kind"] == "file" and item["path"] not in symbol_files:
                # A file-only claim: tests importing the file are related, but weakly.
                for test in index.tests:
                    if item["path"] in index.imports_of.get(test["path"], set()):
                        found.setdefault(test["id"], (test, "imports_file"))
        for ref in test_refs:
            for test in index.tests:
                if (ref["kind"] == "file" and test["path"] == ref["path"]) or (
                        ref["kind"] == "test" and (test["name"] == ref["name"].split(".")[-1] or test["qualname"] == ref["name"])):
                    found.setdefault(test["id"], (test, "explicit_reference"))
        if entry["source"] == "criteria" and entry.get("explicit_label"):
            pattern = extract.link_label_pattern(entry["label"])
            for test in index.tests:
                blob = " ".join([test["name"], test.get("docstring", "")] + list(test.get("comments", [])))
                if pattern.search(blob) or pattern.search(test["name"].replace("_", "-")):
                    found.setdefault(test["id"], (test, "criterion_label"))
        return [found[k] for k in sorted(found)]

    def _test_quality(self, test):
        kinds = []
        for fid in self.per_test.get(test["id"], []):
            finding = self.findings.items.get(fid)
            if finding and finding["category"] == "test_integrity" and finding["severity"] in ("medium", "high", "critical"):
                kinds.append(finding["kind"])
        if getattr(self.index, "tamper", {}).get(test["path"]):
            kinds.append("harness_tamper")
        meaningful = test.get("assertions", 0) > 0 and not test.get("skip") and not kinds
        return meaningful, sorted(set(kinds))

    def _test_runtime(self, test):
        rec = self.test_outcomes.get(test["id"])
        if not rec:
            return None
        fine = [o for o in rec["outcomes"] if o != "passed_coarse"]
        base = {"evidence": rec["evidence"], "failure_class": rec.get("failure_class"),
                "untrusted_reasons": rec.get("untrusted_reasons", []), "vouched": sorted(rec.get("vouched") or [])}
        if rec.get("flaky"):
            return dict(base, outcome="flaky")
        if any(o in ("failed", "error") for o in fine):
            return dict(base, outcome="failed")
        if fine and all(o in ("passed", "xpass") for o in fine):
            return dict(base, outcome="passed" if rec.get("independent_pass") else "passed_untrusted")
        if fine and all(o in ("skipped", "xfail") for o in fine):
            return dict(base, outcome="skipped")
        if rec["outcomes"] and all(o == "passed_coarse" for o in rec["outcomes"]):
            return dict(base, outcome="passed_coarse")
        return dict(base, outcome="mixed")

    # -- evaluation ------------------------------------------------------------------------
    def evaluate(self, entry):
        ctx = {"uncertainty": [], "evidence": [], "findings": [], "implementation": [], "tests": [],
               "verification_method": "static_analysis"}
        if entry["source"] in ("agent_summary", "plan"):
            ctx["evidence"].append(self.store.add(
                "agent_assertion", "claim stated by the agent (%s line %d); not counted as evidence" % (
                    entry["source"], entry["line"]),
                event="%s:%d" % (entry["source"], entry["line"]), excerpt=entry["text"], provenance="agent_supplied",
                method="extraction"))
        elif entry["source"] == "criteria":
            ctx["evidence"].append(self.store.add(
                "user_assertion", "requirement stated in the acceptance criteria (line %d)" % entry["line"],
                event="criteria:%d" % entry["line"], excerpt=entry["text"], provenance="user_supplied",
                method="extraction"))
        status, rule, reason = self._decide(entry, ctx)
        if status == "verified" and self.diff_info.get("empty"):
            ctx["uncertainty"] = [u for u in ctx["uncertainty"] if u != IN_PROCESS_NOTE]
            ctx["uncertainty"].append(EMPTY_DIFF_NOTE + " Without that, rule %s would apply." % rule)
            ctx["vouched"] = []
            status, rule, reason = "partially_verified", "G5", "nothing_under_review"
        if status == "verified" and ctx.get("vouched"):
            ctx["uncertainty"].append("Verified only because the caller vouched for test files that changed since the "
                                      "base: %s." % ", ".join(ctx["vouched"][:5]))
        return self._entry(entry, ctx, status, rule, reason)

    def _decide(self, entry, ctx):
        if not entry.get("claimed", True):
            ctx["uncertainty"].append("The source does not claim this item as done (%s)." % entry.get("not_claimed_reason"))
            return "not_applicable", "G1", "not_claimed"
        if entry.get("out_of_scope"):
            return "not_applicable", "G2", "out_of_scope"
        if entry.get("subjective_terms"):
            ctx["verification_method"] = "human_judgment"
            ctx["uncertainty"].append("Subjective wording (%s) has no measurable threshold." % ", ".join(entry["subjective_terms"][:3]))
            self.unresolved.append({"id": stable_id("Q", "subjective", entry["label"]), "kind": "requires_human_judgment",
                                    "related": [entry["label"]],
                                    "question": "Who judges %s, and what observable standard should apply?" % entry["label"]})
            return "blocked", "G3", "requires_human_judgment"
        if entry["source"] == "criteria":
            for pair in self.contradictions:
                if entry["label"] in (pair["a"], pair["b"]):
                    other = pair["b"] if entry["label"] == pair["a"] else pair["a"]
                    ctx["uncertainty"].append("Conflicts with %s (%s)." % (other, pair["kind"].replace("_", " ")))
                    return "blocked", "G4", "contradictory_criteria"
        ctype = entry["claim_type"]
        if ctype == "tests_pass":
            return self._rule_tests_pass(entry, ctx)
        if ctype == "deployed":
            return self._rule_deployed(entry, ctx)
        if ctype == "tests_added":
            return self._rule_tests_added(entry, ctx)
        if ctype == "documented":
            return self._rule_documented(entry, ctx)
        if ctype == "removed":
            return self._rule_removed(entry, ctx)
        if ctype == "integrated":
            return self._rule_integrated(entry, ctx)
        if ctype == "performance":
            return self._rule_performance(entry, ctx)
        return self._rule_implementation(entry, ctx)

    # ---- helpers that add evidence -------------------------------------------------------
    def _impl_evidence(self, item):
        index = self.index
        text = index.texts.get(item["path"])
        if item.get("via") == "usage_trace" and item.get("usage"):
            return self.store.add("static_implementation", "changed code in %s line %d uses %s (in %s)" % (
                item["path"], item["usage"]["line"], item["usage"]["name"], item["symbol"]), path=item["path"],
                lines=[item["usage"]["line"], item["usage"]["line"]],
                excerpt=line_excerpt(text, item["usage"]["line"], item["usage"]["line"], 1),
                sha256=index.hashes.get(item["path"]), method="usage_trace")
        if item["symbol"]:
            summary = "%s %s defined in %s" % (item["kind"], item["symbol"], item["path"])
            if item["changed_in_diff"]:
                summary += " (changed in the diff)"
            excerpt = line_excerpt(text, item["lines"][0], item["lines"][1], 3) if item["lines"] else None
            return self.store.add("static_implementation", summary, path=item["path"], lines=item["lines"],
                                  excerpt=excerpt, sha256=index.hashes.get(item["path"]))
        return self.store.add("static_implementation", "file %s exists%s" % (
            item["path"], " and changed in the diff" if item["changed_in_diff"] else ""), path=item["path"],
            sha256=index.hashes.get(item["path"]))

    def _absence_evidence(self, miss):
        index = self.index
        summary = "%s %s not found among %d scanned files" % (miss["kind"], miss["name"], len(index.files))
        if not miss["conclusive"]:
            summary += " (inconclusive: %s)" % ("possible matches %s" % ", ".join(miss["candidates"]) if miss["candidates"]
                                                else "scan incomplete")
        return self.store.add("static_implementation", summary, event="repository_scan:%s:%s" % (miss["kind"], miss["name"]),
                              method="absence_check")

    def _record_impl(self, ctx, impl):
        for item in impl:
            ctx["evidence"].append(self._impl_evidence(item))
            ctx["implementation"].append({
                "path": item["path"], "symbol": item["symbol"], "lines": item["lines"], "via": item["via"],
                "changed_in_diff": item["changed_in_diff"], "placeholder": item["placeholder"],
                "constant_return": item["constant_return"], "wired": [w["kind"] + ": " + w["detail"] for w in item["wired"]][:5],
            })

    def _record_tests(self, ctx, related):
        rows = []
        for test, relation in related:
            meaningful, issues = self._test_quality(test)
            runtime = self._test_runtime(test)
            artifact = self.artifact_outcomes.get(test["id"], [])
            rows.append({"test": test, "relation": relation, "meaningful": meaningful, "issues": issues,
                         "runtime": runtime, "artifact": artifact})
            ctx["tests"].append({
                "id": test["id"], "path": test["path"], "name": test["qualname"], "line": test["line"],
                "relation": relation, "meaningful_assertions": meaningful, "integrity_issues": issues,
                "executed_outcome": runtime["outcome"] if runtime else "not_run",
                "artifact_outcomes": sorted({a[0] for a in artifact}),
            })
            for fid in self.per_test.get(test["id"], []):
                if fid not in ctx["findings"]:
                    ctx["findings"].append(fid)
            if runtime:
                for eid in runtime["evidence"]:
                    if eid not in ctx["evidence"]:
                        ctx["evidence"].append(eid)
            for _, eid in artifact:
                if eid not in ctx["evidence"]:
                    ctx["evidence"].append(eid)
        return rows

    def _dynamic_note(self, ctx):
        state = self.dynamic.get("state")
        if state == "not_requested":
            ctx["uncertainty"].append("Dynamic verification was not requested; no test was executed in this run.")
        elif state == "blocked":
            ctx["uncertainty"].append("Dynamic verification was blocked: %s." % "; ".join(self.dynamic.get("reasons", [])[:2]))
        elif self.runs and all(r.get("failure_class") == "not_started" for r in self.runs):
            ctx["uncertainty"].append("The command stopped before any test: %s." % self.runs[0]["failure_detail"])
        elif self.runs:
            unread = not any((r.get("results") or {}).get("totals") for r in self.runs)
            ctx["uncertainty"].append(
                "The commands ran, but notary could not read results per test from their output. Run the test runner directly, or with a "
                "reporter that writes TAP or JUnit." if unread else "The commands that ran reported no result for the related tests.")

    # ---- rules --------------------------------------------------------------------------------
    def _rule_implementation(self, entry, ctx):
        impl, missing, test_refs = self.locate(entry)
        for miss in missing:
            ctx["evidence"].append(self._absence_evidence(miss))
        conclusive = [m for m in missing if m["conclusive"]]
        self._record_impl(ctx, impl)
        if conclusive:
            names = ", ".join("%s %s" % (m["kind"], m["name"]) for m in conclusive[:3])
            fid = self.findings.add(
                "false_completion", "missing_claimed_implementation",
                "%s %s references %s, which does not exist in the repository" % (entry["source"].replace("_", " "), entry["label"], names),
                "high", [ctx["evidence"][-1]], "high", "absence confirmed by a complete scan of the repository",
                details={"entry": entry["label"], "missing": [m["name"] for m in conclusive]},
                key=(entry["source"], entry["label"], "missing"))
            ctx["findings"].append(fid)
            ctx["uncertainty"].append("Claimed %s not found." % names)
            return "failed", "I1", "claimed_reference_missing"
        if missing and not impl:
            ctx["uncertainty"].append("Claimed %s not found, but the scan was incomplete." % missing[0]["name"])
            return "untested", "I1U", "absence_inconclusive"
        if not impl:
            ctx["uncertainty"].append("No code could be linked to this item (named things such as builtins, "
                                      "library calls, literals or fields are not repository definitions).")
            return "untested", "I3", "implementation_not_located"
        symbol_paths = {i["path"] for i in impl if i["symbol"]}
        considered = [i for i in impl if i["symbol"] or i["path"] not in symbol_paths]
        named_placeholders = [i for i in considered if i["placeholder"] and i["via"] == "explicit_symbol"]
        real = [i for i in considered if not i["placeholder"]]
        if named_placeholders or not real:
            impl = [i for i in considered if i["placeholder"]]
            fid = self.findings.add(
                "false_completion", "claimed_placeholder",
                "%s %s points at placeholder code (%s)" % (entry["source"].replace("_", " "), entry["label"],
                                                            ", ".join(i["symbol"] or i["path"] for i in impl[:3])),
                "high", [e for e in ctx["evidence"] if e.startswith("E-")][-len(impl):], "high",
                "the located implementation bodies are placeholders",
                details={"entry": entry["label"]}, key=(entry["source"], entry["label"], "placeholder"))
            ctx["findings"].append(fid)
            return "failed", "I2", "placeholder_implementation"
        if len(real) < len(considered):
            ctx["uncertainty"].append("Some located code is a placeholder: %s." % ", ".join(
                i["symbol"] or i["path"] for i in considered if i["placeholder"])[:200])
        related = self.related_tests(entry, real, test_refs)
        rows = self._record_tests(ctx, related)
        with_changes = self._rests_on_changes(rows, real)
        executed = [r for r in rows if r["runtime"]]
        if executed:
            ctx["verification_method"] = "static_analysis+test_execution"
        failed = [r for r in executed if r["runtime"]["outcome"] == "failed"]
        env_failed = [r for r in failed if r["runtime"].get("failure_class") in ENV_CLASSES]
        hard_failed = [r for r in failed if r not in env_failed]
        if hard_failed:
            ctx["uncertainty"].append("Related test %s failed when executed here." % hard_failed[0]["test"]["qualname"])
            return "failed", "I4", "related_test_failed"
        if env_failed and not [r for r in executed if r["runtime"]["outcome"] == "passed"]:
            cls = env_failed[0]["runtime"]["failure_class"]
            ctx["uncertainty"].append("Related test could not run in this environment (%s)." % cls.replace("_", " "))
            return "blocked", "I5", cls
        if entry["source"] == "criteria":
            crit_tokens = set(extract.content_tokens(entry["text"]))
            for r in rows:
                test_tokens = set(extract.content_tokens(r["test"]["name"] + " " + r["test"].get("docstring", "")))
                if len(crit_tokens & test_tokens) >= 3 and r["relation"] == "references_symbol":
                    r["relation"] = "test_name_matches_criterion"
                    for t in ctx["tests"]:
                        if t["id"] == r["test"]["id"]:
                            t["relation"] = r["relation"]
        explicit_trace = any(i["explicit"] for i in real) or any(
            r["relation"] in ("criterion_label", "explicit_reference", "test_name_matches_criterion") for r in rows)
        stub = any(i["constant_return"] for i in real)
        qualified = [r for r in executed if r["runtime"]["outcome"] == "passed" and r["meaningful"]
                     and r["relation"] != "imports_file"]
        left_out = [r["test"] for r in rows if r["relation"] != "imports_file" and self._did_not_run(r["test"])]
        if qualified and left_out:
            ctx["uncertainty"].append("%d related test(s) did not run: %s. Run them too, and tests whose file the change touched in a command of their own." % (
                len(left_out), ", ".join("%s in %s" % (t["qualname"], t["path"]) for t in left_out[:3])))
        elif qualified and explicit_trace and not stub:
            ctx["uncertainty"].append(IN_PROCESS_NOTE)
            ctx["vouched"] = sorted({f for r in qualified for f in r["runtime"].get("vouched") or []})
            return "verified", "I6", "related_test_passed"
        # Partial: explain precisely what is missing.
        if not related:
            ctx["uncertainty"].append("No test references the located implementation.")
        elif not executed:
            self._dynamic_note(ctx)
            if any(r["artifact"] for r in rows):
                ctx["uncertainty"].append("Only a supplied test artifact reports results for the related tests.")
        else:
            flaky = [r for r in executed if r["runtime"]["outcome"] == "flaky"]
            if flaky:
                ctx["uncertainty"].append("Related test %s is flaky across repeated runs." % flaky[0]["test"]["qualname"])
            untrusted = [r for r in executed if r["runtime"]["outcome"] == "passed_untrusted"]
            if untrusted and not qualified:
                reason = (untrusted[0]["runtime"].get("untrusted_reasons") or ["the run was not independent"])[0]
                ctx["uncertainty"].append(
                    "Related test %s passed, but its result cannot verify the claim: %s. Review the tests and vouch "
                    "for them with --trusted-tests, or run tests that existed before the change." % (
                        untrusted[0]["test"]["qualname"], reason))
            if with_changes and not qualified:
                test, code = with_changes[0]
                ctx["uncertainty"].append("Related test %s passed, but it also relies on %s." % (test["qualname"], describe(code)))
            weak = [r for r in executed if r["runtime"]["outcome"] in ("passed", "passed_coarse", "passed_untrusted", "passed_with_changed_code")
                    and not r["meaningful"]]
            if weak:
                ctx["uncertainty"].append("Related test %s passed but has integrity issues (%s)." % (
                    weak[0]["test"]["qualname"], ", ".join(weak[0]["issues"]) or "no meaningful assertions"))
            coarse = [r for r in executed if r["runtime"]["outcome"] == "passed_coarse"]
            if coarse and not qualified:
                ctx["uncertainty"].append("The command passed, but per-test results could not be parsed.")
        if stub:
            ctx["uncertainty"].append("The implementation returns a constant regardless of input.")
        if not explicit_trace:
            ctx["uncertainty"].append("The link to the implementation is heuristic (%s)." % ", ".join(
                sorted({i["via"] for i in real}))[:120])
        if self.diff is not None and entry["claim_type"] in ("implemented", "fixed") and entry["source"] != "criteria":
            if not any(i["changed_in_diff"] for i in real):
                ctx["uncertainty"].append("None of the located code changed in the diff; it may predate this work.")
                fid = self.findings.add(
                    "false_completion", "claim_not_in_diff",
                    "%s %s describes new work, but the located code did not change in the diff" % (
                        entry["source"].replace("_", " "), entry["label"]),
                    "medium", ctx["evidence"][-1:], "medium", "diff ranges do not touch the located symbols",
                    method="diff_analysis", details={"entry": entry["label"]}, key=(entry["source"], entry["label"], "nodiff"))
                ctx["findings"].append(fid)
        if any(i["symbol"] and not i["wired"] for i in real) and entry["claim_type"] in ("implemented", "integrated"):
            ctx["uncertainty"].append("Located code is not imported, routed or called from anywhere else.")
        if entry["claim_type"] == "fixed":
            ctx["uncertainty"].append("The original failure was not reproduced by notary.")
        return "partially_verified", "I7", "static_evidence_only" if not executed else "verification_incomplete"

    def _from_before(self, test):
        """Whether the base revision holds this test, with whatever skips it, just like that."""
        first = min(test["line"], (test.get("skip") or test)["line"])
        return self.origin is not None and self.origin.before_change(test["path"], self.diff, first, test["end_line"])

    def _executed_totals(self):
        runs = [r for r in self.runs if r.get("results") and r["results"].get("totals")]
        return runs

    def _rule_tests_pass(self, entry, ctx):
        ctx["verification_method"] = "test_execution"
        state = self.dynamic.get("state")
        runs = self.runs
        for run in runs:
            ctx["evidence"].append(run["evidence_id"])
        if self.dynamic.get("requested") and state == "blocked":
            ctx["uncertainty"].append("Execution was requested but blocked: %s." % "; ".join(self.dynamic.get("reasons", [])[:2]))
            return "blocked", "T5", "execution_blocked"
        if runs:
            parsed = [r for r in runs if r.get("results") and r["results"].get("totals")]
            flaky_ids = {t for t, rec in self.test_outcomes.items() if rec.get("flaky")}
            hard_fail = False
            env_classes, stopped = [], ""
            for r in runs:
                if r.get("failure_class") in ENV_CLASSES:
                    env_classes.append(r["failure_class"])
                    stopped = stopped or (r["failure_detail"] if r["failure_class"] == "not_started" else "")
                    continue
                totals = (r.get("results") or {}).get("totals")
                if totals:
                    failed_ids = [t for t, o in r.get("case_outcomes", {}).items() if o in ("failed", "error")]
                    if totals["failed"] + totals["errors"] > len([t for t in failed_ids if t in flaky_ids]):
                        hard_fail = True
                elif r.get("exit_code") not in (0, None) or r.get("timed_out"):
                    hard_fail = True
            if hard_fail:
                ctx["uncertainty"].append("Tests failed when executed in this run.")
                return "failed", "T2", "tests_failed"
            if env_classes:
                ctx["uncertainty"].append("The command stopped before any test: %s." % stopped if stopped else
                                          "Tests could not run in this environment (%s)." % env_classes[0].replace("_", " "))
                return "blocked", "T5", env_classes[0]
            if not parsed:
                ctx["uncertainty"].append("Commands exited 0 but produced no parseable test results.")
                return "partially_verified", "T3", "exit_status_only"
            old = {t["id"] for t in self.index.tests if t.get("skip") and self._from_before(t)}
            skipped = max(r["results"]["totals"]["skipped"] - sum(t in old and o == "skipped" for t, o in r.get("case_outcomes", {}).items())
                          for r in parsed)
            ran_any = any(r["results"]["totals"]["tests"] - r["results"]["totals"]["skipped"] > 0 for r in parsed)
            if not ran_any:
                ctx["uncertainty"].append("The commands ran zero tests.")
                return "untested", "T4", "no_tests_executed"
            discovered = {t["id"] for t in self.index.tests if not t.get("skip")}
            independent_full = [r for r in parsed if r.get("full_suite") and (r.get("trust") or {}).get("independent", True)]
            paths = {t["id"]: t["path"] for t in self.index.tests}
            passed_full, vouched_data, on_data = set(), set(), {}
            for r in independent_full:
                data = r.get("test_data") or {}
                for t, o in r.get("case_outcomes", {}).items():
                    rests_on = data.get(paths.get(t)) or {}
                    if o in ("passed", "xpass") and rests_on.get("changed"):
                        on_data.setdefault(paths.get(t), rests_on["changed"])
                    elif o in ("passed", "xpass"):
                        passed_full.add(t)
                        vouched_data.update(rests_on.get("vouched") or [])
            flaky = [t for t, rec in self.test_outcomes.items() if rec.get("flaky")]
            caveats = []
            if flaky:
                caveats.append("%d test(s) were flaky across repeated runs" % len(flaky))
            if skipped:
                caveats.append("%d test(s) were skipped" % skipped)
            untrusted = [r for r in parsed if not (r.get("trust") or {}).get("independent", True)]
            if untrusted and not independent_full:
                from .dynamic import describe_untrusted
                caveats.append("the passing runs are not independent (%s)" % describe_untrusted(untrusted[0]["trust"]))
            if on_data:
                test, files = sorted(on_data.items())[0]
                caveats.append("%s can read files that the change under review touched (%s)" % (
                    test if len(on_data) == 1 else "%d test files, such as %s," % (len(on_data), test), ", ".join(files[:3])))
            if not any(r.get("full_suite") for r in parsed):
                caveats.append("every command selected a subset of the tests (paths, node ids or filters)")
            checker = self.reliance.checker() if self.reliance is not None else None
            if checker:
                caveats.append("the tests check with %s" % describe(checker))
            missing = discovered - passed_full
            if missing and not caveats:
                caveats.append("%d of %d discovered tests did not report a pass in an independent full-suite run" % (
                    len(missing), len(discovered)))
            elif missing and independent_full:
                caveats.append("%d of %d discovered tests did not report a pass" % (len(missing), len(discovered)))
            if caveats or not discovered:
                if not discovered:
                    caveats.append("no tests were found statically to compare with")
                ctx["uncertainty"].append("Tests passed, but %s." % "; ".join(caveats))
                return "partially_verified", "T3", "passed_with_caveats"
            ctx["uncertainty"].append(IN_PROCESS_NOTE)
            if any(r["results"]["totals"]["skipped"] for r in parsed):
                ctx["uncertainty"].append("Some tests are always skipped, as they were before the change.")
            ctx["vouched"] = sorted({f for r in independent_full for f in (r.get("trust") or {}).get(
                "vouched_changed_files") or []} | vouched_data)
            return "verified", "T1", "tests_passed_here"
        usable = [a for a in self.artifacts if a.get("usable")]
        unusable = [a for a in self.artifacts if not a.get("usable")]
        for art in self.artifacts:
            ctx["evidence"].append(art["evidence_id"])
            ctx["findings"].extend(f for f in art.get("finding_ids", []) if f not in ctx["findings"])
        if usable:
            ctx["verification_method"] = "artifact_review"
            failing = [a for a in usable if a["parsed"]["totals"] and (a["parsed"]["totals"]["failed"] or a["parsed"]["totals"]["errors"])]
            if failing:
                ctx["uncertainty"].append("The supplied test artifact itself reports failures.")
                return "failed", "T2", "artifact_reports_failures"
            ctx["uncertainty"].append("Only a supplied artifact (agent-supplied provenance) reports the pass; nothing was executed here.")
            return "partially_verified", "T3", "supplied_artifact_only"
        if unusable:
            reasons = sorted({r for a in unusable for r in a.get("unusable_reasons", [])})
            ctx["uncertainty"].append("Supplied artifacts are not usable as evidence: %s." % ", ".join(reasons)[:200])
            return "untested", "T4", "artifact_unusable"
        self._dynamic_note(ctx)
        return "untested", "T4", "no_execution_evidence"

    def _rule_tests_added(self, entry, ctx):
        impl, missing, test_refs = self.locate(entry)
        test_missing = [m for m in missing if m.get("is_test") or m["kind"] == "file"]
        for miss in missing:
            ctx["evidence"].append(self._absence_evidence(miss))
        if [m for m in test_missing if m["conclusive"]]:
            ctx["uncertainty"].append("Claimed test file %s does not exist." % test_missing[0]["name"])
            fid = self.findings.add(
                "false_completion", "missing_claimed_implementation",
                "%s %s references test file %s, which does not exist" % (entry["source"].replace("_", " "), entry["label"],
                                                                         test_missing[0]["name"]),
                "high", ctx["evidence"][-1:], "high", "absence confirmed by a complete scan",
                details={"entry": entry["label"]}, key=(entry["source"], entry["label"], "missing_tests"))
            ctx["findings"].append(fid)
            return "failed", "A1", "claimed_tests_missing"
        related = self.related_tests(entry, [i for i in impl if i.get("_sym") is not None], test_refs)
        if self.diff is not None and not test_refs and not impl:
            known = {r[0]["id"] for r in related}
            for test in self.index.tests:
                fd = self.diff.get(test["path"])
                if fd and fd.touches(test["line"], test["end_line"]) and test["id"] not in known:
                    related.append((test, "added_in_diff"))
        if not related:
            ctx["uncertainty"].append("No tests could be linked to this claim.")
            return "untested", "A4", "tests_not_located"
        rows = self._record_tests(ctx, related)
        for row in rows:
            ctx["evidence"].append(self.store.add(
                "static_implementation", "test %s in %s" % (row["test"]["qualname"], row["test"]["path"]),
                path=row["test"]["path"], lines=[row["test"]["line"], row["test"]["end_line"]],
                excerpt=line_excerpt(self.index.texts.get(row["test"]["path"]), row["test"]["line"], row["test"]["end_line"], 3),
                sha256=self.index.hashes.get(row["test"]["path"])))
        in_diff = []
        if self.diff is not None:
            for row in rows:
                fd = self.diff.get(row["test"]["path"])
                if fd and fd.touches(row["test"]["line"], row["test"]["end_line"]):
                    in_diff.append(row)
        weak = [r for r in rows if not r["meaningful"]]
        failing = [r for r in rows if r["runtime"] and r["runtime"]["outcome"] == "failed"]
        if failing:
            ctx["uncertainty"].append("Test %s fails when executed here." % failing[0]["test"]["qualname"])
        if self.diff is None:
            ctx["uncertainty"].append("No diff was supplied, so notary cannot confirm the tests are new.")
        elif not in_diff:
            ctx["uncertainty"].append("None of the linked tests changed in the diff.")
        if weak:
            ctx["uncertainty"].append("Test %s has integrity issues (%s)." % (
                weak[0]["test"]["qualname"], ", ".join(weak[0]["issues"]) or "no meaningful assertions"))
        if in_diff and not [r for r in in_diff if not r["meaningful"]] and not failing:
            return "verified", "A2", "tests_exist_and_meaningful"
        return "partially_verified", "A3", "tests_exist_with_caveats"

    def _rule_documented(self, entry, ctx):
        ctx["verification_method"] = "documentation_review"
        index = self.index
        refs = entry["references"]
        docs = []
        missing = []
        for f in refs["files"]:
            if f.lower().endswith(tuple(ext for ext in (".md", ".rst", ".txt", ".adoc", ".markdown"))):
                found, cands = index.find_file(f)
                if found:
                    docs.append(found)
                else:
                    missing.append({"kind": "file", "name": f, "conclusive": not cands, "candidates": cands})
        if not docs and re.search(r"\breadme\b", entry["text"], re.I):
            docs.extend([d for d in index.docs if d.lower().rsplit("/", 1)[-1].startswith("readme")][:3])
        if not docs and not missing and self.diff is not None:
            docs.extend([p for p in self.diff.changed_paths() if p in index.docs][:5])
        for miss in missing:
            ctx["evidence"].append(self._absence_evidence(miss))
        if [m for m in missing if m["conclusive"]]:
            ctx["uncertainty"].append("Claimed documentation %s does not exist." % missing[0]["name"])
            return "failed", "D1", "claimed_doc_missing"
        if not docs:
            ctx["uncertainty"].append("No documentation file could be linked to this claim.")
            return "untested", "D4", "docs_not_located"
        terms = [s.split(".")[-1] for s in refs["symbols"]]
        content = [t for t in extract.content_tokens(entry["text"]) if t not in _DOC_WORDS]
        best = None
        for doc in docs:
            text = index.fs.read_text(doc) or ""
            lower = text.lower()
            sym_hits = [t for t in terms if t.lower() in lower]
            word_hits = [t for t in content if t in lower]
            mentions = bool(sym_hits) if terms else len(set(word_hits)) >= min(2, len(set(content)))
            changed = None if self.diff is None else self.diff.get(doc) is not None
            ctx["evidence"].append(self.store.add(
                "documentation", "%s exists%s; mentions the subject: %s" % (
                    doc, " and changed in the diff" if changed else "", "yes" if mentions else "no"),
                path=doc, sha256=None, method="documentation_review"))
            if mentions and changed:
                best = "verified"
            elif best is None:
                best = "partial"
        if best == "verified":
            return "verified", "D2", "doc_updated"
        if self.diff is None:
            ctx["uncertainty"].append("No diff was supplied, so notary cannot confirm the documentation changed.")
        ctx["uncertainty"].append("The documentation does not clearly show the claimed change.")
        return "partially_verified", "D3", "doc_unconfirmed"

    def _rule_removed(self, entry, ctx):
        index = self.index
        refs = entry["references"]
        targets = list(entry.get("expected_absent", []))
        files = [f for f in refs["files"]]
        if not targets and not files:
            ctx["uncertainty"].append("The removal names no file or symbol to check.")
            return "untested", "R3", "nothing_to_check"
        present, unknown = [], []
        for name in targets:
            syms = [s for s in index.find_symbols(name) if not s.get("is_test_code")]
            if syms:
                present.append(name)
                for sym in syms[:2]:
                    ctx["evidence"].append(self._impl_evidence(self._symbol_impl(sym, "explicit_symbol", True)))
                continue
            state, where = index.absence(name)
            if state in ("present", "present_unindexed"):
                present.append(name)
                ctx["evidence"].append(self.store.add(
                    "static_implementation", "%s is still defined in %s (found by a text search; the file was not "
                    "indexed)" % (name, ", ".join(where)), path=where[0] if where else None, method="text_search"))
            elif state == "unknown":
                unknown.append((name, where))
        for f in files:
            found, _ = index.find_file(f)
            if found:
                present.append(f)
                ctx["evidence"].append(self.store.add("static_implementation", "file %s still exists" % found, path=found))
        if present:
            ctx["uncertainty"].append("Still present: %s." % ", ".join(present[:3]))
            return "failed", "R1", "still_present"
        if unknown:
            names = ", ".join("%s (unchecked: %s)" % (n, ", ".join(w[:2]) or "budget reached") for n, w in unknown[:3])
            ctx["uncertainty"].append("Not every file could be checked, so absence is not proven: %s." % names)
            for name, where in unknown:
                ctx["evidence"].append(self._absence_evidence({"kind": "symbol", "name": name, "conclusive": False,
                                                               "candidates": list(where)}))
            return "untested", "R3", "absence_inconclusive"
        for name in targets + files:
            ctx["evidence"].append(self._absence_evidence({"kind": "symbol" if name in targets else "file", "name": name,
                                                           "conclusive": True, "candidates": []}))
        return "verified", "R2", "absent"

    def _rule_deployed(self, entry, ctx):
        ctx["verification_method"] = "not_verifiable_locally"
        configs = [f for f in self.index.files if _DEPLOY_FILES.search(f)]
        for f in configs[:3]:
            ctx["evidence"].append(self.store.add("static_implementation",
                                                  "deployment configuration %s exists (configuration is not a deployment)" % f,
                                                  path=f))
        fid = self.findings.add(
            "false_completion", "unsupported_deployment_claim",
            "%s %s claims a deployment that cannot be observed from the repository" % (
                entry["source"].replace("_", " "), entry["label"]),
            "medium", ctx["evidence"][:1], "high", "no runtime observation of the deployed system was supplied",
            details={"entry": entry["label"]}, key=(entry["source"], entry["label"], "deploy"))
        ctx["findings"].append(fid)
        ctx["uncertainty"].append("A deployment record, release log or smoke test against the deployed system is needed.")
        self.unresolved.append({"id": stable_id("Q", "deploy", entry["label"]), "kind": "external_evidence_required",
                                "related": [entry["label"]],
                                "question": "What external evidence shows %s actually happened?" % entry["label"]})
        return "blocked", "P1", "external_evidence_required"

    def _rule_integrated(self, entry, ctx):
        impl, missing, _ = self.locate(entry)
        for miss in missing:
            ctx["evidence"].append(self._absence_evidence(miss))
        self._record_impl(ctx, impl)
        if [m for m in missing if m["conclusive"]] or (impl and all(i["placeholder"] for i in impl)):
            ctx["uncertainty"].append("The claimed integration code is missing or a placeholder.")
            return "failed", "N1", "integration_code_missing"
        ctx["verification_method"] = "not_verifiable_locally"
        fid = self.findings.add(
            "false_completion", "unverified_integration",
            "%s %s claims a third-party integration whose live behaviour cannot be observed locally" % (
                entry["source"].replace("_", " "), entry["label"]),
            "low", ctx["evidence"][:1], "high", "live third-party calls are outside what notary executes",
            details={"entry": entry["label"]}, key=(entry["source"], entry["label"], "integration"))
        ctx["findings"].append(fid)
        if not impl:
            ctx["uncertainty"].append("No local integration code could be located either.")
        ctx["uncertainty"].append("Evidence from the third-party system (for example a sandbox log) is needed.")
        return "blocked", "N2", "live_third_party_unverifiable"

    def _rule_performance(self, entry, ctx):
        impl, missing, _ = self.locate(entry)
        self._record_impl(ctx, impl)
        conclusive = [m for m in missing if m["conclusive"]]
        for miss in missing:
            ctx["evidence"].append(self._absence_evidence(miss))
        if conclusive:
            ctx["uncertainty"].append("Claimed %s %s not found." % (conclusive[0]["kind"], conclusive[0]["name"]))
            return "failed", "I1", "claimed_reference_missing"
        ctx["verification_method"] = "measurement_required"
        ctx["uncertainty"].append("A benchmark against a recorded baseline is needed to confirm a performance change.")
        return "blocked", "F1", "requires_measurement"

    # -- output ------------------------------------------------------------------------------
    def _entry(self, entry, ctx, status, rule, reason):
        ctype = entry["claim_type"]
        required = list(REQUIRED_EVIDENCE.get(ctype, REQUIRED_EVIDENCE["other"]))
        if rule == "G3":
            required = ["user_assertion"]
        prefix = {"agent_summary": "CLM", "plan": "PLN", "criteria": "CRT", "user": "USR"}.get(entry["source"], "CLM")
        eid = stable_id(prefix, entry["source"], re.sub(r"\s+", " ", entry["text"].lower()).strip(), entry["label"]
                        if entry.get("explicit_label") else "")
        seen = set()
        evidence = []
        for e in ctx["evidence"]:
            if e and e not in seen:
                seen.add(e)
                evidence.append(e)
        return {
            "id": eid,
            "label": entry["label"],
            "source": entry["source"],
            "source_line": entry["line"],
            "text": sanitize(entry["text"], 400)["text"],
            "claim_type": ctype,
            "claimed": bool(entry.get("claimed", True)),
            "out_of_scope": bool(entry.get("out_of_scope")),
            "claimed_behaviour": _behaviour(entry),
            "modality": entry.get("modality"),
            "criterion_ids": [l["criterion"] for l in entry.get("criterion_links", [])],
            "criterion_links": entry.get("criterion_links", []),
            "references": entry["references"],
            "implementation": ctx["implementation"],
            "related_tests": ctx["tests"],
            "required_evidence": required,
            "verification_method": ctx["verification_method"],
            "evidence": evidence,
            "findings": sorted(set(ctx["findings"])),
            "status": status,
            "rule": rule,
            "status_reason": reason,
            "depends_on_vouching": list(ctx.get("vouched") or []) if status == "verified" else [],
            "uncertainty": [sanitize(u, 300)["text"] for u in ctx["uncertainty"]],
            "basis": "derived",
        }

    def build(self, criteria, claims):
        self.link(claims, criteria)
        if self.origin is not None and self.origin.base is not None:
            self.reliance = Reliance(self.index, self.diff, self.origin, self._described(criteria))
        entries = [self.evaluate(c) for c in criteria] + [self.evaluate(c) for c in claims]
        for pair in self.contradictions:
            ev = self.store.add("user_assertion", "criteria %s and %s conflict (%s)" % (pair["a"], pair["b"], pair["kind"]),
                                event="criteria:%s:%s" % (pair["a"], pair["b"]), provenance="user_supplied",
                                method="contradiction_check", details={"shared_terms": pair.get("shared_terms", [])})
            self.findings.add("traceability", "contradictory_criteria",
                              "Acceptance criteria %s and %s contradict each other" % (pair["a"], pair["b"]),
                              "medium", [ev], "medium", "opposite requirement language or incompatible numeric bounds "
                              "over overlapping terms (%s)" % ", ".join(pair.get("shared_terms", [])[:5]),
                              method="heuristic", details=dict(pair), key=(pair["a"], pair["b"]))
            self.unresolved.append({"id": stable_id("Q", "contradiction", pair["a"], pair["b"]),
                                    "kind": "contradictory_criteria", "related": [pair["a"], pair["b"]],
                                    "question": "Criteria %s and %s conflict. Which one applies?" % (pair["a"], pair["b"])})
        trace = []
        for entry in entries:
            if entry["source"] != "criteria":
                continue
            claims_for = [e["label"] for e in entries if e["source"] != "criteria" and entry["label"] in e["criterion_ids"]]
            missing_validation = []
            if not entry["implementation"] and entry["status"] not in ("not_applicable",) and entry["rule"] not in ("G3", "G4", "P1"):
                missing_validation.append("no implementation located")
                ev = entry["evidence"][:1]
                self.findings.add("traceability", "untraced_requirement",
                                  "Requirement %s cannot be traced to any implementation" % entry["label"],
                                  "medium", ev, "medium", "no referenced, linked or name-matched code was found",
                                  method="heuristic", details={"criterion": entry["label"]}, key=(entry["label"], "untraced"))
                self.unresolved.append({"id": stable_id("Q", "untraced", entry["label"]), "kind": "untraced_requirement",
                                        "related": [entry["label"]],
                                        "question": "Where is %s implemented?" % entry["label"]})
            if entry["implementation"] and not entry["related_tests"]:
                missing_validation.append("no related test found")
            if entry["related_tests"] and not any(t["executed_outcome"] not in ("not_run",) for t in entry["related_tests"]):
                missing_validation.append("no related test executed in this run")
            if entry["rule"] == "G3":
                missing_validation.append("requires human judgment")
            if entry["rule"] in ("P1", "N2"):
                missing_validation.append("needs evidence from an external system")
            vias = {i["via"] for i in entry["implementation"]}
            traced = "none"
            if entry["implementation"]:
                traced = "explicit" if any(v.startswith("explicit") or v == "linked_claim_explicit_id" for v in vias) else "heuristic"
            trace.append({
                "criterion": entry["label"], "entry_id": entry["id"], "status": entry["status"], "claims": claims_for,
                "implementation": [{"path": i["path"], "symbol": i["symbol"], "via": i["via"]} for i in entry["implementation"]][:6],
                "tests": [{"id": t["id"], "path": t["path"], "name": t["name"], "executed_outcome": t["executed_outcome"]}
                          for t in entry["related_tests"]][:8],
                "runtime_evidence": [e for e in entry["evidence"] if (self.store.get(e) or {}).get("kind") in (
                    "independent_test_execution", "runtime_observation", "reproduced_failure")],
                "missing_validation": missing_validation,
                "traced": traced,
            })
        return entries, trace


def _behaviour(entry):
    if entry.get("gwt"):
        g = entry["gwt"]
        return {"given": [sanitize(x, 200)["text"] for x in g.get("given", [])],
                "when": [sanitize(x, 200)["text"] for x in g.get("when", [])],
                "then": [sanitize(x, 200)["text"] for x in g.get("then", [])]}
    text = re.sub(r"^(?:I\s+(?:have\s+)?|we\s+(?:have\s+)?)", "", entry["text"], flags=re.I).strip()
    return sanitize(text, 300)["text"]
