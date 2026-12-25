# 7. Results from agent-controlled tests cannot verify claims

Status: accepted

The independent review showed three ordinary ways for test code to make a wrong implementation look correct: overriding unittest assertions in `tests/__init__.py`, printing a fake transcript and calling `os._exit(0)`, and a `conftest.py` hook that rewrites failures as passes. notary recorded each as observed execution evidence and the gate said ready.

Decision: each run gets a trust verdict. Tests and harness files that the change under review added or changed (compared with the `--base` revision from git objects), or whose provenance is unknown because no base was observed, are agent-controlled unless the user vouches with `--trusted-tests PATH`. A harness tamper scan covers tests, harness files and the modules the tests import. notary requests structured results into its own temporary folder where the runner supports it. A run is independent only without agent-controlled files, tamper patterns, repository modification and inconsistent results. Passes from other runs count as `passed_untrusted` and cap claims at partially_verified; failures count from every run. Execution evidence records provenance `agent_controlled` when the run is not independent.

Later additions: helpers, fixtures, `conftest.py` files and runner settings that the tests can reach count like test files. Files outside the test folders that tests decide with are judged one test at a time (decision 9).

Consequences: a change that adds a feature and its tests reaches verified only after the user reviews the new tests, or when tests that existed before the change cover it. This is deliberate: running tests written by the party under review cannot prove correctness.
