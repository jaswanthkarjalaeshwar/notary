# Release gate

The gate is advisory. notary never deploys, merges or approves anything. `verify` includes a decision; `gate --ledger FILE [--policy FILE]` recomputes it from a saved ledger without re-running verification. A decision embedded in a supplied ledger is ignored.

## Decisions

* ready: every evaluated item is verified and nothing blocks.
* ready_with_exceptions: no failures and no untested items; the remaining items are documented exceptions the policy accepts (partially verified items, items that need a person or an external system).
* not_ready: an item failed, or a finding at or above the policy's severity floor exists.
* insufficient_evidence: items are untested, blocked for reasons the policy does not accept (for example contradictory criteria), too few items are verified, or there was nothing to evaluate.

## Procedure

1. Check ledger consistency. An entry whose status does not match its rule, that cites evidence missing from the ledger, or that is verified by an execution rule (I6, T1) without execution evidence observed by notary is treated as untested and listed in `inconsistent_entries`. This catches hand-edited statuses. It cannot catch a ledger whose evidence items were forged as well: the gate checks internal consistency, not truth. To trust a ledger from someone else, re-run `verify` (the manifest lists the inputs and their hashes).
2. Skip not_applicable items.
3. If nothing remains: insufficient_evidence. If the policy requires criteria and none were supplied: insufficient_evidence.
4. not_ready if any item has a status in `not_ready.statuses`, or any finding has severity at least `not_ready.min_finding_severity` in `not_ready.finding_categories`.
5. insufficient_evidence if any item has a status in `insufficient_evidence.statuses`, or is blocked for a reason outside `exceptions.allowed_block_reasons`.
6. Every remaining non-verified item must be in `exceptions.allowed_statuses`; it becomes a documented exception.
7. insufficient_evidence if there are exceptions and the verified share is below `insufficient_evidence.min_verified_ratio`, or if there are more than `exceptions.max_exceptions`.
8. With no exceptions: ready, unless inputs contained instruction-like text and `security.instruction_events_downgrade_ready` is true, which gives ready_with_exceptions so a person reviews it.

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
