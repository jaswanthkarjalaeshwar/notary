# Compatibility

Labels: Tested (an actual runtime test was executed), Specification-compatible, Documented but untested, Partially supported, Unsupported, Unknown.

| Runtime | Label | Version | Model | Date | Tested capabilities | Notes |
|---|---|---|---|---|---|---|
| Direct CLI on Windows 11 | Tested | Python 3.14.4, git 2.51 | none | 2026-12-23 | every command, static and dynamic verification (host execution accepted explicitly), standalone copy under a path with spaces and characters outside the console code page, output piped without PYTHONIOENCODING | full unittest suite |
| Direct CLI on Windows 11 | Tested | Python 3.13.14, git 2.51 | none | 2026-12-23 | same as above | full unittest suite |
| Direct CLI on Linux and macOS | Documented but untested | Python 3.10 to 3.14 | none | | | CI matrix defined in `.github/workflows/ci.yml`; it has not run yet because the repository has no remote |
| Claude Code | Documented but untested | | | | | skill folder `.claude/skills/notary` or the plugin marketplace; invoke with `/notary` |
| OpenAI Codex | Documented but untested | | | | | skill folder `.agents/skills/notary`; invoke with `$notary`; Codex 0.176 and later hides skill descriptions unless `omit_skill_descriptions = false` |
| OpenCode | Documented but untested | | | | | reads `.opencode/skills`, `.claude/skills` and `.agents/skills`; invoke with `@notary` |
| Other Agent Skills runtimes (Cursor, Gemini CLI, GitHub Copilot, Cline, Roo Code, Pi) | Specification-compatible (untested) | | | | | SKILL.md uses only the specification's portable fields; no adapters or install guides |

Requirements: Python 3.10 or newer. git is optional (needed for `--base` and commit fingerprints). No network access. Windows, macOS and Linux paths are handled; reports use forward slashes and repository-relative paths.
