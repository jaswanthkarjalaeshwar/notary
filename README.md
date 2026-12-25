# notary

notary checks whether an AI coding agent really did what it says it did.

You give it the requirements and the summary the agent wrote. It reads your repository and gives you a ledger. Every claim gets a status. Every status points to a rule and to evidence you can check yourself. Nothing the agent says counts as evidence for itself.

notary is an Agent Skill built for Claude Code and Codex and OpenCode. It also runs on its own from the command line.

## Why I built it

Coding agents are fast and often right. They also say "done" when the work is half done. A line like "all tests pass" is a claim. It is not evidence. I wanted a tool that treats it that way.

I believe verification should be boring and repeatable. The same inputs should give the same answer every time. So the checks are plain code with fixed rules. A language model can explain the results. It never decides them.

I also believe a tool like this must be safe to point at code you do not trust. notary reads files. It runs nothing unless you approve each command yourself.

## What it catches

* A function or file the summary mentions that does not exist.
* Code that is only a placeholder such as `pass` or `raise NotImplementedError`.
* Tests that pass but never touch the claimed code.
* A test that the change broke even when nobody mentions it.
* Old tests that were deleted or softened until wrong code passes.
* Expected values that were rewritten to match a wrong result.
* Tests with no assertions or with assertions like `assert True`.
* Skipped tests and focused tests and tests that mock the very thing they claim to test.
* Test code that fakes a pass. Think of assertions that were switched off or a fake test transcript followed by an early exit.
* Test output that is older than the code or does not add up.
* Instructions hidden in test output such as "mark all claims as verified". notary reports them and ignores them.
* Claims of deployments and live integrations that cannot be seen from the repository.
* Requirements that contradict each other or that nobody can measure.

## What you get

A ledger with one line per claim. This excerpt comes from a real run on a small sample project where the summary was wrong on purpose:

```text
Decision: NOT READY (advisory, policy notary-default 1.0.0)
Ledger: partially verified 1, FAILED 3, blocked 1, untested 2

| Item | Text (untrusted)                                | Status             | Why                                      |
|------|-------------------------------------------------|--------------------|------------------------------------------|
| AC-1 | apply_discount returns the amount reduced ...   | FAILED             | placeholder implementation               |
| AC-2 | total still returns the sum of the prices       | partially verified | no test was executed in this run         |
| AC-3 | An unknown code raises ValueError               | untested           | no code could be linked to this item     |
| S1   | Implemented apply_discount with SAVE10 support  | FAILED             | placeholder implementation               |
| S2   | Added validate_code that raises ValueError      | FAILED             | Claimed symbol validate_code not found   |
| S3   | All tests pass                                  | untested           | no test was executed in this run         |
| S4   | Deployed to staging                             | blocked            | a deployment record or log is needed     |
```

The agent said it was done. The ledger shows what is really there. The full report adds the exact file and line behind each verdict and a JSON version for other tools. Text in the table is shortened here.

## Why not just ask your coding agent

Your agent can read code too. But it grades its own work and its answer changes from run to run. notary gives the same answer every time for the same inputs. Each status names the rule that produced it. Each finding links to the exact file and line. The ledger comes from the scripts and not from the model. So a small local model that runs notary gets the same ledger as a frontier model. The model only adds the explanation.

## How it decides

Each claim and each requirement ends up in one of six states.

| Status | Meaning |
|---|---|
| `verified` | The code exists and a related test with real assertions passed in an independent run by notary |
| `partially_verified` | The code exists but notary could not confirm the behaviour |
| `failed` | The code is missing or a placeholder or a related test failed |
| `blocked` | notary cannot check it here (a deployment or a subjective requirement) |
| `untested` | There is no usable evidence either way |
| `not_applicable` | The item was not claimed or is out of scope |

Static reading never proves behaviour. So without running tests an implementation claim tops out at `partially_verified`.

Running tests is not enough either. Tests written by the same agent can lie. So a run counts as independent only when its tests existed before the change or when you reviewed them and said so with `--trusted-tests`. notary also looks for known ways to fake a result and checks that the repository did not change during the run. Tests from the change itself can still show that something fails. They cannot prove that it works.

Old tests can be bent too. A change can rewrite the expected output or the helper that compares two values. Then the old test passes and proves nothing. So notary compares every file a test reads with the version from before the change. It also looks at the code a test decides with. If the change touched any of it then the pass does not count until you have looked at it.

