"""Copy skills/notary into an agent's skills folder. Prints the plan; needs --yes to act.

Targets (project scope uses --project, default the current directory):
  claude-code  .claude/skills/notary      or ~/.claude/skills/notary
  codex        .agents/skills/notary      or ~/.agents/skills/notary
  opencode     .opencode/skills/notary    or ~/.config/opencode/skills/notary
OpenCode also reads .claude/skills and .agents/skills, so one copy for Claude
Code or Codex is usually enough for it too. Claude Code and Codex read
different folders, so using both needs two copies (pass both agents).

Never edits agent configuration. Refuses to replace an existing different
skill unless --force. Uninstall by deleting the folder it created.
"""

from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "notary")
TARGETS = {
    "claude-code": (".claude/skills", "~/.claude/skills"),
    "codex": (".agents/skills", "~/.agents/skills"),
    "opencode": (".opencode/skills", "~/.config/opencode/skills"),
}


def _same_tree(a, b):
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    return all(_same_tree(os.path.join(a, d), os.path.join(b, d)) for d in cmp.common_dirs)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", action="append", choices=sorted(TARGETS), required=True)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--user", action="store_true", help="install for your user instead of one project")
    scope.add_argument("--project", default=".", help="project directory for project scope (default .)")
    parser.add_argument("--yes", action="store_true", help="perform the copy (otherwise only print the plan)")
    parser.add_argument("--force", action="store_true", help="replace an existing different copy")
    args = parser.parse_args(argv)
    plan = []
    for agent in sorted(set(args.agent)):
        project_dir, user_dir = TARGETS[agent]
        base = os.path.expanduser(user_dir) if args.user else os.path.join(os.path.abspath(args.project), *project_dir.split("/"))
        plan.append((agent, os.path.join(base, "notary")))
    status = 0
    for agent, dest in plan:
        state = "new"
        if os.path.exists(dest):
            state = "identical" if _same_tree(SKILL, dest) else "different"
        print("%-12s %s (%s)" % (agent, dest, state))
        if not args.yes:
            continue
        if state == "identical":
            continue
        if state == "different":
            if not args.force:
                print("  refusing to replace an existing different copy; pass --force to replace it")
                status = 1
                continue
            shutil.rmtree(dest)
        shutil.copytree(SKILL, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print("  installed")
    if not args.yes:
        print("Plan only. Re-run with --yes to copy.")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
