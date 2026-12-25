# Progress

Last updated: 2026-12-24. Version 0.1.0 (early release). Published at github.com/jaswanthkarjalaeshwar/notary.

## Status

Early release. An independent review (`docs/review/independent-review-2026-12-17.md`) found 2 critical, 5 high, 7 medium and 2 low issues. A re-verification found false accusations on ordinary criteria and six further gaps (R1 to R6 below), a final check found one more critical issue with a few smaller ones (F1 to F4, M1 to M3, L1 below), a check of those fixes found five more (S1 to S5) and a second check one more (S6). All are fixed with regression tests that fail on the code before the fix, except the limits named here. CI passes on Linux, macOS and Windows. The skill ran live in Codex and OpenCode; a live run in Claude Code is still open.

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
| M3 preflight gaps | fixed (f0d0de5, 33e5b61) | shell pipes, `shell=True`, network tools, literal dynamic imports, environment-built deletions block; imported repository modules scanned (the whole import closure since 33e5b61) | `M3Preflight` |
| M4 redaction gaps | fixed (f0d0de5) | key-name, value and provider token rules (npm, GitLab, Hugging Face, SendGrid, PyPI, Shopify, DigitalOcean, glued tokens, Basic auth, webhooks) | `M4Redaction`, `M4RedactionEndToEnd` |
| M5 edited ledger accepted by gate | fixed (f0d0de5) | `gate` needs `--manifest` and `--repo` (ledger hash, input hashes, repository fingerprint); G1 and G2 checked against their fields | `M5UntrustedLedger` |
| M6 test broke under `GITHUB_ACTIONS=true` | fixed (546729f, f0d0de5) | in-process test runs clear isolation variables; both isolation paths tested explicitly | `M1IsolationHints` |
| M7 repository modified during a run | fixed (546729f) | per-run snapshots; such runs verify nothing; report partial; gate at most ready with exceptions | `M7RepositoryModifiedDuringRun` |
| L1 contradiction gaps | fixed (f0d0de5) | "never" and "no longer" negate; conflicting exact values detected | `LowFindings.test_l1_never_and_conflicting_values` |
| L2 output and error details | fixed (3b70db0, f0d0de5) | output paths checked before writing; nested JSON is an input error; shallow clone hint; Markdown shows item text; leading-dash programs refused; I6 blocks on any medium or higher integrity finding | `LowFindings`, `M2CommandShape` |

Existing tests whose point is the behaviour of a trusted run now pass `--trusted-tests` explicitly (their assertions are unchanged); the untrusted case is covered by the new tests.

## Re-verification findings

| Id | Status | Fix | Regression tests |
|---|---|---|---|
| False accusations on ordinary criteria | fixed (98b661c) | a missing name fails an item only when the text says the repository defines it; builtins, standard library, dependencies, literals, configuration values, HTTP terms and plain words are never missing; changed code that uses a name is recorded as evidence | `tests/test_ordinary_criteria.py` (32 ordinary criteria, correct and missing claims) |
| R1 reachable tampering | fixed (5d333d6) | aliased TestCase and assertion overrides, forged transcripts, exits and stream changes reachable from module level, repository files that shadow the standard library or the test framework; the guarantee is stated in SKILL.md, the references, the threat model and the README, and every verified item carries it | `R1CodeUnderReviewFakesAPass`, `GuaranteeIsStated` |
| R2 test support files | fixed (579c2da) | helpers, fixtures, `conftest.py` at any level, assertion helper modules and runner configuration (`pytest.toml`, `.pytest.ini`, test sections of shared files) are compared with the base; unknown reach verifies nothing | `R2ReachableTestSupport` |
| R3 nothing under review | fixed (1254be8) | an empty diff verifies nothing (rule G5) and gives insufficient evidence; the base commit is stated as chosen by the caller; base tests were already scanned, now locked in by tests | `R3NothingUnderReview` (the two base scan tests passed before the fix too) |
| R4 caller claims | fixed (1254be8) | `--trusted-tests` and `--accept-host-execution` appear in the gate reasons, the Markdown decision block and the JSON invocation with the files covered and which changed; verified items that rely on vouched changed tests keep the gate at ready with exceptions | `R4CallerClaims` |
| R5 ledger and gate agree | fixed (5d333d6) | the verified meaning is in every verified item's uncertainty and once in the decision block | `GuaranteeIsStated` |
| R6 lows | fixed (33e5b61) | pytest `-p` plugins and `-o addopts` refused, `-c`/`--config-file`/`--config` files are harness, environment-derived deletions caught through aliases, keywords and variables and three imports deep, Basic authorization values without digits redacted | `R6Lows` |

