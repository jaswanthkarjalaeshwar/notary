# Findings catalog

Findings are patterns with evidence, never accusations. A skipped test can be deliberate and a placeholder can be planned. Report them as "notary found X at Y (evidence Z)" and let the user judge intent. Severity reflects how much the pattern can hide a defect.

## test_integrity

| Kind | Severity | Meaning |
|---|---|---|
| no_assertions | medium | The test has no assert, assertion call or raises check. |
| weak_assertion | medium | Every assertion accepts almost any result: `assertIsNotNone`, `isinstance`, `callable`, `x in (True, False)`, `len(x) >= 0`, `toBeDefined`, `.not.toBeNull()`, `typeof` checks. |
| harness_tamper | high (medium for exit or runner-like text in non-test code) | Code or configuration that can make tests report success falsely: assignments to unittest or pytest machinery, outcome-changing pytest hooks, forced plugins (`addopts -p`), `pytest_plugins`, overrides of unittest internals or built-in assertions, exit calls in tests or at import time, text imitating runner output, startup hook files, jest result processors, objects whose comparison always reports a match, code that reaches into the loaded test framework through `sys.modules`. Runs with this in scope verify nothing. |
| trivial_assertion | medium (low if other assertions exist) | `assert True`, `x == x`, `assertEqual(1, 1)`, `expect(true).toBe(true)`. |
| skipped_test | medium | Unconditional skip: decorator, `skipif(True)`, `xit`, `.skip`, a skip call or a bare `return` as the first statement. Conditional skips (platform checks) are not reported. |
| focused_test | high | `.only`, `fit`, `fdescribe`: the rest of the suite stops running. |
| xfail_test, todo_test | low | Expected failures and `test.todo` placeholders. |
| early_return, disabled_assertion | high, medium | Assertions after a `return` or inside an always false condition never run. |
| commented_assertion | medium or low | Assertions commented out inside the test. |
| swallowed_assertion | high | An except or catch around assertions that never re-raises. |
| mocks_unit_under_test | high | The test calls a function that a patch replaced: patches from decorators, the test body, `setUp` and `setUpClass`, class decorators and pytest fixtures (including autouse and conftest fixtures) are collected (heuristic, medium confidence). |
| hardcoded_success | high | Everything the test checks is written down in the test file itself: no checked value comes from an import, a fixture, `setUp`, a base class or a helper that uses one. |
| assertion_changed | medium (low when the new value appears in the criteria) | A diff changed only the expected literal of an assertion. Check that a requirement change justifies it. |
| tests_removed | medium | The change deleted tests although what they tested still exists. Tests that moved, were renamed or tested a removed feature are left out. |
| tests_rewritten | medium | The change removed or altered checks, inputs, cases or expected values of tests that were there before. Python tests are compared function by function without layout and comments, other languages and test data line by line. Renamed functions and new values that the criteria name are left out. |
| older_findings | info | Weak spots that were there before the change, counted by kind. `scan-tests` lists them. |
| ci_hides_failures | high or medium | `continue-on-error`, `\|\| true`, `exit 0`, `--passWithNoTests`, ignored test paths, tox `ignore_outcome`. |

A test with any medium or higher test integrity finding, or a tamper pattern in its file, never verifies a claim.

`verify` with `--base` holds only the change against the change. A weak spot on lines that are the same in the base stays in the report with severity low and `before_change: true` in its details when an item is linked to that test; all others are counted in one `older_findings` entry. Two kinds of old code still count in full: code that acts on every test of a run (hooks that force outcomes, patches that run at import, startup files) and code that the changed files can use (patches, objects that equal everything).

## false_completion

