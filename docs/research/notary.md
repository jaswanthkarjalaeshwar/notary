# Research: verifying agent-generated work

Scope: tools and practices that check whether code changes do what someone claims. Written from public documentation and repositories known to the maintainer at the time of writing. Licenses are listed as known and were not re-checked for this document. Check each project before reusing anything. notary copies no code from these projects.

## Existing alternatives

| Project | What it does well | Gap that notary addresses | License (check before reuse) |
|---|---|---|---|
| `verification-before-completion` skill in obra/superpowers | Strong instruction: run the verification command and read its output before claiming success. Cheap and agent-agnostic. | Instructions only. Nothing deterministic records what was checked, so a weak model can still assert success. No ledger, no evidence ids, no tamper checks. | MIT |
| Test smell detectors (tsDetect for Java, PyNose for Python, academic catalogues of smells such as Empty Test or Assertion Roulette) | Mature catalogues of test anti-patterns with research backing. | Not tied to a claim or a requirement; no notion of "does this test support that claim"; mostly not packaged for agents. | varies (research artifacts) |
| Mutation testing (mutmut for Python, Stryker for JavaScript and TypeScript, Cosmic Ray) | The strongest automated signal that tests actually detect defects. | Slow, needs execution of the full suite many times, needs installation into the project. notary deliberately does not run mutants against user code; it uses mutation only to evaluate itself. | mutmut BSD-3-Clause; Stryker Apache-2.0 |
| AI code review services and bots (hosted PR reviewers, IDE review features) | Broad semantic review, good at style and obvious bugs. | Model judgment with no fixed rules, results vary run to run, little provenance, often send code to a hosted service. They review code, they do not audit an agent's claims against requirements. | mostly commercial |
| SWE-bench style harnesses | Gold standard for "did the patch fix the issue": run hidden tests in containers and compare outcomes. | Built for benchmarks with known gold tests and prebuilt environments, not for arbitrary repositories and free-text claims. | SWE-bench MIT |
| CI test reports (JUnit consumers, coverage gates) | Reliable when CI itself produced them. | Accept whatever report they are given. No freshness or consistency checks against the repository, no link to claims. | varies |

## Differentiation

* Claims and requirements are first-class inputs. Each becomes a ledger entry with a deterministic status, a named rule and evidence ids.
* An agent's statement is never evidence. Supplied test output is agent-supplied evidence that can at most partially verify, and only when fresh and consistent.
* Test relevance is checked: a passing test counts only if it references the claimed code and has meaningful assertions.
* Static by default. Execution needs explicit authorization, explicit commands, an isolation decision and a preflight scan.
* Everything is reproducible: deterministic ids, hashes, a manifest and a regression comparison between ledgers.
* Standard library only and works without a model, so a small local model and a frontier model get the same ledger.

## Deliberately not built

* No hosted service, dashboard or telemetry.
* No automatic dependency installation, no container orchestration and no mutation testing of user code.
* No language-model calls inside the tool. Semantic interpretation belongs to the calling agent and is labelled as inference.
* No deployment or approval actions. The gate is advisory.
* No coverage measurement: coverage shows what ran, not what was asserted.

## References for implementation

* Agent Skills specification and its reference validator (frontmatter rules mirrored by `tools/validate_skill.py`).
* JUnit XML conventions as produced by pytest, Maven Surefire and jest-junit; jest and vitest JSON reporters; TAP version 13.
* OWASP cheat sheets on OS command injection, prompt injection and AI agent security (argv-only subprocesses, `--` before operands, strict ref validation, treating content as data).
