# Progress

Last updated: 2026-12-23. Version 0.1.0 (unreleased). Repository state: all work committed on `main`; no remote.

## Status

Experimental. An independent review (`docs/review/independent-review-2026-12-17.md`) found 2 critical, 5 high, 7 medium and 2 low issues. All of them are fixed with regression tests built from the review's reproductions. A second independent review of the fixes has not happened yet, CI has not run on Linux or macOS, and the skill has not been run inside Claude Code, Codex or OpenCode, so the skill is not release-ready.

## Review findings

| Id | Status | Fix | Regression tests |
|---|---|---|---|
| C1 tests can forge execution evidence | fixed (546729f) | test provenance (agent-controlled unless unchanged from `--base` or vouched with `--trusted-tests`), harness tamper scan, notary-requested structured results, run trust verdict, `agent_controlled` evidence provenance, gate needs independent execution | `C1ForgeableExecution` (assertion override, fake transcript with `os._exit`, conftest hook, agent-written tests capped, unchanged tests independent, no base means unknown provenance) |
| C2 git filter drivers ran during static analysis | fixed (d3400e0) | no git command reads working-tree content; Python comparisons from git objects (ADR 6) | `GitHardening.test_filter_drivers_never_run` (lower and upper case names, `core.attributesFile`, `include.path`, nested and info attributes, across verify, scan-tests and scan-completion) |
| H1 mocks in setUp and weak assertions verified wrong code | fixed (546729f, 8815ce4) | patch targets from setUp, class decorators and fixtures (including conftest and autouse); weak assertion class for Python and JavaScript | `H1WeakTests`, `H1WeakJsAssertions` |
| H2 removal verified while the symbol still existed | fixed (3b70db0) | tracked files never skipped by folder; oversize files searched as text; unchecked files make absence unproven and the scan partial | `H2ExistenceCoverage` |
| H3 ready without execution | fixed (546729f) | behavioural items need an independent run for ready; A2 does not count toward the verified share; `uncovered_change` finding | `H3StaticOnlyReady` |
| H4 crash on characters outside the console code page | fixed (3b70db0) | stdout and stderr reconfigured to UTF-8 | `StandaloneInstall.test_output_with_characters_outside_the_console_code_page` (no `PYTHONIOENCODING`) |
| H5 duplicate subset commands verified "tests pass" | fixed (546729f) | identical commands run once; T1 needs an independent full-suite run that reports every discovered test | `H5SubsetRuns` |
| M1 isolation from spoofable environment variables | fixed (f0d0de5) | environment variables are hints; filesystem signals or `--accept-host-execution` required; `execution_allowed` event; isolation never "verified" | `M1IsolationHints` |
| M2 command shape bypasses | fixed (f0d0de5) | known test runners only unless `--allow-any-command`; flag clusters, launchers, metacharacters, stdin scripts, leading dash and outside paths refused | `M2CommandShape` |
| M3 preflight gaps | fixed (f0d0de5) | shell pipes, `shell=True`, network tools, literal dynamic imports, environment-built deletions block; imported repository modules scanned two levels deep | `M3Preflight` |
| M4 redaction gaps | fixed (f0d0de5) | key-name, value and provider token rules (npm, GitLab, Hugging Face, SendGrid, PyPI, Shopify, DigitalOcean, glued tokens, Basic auth, webhooks) | `M4Redaction`, `M4RedactionEndToEnd` |
| M5 edited ledger accepted by gate | fixed (f0d0de5) | `gate` needs `--manifest` and `--repo` (ledger hash, input hashes, repository fingerprint); G1 and G2 checked against their fields | `M5UntrustedLedger` |
| M6 test broke under `GITHUB_ACTIONS=true` | fixed (546729f, f0d0de5) | in-process test runs clear isolation variables; both isolation paths tested explicitly | `M1IsolationHints` |
| M7 repository modified during a run | fixed (546729f) | per-run snapshots; such runs verify nothing; report partial; gate at most ready with exceptions | `M7RepositoryModifiedDuringRun` |
| L1 contradiction gaps | fixed (f0d0de5) | "never" and "no longer" negate; conflicting exact values detected | `LowFindings.test_l1_never_and_conflicting_values` |
| L2 output and error details | fixed (3b70db0, f0d0de5) | output paths checked before writing; nested JSON is an input error; shallow clone hint; Markdown shows item text; leading-dash programs refused; I6 blocks on any medium or higher integrity finding | `LowFindings`, `M2CommandShape` |

Existing tests whose point is the behaviour of a trusted run now pass `--trusted-tests` explicitly (their assertions are unchanged); the untrusted case is covered by the new tests.

## Deferred, with reasons

* unittest has no option for structured results, so notary parses its console output. A forged transcript is still caught by the tamper scan and the provenance rule, but a run cannot be cross-checked against a file notary controls. A notary-owned unittest runner would close this; not done because it changes how users' commands run.
* The pytest variant of the conftest hook was tested through a unittest run (the hook is detected statically and makes runs untrusted); pytest is not installed on this machine, so the junit injection path was not executed here.
* The tamper scan and the preflight are pattern based. Detection of every way to subvert a test framework is not possible; the docs say so.
* The symlink escape test is skipped on this Windows account (symlink creation needs extra rights); it runs on Linux and macOS.

## Executed tests

* `python -W error::ResourceWarning -m unittest discover -s tests -t .` on Python 3.14.4 (Windows 11, 2026-12-23): 110 tests, 109 passed, 1 skipped, 0 failed.
* `py -3.13 -m unittest discover -s tests -t .` on Python 3.13.14: 110 tests, 109 passed, 1 skipped, 0 failed.
* `python evals/mutation/run_mutation.py`: 5 of 5 mutations detected.
* Tools: validate_skill valid, security_lint 0 problems, check_stdlib_only ok, scan_secrets clean, package_skill identical hashes on two builds, README style check clean.

## Unexecuted tests

* Activation, workflow, baseline and cross-model evaluations (`evals/`): written, not executed against live agents or models.
* CI matrix on Linux and macOS and Python 3.10 to 3.12: defined, not run (no remote).

## Architectural decisions

See `docs/architecture/decisions/` (1 to 8). Newest: working-tree comparisons in Python (6), results from agent-controlled tests cannot verify claims (7), ready needs independent execution and a confirmed ledger (8).

## Known limits

* Criteria that do not name code rely on name similarity; they reach verified only through explicit ids or descriptive test names.
* JS/TS analysis is a tokenizer, not a full parser; unusual syntax degrades to partial coverage.
* Files that use a git filter (for example LFS pointers) are compared as stored bytes.

## File locations

* Skill: `skills/notary/` (SKILL.md, scripts, references, assets).
* Tests: `tests/`; fixtures: `fixtures/scenarios.py` and `fixtures/build.py`; evaluations: `evals/`; tools: `tools/`; review: `docs/review/`.

## Next recommended action

1. Independent review of the fixes (C1 and C2 first), against this repository and the regression tests.
2. Push to a remote and let CI run the Linux and macOS matrix.
3. Run the skill inside Claude Code, Codex and OpenCode on the `delivered`, `fabricated_summary` and `reset_*` fixtures and record the results in COMPATIBILITY.md.
