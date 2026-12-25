# Compatibility

Labels: Tested (an actual runtime test was executed), Specification-compatible, Documented but untested, Partially supported, Unsupported, Unknown.

| Runtime | Label | Version | Model | Date | Tested capabilities | Notes |
|---|---|---|---|---|---|---|
| Direct CLI on Windows 11 | Tested | Python 3.14.4, git 2.51 | none | 2026-12-24 | every command, static and dynamic verification (host execution accepted explicitly), standalone copy under a path with spaces and characters outside the console code page, output piped without PYTHONIOENCODING | full unittest suite |
| Direct CLI on Windows 11 | Tested | Python 3.13.14, git 2.51 | none | 2026-12-24 | same as above | full unittest suite |
| Direct CLI, Ubuntu (Python 3.10, 3.12, 3.14), macOS and Windows (Python 3.13) | Tested |  |  |  |  | GitHub Actions on every push: lint, tests and packaging |
| Claude Code | Install tested, no live run |  |  |  |  | SKILL.md follows the Agent Skills specification; folder `.claude/skills/`, `/notary` invokes it by name. Installing it from GitHub as a plugin works and Claude Code lists the skill (version 2.1.287, 2026-12-24). No live run yet: its command line was not logged in on the test machine |
| OpenAI Codex | Tested |  |  |  |  | CLI 0.180.0-alpha.5.1, Windows 11, account default model, 2026-12-23. Picked by itself in 2 of 2 runs; `$notary` invokes it by name. Folder `.agents/skills/`. [Live tests](docs/evaluation/runtime-tests.md) |
| OpenCode | Tested |  |  |  |  | 2.2.7, Windows 11, `opencode/deepseek-v4.1-flash-free`, 2026-12-23. Picked by itself; `@notary` invokes it by name. Reads `.opencode/skills/`, `.claude/skills/` and `.agents/skills/`. [Live tests](docs/evaluation/runtime-tests.md) |
| Other Agent Skills runtimes (Cursor, Gemini CLI, GitHub Copilot, Cline, Roo Code, Pi) | Specification-compatible (untested) | | | | | SKILL.md uses only the specification's portable fields; no adapters or install guides |

Test runners that ran through notary here: unittest, pytest 9.1 and `node --test` of Node 26 on Windows 11, and what the GitHub images bring along on Linux and macOS. jest, vitest and the runners of other languages follow their documented output formats but were not run.

Requirements: Python 3.10 or newer. git is optional (needed for `--base` and commit fingerprints). No network access. Windows, macOS and Linux paths are handled; reports use forward slashes and repository-relative paths.
