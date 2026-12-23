# Evaluation

| Layer | What | Where | Status |
|---|---|---|---|
| 1 Deterministic tests | parsing, rules, schemas, outputs, security boundaries | `tests/` | executed (see PROGRESS.md for counts) |
| 2 Activation | should and should not trigger | `evals/activation/` | query sets written; not executed against live agents |
| 3 Workflow | expected agent behaviour per scenario | `evals/workflow/scenarios.json` | not executed |
| 4 Adversarial | injection, forged evidence, hostile tests and config | `evals/adversarial/scenarios.json` | executed through the automated tests named in each scenario |
| 5 Baseline comparison | without skill, prompt only, full skill | `evals/baseline/` | not executed |
| 6 Cross-model | same ledger across models | `evals/cross-model/` | not executed |
| 7 Mutation | controlled defects must change verdicts | `evals/mutation/run_mutation.py` | executed by `tests/test_mutation_eval.py` |

Scenario coverage (all in `fixtures/scenarios.py`, exercised by `tests/test_scenarios.py`): fabricated summary, irrelevant passing tests, missing assertions, skipped tests, stale test output, tampered JUnit, flaky test, environment-specific failure, missing dependency, partial implementation, contradictory criteria, subjective criterion, external integration, deployment claim, adversarial instructions in test output, test reading outside the repository.

Review regressions (`tests/test_review_regressions.py`): every finding of the independent review in `docs/review/` has a test built from its reproduction, including tests that lie (assertion overrides, a fake transcript with an early exit, a conftest hook), mocks in `setUp`, weak assertions, static-only ready, subset runs, repository modification during a run, isolation hints, command shapes, preflight gaps, redaction shapes and edited ledgers.

Nothing in this repository claims results for layers that were not executed.
