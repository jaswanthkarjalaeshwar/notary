# Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `python3` not found | On Windows use `python` or `py -3`. Python 3.10 or newer is required. |
| Exit 2, "refusing to analyse a home directory or filesystem root" | Point `--repo` at the project folder. `--allow-broad-root` exists but is rarely right. |
| Exit 2, "refusing to overwrite existing file" | Choose a new `--json-out` path or add `--overwrite`. |
| Exit 2, "invalid git revision" | `--base` accepts branch names, tags, SHAs and expressions like `HEAD~1`, not ranges (`a..b`) or values starting with `-`. |
| Exit 3, dynamic verification blocked | Read `dynamic.reasons`. Without an isolation signal the user must decide on `--accept-host-execution`. Preflight blocks list file and line; review them with the user. |
| `--command` refused | Commands run without a shell: no `&&`, pipes or redirects, no `bash -c`, no `python -c`. Use one `--command` per command and forward slashes in paths. |
| Implementation claims stay partially_verified | Nothing was executed, no related test references the symbol, the related test has integrity findings, or the link is heuristic. The `uncertainty` list names the reason. |
| "Tests pass" is untested | No command ran in this run and the supplied artifact was missing, stale or inconsistent (see `artifacts[].unusable_reasons`). |
| Per test outcomes missing | Use a verbose runner: `python -m pytest -v`, `python -m unittest -v`, `npx jest --json`. Exit status alone gives at most partially_verified. |
| `git_filter_driver_refused` | The repository configures a git filter driver that a worktree diff could run. Use `--base A --head B` (commit to commit) or, if the user trusts the repository, `--trust-repo-config`. |
| Status partial with parse errors | Files that fail to parse are listed under `coverage.unsupported`; absence checks become inconclusive (I1U instead of I1). |
| Status partial with budgets | Raise `--max-files`, `--max-file-bytes` or `--max-total-bytes`. |
| Diff not used ("does not match the repository") | The supplied diff adds lines that are not in the files. Regenerate it, or use `--base`. |
| Claims missing from the ledger | notary extracts bullets, numbered items, checklists, Given/When/Then scenarios, requirement sentences (MUST, SHOULD, ...) and prose sentences that describe work. Put each claim on its own bullet and name files and functions in backticks for exact matching. |
| Criteria never reach verified | Name the function in backticks in the criterion, reference the criterion id in the summary ("(AC-2)") or in the test name or docstring (`test_ac2_rejects_expired_token`). |

No git installed: notary still runs on plain directories (fingerprint from file hashes) but `--base` is unavailable.
