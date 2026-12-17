# 3. Execution needs authorization, explicit commands and an isolation decision

Status: accepted

Tests execute arbitrary code. notary runs commands only with `--allow-exec`, one or more explicit `--command` values and either a detected isolation signal (container, CI runner, Codex sandbox) or the user's `--accept-host-execution`. A static preflight blocks tests that reach for credentials, the network or files outside the repository unless `--allow-suspicious-tests` is given.

Consequences: inside Claude Code and OpenCode, which document no sandbox signal, users must choose host execution explicitly. Detection signals can be forged by whoever controls the environment; the flag name makes the remaining risk explicit.