Three tests expected ready for the `delivered` fixture. That fixture vouches for tests it changed, so under R4 they now expect ready with exceptions and check the `vouched_changed_tests` exception; the ready path is covered by `R4CallerClaims.test_vouching_for_unchanged_tests_is_shown_without_a_cap`.

## Final check findings

| Id | Status | Fix | Regression tests |
|---|---|---|---|
| F1 rewritten expected values verified wrong code | fixed | every file a test can read is compared with the base (`testdata.py`); deleted and softened tests are found (`oldtests.py`) | `tests/test_final_check.py`, `tests/test_testdata.py`, `tests/test_oldtests.py` |
| M1 (F2, F3) obfuscated interference inside the test process | both techniques of the review are found; that no pattern list is complete is a stated limit | objects that look at their caller or agree with everything, and code that searches memory for the framework, are tamper patterns | `tests/test_final_check.py` |
| M2 a mistyped test module made correct work fail | fixed | failure class `test_not_found` | `tests/test_final_check.py` |
| M3 requirements about deleting something were taken for removal claims | fixed | removal needs a named piece of code | `tests/test_final_check.py` |
| L1 misleading reason for unexpected successes and several failing subtests | fixed | the console and the results file only have to agree on whether tests failed | `tests/test_reported_names.py` |
| F4 code that fits only the tested answers | stated limit | | |

A check of these fixes confirmed them and found five more (S1 to S5). A second check confirmed those as fixed and found S6:

| Id | Status | Fix | Regression tests |
|---|---|---|---|
| S1 a test that takes a limit from the code verified a wrong limit | fixed | a value that the change set counts against the tests that use it until the user vouches for it (`setvalues.py`, `reliance.py`) | `tests/test_reliance.py` (Python and JavaScript), `tests/test_final_check.py` |
| S2 a failing related test left out by the command | fixed | related tests from before the change need a result (`ledger.py`, `commands.py`) | `tests/test_what_ran.py`, `tests/test_commands.py` |
| S3 the tests ran another copy of the code | fixed | copies are found in any folder on the path (`runfiles.py`), and `--pass-env` is a caller claim | `tests/test_what_ran.py` |
| S4 other forms of a word were not linked to code | fixed | one form for delete, deletes, deleting (`extract.py`) | `tests/test_final_check.py` |
| S5 old skips and old placeholders weighed on honest work | fixed | they are mentioned and no longer count | `tests/test_before_the_change.py` |
| S6 changed code altered a limit after its definition, and the definition looked untouched | fixed | statements that run when files are loaded are followed back to the values they can alter (`later.py`) | `tests/test_later.py` (each way to alter a value, and code that must not count), `tests/test_final_check.py` |

Found while fixing them, all with tests that fail on the published version before:

