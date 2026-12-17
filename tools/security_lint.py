"""AST security lint for the shipped skill code.

Fails on: eval/exec/compile, os.system/os.popen, shell=True, subprocess calls
outside proc.py, subprocess with a non-list command, pickle/marshal,
non-literal __import__ or importlib.import_module, network modules, and file
writes outside common.write_output (plus the documented exceptions below).
"""

from __future__ import annotations

import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "skills", "notary", "scripts")
NETWORK = {"socket", "urllib.request", "http.client", "ftplib", "smtplib", "telnetlib", "ssl", "asyncio.streams",
           "urllib3", "requests", "httpx", "aiohttp", "xmlrpc.client"}
SUBPROCESS_ALLOWED = {"notary_lib/proc.py"}
WRITE_ALLOWED = {"notary_lib/common.py"}


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def lint(path, rel):
    problems = []
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read(), filename=rel)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for name in names:
                if name in NETWORK or name.split(".")[0] in ("requests", "httpx", "aiohttp", "urllib3", "socket"):
                    problems.append("%s:%d imports network module %s" % (rel, node.lineno, name))
                if name in ("pickle", "marshal", "shelve"):
                    problems.append("%s:%d imports %s" % (rel, node.lineno, name))
        if not isinstance(node, ast.Call):
            continue
        name = dotted(node.func)
        if name in ("eval", "exec", "compile") or name.endswith((".eval", ".exec")) and name.startswith("builtins"):
            problems.append("%s:%d calls %s" % (rel, node.lineno, name))
        if name in ("os.system", "os.popen", "os.execv", "os.execve", "os.spawnv", "os.startfile"):
            problems.append("%s:%d calls %s" % (rel, node.lineno, name))
        for kw in node.keywords:
            if kw.arg == "shell" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                problems.append("%s:%d passes shell=%s" % (rel, node.lineno, ast.dump(kw.value)[:40]))
        if name.startswith("subprocess."):
            if rel not in SUBPROCESS_ALLOWED:
                problems.append("%s:%d calls %s outside proc.py" % (rel, node.lineno, name))
            elif node.args and not isinstance(node.args[0], (ast.List, ast.Name, ast.BinOp)):
                problems.append("%s:%d subprocess command is not an argv list" % (rel, node.lineno))
        if name in ("__import__", "importlib.import_module") and not (node.args and isinstance(node.args[0], ast.Constant)):
            problems.append("%s:%d dynamic import" % (rel, node.lineno))
        if name == "open" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and any(
                c in str(node.args[1].value) for c in "wax+") and rel not in WRITE_ALLOWED:
            problems.append("%s:%d opens a file for writing outside common.write_output" % (rel, node.lineno))
        if name.endswith(("fdopen",)) and rel not in WRITE_ALLOWED:
            problems.append("%s:%d uses fdopen outside common.write_output" % (rel, node.lineno))
    return problems


def main():
    problems = []
    count = 0
    for dirpath, _, files in os.walk(LIB):
        for name in sorted(files):
            if name.endswith(".py"):
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, LIB).replace("\\", "/")
                problems.extend(lint(path, rel))
                count += 1
    for problem in problems:
        print(problem)
    print("security_lint: %d file(s), %d problem(s)" % (count, len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
