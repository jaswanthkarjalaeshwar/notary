# 2. `verify` needs criteria or a summary or a plan

Status: accepted

The original command design required `--criteria`. The most common real request is "did the agent really do what it said?" with only the agent's summary at hand. `verify` therefore accepts any of `--criteria`, `--summary` or `--plan`.

Consequences: without criteria notary still verifies claims. The default policy does not require criteria; a stricter policy can set `insufficient_evidence.require_criteria` to true.
