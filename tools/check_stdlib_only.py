"""Check that the shipped skill imports only the standard library and parses as Python 3.10."""

from __future__ import annotations

import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "notary", "scripts")
LOCAL = {"notary_lib"}


def main():
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    if not stdlib:
        print("check_stdlib_only: sys.stdlib_module_names needs Python 3.10+")
        return 1
    problems = []
    for dirpath, _, files in os.walk(SCRIPTS):
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, ROOT).replace("\\", "/")
            with open(path, encoding="utf-8") as handle:
                source = handle.read()
            try:
                tree = ast.parse(source, filename=rel, feature_version=(3, 10))
            except SyntaxError as exc:
                problems.append("%s: not valid Python 3.10 syntax: %s" % (rel, exc))
                continue
            for node in ast.walk(tree):
                modules = []
                if isinstance(node, ast.Import):
                    modules = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules = [node.module]
                for module in modules:
                    top = module.split(".")[0]
                    if top not in stdlib and top not in LOCAL and top != "__future__":
                        problems.append("%s:%d imports non-stdlib module %s" % (rel, node.lineno, module))
    for problem in problems:
        print(problem)
    print("check_stdlib_only: %s" % ("ok" if not problems else "%d problem(s)" % len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
