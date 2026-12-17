# Progress

Last updated: 2026-12-17. Version 0.1.0 (unreleased). Repository state: all work committed on `main`; no remote.

## Status

Experimental. The P0 scope and most of P1 are implemented and tested locally. Not yet release-ready: no runtime test inside Claude Code, Codex or OpenCode, CI has not run on Linux or macOS, and no independent review has been completed (see "Next recommended action").

## Completed

* Deterministic core (`skills/notary/scripts/notary_lib`, standard library only): extraction, repository index (Python `ast`, JS/TS tokenizer), diff parsing, test integrity and false-completion scans, test result parsers (JUnit, pytest, unittest, jest/vitest JSON, TAP) with consistency, cross-checks and freshness, ledger with 32 documented rules, advisory gate with a versioned policy and ledger consistency checks, dynamic verification (isolation detection, preflight, argv execution, failure classes, flaky detection), manifest, regression comparison, impact report hints.
* Commands: `capabilities`, `extract`, `verify`, `scan-tests`, `scan-completion`, `gate`, `manifest`, `compare`.
* SKILL.md (validates; 76 body lines) and six references. Report and manifest schemas.
* Repository tools: `validate_skill.py`, `security_lint.py`, `check_stdlib_only.py`, `scan_secrets.py`, `package_skill.py` (deterministic zip, identical hashes across builds), `install_skill.py`.
* Docs: README, research, architecture with five decision records, threat model, evaluation, interop, compatibility, security, contributing, changelog, roadmap. CI workflow (not yet run).

## Executed tests

* `python -m unittest discover -s tests -t . -v` on Python 3.14.4 (Windows 11, 2026-12-17): 75 tests, 74 passed, 1 skipped, 0 failed (also with `-W error::ResourceWarning`).
* Same command on Python 3.13.14 (`py -3.13`): 75 tests, 74 passed, 1 skipped, 0 failed.
* `python evals/mutation/run_mutation.py`: 5 of 5 mutations detected (baseline, trivial assertion, placeholder body, skipped test, deleted function).
* Tools: validate_skill valid, security_lint 0 problems, check_stdlib_only ok, scan_secrets clean, package_skill identical hashes on two builds.

## Unexecuted tests

* Activation, workflow, baseline and cross-model evaluations (`evals/`): written, not executed against live agents or models.
* CI matrix on Linux and macOS and Python 3.10 to 3.12: defined, not run.
* Symlink escape test: skipped on this Windows account (symlink creation needs extra rights); runs on Linux and macOS.

## Architectural decisions

See `docs/architecture/decisions/`: the verify JSON is the ledger file; verify accepts criteria or a summary or a plan; execution needs authorization, explicit commands and an isolation decision; heuristic links never produce verified; a test that only imports the claimed file never verifies a claim.

## Known bugs and limits

* Isolation detection knows no documented environment signal for the Claude Code or OpenCode sandboxes, so execution there needs `--accept-host-execution`.
* The Codex sandbox signal comes from the Codex open source code and was not checked against a live Codex run.
* Criteria that do not name code rely on name similarity; they reach verified only through explicit ids or descriptive test names.
* Per-test results are read from command output only; result files written by the command (for example `--junitxml`) are not read yet.
* JS/TS analysis is a tokenizer, not a full parser; unusual syntax degrades to partial coverage.

## Security findings

No open findings. Controls and residual risks are listed in `docs/security/threat-model.md`. Repository-configured git commands (filter driver, fsmonitor, pager, external diff) are covered by tests that assert nothing ran.

## Blockers

None in the code. Release needs runtime checks in the three target agents and a CI run.

## File locations

* Skill: `skills/notary/` (SKILL.md, scripts, references, assets).
* Tests: `tests/`; fixtures: `fixtures/scenarios.py` and `fixtures/build.py`; evaluations: `evals/`; tools: `tools/`.

## Next recommended action

1. Run an independent review of correctness, security and documentation accuracy against this repository.
2. Push to a remote and let CI run the Linux and macOS matrix.
3. Run the skill inside Claude Code, Codex and OpenCode on the `delivered` and `fabricated_summary` fixtures and record the results in COMPATIBILITY.md.