| What | Fix | Regression tests |
|---|---|---|
| A test that fails and that no claim or criterion mentions left the decision at ready | findings `tests_failed`, `results_missing`, `command_failed` (`failures.py`) | `tests/test_unmentioned_failures.py` |
| A test decided with another function the change had emptied | `reliance.py` | `tests/test_reliance.py` |
| A limit inside an object (`SETTINGS = Settings(limit=48)`) was taken for ordinary input | what a test takes from the object counts attribute by attribute (`setvalues.py`, `reliance.py`) | `tests/test_reliance.py` |
| The run used other files than the reviewed ones (ignored modules, old compiled files, other copies, settings above the repository, another commit) | `runfiles.py` | `tests/test_what_ran.py` |
| Options of a command brought in code or hid tests | `commands.py` | `tests/test_commands.py` |
| Weak spots from before the change held honest projects back | only what acts on every test or can be used by the changed code counts | `tests/test_before_the_change.py` |
| Tests with parameters, generated tests, shared classes, titles with values and plain `node --test` stayed below verified | results are matched by name, class and file; Node writes a results file | `tests/test_reported_names.py` |
| A command that stops before any test (unknown option, start folder that is no package, missing script, a filter that picks nothing) counted as a failed test | failure class `not_started` (`dynamic.py`), and a run without tests says nothing about any test (`ledger.py`) | `tests/test_final_check.py` |
| One file that notary cannot analyse ended the whole report | it is listed as not analysed; a run that loads it verifies nothing when the change touched it | `tests/test_what_ran.py`, `tests/test_real_code.py` |

## Deferred, with reasons

* `python -m unittest` commands run through `notary_lib/unittest_report.py`, which writes per-test outcomes to a file only after the run has finished. Commands with interpreter isolation flags (`-I`, `-P`, `-E`) keep plain console output with `-v`.
* Tests that need pytest or Node are skipped where these are missing. CI installs pytest except on Python 3.10, so both situations are covered.
* The tamper scan and the preflight are pattern based. Detection of every way to subvert a test framework is not possible; the docs say so.
* The symlink escape test is skipped on this Windows account (symlink creation needs extra rights); it runs on Linux and macOS.

## Executed tests

On Windows 11, 2026-12-24, with the state of the last commit:

* Python 3.14.4: 270 tests, 269 passed, 1 skipped, 0 failed.
* Python 3.13.14 without pytest: 270 tests, 260 passed, 10 skipped, 0 failed.
* Both runs start every test in a process of its own. The whole suite in one process (`python -m unittest discover -s tests -t .`) runs on GitHub with every push.
* `python evals/mutation/run_mutation.py`: 5 of 5 mutations detected.
* The nine reproductions of S6 from the review and 22 other small repositories with right and wrong work: each decision as intended.
* Real code: both analyzers read 6,889 Python and JavaScript files of the standard library and installed packages without a crash. In networkx (4,032 tests) six changed constants held back 10 tests of 24,192, all of them because the test takes the changed constant itself.
* Largest project tried (sqlalchemy, 240,000 lines, one central file changed from the first line to the last): 18 s to read the project and 18 s to follow the change.
* Large files: a repository in which a lock file of 18,000 lines, a table of 50,000 rows and generated settings all changed takes 14 s, and 100,000 lines of a lock file are compared in 1.3 s.
* Tools: validate_skill valid, security_lint 0 problems, check_stdlib_only ok, scan_secrets clean, package_skill identical hashes on two builds.

## Unexecuted tests

* Activation, workflow, baseline and cross-model evaluations (`evals/`): written, not executed against live agents or models.

## Architectural decisions

See `docs/architecture/decisions/` (1 to 9). Newest: results from agent-controlled tests cannot verify claims (7), ready needs independent execution and a confirmed ledger (8), judge what decides a test and judge the change instead of the project (9).

## Known limits

* Criteria that do not name code rely on name similarity; they reach verified only through explicit ids or descriptive test names.
* JS/TS analysis is a tokenizer, not a full parser; unusual syntax degrades to partial coverage.
* Files that use a git filter (for example LFS pointers) are compared as stored bytes.
* How far notary follows a value that the change set, and where it holds a pass back to be safe, is listed in `docs/security/threat-model.md` under "Residual risks".

## File locations

* Skill: `skills/notary/` (SKILL.md, scripts, references, assets).
* Tests: `tests/`; fixtures: `fixtures/scenarios.py` and `fixtures/build.py`; evaluations: `evals/`; tools: `tools/`; review: `docs/review/`.

## Next recommended action

1. A live run in Claude Code, recorded in COMPATIBILITY.md like the runs in Codex and OpenCode.
2. The activation and baseline evaluations in `evals/` against live agents.
