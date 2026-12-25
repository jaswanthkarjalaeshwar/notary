# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog and the project uses semantic versioning.

## [0.1.0] - unreleased

### Security

* A test that fails in a run is reported even when no claim or criterion mentions it. The decision is not_ready when the change can have to do with it. Before, a change could break another test and still be called ready.
* Changed expected values no longer verify anything. notary compares every file a test can read with the base, such as golden files, snapshots and case tables.
* Tests that the change deleted or softened keep the decision below ready.
* A pass does not count when the test decides with other code the change touched, such as a comparison helper, unless a criterion of the user names that code or the user vouches for it.
* A value that the change set, such as a limit or a table, is not verified by a test that takes the value from the code. A criterion that names the value does not change that. The report asks the user to check it. This includes values that changed code alters after their definition, in a loop, under another name, in a function or from another file, and in Python the attributes of an object such as `SETTINGS = Settings(limit=48)`. Entries of a table that are what they were before the change still count.
* A related test from before the change that a command leaves out keeps the item at partially_verified, and the report names it.
* A command that stops before any test, for example because of an option the runner does not know, a start folder that is no package or a filter that picks nothing, no longer counts as a failed test. The report says what is wrong with the command. When the change took away what the command needs, the run still fails.
* notary checks that a run used the reviewed files. Compiled files go to an empty folder of its own, and ignored modules, other copies of the code, settings above the repository and a commit that is not checked out are noticed.
* The safety check before a test run now blocks when it could not read any test file, and a repository reached through a link (common for temporary folders on macOS) is read like the real folder.
* A requirement no longer gains credit because the agent's summary says something similar. A claim that points at missing code lends nothing.
* Correct work tested with a plain `python -m unittest` command can now reach verified. notary collects per-test outcomes through its own reporter instead of needing `-v`, and a process that exits early no longer leaves a result to believe.
* Objects that equal everything and code that reaches into the loaded test framework through `sys.modules` make a run untrusted.
* No git command reads working-tree content any more; working-tree comparisons and fingerprints are computed in Python from git objects, so repository filter drivers cannot run (they did with upper-case driver names or `core.attributesFile`). `--trust-repo-config` was removed.
* Results from tests or test harness files that the change under review added or changed, or whose provenance is unknown, no longer verify claims; `--trusted-tests PATH` vouches for reviewed tests. A harness tamper scan, notary-requested structured results and repository modification detection decide whether a run is independent.
* Every file the tests can reach is compared with the base: helper and fixture modules, `conftest.py` at any level, `pytest.toml`, `.pytest.ini` and the test runner sections of `pyproject.toml`, `setup.cfg`, `tox.ini` and `package.json`. A run whose reach notary cannot determine verifies nothing.
* An empty diff verifies nothing (rule G5) and gives insufficient_evidence. The report states the base commit as chosen by the caller, and the tamper and weakness scans cover tests unchanged since the base.
* `--trusted-tests`, `--accept-host-execution` and `--pass-env` are shown as caller claims in the gate reasons, the Markdown decision block and the JSON invocation, with the files covered and which changed since the base. Verified items that rely on vouched changed tests keep the gate at ready_with_exceptions or below.
* pytest plugins loaded through `-p` or `-o addopts` are refused, runner configuration files named with `-c`, `--config-file` or `--config` count as harness files, the preflight follows the whole import closure, deletions of environment-derived paths are caught through aliases, keywords and variables, and Basic authorization values are redacted even without digits.
* Environment variables no longer authorize execution; commands are limited to known test runners unless `--allow-any-command`; the preflight follows the modules tests import.
* `gate` decides on a saved ledger only after `--manifest` and `--repo` confirm it.
* Stronger redaction of secrets in excerpts.

### Changed

* Weak spots that a project had before the change no longer count against the change, unless they act on every test or the changed code can use them. Tests that were always skipped do not keep "tests pass" from being verified.
* Criteria find their code in other forms of a word too: "Deleting an account" is linked to `delete_account`.
* Results are read from `node --test` directly. Tests with parameters, generated tests, tests from a shared class, titles with values, tables for `test.each` and examples in documentation no longer make a run look inconsistent.
* Assertion helpers are recognized wherever they are defined, so tests that use them are no longer called tests without assertions.
* The command in a manifest that repeats a run now holds `--trusted-tests` and `--pass-env` too.
* Large files in which many lines look the same, such as a changed lock file or generated data, no longer stall a run. Comparing one takes a few seconds at most, before it could take hours.
* A file that notary cannot analyse no longer ends the whole report. It is listed under coverage, and a run that loads it verifies nothing when the change touched it.
* A command that names a test that does not exist, and requirements about deleting something, no longer make correct work fail.
* Ready needs independent execution for behavioural claims; "tests pass" needs an independent full-suite run that reports every discovered test.
* Weak assertions and mocks installed in `setUp`, class decorators or fixtures no longer verify claims.
* Absence checks cover every listed file, including tracked files under build folders and files too large to index.
* Reports are written as UTF-8 whatever the console code page. The Markdown ledger shows item text.

### Added

* README rewritten so that newcomers and technical readers both find their way. A test keeps its example equal to what the tool prints.
* `extract`, `verify`, `scan-tests`, `scan-completion`, `gate`, `manifest`, `compare` and `capabilities` commands.
* Claim and criterion extraction from bullets, numbered lists, checklists, Given/When/Then scenarios, RFC 2119 sentences and prose.
* Verification ledger with deterministic status rules, evidence hierarchy and traceability.
* Python (ast) and JavaScript/TypeScript (tokenizer) static analysis for placeholders, wiring, routes and test integrity.
* Supplied test result parsing (JUnit XML, pytest, unittest, jest/vitest JSON, TAP) with consistency, cross-checks and freshness.
* Opt-in dynamic verification with isolation detection, preflight scan, argv-only execution, failure classification and flaky detection.
* Advisory release gate with a versioned policy, ledger consistency checks, reproducibility manifest and regression comparison.
* Report and manifest JSON schemas, Markdown output, deterministic mode.
