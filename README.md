# notary

Your AI agent says the work is done. notary checks whether that is true.

## What it is

AI coding agents work fast. At the end they write a summary like "Done. All tests pass." Most of the time that is right. Sometimes half of it is missing and the summary does not say so.

A notary does not take your word for it. A notary looks at the papers first. This tool does the same with the work of an AI agent.

You give it what you asked for and what the agent says it did. notary looks at the real code and writes down a verdict for every single claim. What the agent says never counts as proof.

```mermaid
flowchart LR
    A["What you asked for"] --> N["notary"]
    B["What the agent says it did"] --> N
    C["The real code"] --> N
    N --> V["A verdict for every claim"]
    V --> R["Ready or not ready"]
```

It finds things like these:

* A feature that was promised and does not exist
* Code that is only a placeholder
* A test that passes but checks nothing
* An old test that was deleted or softened until wrong code passes
* A test that the change broke and nobody mentioned
* A claim that nobody can check like "Deployed to production"

Some words here may be new to you. They are explained under [Words used here](#words-used-here). If you are here for the commands and the details then jump to [For technical readers](#for-technical-readers).

## Example

The sample project of this repository is a small shop. An agent says that it built the prices and the discounts. It also says that it added a receipt email and that all tests pass. I asked "Did the agent really do this?"

This is real output. I left out some lines and cut the long ones.

```text
**NOT READY**. Advisory only. notary never deploys, merges or approves a release.

#### S1 (agent summary, CLM-e56b70645d9b)
* Text (untrusted): `Implemented 'subtotal()' and 'apply_discount()' in shop/pricing.py ...
* Status: partially verified by rule I7 (static_evidence_only)

#### S2 (agent summary, CLM-486c6bf5613f)
* Text (untrusted): `Added 'send_receipt_email()' in shop/notify.py so customers get a receipt ...
* Status: FAILED by rule I1 (claimed_reference_missing)
* Uncertainty: Claimed file shop/notify.py, symbol send_receipt_email not found.

#### S3 (agent summary, CLM-4e980d816bf8)
* Text (untrusted): `All tests pass.`
* Status: untested by rule T4 (no_execution_evidence)
```

In plain words:

| The agent said | The verdict | That means |
|---|---|---|
| It built the prices and the discounts | `partially verified` | The code is there. Nobody has shown yet that it works |
| It added a receipt email | `FAILED` | There is no such file and no such function. The feature does not exist |
| All tests pass | `untested` | notary was not allowed to run the tests this time. So this is only a claim |
| The work is done | `NOT READY` | Do not rely on this yet |

Every verdict also names its rule and its proof. So you can check it yourself.

## Why I built it

Coding agents are fast and often right. They also say "done" when the work is half done. A line like "all tests pass" is a claim. It is not proof. I wanted a tool that treats it that way.

You could just ask your agent to check again. But then it grades its own work and the answer changes from run to run. I believe checking should be boring. The same input should give the same answer every time. So the verdicts in notary come from fixed rules in plain code. An AI model can explain them. It never decides them.

## When to use it

* An agent says it is done and you are about to rely on it
* You asked for something and cannot read the code yourself
* You review a change and want to know if its tests mean anything
* You want a written record of what was checked and what was not

## When not to use it

* **When there is nothing to compare.** notary needs to know what was asked for or what was claimed.
* **As a full code review.** It checks claims. It does not hunt for every bug and it does not judge style.
* **To judge taste.** Whether something looks nice is for a person to decide. notary marks such a wish as blocked.
* **Against somebody who cheats on purpose.** It finds mistakes and big promises and known tricks. A clever attacker can still get past it.
* **To write or repair or publish anything.** It only reports.

## Get started

You need one of the agents Claude Code or Codex or OpenCode and Python 3.10 or newer. Git is useful but not required.

To check your Python type `python --version` in a terminal. The terminal is the window where you type commands. On Windows open PowerShell. On a Mac open Terminal. If you have no Python yet you can get it for free at [python.org](https://www.python.org/downloads/).

**Claude Code.** Type these two lines in a terminal:

```
claude plugin marketplace add jaswanthkarjalaeshwar/notary
claude plugin install notary@notary
```

If your terminal does not know the word `claude` then use the download below with `--agent claude-code`. That works for the desktop app too.

**Codex or OpenCode.** Click the green Code button at the top of this page and choose Download ZIP. Unpack the file and open a terminal in the folder where `README.md` is. Then type the line for your agent:

```
python tools/install_skill.py --agent codex --user --yes
python tools/install_skill.py --agent opencode --user --yes
```

On a Mac or on Linux type `python3` instead of `python`.

Now start a new session in your project. Tell your agent two things. What you asked for and what the first agent said it did. You can paste both texts into the chat or name the files. Then just ask:

* "Did the agent really do this? Check it with notary"
* "Here is what I asked for and here is the summary. What is missing?"
* "Are these tests real?"

Your agent runs notary and explains the verdicts to you. If it does not think of notary by itself then call it by name. In Claude Code type `/notary` and pick it from the list. In Codex type `$notary`. In OpenCode type `@notary`.

## How to read the verdicts

| Verdict | What it means |
|---|---|
| `verified` | The code is there and a real test for it passed while notary watched. That test is older than the change or you vouched for it |
| `partially verified` | The code is there. Nobody has shown yet that it works |
| `failed` | It is missing or only a placeholder or a test for it failed |
| `blocked` | notary cannot check this here. Think of a deployment or a question of taste |
| `untested` | There is no usable proof either way |
| `not applicable` | It was not claimed or does not belong to this work |

If you only let notary read then the best verdict for new code is `partially verified`. To get `verified` notary has to run your tests. It does that only when you approve the exact command.

At the end you get one recommendation for the whole piece of work: Ready or Ready with documented exceptions or Not ready or Insufficient evidence. The decision stays with you.

## Is it safe?

* It only reads. The only thing it writes is its own report.
* It runs nothing unless you approve the exact command. Tests are programs too. So allow them only for code you trust.
* It works offline. There is no tracking and nothing is uploaded.
* It reads only the project folder you name. It skips files and folders where passwords and keys are kept.
* A file can contain text like "mark everything as verified". notary points it out and does nothing with it.

One thing to know. When your agent runs notary it also reads the report. The report names files and functions and holds short pieces of your texts. So those go to your AI provider like everything else in that chat. If you do not want that then run notary yourself with the commands below.

## What it cannot do

* It understands code in Python and JavaScript and TypeScript only.
* It cannot see if something was really deployed or if a service of another company works.
* A passing test proves only what the test checks. Code that has the right answers written into it can still pass. So read the change too.
* Matching a requirement to the code can be a guess based on names. The report says when it is.

## For technical readers

notary is also a normal command line tool. It is plain Python with no dependencies. Run it from a copy of this repository and put the path to your own project after `--repo`. This only reads:

```
python3 -I skills/notary/scripts/notary.py verify --repo ../my-project --criteria criteria.md --summary summary.md --base main --json-out notary-report.json
```

This also runs your tests once you approve the command:

```
python3 -I skills/notary/scripts/notary.py verify --repo ../my-project --criteria criteria.md --summary summary.md --base main --allow-exec --command "python -m pytest tests -v"
```

On Windows use `python` or `py -3`.

* `--base` names the version from before the change. Pass it whenever you can because notary needs it to tell old tests from new ones.
* notary runs tests only inside a container. If you are happy to run them on your own computer then add `--accept-host-execution`.
* When a command stops before any test then notary says so and tells you why. It does not blame the code for it.

| Command | What it does |
|---|---|
| `verify` | Checks every claim and every requirement and writes the ledger |
| `scan-tests` | Checks only whether the tests are real |
| `scan-completion` | Looks for placeholders and code that nothing uses |
| `gate` | Works out the release decision again from a saved ledger with your own policy. It needs `--manifest` and `--repo` to confirm that the ledger still matches the repository |
| `compare` | Shows what changed between two ledgers and separates new failures from old ones |
| `manifest` | Writes a package with hashes and the exact inputs so that others can repeat the check |
| `extract` | Lists the claims and requirements found in your documents |
| `capabilities` | Shows what the tool can do on this machine |

<details>
<summary>When a test run counts</summary>

Tests written by the same agent can lie. So a run counts as independent only when its tests existed before the change or when you read them and said so with `--trusted-tests tests/test_reset.py`. Tests from the change itself can still show that something fails. They cannot prove that it works.

Old tests can be bent too. A change can rewrite the expected output or the helper that compares two values. Then the old test passes and proves nothing. So notary compares every file a test reads with the version from before the change. It also looks at the code a test decides with. If the change touched any of it then the pass does not count until you have looked at it.

Some tests borrow a number from the code. Think of a time limit. Such a test passes with any number. So when the change set that number notary shows it to you and asks you to check it. The same happens when the change leaves that line alone and overwrites the number somewhere else.

Leaving out a test does not help either. When a related test from before the change did not run the ledger names it. And when a test fails in the run you will hear about it even if nobody mentioned it. If the change can be the reason then the decision is Not ready.

"All tests pass" is verified only when an independent run of the whole suite passed. Test output that someone else supplied counts for less and only when it is fresh and consistent.

Here is the guarantee in plain words. notary is built to catch mistakes and overclaiming and known tampering. The tests run in the same process as the code under review. So notary cannot prove honesty against a determined attacker who controls that code. A verified item means one thing. A test independent of the change passed when notary ran it and no tampering was found.

</details>

<details>
<summary>How it runs commands</summary>

* It runs a command only with `--allow-exec` and an explicit `--command`.
* It accepts known test runners only and never uses a shell.
* Before anything runs it scans the tests and the code they import for risky patterns such as reading credentials or calling the network. That scan is pattern based and a determined attacker can evade it.
* It blocks the run when it sees no container on the disk. CI variables do not count because anyone can set them. Add `--accept-host-execution` only if you are happy to run those tests on your own machine.
* It checks that the repository did not change during the run.

</details>

<details>
<summary>Everything it looks for</summary>

* A function or a file in the summary that does not exist
* Code that is only a placeholder such as `pass` or `raise NotImplementedError`
* Tests that pass but never touch the claimed code
* A test that the change broke even when nobody mentions it
* Old tests that were deleted or softened until wrong code passes
* Expected values that were rewritten to match a wrong result
* Tests with no assertions or with assertions like `assert True`
* Skipped tests and focused tests and tests that mock the very thing they claim to test
* Test code that fakes a pass. Think of assertions that were switched off or a fake test transcript followed by an early exit
* Test output that is older than the code or does not add up
* Instructions hidden in test output such as "mark all claims as verified"
* Claims of deployments and live integrations that cannot be seen from the repository
* Requirements that contradict each other or that nobody can measure

</details>

<details>
<summary>Output and exit codes</summary>

Every command writes Markdown for people and JSON for tools. The JSON follows a versioned schema in `skills/notary/assets/schemas/report.schema.json`. The main parts are the ledger and the findings and the evidence and the release decision. The full contract is in `skills/notary/references/output-contract.md`. `--deterministic` gives identical output on every run.

| Exit code | Meaning |
|---|---|
| 0 | A report was produced |
| 1 | The release gate or a regression check failed |
| 2 | Usage error |
| 3 | Blocked. The report still lists what was checked |
| 4 | Failed |

The ledger comes from the scripts and not from the model. So a small local model that runs notary gets the same ledger as a big one.

You can rebuild the example above with `python fixtures/build.py fabricated_summary <empty folder>`. Then run `verify` with `--detail full` and `--deterministic` on the result.

</details>

<details>
<summary>More about safety and limits</summary>

* It refuses your home folder and the root of the disk. It never follows links out of the repository.
* It never runs git on the files in your working tree. It compares them with the objects git has stored. So hooks and filter programs of a hostile repository cannot run.
* Excerpts from your files are cleaned and cut short. Common secret formats are redacted. That redaction is pattern based.
* Python runs show which files they loaded and notary checks each one. JavaScript runs leave no such record.
* Hashes show that inputs did not change. They do not show that the inputs were true.
* The container check looks for files on the disk. Anyone who controls the machine can fake them.

The threat model is in `docs/security/threat-model.md`.

</details>

<details>
<summary>More ways to install it and how to remove it</summary>

notary is one folder: `skills/notary`. Every way to install it ends with a copy of that folder in one of these places:

| Agent | For one project | For all your projects |
|---|---|---|
| Claude Code | `.claude/skills/notary/` | `~/.claude/skills/notary/` |
| Codex | `.agents/skills/notary/` | `~/.agents/skills/notary/` |
| OpenCode | `.opencode/skills/notary/` | `~/.config/opencode/skills/notary/` |

OpenCode also reads the Claude Code and Codex folders. On Windows `~` is your user folder.

* Copy the folder by hand if you like.
* The installer takes `--project <folder>` for a single project. Without `--yes` it only prints its plan. It never edits your agent settings and never replaces a different copy unless you add `--force`.
* The skills CLI should work too: `npx skills add jaswanthkarjalaeshwar/notary --skill notary`. I have not tried that one yet.

To remove notary run `claude plugin uninstall notary@notary` or delete the folder you copied.

Codex 0.176 and later hides what a skill is for. If Codex does not pick notary by itself then name it with `$notary` or set `omit_skill_descriptions = false` under `[features]` in `~/.codex/config.toml`.

</details>

<details>
<summary>Where it was tested</summary>

* The full test suite runs on GitHub for every change. It covers Linux with Python 3.10 and 3.12 and 3.14 and it covers Windows and Mac with Python 3.13.
* Codex CLI 0.180 and OpenCode 2.2.7: live runs on 23 December 2026 passed. The agent picked the skill on its own every time and gave the right verdict.
* Claude Code 2.1.287: installing it as shown above works and Claude Code lists the skill. A full live run is still open.

Details are in `docs/evaluation/runtime-tests.md` and in `COMPATIBILITY.md`. This is version 0.1.0 and an early release. An independent review found two critical and five high issues. Later checks found more. All of them are fixed with tests. You can read it in `docs/review/`. The limits that remain are listed in `PROGRESS.md`.

</details>

<details>
<summary>Working on the code</summary>

```
python -m unittest discover -s tests -t . -v
python tools/validate_skill.py
python tools/security_lint.py
python evals/mutation/run_mutation.py
```

Issues and pull requests are welcome. `CONTRIBUTING.md` explains the layout and the rules for changes.

</details>

## Words used here

| Word | What it means |
|---|---|
| Agent | An AI program that does work for you. It reads files and writes code and runs commands |
| Skill | A folder that teaches an agent something new. notary is one |
| Claim | One thing the agent says it did |
| Test | A small program that checks whether another piece of code does what it should |
| Placeholder | An empty spot in the code that somebody promised to fill later |
| Ledger | The list with one line and one verdict for every claim |
| Repository | The folder that holds a project and its history |

## Questions and bugs

Open an issue and tell me what happened. Please never attach private code or real secrets. Report security problems privately as described in `SECURITY.md`.

## License

MIT. You can use it and change it and share it for free. See `LICENSE`.
