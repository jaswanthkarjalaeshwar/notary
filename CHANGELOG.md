# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog and the project uses semantic versioning.

## [0.1.0] - unreleased

### Security

* The safety check before a test run now blocks when it could not read any test file, and a repository reached through a link (common for temporary folders on macOS) is read like the real folder.
* A requirement no longer gains credit because the agent's summary says something similar. A claim that points at missing code lends nothing.
* Correct work tested with a plain `python -m unittest` command can now reach verified. notary collects per-test outcomes through its own reporter instead of needing `-v`, and a process that exits early no longer leaves a result to believe.
* Objects that equal everything and code that reaches into the loaded test framework through `sys.modules` make a run untrusted.
* No git command reads working-tree content any more; working-tree comparisons and fingerprints are computed in Python from git objects, so repository filter drivers cannot run (they did with upper-case driver names or `core.attributesFile`). `--trust-repo-config` was removed.
* Results from tests or test harness files that the change under review added or changed, or whose provenance is unknown, no longer verify claims; `--trusted-tests PATH` vouches for reviewed tests. A harness tamper scan, notary-requested structured results and repository modification detection decide whether a run is independent.
* Every file the tests can reach is compared with the base: helper and fixture modules, `conftest.py` at any level, `pytest.toml`, `.pytest.ini` and the test runner sections of `pyproject.toml`, `setup.cfg`, `tox.ini` and `package.json`. A run whose reach notary cannot determine verifies nothing.
* An empty diff verifies nothing (rule G5) and gives insufficient_evidence. The report states the base commit as chosen by the caller, and the tamper and weakness scans cover tests unchanged since the base.
* `--trusted-tests` and `--accept-host-execution` are shown as caller claims in the gate reasons, the Markdown decision block and the JSON invocation, with the files covered and which changed since the base. Verified items that rely on vouched changed tests keep the gate at ready_with_exceptions or below.
* pytest plugins loaded through `-p` or `-o addopts` are refused, runner configuration files named with `-c`, `--config-file` or `--config` count as harness files, the preflight follows the whole import closure, deletions of environment-derived paths are caught through aliases, keywords and variables, and Basic authorization values are redacted even without digits.
* Environment variables no longer authorize execution; commands are limited to known test runners unless `--allow-any-command`; the preflight follows the modules tests import.
* `gate` decides on a saved ledger only after `--manifest` and `--repo` confirm it.
* Stronger redaction of secrets in excerpts.

### Changed

* Ready needs independent execution for behavioural claims; "tests pass" needs an independent full-suite run that reports every discovered test.
* Weak assertions and mocks installed in `setUp`, class decorators or fixtures no longer verify claims.
* Absence checks cover every listed file, including tracked files under build folders and files too large to index.
* Reports are written as UTF-8 whatever the console code page. The Markdown ledger shows item text.

### Added

* `extract`, `verify`, `scan-tests`, `scan-completion`, `gate`, `manifest`, `compare` and `capabilities` commands.
* Claim and criterion extraction from bullets, numbered lists, checklists, Given/When/Then scenarios, RFC 2119 sentences and prose.
* Verification ledger with deterministic status rules, evidence hierarchy and traceability.
* Python (ast) and JavaScript/TypeScript (tokenizer) static analysis for placeholders, wiring, routes and test integrity.
* Supplied test result parsing (JUnit XML, pytest, unittest, jest/vitest JSON, TAP) with consistency, cross-checks and freshness.
* Opt-in dynamic verification with isolation detection, preflight scan, argv-only execution, failure classification and flaky detection.
* Advisory release gate with a versioned policy, ledger consistency checks, reproducibility manifest and regression comparison.
* Report and manifest JSON schemas, Markdown output, deterministic mode.
