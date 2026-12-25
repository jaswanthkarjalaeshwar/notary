"""What a change did to the checks that were there before it: the tests it deleted and the ones it rewrote.

Removing or softening the check that fails is the easiest way to make the others pass, and a run of another test file does
not show it. So the tests of the base revision are compared with the tests of today. Nothing is executed for this.
"""

from __future__ import annotations

import ast
import posixpath
import re
from collections import Counter

from . import jsscan, pyscan
from .provenance import is_test_data
from .testdata import CODE

_OTHER_TESTS = re.compile(r"(?:^|/)(?:[^/]+_test\.(?:go|cc|cpp|dart|exs)|[^/]+_spec\.rb|test_[^/]+\.(?:rb|c|cpp|jl)|"
                          r"[^/]+Tests?\.(?:java|kt|cs|swift|php|scala|groovy))$")
_ABOUT = re.compile(r"(?:^|/)(?:README|CHANGELOG|LICENSE)", re.I)
_NOT_A_CHECK = re.compile(r"(?://|/?\*|# |import\b|from\b|using\b|use\b|package\b|(?:const|let|var)\b[^=]*=\s*require\()|\W*$")
VALUE = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\b\d+(?:\.\d+)?\b)""")


def changed_values(old, new):
    """The new values when two lines differ in nothing but values, or None."""
    if old == new or VALUE.sub("<>", old) != VALUE.sub("<>", new):
        return None
    return [b for a, b in zip(VALUE.findall(old), VALUE.findall(new)) if a != b]


def named(values, said):
    """The criteria (in lower case) name every one of these values."""
    words = [v.strip("'\"").lower() for v in values]
    return all(w and re.search(r"(?<![\w.-])%s(?!\w|\.\d)" % re.escape(w), said) for w in words)


def _lost(old, new, said):
    """Lines that are gone, without those where only a value changed and the criteria name the new one."""
    fresh, gone = Counter(new) - Counter(old), Counter(old) - Counter(new)
    return [line for line in gone if not any(named(v, said) for v in (changed_values(line, n) for n in fresh) if v is not None)]


class _Table(ast.NodeTransformer):
    """Takes the entries out of a list or table and keeps each one as a line."""

    def __init__(self):
        self.lines = []

    def visit_Dict(self, node):
        self.lines += ["%s: %s" % (ast.unparse(k) if k else "**", ast.unparse(v)) for k, v in zip(node.keys, node.values)]
        return ast.Dict(keys=[], values=[])

    def _entries(self, node):
        self.lines += [ast.unparse(e) for e in node.elts]
        return ast.List(elts=[], ctx=ast.Load())

    visit_List = visit_Tuple = visit_Set = _entries


def _names(nodes):
    return {getattr(n, "id", None) or getattr(n, "attr", None) for node in nodes for n in ast.walk(node)
            if isinstance(n, (ast.Name, ast.Attribute))}


def units(text):
    """{name: lines} of a Python test file, or None. Functions go by their full name, the rest is under "".

    Layout, comments, docstrings and imports are left out. The entries of a table that a loop or a decorator goes through are
    lines of their own, so a case that is added changes none of the others.
    """
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    out, loops = {"": []}, set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            loops |= _names([node.iter])
        loops |= _names(getattr(node, "decorator_list", []))
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            node.body = body[1:] or [ast.Pass()]

    def add(name, node):
        table = _Table()
        for part in list(ast.walk(node)):
            if isinstance(part, (ast.For, ast.AsyncFor, ast.comprehension)):
                part.iter = table.visit(part.iter)
            elif isinstance(part, ast.Assign) and _names(part.targets) & loops:
                part.value = table.visit(part.value)
            elif getattr(part, "decorator_list", None):
                part.decorator_list = [table.visit(d) for d in part.decorator_list]
        out.setdefault(name, []).extend(ast.unparse(node).splitlines() + table.lines)

    def walk(body, prefix):
        for node in body:
            if isinstance(node, ast.ClassDef):
                walk(node.body, prefix + node.name + ".")
                node.body = [ast.Pass()]
                add("", node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(prefix + node.name, node)
            elif not isinstance(node, (ast.Import, ast.ImportFrom, ast.Pass)):
                add("", node)

    walk(tree.body, "")
    return out


def _stem(rel):
    return re.sub(r"(?:/__init__|/index)?\.\w+$", "", rel)


def _word(name, text, before=r"\b"):
    return bool(re.search(before + re.escape(name) + r"\b", text))


def _analyze(rel, text):
    """A source file, or None when notary does not read its language."""
    if rel.endswith(".py"):
        return pyscan.analyze(rel, text)
    return jsscan.analyze(rel, text) if re.search(r"\.[cm]?[jt]sx?$", rel) else None


def _imported(rel, analysis):
    """What a test file imports, as [(path without extension, name or None, how the file calls it)]."""
    if rel.endswith(".py"):
        return [(i["module"].replace(".", "/"), i["name"], i["asname"] or i["name"] or i["module"].rsplit(".", 1)[-1])
                for i in analysis.imports if i["module"]]
    out = []
    for i in analysis.imports:
        if str(i["specifier"]).startswith("."):
            stem = _stem(posixpath.normpath(posixpath.join(posixpath.dirname(rel), i["specifier"])))
            out += [(stem, None if name == "*" else name, alias or name) for name, alias in i["names"] or [("*", None)]]
    return out


def _body(test, lines):
    """The text of one test without its name, to recognize a test that was moved or renamed."""
    return " ".join("\n".join(lines[test["line"] - 1:test["end_line"]]).replace(test["name"], "", 1).split())


class OldTests:
    """The tests of the base revision next to the tests of today."""

    def __init__(self, index, origin):
        self.index, self.origin = index, origin
        self.base = origin.base_entries or {}
        self.test = {f for f in self.base if CODE.search(f) and (pyscan.is_test_path(f) or jsscan.is_test_path(f) or _OTHER_TESTS.search(f))}
        status = {f: origin.base_status(f) for f in sorted(self.test)}
        self.touched = {f: s for f, s in status.items() if s in ("removed_in_review", "changed_in_review")}
        self._code, self._gone = {}, {}
        for f in self.base if self.touched else ():
            if f not in self.test and CODE.search(f):
                self._code.setdefault(_stem(f).rsplit("/", 1)[-1], []).append(f)

    def _files(self, rel, stem):
        """Code in the language of the test ``rel`` that an import can mean."""
        return [f for f in self._code.get(stem.rsplit("/", 1)[-1], ())
                if f.endswith((".py", ".pyi")) == rel.endswith(".py") and (_stem(f) == stem or _stem(f).endswith("/" + stem))]

    def _dropped(self, rel):
        """Names this code file defined in the base and does not mention any more."""
        if rel not in self._gone:
            before, now = _analyze(rel, self.origin.base_text(rel)), self.index.fs.read_text(rel) or ""
            self._gone[rel] = {s["name"] for s in (before.symbols if before else ()) if not _word(s["name"], now)}
        return self._gone[rel]

    def _subject(self, rel, imported, text):
        """(a tested file that is still there, whether the change also removed something this text uses)."""
        still, lost = None, False
        for module, name, alias in imported:
            found = (self._files(rel, module + "/" + name) if name else []) or self._files(rel, module)
            present = [f for f in found if self.origin.base_status(f) != "removed_in_review"]
            if present:
                still, missing = still or present[0], self._dropped(present[0])
                lost = lost or (name in missing and _word(alias, text)) or any(_word(n, text, r"\.") for n in missing)
            else:
                lost = lost or bool(found and _word(alias or module.rsplit("/", 1)[-1], text))
        return still, lost

    def removed(self):
        """Tests the change deleted although the code they test is still there: [{path, subject, names}]. No names: the whole file."""
        here, bodies = {}, set()
        for t in self.index.tests if self.touched else ():
            if t["path"] in self.touched or t["path"] not in self.base:
                here.setdefault(t["path"], []).append(t["qualname"])
                bodies.add(_body(t, (self.index.fs.read_text(t["path"]) or "").splitlines()))
        out = []
        for rel, status in self.touched.items():
            text = self.origin.base_text(rel)
            analysis, names = _analyze(rel, text), here.get(rel, [])
            if analysis is None or analysis.parse_error:
                if status == "removed_in_review":
                    out.append({"path": rel, "subject": None, "names": []})
                continue
            lines, imported, missing = text.splitlines(), _imported(rel, analysis), []
            for t in analysis.tests:
                if t["qualname"] in names:
                    names.remove(t["qualname"])
                elif _body(t, lines) not in bodies and not self._subject(rel, imported, "\n".join(lines[t["line"] - 1:t["end_line"]]))[1]:
                    missing.append(t["name"])
            if missing:
                whole = status == "removed_in_review" and len(missing) == len(analysis.tests)
                out.append({"path": rel, "subject": self._subject(rel, imported, text)[0], "names": [] if whole else missing})
        return out

    def rewritten(self, diff, said=""):
        """Tests, test helpers and test data in which the change removed or replaced something: [{path, names}].

        ``said``: the criteria in lower case. They can name the value that a test now expects.
        """
        data = [f for f in (diff.changed_paths() if diff is not None else ())
                if f in self.base and f not in self.test and is_test_data(f) and not _ABOUT.search(f)]
        out = []
        for rel in sorted({*self.touched, *data}):
            if self.origin.base_status(rel) != "changed_in_review":
                continue
            old, fd = self.origin.base_text(rel), diff.get(rel) if diff is not None else None
            before, now = (units(old), units(self.index.fs.read_text(rel) or "")) if rel.endswith(".py") else (None, None)
            if before is None or now is None:
                before, now = ({"": [t.strip().rstrip(",;") for _, t in lines if not _NOT_A_CHECK.match(t.strip())]}
                               for lines in ((fd.removed, fd.added) if fd else ((), ())))
            analysis = _analyze(rel, old)
            imported = _imported(rel, analysis) if analysis is not None and not analysis.parse_error else []
            names = []
            for name, lines in before.items():
                lost = _lost(lines, now[name], said) if name in now else []
                if lost and not self._subject(rel, imported, "\n".join(lost))[1]:
                    names.append(name)
            if names or (fd is not None and fd.binary):
                out.append({"path": rel, "names": [n for n in names if n]})
        return out
