# Roadmap

Near term

* Runtime tests of the skill inside Claude Code, Codex and OpenCode, recorded in COMPATIBILITY.md.
* Reading JUnit or JSON result files written by an executed command (for example `--junitxml`) in addition to stdout.
* Reproduced failures for "fixed" claims: run a related test against the base revision in a temporary worktree.
* More languages for static analysis (Go, Java) behind the same index interface.

Later

* Optional user-supplied trace files that map criteria to tests explicitly.
* Policy presets for regulated teams (for example require criteria, no exceptions).

Not planned: hosted services, telemetry, automatic dependency installation, deployment or approval actions.
