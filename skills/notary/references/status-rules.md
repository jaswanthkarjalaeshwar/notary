# Status rules

Every ledger entry carries `status`, `rule` and `status_reason`. Rules are applied in the order below; the first that matches decides. Free text in inputs never changes a status: rules read only structured facts (symbols found, diff ranges, parsed test outcomes, finding kinds).

## Evidence hierarchy

Each evidence item records its `kind` and `provenance`: observed (notary observed it and nothing the party under review controls produced it), agent_controlled (notary ran it, but tests or harness files written or changed by that party produced the outcome), agent_supplied, user_supplied. Strongest first, although the right kind depends on the claim:

1. runtime_observation: behaviour observed in a running system (notary does not collect these today).
2. independent_test_execution: a command notary ran in this run, with exit code and parsed results. Only runs with provenance observed can verify anything (see "Independent runs").
3. reproduced_failure: a failure notary reproduced (planned; not collected today).
4. static_implementation: files, symbols, bodies, wiring and diff ranges read by notary.
5. existing_test_artifact: test output supplied by someone else (agent_supplied).
6. documentation: documentation files read by notary.
7. agent_assertion: the agent's own claim. Recorded for traceability, never counted.
8. user_assertion: the user's requirement statement. Recorded, never counted as proof of delivery.

## General rules (all items)

| Rule | Status | When |
|---|---|---|
| G1 | not_applicable | The item is unchecked, under a heading such as "Next steps", or says the work was not done. |
| G2 | not_applicable | The criterion is marked N/A or out of scope. |
| G3 | blocked (requires_human_judgment) | Subjective wording with no measurable threshold ("intuitive", "fast" without a number). |
| G4 | blocked (contradictory_criteria) | The criterion conflicts with another (opposite requirement words over the same terms, or incompatible numeric bounds). |
| G5 | partially_verified (nothing_under_review) | Applied after the other rules: an item that would be verified when the diff is empty (`--base` names the current state, or the supplied diff lists no files). Nothing is under review, so no evidence can be independent of the change. |

## Implementation claims (implemented, fixed, refactored, other) and criteria

| Rule | Status | When |
|---|---|---|
| I1 | failed | A file or symbol the item names explicitly (in backticks or as `name()`) does not exist, and the scan was complete. |
| I1U | untested | Same, but the scan was incomplete (budget hit or unparsed files), so absence is not conclusive. |
| I2 | failed | An explicitly named symbol has a placeholder body (`pass`, `...`, docstring only, `raise NotImplementedError`, `throw new Error("not implemented")`), or every located implementation is a placeholder. |
| I3 | untested | No implementation could be located. |
| I4 | failed | A related test executed in this run failed (not flaky, not an environment problem). Failures count from every run, independent or not. |
| I5 | blocked | A related test could not run here: missing dependency, environment specific error, timeout or missing executable. |
| I6 | verified | Implementation found, not a placeholder, not a constant-return stub, traced explicitly, and at least one related test with meaningful assertions and no medium or higher integrity finding passed in an independent run that notary executed, without relying on other code or data that the change touched. Every related test from before the change (or vouched for) has a result. |
| I7 | partially_verified | Implementation found statically, but I6 is not fully met. The uncertainty list says which condition is missing. |

A requirement can inherit code from a similar claim in the agent's summary only when that claim's own references exist, and a merely similar sentence passes on only a definition that was really found, never just a file name. The agent's words are not evidence.

Explicit trace (needed for I6): the item names the file or symbol, or a criterion is linked to a claim by its id (for example "(AC-2)"), or a related test mentions the criterion id in its name, docstring or comments, or the related test's own name shares at least three content terms with the criterion. Links found only by name similarity are heuristic and cap the status at partially_verified.

## Independent runs

What a verified status guarantees: a test independent of the change passed when notary ran it, and no tampering was found. notary is built to catch mistakes, overclaiming and known tampering. Tests run in the same process as the code under review, so no pattern list can rule out deliberate tampering by a determined adversary who controls that code; every item verified this way carries that note in its uncertainty.

