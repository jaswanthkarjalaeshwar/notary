# 8. Ready needs independent execution and a confirmed ledger

Status: accepted

The review showed the gate saying ready with no execution at all (tests added and documentation verified statically) and accepting a hand-edited ledger whose failed entries were relabelled not applicable.

Decision: when behavioural items exist, ready and ready_with_exceptions need at least one item verified by an independent run (I6 or T1); static verifications of behavioural items do not count toward the verified share. Entries using G1 or G2 must match their own fields. `gate` on a saved ledger decides only after `--manifest` and `--repo` confirm the ledger hash, the input hashes and the repository fingerprint; otherwise the decision is insufficient_evidence and the ledger's own decision is reported as `unverified_decision`.

Consequences: static-only verification never reaches ready for a change in behaviour, and moving a ledger to a changed repository invalidates it.
