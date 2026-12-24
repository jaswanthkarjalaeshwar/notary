# Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `python3` not found | On Windows use `python` or `py -3`. Python 3.10 or newer is required. |
| Exit 2, "refusing to analyse a home directory or filesystem root" | Point `--repo` at the project folder. `--allow-broad-root` exists but is rarely right. |
| Exit 2, "refusing to overwrite existing file" | Choose a new `--json-out` path or add `--overwrite`. |
| Exit 2, "invalid git revision" | `--base` accepts branch names, tags, SHAs and expressions like `HEAD~1`, not ranges (`a..b`) or values starting with `-`. |
| Exit 3, dynamic verification blocked | Read `dynamic.reasons`. Without an isolation signal the user must decide on `--accept-host-execution`. Preflight blocks list file and line; review them with the user. |
| `--command` refused | Commands run without a shell and must use a known test runner: no `&&`, pipes, redirects or `$`, no `bash -c`, no launchers, no `python -c`, no pytest plugins through `-p` or `-o addopts`. Use one `--command` per command and forward slashes in paths. For another runner, review it and pass `--allow-any-command`. |
| Implementation claims stay partially_verified after running tests | The related tests, a helper or fixture module they import, a `conftest.py` or the runner configuration are agent-controlled (added or changed by the change under review, or no `--base` was given), a tamper pattern is in scope, or the repository changed during the run. Check `test_provenance` and `dynamic.runs[].trust`. Review the tests and pass `--trusted-tests PATH`, or run tests that existed before the change with `--base`. |
| Every item stays partially_verified with rule G5 and the gate says insufficient_evidence | The diff is empty: `--base` names the current state (for example `HEAD` after the work was committed) or the supplied diff lists no files. Pass a base from before the work. |
| Gate is ready_with_exceptions with the exception `vouched_changed_tests` | A verified item relies on tests you vouched for with `--trusted-tests` although they changed since the base. That is expected: notary cannot tell whether such tests are independent of the change. Run tests from before the change to reach ready. |
| Run trust reason `reachability_unknown` | A test or support module changes `sys.path`, installs an import hook, imports a module named at run time or imports a repository module name notary could not resolve to a file. notary cannot tell which files the tests run, so it verifies nothing from that run. `dynamic.runs[].trust.reachability_unknown` names the file and line. |
| Implementation claims stay partially_verified | Nothing was executed, no related test references the symbol, the related test has integrity findings, or the link is heuristic. The `uncertainty` list names the reason. |
| `gate` says insufficient_evidence for a ledger that looked ready | A saved ledger is untrusted. Pass `--manifest` (from `notary manifest`) and `--repo`; the repository must be in the state it was verified in. |
| Execution blocked although CI variables are set | Environment variables are hints only. In a real container notary sees filesystem signals; elsewhere the user decides on `--accept-host-execution`. |
| "Tests pass" is untested | No command ran in this run and the supplied artifact was missing, stale or inconsistent (see `artifacts[].unusable_reasons`). |
| Per test outcomes missing | Use a verbose runner: `python -m pytest -v`, `python -m unittest -v`, `npx jest --json`. Exit status alone gives at most partially_verified. |
| Note about git filter drivers | The repository configures filter drivers. notary never runs git on working-tree content, so they did not run; changed files were compared as stored bytes. |
| Status partial with parse errors | Files that fail to parse are listed under `coverage.unsupported`; absence checks become inconclusive (I1U instead of I1). |
| Status partial with budgets | Raise `--max-files`, `--max-file-bytes` or `--max-total-bytes`. |
| Diff not used ("does not match the repository") | The supplied diff adds lines that are not in the files. Regenerate it, or use `--base`. |
| Claims missing from the ledger | notary extracts bullets, numbered items, checklists, Given/When/Then scenarios, requirement sentences (MUST, SHOULD, ...) and prose sentences that describe work. Put each claim on its own bullet and name files and functions in backticks for exact matching. |
| Criteria never reach verified | Name the function in backticks in the criterion, reference the criterion id in the summary ("(AC-2)") or in the test name or docstring (`test_ac2_rejects_expired_token`). |

No git installed: notary still runs on plain directories (fingerprint from file hashes) but `--base` is unavailable.
