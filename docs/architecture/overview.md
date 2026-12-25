# Architecture

notary has three layers.

1. Deterministic core (`skills/notary/scripts/notary_lib`): Python standard library only. Parses documents, indexes the repository, applies status rules, writes JSON and Markdown. No model calls.
2. Agent Skill (`skills/notary/SKILL.md` plus `references/`): tells an agent when to use notary, which command to run, how to read the ledger and how to report without overstating results.
3. Optional integration: a Claude Code plugin manifest (`.claude-plugin/marketplace.json`) and an installer script. Neither is required.

## Pipeline for `verify`

```
inputs (criteria, summary, plan, diff, test results, impact report, baseline)
  -> extract.py        claims and criteria with line numbers, types, references, modality
  -> repoindex.py      files via git ls-files or a safe walk; pyscan.py (ast) and jsscan.py (tokenizer)
                       symbols, tests, routes, imports, wiring, coverage
  -> diffparse.py      supplied diff (consistency checked) or hardened git diff
  -> scans.py          test integrity, CI configuration, false completion
  -> provenance.py     tests and test settings compared with the base, oldtests.py for deleted and softened tests
  -> artifacts.py      supplied test results: parse, cross-check with the repository, freshness
  -> dynamic.py        only when authorized: isolation, preflight, argv execution, parsing, flakiness
                       commands.py (accepted commands), testdata.py (files a test can read), runfiles.py (files a run loaded)
  -> ledger.py         linking, implementation location, related tests, status rules
                       reliance.py (other changed code a test decides with), setvalues.py and later.py (values the change set)
  -> failures.py       failures in the runs that no item mentions
  -> gate.py           advisory decision under a versioned policy
  -> report.py         envelope, Markdown
```

## Module boundaries

* `fsguard.py` is the only place that reads repository files. It canonicalizes paths, refuses symlinks and reparse points, skips credential stores and caps sizes.
* `proc.py` is the only subprocess wrapper (argv lists, no shell, no stdin, timeouts with process-tree kill, output caps, minimal environment).
* `gitio.py` wraps git with hardened options and reads configuration before trusting the worktree.
* `common.write_output` is the only writer (atomic, refuses to overwrite without `--overwrite`).
* `tools/security_lint.py` enforces these boundaries in CI.

## Data contracts

* Report schema `notary.report` 1.0.0 (`assets/schemas/report.schema.json`). The verify JSON is the ledger file.
* Manifest schema `notary.manifest` 1.0.0 (`assets/schemas/manifest.schema.json`).
* Policy format `notary.policy` (`assets/policies/default.json`).

Decision records are in `decisions/`.
