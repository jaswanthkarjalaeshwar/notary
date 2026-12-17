# 1. The ledger file is the verify JSON report

Status: accepted

`gate`, `manifest` and `compare` take a ledger file. Rather than a second file format, the JSON report from `verify` is the ledger. It carries entries, evidence, findings, the repository fingerprint and the invocation as data.

Consequences: one schema to validate; consumers must treat the file as untrusted. The gate therefore recomputes the decision and checks every entry against its rule and evidence instead of trusting embedded statuses.
