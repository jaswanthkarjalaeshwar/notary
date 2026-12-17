# Baseline comparison harness (NOT EXECUTED)

Goal: compare (A) an agent without the skill, (B) the agent with only the SKILL.md text and no scripts, and (C) the agent with the full skill, on the scenarios in `fixtures/scenarios.py`.

Procedure:

1. Materialize each scenario with `python fixtures/build.py <scenario> <dir>`.
2. Give each configuration the same request (from `evals/workflow/scenarios.json`) and the same files.
3. Score: correct status per claim (against the expectations in `tests/test_scenarios.py`), unsupported claims of success, false failures, evidence cited, tokens and wall time.

Status: not executed. No result in this repository claims an improvement from the skill.
