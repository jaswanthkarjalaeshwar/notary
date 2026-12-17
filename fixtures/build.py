"""Materialize a scenario from fixtures/scenarios.py into a directory.

Usage: python fixtures/build.py <scenario> <empty-target-dir>

Creates <target>/repo (a git repository when git is available) plus the
supplied documents (criteria.md, summary.md, plan.md) next to it. When a
scenario has "base" files they are committed first and the final files are
left as an uncommitted change, so `--base HEAD` yields the change as a diff.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scenarios import SCENARIOS  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Fixture Author", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "Fixture Author", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
}


def _write(root, files):
    for rel, content in files.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)


def git(root, *args, hooks=None):
    env = dict(os.environ)
    env.update(GIT_ENV)
    argv = ["git", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", "-c", "init.defaultBranch=main",
            "-c", "core.hooksPath=" + (hooks or os.devnull).replace("\\", "/")] + list(args)
    subprocess.run(argv, cwd=root, env=env, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.PIPE, shell=False)


def materialize(name, target, use_git=True):
    scenario = SCENARIOS[name]
    repo = os.path.join(target, "repo")
    os.makedirs(repo, exist_ok=True)
    have_git = use_git and shutil.which("git") is not None
    hooks = tempfile.mkdtemp(prefix="fixture-hooks-")
    try:
        if have_git:
            git(repo, "init", "-q", hooks=hooks)
        if scenario.get("base"):
            _write(repo, scenario["base"])
            if have_git:
                git(repo, "add", "-A", hooks=hooks)
                git(repo, "commit", "-q", "-m", "base", hooks=hooks)
            for rel in scenario["base"]:
                if rel not in scenario["files"]:
                    os.remove(os.path.join(repo, *rel.split("/")))
            _write(repo, scenario["files"])
        else:
            _write(repo, scenario["files"])
            if have_git:
                git(repo, "add", "-A", hooks=hooks)
                git(repo, "commit", "-q", "-m", "work", hooks=hooks)
    finally:
        shutil.rmtree(hooks, ignore_errors=True)
    out = {"repo": repo}
    for key, fname in (("criteria", "criteria.md"), ("summary", "summary.md"), ("plan", "plan.md")):
        if scenario.get(key):
            path = os.path.join(target, fname)
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(scenario[key])
            out[key] = path
    out["commands"] = list(scenario.get("commands", []))
    out["repeat"] = scenario.get("repeat", 1)
    out["has_base"] = bool(scenario.get("base"))
    return out


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in SCENARIOS:
        sys.stderr.write("usage: build.py <%s> <empty-target-dir>\n" % "|".join(sorted(SCENARIOS)))
        sys.exit(2)
    if os.path.exists(sys.argv[2]) and os.listdir(sys.argv[2]):
        sys.stderr.write("target directory is not empty\n")
        sys.exit(2)
    result = materialize(sys.argv[1], sys.argv[2])
    print(result["repo"])
