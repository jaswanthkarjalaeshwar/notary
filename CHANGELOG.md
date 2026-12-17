# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog and the project uses semantic versioning.

## [0.1.0] - unreleased

### Added

* `extract`, `verify`, `scan-tests`, `scan-completion`, `gate`, `manifest`, `compare` and `capabilities` commands.
* Claim and criterion extraction from bullets, numbered lists, checklists, Given/When/Then scenarios, RFC 2119 sentences and prose.
* Verification ledger with deterministic status rules, evidence hierarchy and traceability.
* Python (ast) and JavaScript/TypeScript (tokenizer) static analysis for placeholders, wiring, routes and test integrity.
* Supplied test result parsing (JUnit XML, pytest, unittest, jest/vitest JSON, TAP) with consistency, cross-checks and freshness.
* Opt-in dynamic verification with isolation detection, preflight scan, argv-only execution, failure classification and flaky detection.
* Advisory release gate with a versioned policy, ledger consistency checks, reproducibility manifest and regression comparison.
* Report and manifest JSON schemas, Markdown output, deterministic mode.