A run's results can verify claims only when all of these hold. Otherwise its passes count as `passed_untrusted` and cap claims at partially_verified; its failures still count.

* No test file of the run, no test support file the tests can reach and no harness file is agent-controlled, and the change deleted no test file from the run's scope. The files of a run are the ones its command names, the ones the run loaded and the ones it reported results for. Test support files are the files of the tests' whole import closure that are test code: modules in test folders (helpers, fixtures), plugins that a setting names and `conftest.py` at any level. The closure includes the `__init__.py` of every package on the way. Harness files are `conftest.py`, test `__init__.py`, `pytest.ini`, `pytest.toml`, `.pytest.ini`, `.pytest.toml`, `tox.ini`, `setup.cfg`, `pyproject.toml`, `noxfile.py`, `sitecustomize.py`, `.pth` files, `package.json` and jest, vitest, vite, playwright, cypress or ava configuration and workspace files. A file is agent-controlled when it was added or changed relative to the `--base` revision (compared from git objects by notary) or when no base was observed, unless the user vouched for it with `--trusted-tests PATH`. For the shared files `pyproject.toml`, `setup.cfg`, `tox.ini` and `package.json` only the sections a test runner reads are compared (pytest, coverage and tox sections; test scripts and jest, vitest, mocha or ava keys), so a dependency change alone leaves the run independent.
* notary could determine every file the tests can reach. Changes to the import path (`sys.path`, `site.addsitedir`, import hooks), imports named at run time and imports of a repository module name that cannot be resolved to a file make the run untrusted with the reason `reachability_unknown`.
* No tamper pattern is in scope: assignments to unittest or pytest machinery (also through import aliases and simple assignments), outcome-changing pytest hooks or forced plugins, overrides of unittest internals or built-in assertions, exit calls and closed or redirected standard streams in tests or reachable at import time (also through functions called at module level), text that imitates runner output (also assembled from pieces), startup hook files, and repository modules that shadow the standard library or the test framework on the test run's import path. The scope is the whole import closure of the tests, and a high tamper finding anywhere in the repository makes every run untrusted.
* What ran is what is under review. A run is not independent when it loaded code notary did not check, a module that git ignores in place of the reviewed one, another copy of the code that differs from the repository (an installed one, or one from any folder on the path), files that differ from the commit named with `--head`, or pytest settings from above the repository. When such other code makes a test fail, the item is blocked (`other_code_tested`), because the failure says nothing about the reviewed code either.
* The repository did not change while the run executed.
* The results are consistent (the structured file and the console agree on whether tests failed, and neither contradicts itself), and a runner that was asked for a structured results file wrote one.

What the project had before the change is its own setup. An old hook, an old plugin list or an old patch that nobody calls does not count against a run. It does count when it acts on every test of the run or when the changed code can use it.

## What else a test relies on

A pass can come from an independent run and still say nothing about the item, because the test decides with the help of something else that the change touched. Such a pass is not used.

* Data: the test can read a file that the change added, changed or deleted, such as a golden file, a snapshot or a folder of cases. notary works out from the test sources which files a test can read; a part of a path that is only known at run time matches more files, never fewer. The outcome is `passed_untrusted`.
* Code outside the test folders: a function that compares, a function or constant that gives the expected value, or a helper that asserts. It counts when the change touched it, or something it calls, and no criterion names it. Code that only prepares the input of the function under test does not count. The outcome is `passed_with_changed_code` and the uncertainty names the function. Add a criterion about that code, or review it and vouch for it with `--trusted-tests PATH`. What the agent's summary says about it does not help. T1 applies the same rule to functions with assertions that tests call.
* Values: a constant, a table, a class attribute, a function that returns a fixed value or one that reads a data file. When the change set such a value and the test takes it from the code (`expired(LIMIT + 1)`), the test passes with any value, so its pass is not used. The same holds when the definition stays as it was and changed code alters the value while files are loaded: `HOURS["day"] = 48` in a loop, under another name, in a function that is given the table or in another file. The report names the line that does it, and its file is the one to vouch for. A criterion that names the value does not change that. The test has to hold the expected value itself, or the user checks the value and vouches for its file with `--trusted-tests PATH`. A changed comment or description does not count, and neither does an object that the code sets up, such as an application or an empty list. What a test takes from an object does count: after `SETTINGS = Settings(limit=48)` that is `SETTINGS.limit`, and passing `SETTINGS` on or calling its methods is not affected. Tables and enumerations are compared entry by entry: a test that names its entries (`HOURS["day"]`, `Status.PAID`) and uses only those that are what they were before the change keeps its weight, unless the item is about the table itself.

