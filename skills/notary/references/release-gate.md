# Release gate

The gate is advisory. notary never deploys, merges or approves anything. `verify` includes a decision; `gate --ledger FILE --manifest FILE --repo PATH [--policy FILE]` recomputes it from a saved ledger without re-running verification. A decision embedded in a supplied ledger is ignored.

A saved ledger is untrusted input. `gate` decides on it only after confirming that the ledger's sha256 matches the manifest, that the input hashes match, and that the repository's fingerprint now (HEAD, working-tree changes computed by notary, untracked files, content hash) matches the one recorded. Without `--manifest` and `--repo`, or on any mismatch, the decision is insufficient_evidence; the decision the ledger would have given is shown as `unverified_decision`.

## Decisions

* ready: every evaluated item is verified and nothing blocks.
* ready_with_exceptions: no failures and no untested items; the remaining items are documented exceptions the policy accepts (partially verified items, items that need a person or an external system).
* not_ready: an item failed, or a finding at or above the policy's severity floor exists.
* insufficient_evidence: items are untested, blocked for reasons the policy does not accept (for example contradictory criteria), too few items are verified, there was nothing to evaluate, or the diff is empty so nothing is under review.

## Procedure

1. Check ledger consistency. An entry whose status does not match its rule, that cites evidence missing from the ledger, that is verified by an execution rule (I6, T1) without independent execution evidence observed by notary, or that uses G1 (not claimed) or G2 (out of scope) while its own fields say otherwise, is treated as untested and listed in `inconsistent_entries`. Consistency is not truth: the ledger check above is what ties a ledger to the repository.
2. Skip not_applicable items.
3. If nothing remains: insufficient_evidence. If the policy requires criteria and none were supplied: insufficient_evidence.
4. not_ready if any item has a status in `not_ready.statuses`, or any finding has severity at least `not_ready.min_finding_severity` in `not_ready.finding_categories`.
   A test that fails in a run blocks as well when no item mentions it: the finding `tests_failed` is high as soon as the change can have to do with it.
5. insufficient_evidence if any item has a status in `insufficient_evidence.statuses`, or is blocked for a reason outside `exceptions.allowed_block_reasons`, or if a command could not run or left no readable results (finding `results_missing`).
6. Every remaining non-verified item must be in `exceptions.allowed_statuses`; it becomes a documented exception.
7. insufficient_evidence if behavioural items exist (implemented, fixed, refactored, tests added, tests pass, integrations, performance, criteria of those types) and no item is verified by an independent test run (I6 or T1). Static verification alone never gives ready for a change in behaviour.
8. insufficient_evidence if there are exceptions and the verified share is below `insufficient_evidence.min_verified_ratio`, or if there are more than `exceptions.max_exceptions`. Static verifications of behavioural items (A2) do not count toward the share.
9. A run that modified the repository adds an exception, so the decision is at most ready_with_exceptions. So does a verified item that relies on tests the caller vouched for with `--trusted-tests` although they changed since the base (exception `vouched_changed_tests`), and so do the findings `tests_removed`, `tests_rewritten`, `file_not_in_git`, `command_failed` and a medium `tests_failed`: a person should look at them. Vouching for a rewritten test file with `--trusted-tests` settles its finding.
10. With no exceptions: ready, unless inputs contained instruction-like text and `security.instruction_events_downgrade_ready` is true, which gives ready_with_exceptions so a person reviews it.
11. Whatever the steps above decide, an empty diff (`--base` names the current state, or the supplied diff lists no files) gives insufficient_evidence: nothing is under review, so no evidence can be independent of the change.

Weak spots that were there before the change do not block it. They have severity low or info (see references/findings.md), unless they act on every test of a run or the changed code can use them.

A test that failed before the change too still shows up. If notary links it to the change, the decision is not_ready although the change is not to blame. Select the tests that matter with a narrower `--command`, or repair the test first.

Caller claims: `--trusted-tests`, `--accept-host-execution` and `--pass-env` stand for things notary does not check. Each one is listed in the gate reasons (`gate.caller_claims`), in the decision block of the Markdown report and in `invocation`, with the files each `--trusted-tests` path covers and which of them changed since the base. `gate` on a saved ledger rebuilds these lines from the ledger's structured fields.

## Default policy (`assets/policies/default.json`, id notary-default, version 1.0.0)

```json
{
  "not_ready": {"statuses": ["failed"], "min_finding_severity": "high",
                "finding_categories": ["test_integrity", "false_completion", "evidence_integrity", "traceability", "execution"]},
  "insufficient_evidence": {"statuses": ["untested"], "require_criteria": false, "min_verified_ratio": 0.5},
  "exceptions": {"allowed_statuses": ["partially_verified", "blocked"],
                 "allowed_block_reasons": ["requires_human_judgment", "external_evidence_required",
                                           "live_third_party_unverifiable", "requires_measurement"],
                 "max_exceptions": 10},
  "security": {"instruction_events_downgrade_ready": true}
}
```

## Custom policies

Copy the default, change `policy_id` and `version`, and pass it with `--policy`. Required keys: `schema` ("notary.policy"), `policy_id`, `version`, `not_ready`, `insufficient_evidence`, `exceptions`. An invalid policy is a usage error (exit code 2). The report states the policy id, version, sha256 and whether it was the default or user supplied.

Exit codes for `gate`: 1 for not_ready and insufficient_evidence, 0 otherwise; with `--strict`, ready_with_exceptions also exits 1.
