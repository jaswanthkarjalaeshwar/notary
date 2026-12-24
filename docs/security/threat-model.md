# Threat model

## Assets

* The user's machine and credentials (SSH keys, cloud credentials, tokens in the environment).
* The integrity of the verdict: a wrong "verified" or "ready" could ship broken work.
* The analysed repository (must not be modified by analysis).
* Privacy of repository content (no uploads).

## Actors and trust levels

From most to least trusted: host agent policy and the user's approvals, the installed notary code, the user's explicit command-line arguments, validated policy files, then untrusted data: repositories, agent summaries and plans, diffs, test output, earlier reports and impact reports from other tools, and finally inferred conclusions (including the calling model's interpretation).

The implementation agent is assumed to be possibly wrong and possibly adversarial: it may fabricate claims, supply stale or edited test output, plant instructions in output, or write tests that pass without testing anything.

## Threats and controls

| Threat | Control | Enforced in code |
|---|---|---|
| Fabricated completion claims | Claims are agent_assertion evidence that never counts; statuses come from repository facts and rules | yes |
| Hollow tests (no, trivial or weak assertions, skips, self-mocks including setUp and fixture patches, hardcoded values) | Test integrity scan; such tests never qualify for verified | yes (pattern based) |
| Tests that lie: assertion overrides, outcome-changing pytest hooks, fake runner transcripts with early exits, plugins forced through configuration | Test provenance (tests, the helper, fixture and `conftest.py` files they can reach and harness or runner configuration files added or changed by the change under review, or of unknown provenance, cannot verify claims unless the user vouches with `--trusted-tests`; a run whose reach cannot be determined verifies nothing), harness tamper scan of tests, harness and imported modules, notary-requested structured results, consistency checks, modification detection | provenance and checks enforced; tamper detection pattern based |
| Stale or edited test output | Count consistency, unknown tests, source contradictions, freshness and commit checks; artifacts can at most partially verify | yes (freshness is "not detectably stale") |
| Forged ledgers fed to `gate` | Rule and status consistency, cited evidence must exist, execution rules need observed execution evidence | yes |
| Prompt injection in summaries, diffs, test output, reports, code comments | No code path reads free text to decide a status or an action; detection reports `untrusted_instruction_observed`; excerpts are sanitized and labelled untrusted | structural control enforced; detection heuristic; the calling model must still follow SKILL.md |
| Running hostile test code | Off by default; needs `--allow-exec`, explicit argv commands for known test runners without a shell, a filesystem isolation signal or the user's `--accept-host-execution`, and a preflight scan of the tests and the modules they import; minimal environment; timeouts; output caps; modification detection | yes, but the preflight is pattern based; environment variables never authorize execution |
| Shell or argument injection through commands | shlex argv parsing; shells, launchers, metacharacters, inline code in any flag form, stdin scripts and paths outside the repository refused; unknown runners need `--allow-any-command`; batch file metacharacters refused on Windows | yes |
| Git configured to run code (hooks, fsmonitor, pager, external diff, textconv, filter drivers under any name or attributes source) | No git command reads working-tree content: comparisons use tree and index listings, raw blobs and files read through the path guard; `-c` overrides, empty hooks path and config preflight as defence in depth | yes (structural) |
| Forged or stale ledgers given to `gate` | Consistency checks per rule, and a decision only after the manifest and the repository fingerprint confirm the ledger | yes |
| Path traversal and symlink escape | Canonical containment checks, symlinks and reparse points not followed, unsafe diff and impact paths rejected | yes |
| Credential exposure | Credential stores and `.env` files skipped; excerpts redact common secret formats; secrets in the parent environment are not passed to commands | yes (redaction is pattern based) |
| Hostile XML | DOCTYPE and ENTITY declarations rejected before parsing; size caps | yes |
| Resource exhaustion | File, byte and input caps; token budget in the JS tokenizer; command timeouts and output caps | yes |
| Overwriting user files | Atomic writes only to explicit paths; refuses existing files without `--overwrite` | yes |
| Cross-tool trust (impact reports) | Minimal schema check; only repository-relative existing paths are used; risk and verdict fields are ignored | yes |
| A base chosen after the work started, or an empty diff, so the agent's own tests look like pre-existing ones | The report states the base commit as chosen by the caller with its commit time and distance to HEAD; an empty diff verifies nothing and gives insufficient_evidence; the tamper and weakness scans cover tests unchanged since the base | yes; whether the base predates the work is the caller's responsibility |
| Vouching flags used to wave changed tests through | `--trusted-tests` and `--accept-host-execution` are listed as caller claims in the gate reasons, the Markdown decision block and the JSON invocation, with the files covered and which changed since the base; verified items that rely on vouched changed tests keep the gate at ready_with_exceptions or below | yes |

## Residual risks

* The guarantee is limited by design. notary is built to catch mistakes, overclaiming and known tampering. Tests run in the same process as the code under review, so that code can interfere with them in ways no pattern list can rule out; notary does not prove honesty against a determined adversary who controls the code being tested. "verified" means a test independent of the change passed when notary ran it and no tampering was found, and every such item says so.
* Running tests written by the party under review cannot prove correctness. notary refuses to count their passes as verification, but a user who vouches for tests with `--trusted-tests` takes on that review.
* The tamper scan follows the whole import closure of the tests, resolves import aliases and follows module-level calls, but it is pattern based.

* Detection of instruction-like text is heuristic and multilingual coverage is partial. Prompt injection is not solved; the control is that notary cannot act on content.
* `--accept-host-execution` runs user-approved tests with the user's permissions. The preflight can be evaded by obfuscated code.
* Hashes and metadata (file names, symbol names) in reports can still reveal information about the repository.
* Python's `ast` parser runs in process on untrusted source; deeply nested input is caught (RecursionError) and reported as a parse failure.