Tests that a command leaves out are named. When a related test from before the change has no result in any run, the item stays partially_verified, so that nobody gets to verified by choosing the tests that pass. Tests that the project's own settings leave out do not count, and neither do tests that the change wrote. Run those in a command of their own.

Related test: a test that references the symbol and imports its module (directly, through one intermediate module, or the name is unique in the repository). A test that only imports the claimed file is weakly related and never verifies a claim. A passing test proves only what it asserts.

## Tests pass

| Rule | Status | When |
|---|---|---|
| T1 | verified | An independent run of the full suite (no paths, node ids or filters) reported a pass for every test notary discovered statically, with no failures, skips or flaky tests. A test that was always skipped before the change is mentioned and does not count. Duplicate commands run once. |
| T2 | failed | Tests failed when executed here, or a usable supplied artifact itself reports failures. |
| T3 | partially_verified | Passed with caveats (subset, skips, flaky), exit status only, or only a fresh and consistent supplied artifact reports a pass. |
| T4 | untested | Nothing executed here and supplied artifacts are missing, stale, inconsistent or unrecognized. |
| T5 | blocked | Execution was requested but blocked (isolation, preflight, refused command, missing executable, timeout, missing dependency, environment), or the command stopped before any test. |

A supplied artifact is usable only when its counts agree with its listed cases, every listed test exists in the repository, no test it reports as passed is skipped in source, it is not older than the last change to the relevant files, it does not reference a different commit than HEAD, and its timestamps are plausible. Freshness can only be "not detectably stale": file times and embedded timestamps are under the producer's control.

## Other claim types

| Rule | Status | When |
|---|---|---|
| A1 | failed | Tests added: a named test file or test does not exist. |
| A2 | verified | Tests added: the tests exist, changed in the diff, contain meaningful assertions and have no integrity findings. |
| A3 | partially_verified | Tests added: they exist, but no diff, unchanged in the diff, integrity findings, or they fail when executed. |
| A4 | untested | Tests added: no tests could be linked. |
| D1 | failed | Documented: a named documentation file does not exist. |
| D2 | verified | Documented: the file exists, changed in the diff and mentions the claimed subject. |
| D3 | partially_verified | Documented: exists, but unchanged, no diff, or does not mention the subject. |
| D4 | untested | Documented: no documentation file could be linked. |
| R1 | failed | Removed: the named file or symbol still exists. |
| R2 | verified | Removed: absent from every listed file (tracked files in any folder, and files too large to index searched as text). |
| R3 | untested | Removed: nothing specific to check, or some file could not be checked. |
| P1 | blocked (external_evidence_required) | Deployed: deployment cannot be observed locally. Deployment config files are recorded but are not a deployment. |
| N1 | failed | Integrated: the named integration code is missing or a placeholder. |
| N2 | blocked (live_third_party_unverifiable) | Integrated: local code exists, live third party behaviour cannot be observed. |
| F1 | blocked (requires_measurement) | Performance: needs a benchmark against a recorded baseline. |

## Claim types

Claim types come from deterministic keyword rules, checked in this order: tests_pass, deployed, tests_added, fixed, removed, integrated, performance, documented, refactored, implemented, other. Compound sentences ("implemented X and added tests") are split into separate claims. When a type looks wrong, say so in your report as an inference; the ledger keeps the deterministic type.