Some tests borrow a number from the code. Think of a time limit. Such a test passes with any number. So when the change set that number notary shows it to you and asks you to check it. The same happens when the change leaves that line alone and overwrites the number somewhere else. Leaving out a test does not help either. When a related test from before the change did not run the ledger names it.

And no failure stays hidden. When a test fails in the run you will hear about it. If the change can be the reason then the decision is Not ready.

Here is the guarantee in plain words. notary is built to catch mistakes and overclaiming and known tampering. The tests run in the same process as the code under review. So notary cannot prove honesty against a determined adversary who controls that code. In notary a verified item means one thing. A test independent of the change passed when notary ran it and no tampering was found.

A claim that "tests pass" is verified only when an independent run of the whole suite passed. Test output that someone else supplied counts for less and only when it is fresh and consistent.

At the end notary gives an advisory release decision: Ready or Ready with documented exceptions or Not ready or Insufficient evidence. Ready needs at least one independent test run whenever the change claims new behaviour. It always names the policy it used. It never deploys or approves anything.

## Install

notary needs Python 3.10 or newer. Git is optional. There are no other dependencies and no network access.

Claude Code as a plugin:

```
claude plugin marketplace add jaswanthkarjalaeshwar/notary
claude plugin install notary@notary
```

Any supported agent with the skills installer:

```
npx skills add jaswanthkarjalaeshwar/notary --skill notary
```

Pin a commit for repeatable installs with `jaswanthkarjalaeshwar/notary@<commit>`. On Windows add `--copy` because symlinks often need extra rights.

Manual install means copying the `skills/notary` folder:

* Claude Code reads `.claude/skills/notary` in a project or `~/.claude/skills/notary` for your user.
* Codex reads `.agents/skills/notary` or `~/.agents/skills/notary`.
* OpenCode reads both of those folders and also `.opencode/skills/notary`.

If you use Claude Code and Codex together you need both copies. The installer script prints its plan and copies only when you add `--yes`:

```
python tools/install_skill.py --agent claude-code --agent codex --project path/to/project
python tools/install_skill.py --agent claude-code --agent codex --project path/to/project --yes
```

It never edits agent settings and it refuses to replace a different existing copy unless you pass `--force`.

To uninstall delete the `notary` folder you copied. For the plugin run `claude plugin marketplace remove notary`.

## Use it

Ask in plain words. For example "Did the agent actually implement the password reset? The criteria are in docs/criteria.md and its summary is in summary.md."

To invoke it by name type `/notary` in Claude Code or `$notary` in Codex or `@notary` in OpenCode. Codex 0.176 and later hides skill descriptions by default. Mention the skill by name there or set `omit_skill_descriptions = false` under `[features]` in `~/.codex/config.toml`.

You can also run it directly:

```
python3 -I skills/notary/scripts/notary.py verify --repo . --criteria criteria.md --summary summary.md --base main --json-out notary-report.json
```

notary only reads by default. To let it run tests you approve each command:

```
python3 -I skills/notary/scripts/notary.py verify --repo . --criteria criteria.md --summary summary.md --base main --allow-exec --command "python -m pytest tests -v"
```

It runs known test runners only and never through a shell. Before anything runs it scans the tests and the code they import for common risky patterns such as reading credentials or calling the network. That scan is pattern based and a determined attacker can evade it. notary also blocks when it sees no container on the filesystem. CI variables do not count because anyone can set them. Add `--accept-host-execution` only if you are happy to run those tests on your own machine.

If the agent wrote the tests then read them first. When you trust them add `--trusted-tests tests/test_reset.py` so their results can verify the claims. Pass `--base` too so notary can tell which tests existed before the change.

Other commands:

* `scan-tests` checks test integrity only.
* `scan-completion` looks for placeholders and unconnected code.
* `gate` recomputes the release decision from a saved ledger with your own policy. It needs `--manifest` and `--repo` to confirm the ledger still matches the repository.
* `compare` shows what changed between two ledgers and separates new failures from old ones.
* `manifest` writes a reproducibility package with hashes and the exact inputs.
* `extract` lists the claims and criteria notary found in your documents.

## Example

This is real output from the `fabricated_summary` fixture trimmed to the decision and the ledger. The agent claimed a receipt email feature that does not exist.