| Kind | Severity | Meaning |
|---|---|---|
| missing_claimed_implementation | high | The item names a file or symbol that does not exist (complete scan). |
| claimed_placeholder | high | The item points at placeholder code. |
| placeholder | high in changed code, low when it was there before, medium without a diff | `pass`, `...`, docstring only, `raise NotImplementedError` (abstract methods, Protocols, overloads, `.pyi` stubs and overridden base methods are exempt), `throw new Error("not implemented")`, empty JS function bodies. |
| constant_return_stub | medium or low | A function named like logic (validate, charge, is_valid) returns a literal regardless of input. Caps the claim at partially_verified. |
| claim_not_in_diff | medium | New work is claimed but the located code did not change in the diff. |
| todo_in_changed_code | low | TODO or FIXME added in the diff. |
| empty_error_handler | medium in changed code, else low | `except: pass`, empty `catch {}`, `.catch(() => {})`. Optional imports are info. |
| unconnected_component | medium or low | An exported UI component nothing imports or renders. |
| missing_route | medium | Frontend `fetch` or `axios` calls a same origin path that no route in the repository serves. Routes built dynamically are not seen. |
| lorem_ipsum, mock_data | medium or low | Placeholder text or literal mock data in non-test code. |
| unsupported_deployment_claim | medium | A deployment is claimed without external evidence. |
| unverified_integration | low | A live third party integration cannot be observed locally. |

## evidence_integrity

| Kind | Severity | Meaning |
|---|---|---|
| artifact_inconsistent | high | Declared counts disagree with listed cases, or the status disagrees with failures. |
| artifact_unknown_tests | high | The artifact lists tests that do not exist in the repository. |
| artifact_contradicts_source | high | The artifact reports a pass for a test that is skipped in source. |
| artifact_stale | medium | Older than the last change to the relevant files, or references another commit. |
| artifact_timestamp_anomaly | medium | Timestamps in the future or later than the file itself. |
| diff_mismatch | high | A supplied diff adds lines that are not in the repository. The diff is not used. |
| execution_results_untrusted | high | A runner exited 0 without writing the structured results file notary requested. |
| repository_modified_during_execution | medium | Files under the repository changed while a verification command ran; the run verifies nothing. |
| file_not_in_git | medium | New code imports a file that git ignores, so a fresh copy of the repository does not work. |

## traceability

| Kind | Severity | Meaning |
|---|---|---|
| contradictory_criteria | medium | Two criteria conflict; an unresolved question asks which applies. |
| untraced_requirement | medium | No code could be linked to a criterion. |
| uncovered_change | medium | A source file changed in the diff but no claim or criterion covers it. |
| impacted_without_evidence | low | An impact report lists a file that no claim or criterion covers. |

## execution

Failures in the runs that no claim or criterion speaks about. What already makes a ledger entry fail is not repeated here.

| Kind | Severity | Meaning |
|---|---|---|
| tests_failed | high | Tests failed, and the change touches code or files they can use, or notary cannot rule that out: the base is unknown, a file was deleted, a file that is no Python or JavaScript changed, or the test starts programs. The gate says not_ready. |
| tests_failed | medium | Tests failed that notary finds no link to the change for, so they may have failed before, or tests that passed in another repetition. An exception in the gate. |
| results_missing | medium | A command could not run here (a missing package, a timeout), or it failed and notary could not read any results. The gate says insufficient_evidence. |
| command_failed | medium | A command failed although no test did (a coverage limit, for example), it names tests that do not exist, or tests without a link to the change could not run here. An exception in the gate. |

## Security events (not findings)

`untrusted_instruction_observed` (instruction-like text in inputs, ignored), `suspicious_test_behaviour`, `execution_blocked`, `execution_allowed` (names the basis and signals), `command_refused`, `repository_modified_during_execution`, `git_config_risky` (filter drivers are listed as not invoked: notary never runs git on working-tree content), `xml_doctype_rejected`, `diff_path_rejected`, `impact_path_rejected`, `ledger_inconsistent`, `ledger_unverified`, and skipped paths (`credential_or_env_file_skipped`, `symlink_or_reparse_point_not_followed`, `unsafe_path_rejected`).
