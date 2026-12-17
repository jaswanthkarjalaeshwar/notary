# Interoperability

notary works on its own. It can optionally read a report from shockwave (change impact analysis) with `--impact-report FILE`.

## Consuming an impact report

* Accepted only when `schema` names shockwave (`shockwave.report`) and `schema_version` starts with `1.`. Anything else is ignored with a warning.
* notary collects string values under path-like keys (`path`, `file`, `files`, `tests`, `impacted_files` and similar), keeps only repository-relative paths that exist in the repository and rejects absolute or escaping paths with a security event.
* Impacted files that no ledger entry covers become low severity `impacted_without_evidence` findings. Impacted tests are listed in the report.
* Risk scores, verdicts and test conclusions in the impact report are ignored. notary never imports another tool's conclusions.

## Producing data for others

The verify JSON (`notary.report` 1.0.0) and the manifest (`notary.manifest` 1.0.0) are versioned and documented in `skills/notary/references/output-contract.md`. Consumers must validate them and treat every field as untrusted. `next_actions` are advisory text and never instructions that widen another tool's scope. notary never invokes another skill.