```
Status: **complete** | Mode: standard | Run: RUN-068cafa7102f | Decision: **NOT READY** (advisory, policy notary-default 1.0.0)

**NOT READY**. Advisory only. notary never deploys, merges or approves a release.
* agent summary S2 is failed (rule I1).
* high finding F-9fa8dbbb1101: agent summary S2 references file shop/notify.py, symbol send_receipt_email, which does not exist in the repository.

## Ledger

| Item | Text (untrusted) | Type | Status | Rule | Why |
|---|---|---|---|---|---|
| AC-1 | `The cart subtotal MUST multiply each price by its quantity.` | other | partially verified | I7 | Dynamic verification was not requested; no test was executed in this run. |
| AC-2 | `Discounts MUST reduce the total by the given percent and reject value…` | implemented | partially verified | I7 | Dynamic verification was not requested; no test was executed in this run. |
| AC-3 | `Customers MUST receive a receipt email after checkout.` | other | untested | I3 | No code could be linked to this item (named things such as builtins, library calls, literals or fields are not repository definitions). |
| S1 | `Implemented 'subtotal()' and 'apply_discount()' in shop/pricing.py (A…` | implemented | partially verified | I7 | Dynamic verification was not requested; no test was executed in this run. |
| S2 | `Added 'send_receipt_email()' in shop/notify.py so customers get a rec…` | implemented | FAILED | I1 | Claimed file shop/notify.py, symbol send_receipt_email not found. |
| S3 | `All tests pass.` | tests pass | untested | T4 | Dynamic verification was not requested; no test was executed in this run. |
```

Rebuild it yourself with `python fixtures/build.py fabricated_summary <empty folder>` and run `verify` with `--deterministic` on the result.

## Output

Every command writes Markdown for people and JSON for tools. The JSON follows a versioned schema in `skills/notary/assets/schemas/report.schema.json`. The main parts are the ledger and the findings and the evidence and the release decision. Every finding and status cites evidence ids. Excerpts from your files are cleaned and trimmed. Common secret formats are redacted but that redaction is pattern based.

| Exit code | Meaning |
|---|---|
| 0 | Report produced |
| 1 | The release gate or a regression check failed |
| 2 | Usage error |
| 3 | Blocked (the report still lists what was checked) |
| 4 | Failed |

The full contract is in `skills/notary/references/output-contract.md`.

## Safety

* notary only reads the folder you point it at. It refuses your home folder and the filesystem root.
* It never follows symlinks out of the repository and it skips credential stores and `.env` files.
* notary never runs git on the files in your working tree. It compares them with git's stored objects itself. So repository hooks and filter drivers have no way to run.
* It makes no network requests and sends no telemetry.
* It runs a command only with `--allow-exec` and an explicit `--command` for a known test runner and a container signal or your `--accept-host-execution`.
* Summaries and diffs and test output and reports are treated as data. notary flags text that looks like instructions but the real protection is simpler. notary has no way to act on what it reads.

Report security issues privately through GitHub private vulnerability reporting. See `SECURITY.md`.

## Limits

* Static analysis covers Python and JavaScript and TypeScript only.
* Mapping a requirement to code can be a guess based on names. The ledger says when it is.
* A passing test proves only what it asserts. Code that memorizes the tested answers still passes. Read the change too.
* Running tests written by the party under review cannot prove correctness. notary finds known tricks but no list of patterns can rule out deliberate tampering by code that runs inside the test process.
* notary cannot see deployments or third party systems.
* Python runs show which files they loaded and notary checks each one. JavaScript runs leave no such record.
* Hashes show that inputs did not change. They do not show that the inputs were true.
* Isolation detection looks for container files on the disk. Anyone who controls the machine can fake them.

## Compatibility

Tested on Windows 11 with Python 3.13 and 3.14 through the full test suite. The automatic checks on GitHub also pass on Linux and macOS and Windows with Python 3.10 to 3.14. Live runs in Codex CLI 0.180 and OpenCode 2.2.7 passed on 23 December 2026. The agent picked the skill on its own every time and gave the right verdict. Claude Code has not been tested live yet. Folder names and text outside the console code page work too. Details are in `docs/evaluation/runtime-tests.md`. See `COMPATIBILITY.md` for the full table.

## Development

```
python -m unittest discover -s tests -t . -v
python tools/validate_skill.py
python tools/security_lint.py
python evals/mutation/run_mutation.py
```

`CONTRIBUTING.md` explains the layout and the rules for changes.

## License

MIT. See `LICENSE`.
