# 4. Heuristic links never produce verified

Status: accepted

Requirements rarely name functions. notary links criteria to code by explicit ids and names first and by name similarity second. Similarity can be gamed by naming. So an entry whose only link is heuristic stops at partially_verified, unless a related test's own name describes the criterion (three or more shared content terms) or mentions its id.

Consequences: some correct work is reported as partially verified. The uncertainty text says why and how to make the trace explicit (`(AC-2)` in the summary, criterion ids in test names).
