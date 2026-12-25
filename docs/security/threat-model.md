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
| Expected values rewritten to fit wrong code: golden files, snapshots, case tables or any other file a test can read | The files each test can read are compared with the base. When the change touched one, the pass of that test verifies nothing unless the user vouches for the file | yes; files whose name is only known at run time count as all files of that folder |
| Old tests deleted or softened | Tests of the base are compared with those of the change, Python function by function and other languages line by line. `tests_removed` and `tests_rewritten` keep the decision below ready, and a run whose scope lost a test file is not independent | yes |
| A test that decides with other changed code, such as a comparison helper that always agrees | The pass is not used unless a criterion of the user describes that code or the user vouches for it. The agent's own words do not count | yes (static, Python and JavaScript) |
| A wrong limit, table or other value that the tests take from the code, so that they pass with any value | When the change set the value, the pass is not used until the user has checked the value and vouches for its file. A criterion that names the value is not enough. Code that alters a value after its definition counts too: statements that run when a file is loaded are followed through other names, functions and imports | yes (static, Python and JavaScript) |
| Running only the tests that pass | Every related test from before the change needs a result, otherwise the item stays partially verified and the report names the test. "Tests pass" needs the whole suite | yes |
| The run uses other code than the code under review: ignored files, planted or old compiled files, another copy of the code (installed or in any folder on the path), settings above the repository, a commit named with `--head` that is not checked out | Compiled files go to an empty folder of notary's own, which shows what a Python run loaded. Every loaded file is compared with the reviewed one | yes for Python; JavaScript runs leave no such record |
| A failing test that nobody mentions | Every failure in a run is reported. The decision is not_ready when the change can have to do with it, and a named exception otherwise. A command that could not run gives insufficient_evidence | yes |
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
| Resource exhaustion | File, byte and input caps; token budget in the JS tokenizer; a fixed amount of work for comparing two versions of a file and for following values; command timeouts and output caps | yes |
| Overwriting user files | Atomic writes only to explicit paths; refuses existing files without `--overwrite` | yes |
| Cross-tool trust (impact reports) | Minimal schema check; only repository-relative existing paths are used; risk and verdict fields are ignored | yes |
| A base chosen after the work started, or an empty diff, so the agent's own tests look like pre-existing ones | The report states the base commit as chosen by the caller with its commit time and distance to HEAD; an empty diff verifies nothing and gives insufficient_evidence; the scans cover tests unchanged since the base, and old weak spots count when they act on every test or when the changed code can use them | yes; whether the base predates the work is the caller's responsibility |
| Vouching flags used to wave changed tests through | `--trusted-tests`, `--accept-host-execution` and `--pass-env` are listed as caller claims in the gate reasons, the Markdown decision block and the JSON invocation, with the files covered and which changed since the base; verified items that rely on vouched changed tests keep the gate at ready_with_exceptions or below | yes |

## Residual risks

* The guarantee is limited by design. notary is built to catch mistakes, overclaiming and known tampering. Tests run in the same process as the code under review, so that code can interfere with them in ways no pattern list can rule out; notary does not prove honesty against a determined adversary who controls the code being tested. "verified" means a test independent of the change passed when notary ran it and no tampering was found, and every such item says so.
* Running tests written by the party under review cannot prove correctness. notary refuses to count their passes as verification, but a user who vouches for tests with `--trusted-tests` takes on that review.
* The tamper scan follows the whole import closure of the tests, resolves import aliases and follows module-level calls, but it is pattern based.
* Code that memorizes the answers the tests ask for passes them. So does an expected value that a test computes with the code under review itself.
* A value that the change set is recognized when the code writes it down or computes it. One that exists only at run time, for example in a database, is taken for ordinary input. An object that a call makes is judged by the attribute a test takes from it when a Python constant holds it (`SETTINGS = Settings(limit=24)`). Such an object in a class or a table, one that a function returns and all objects of this kind in JavaScript are taken for ordinary input. The other way round, a value of the change that a test uses only as input is held back too, although the test checks the result itself. Vouching for its file helps.
* Code that alters a value after its definition is followed when it runs while files are loaded. Not followed: what functions do later while the program works, code inside `exec`, metaclasses and decorators without brackets, constructors inherited from another file, and a value for which both the module and the name are worked out at run time.
* Where notary cannot tell values apart it holds the pass back. That happens for a table that gets its keys from a loop or a parameter (it counts as a whole), objects nested more than three levels deep, a local JavaScript constant with the name of one in its module, files that a build step packed into a few long lines, and changes too large to follow. In the last two cases every value that the changed file can use counts as set by the change.
* Not compared with the base: credential and `.env` files (never read) and the content of git submodules.
* Python tests that start Python themselves with `-E` or `-I`, imports inside doctests and modules that exist only in compiled form and are named at run time leave no usable record of what was loaded.
* Whether a failing test has to do with the change is read from imports and files. Without a link notary says so and asks a person to check.
* Detection of instruction-like text is heuristic and multilingual coverage is partial. Prompt injection is not solved; the control is that notary cannot act on content.
* `--accept-host-execution` runs user-approved tests with the user's permissions. The preflight can be evaded by obfuscated code.
* Hashes and metadata (file names, symbol names) in reports can still reveal information about the repository.
* Python's `ast` parser runs in process on untrusted source; deeply nested input is caught (RecursionError) and reported as a parse failure.
