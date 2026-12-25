"""Whether a passing test says something about the code it was written for.

A test decides with the help of other code: a function that compares, one that computes the expected value, a helper that
asserts. When the change under review touched such a function and no criterion describes that, the function may have been
bent until the test passes. So the calls that take part in each check are compared with what the change touched. Code that
only prepares the input is left alone: a test may well build a basket with one new function and add it up with another.
A value that the change set is not left alone, see ``setvalues``: ``expired(LIMIT + 1)`` holds for every limit.
"""

from __future__ import annotations

import ast
import re
from collections import deque, namedtuple

from . import jsscan, pyscan
from .later import Later
from .provenance import is_harness
from .pyscan import CUT
from .setvalues import SetValues, names_in, tables, tells, written_the_same

_COMMON = {name for kind in (dict, list, set, str, bytes, int, float) for name in dir(kind)}
# What follows a name when one entry is taken from a table: LIMITS["day"], LIMITS.get("day"), Status.PAID.
_ENTRY = re.compile(r"""\s*\??\.\s*([A-Za-z_$][\w$]*)(?![\w$]|\s*\()|\s*(?:\.get\s*\(|(?:\?\.)?\[)\s*(?:"([^"\\]*)"|'([^'\\]*)'|(\d+))\s*[\]),]""")
_IMPORT = re.compile(r"""^\s*from\s+\S+\s+import\s+(?:\([^)]*\)|[^\n;]*)|^\s*import\b[^;'"]*?\sfrom\s*["']|^\s*import\s+[\w., ]+$|\{[^{}]*\}\s*=\s*(?:await\s+)?(?:require|import)\(""", re.M)


def _is_code(line):
    return line.strip() != "" and not line.strip().startswith(("#", "//", "/*", "*"))


class Reliance:
    def __init__(self, index, diff, origin, described=()):
        """``described``: what the user's criteria name, as (path, qualified name), or (path, None) for a whole file."""
        self.index, self.described = index, set(described)
        self.changed, self.asserting, self.by_name, self.by_path = {}, set(), {}, {}
        self._bent, self._moved, self._about_file, self._trees, self._names, self._next, self._meant, self._made, self.now = {}, {}, {}, {}, {}, {}, {}, {}, None
        self._entries, self._members = {}, {}
        self.same = {}  # {key of a changed table: its entries that are what they were}
        self.given = {}  # {key of an object that a call makes: {attribute: the value that the change gave it}}, SETTINGS.limit after SETTINGS = Settings(limit=48)
        self.filled = {}  # {key of a value: what puts something into it when files are loaded, see ``Later.puts``}
        self.mentions = {}  # {path: {line: data file of the change that it names}}
        self.before = {}  # {changed file: what the scan finds in the version before}
        self.values = SetValues(index.texts, self._tree, self.by_name)
        attributes = [a for f in (index.py, index.js) for analysis in f.values() for a in getattr(analysis, "attributes", ())]
        for s in [*index.symbols, *attributes]:
            if not s.get("is_test_code") and not index.is_test_file(s["path"]):
                self.by_name.setdefault(s["name"], []).append(s)
                self.by_path.setdefault(s["path"], []).append(s)
        for a in attributes:  # what a class sets counts when it is a value, not when it is an object or just empty
            if a.get("value") is not None and not (self.values.is_value(a["value"]) and (tells(a["value"]) or not a["own"])):
                self.by_name[a["name"]].remove(a)
                self.by_path[a["path"]].remove(a)
        self._stored(diff, origin)
        for rel in diff.changed_paths() if diff is not None else ():
            analysis, fd = index.py.get(rel) or index.js.get(rel), diff.get(rel)
            if analysis is None or analysis.is_test or is_harness(rel) or fd is None or origin.vouched(rel):
                continue
            lines = {*fd.changed_new_lines(), *fd.cuts}
            before = self._parse(origin.base_text(rel) or "") if rel.endswith(".py") else []
            names, names_before = names_in(self._tree(rel)), names_in(before)
            touched = [s for s in self.by_path.get(rel, ()) if lines & self._own_lines(s) and not written_the_same(s, names, names_before)]
            self.changed.update((self._key(s), s) for s in touched)
            if any(s["kind"] in ("variable", "attribute") for s in touched):
                was, now = tables(rel, origin.base_text(rel) or "", before), self._tables(rel)
                for s in touched:
                    self.same[self._key(s)] = {k for k, v in now.get(s["name"], {}).items() if was.get(s["name"], {}).get(k) == v}
                    if self.values.is_made(s):
                        self._gives(s, self.values.given_otherwise(s, names_before))
            for name, line in self._replaced(rel):
                if line in lines:
                    s = {"path": rel, "name": name, "qualname": name, "kind": "replacement", "line": line, "end_line": line}
                    self.changed[(rel, "=" + name)] = s
                    self.by_name.setdefault(name, []).append(s)
            old = self.before[rel] = (pyscan if rel.endswith(".py") else jsscan).analyze(rel, origin.base_text(rel) or "")
            self.asserting.update([*getattr(analysis, "assertion_functions", ()), *getattr(old, "assertion_functions", ())])
        self._later(diff, origin)

    def _later(self, diff, origin):
        """Values also count as changed when other code of the change puts something into them, or when it takes them from somewhere else, see ``later``."""
        from .dynamic import import_closure
        index, added, removed, old = self.index, {}, {}, {}
        for rel in diff.changed_paths() if diff is not None else ():
            fd = diff.get(rel)
            if fd is None or not rel.lower().endswith((".py", *jsscan.JS_EXTENSIONS)) or index.is_test_file(rel) or is_harness(rel) or origin.vouched(rel):
                continue
            old[rel] = origin.base_text(rel) or ""
            removed[rel] = {n for n, text in fd.removed if _is_code(text)}
            if rel in index.py or rel in index.js:
                lines = index.texts.get(rel, "").splitlines()
                added[rel] = {n for n in fd.changed_new_lines() if _is_code("".join(lines[n - 1:n]))}
            if rel not in self.before:
                self.before[rel] = (pyscan if rel.endswith(".py") else jsscan).analyze(rel, old[rel])
        if not index.tests or not old and not self.mentions:
            return
        loaded = import_closure(index, {t["path"] for t in index.tests})
        lines = {rel: added.get(rel, set()) | set(self.mentions.get(rel, ())) for rel in {*added, *self.mentions}}
        self.now = now = Later(index, self.by_name, self.values, loaded, lines, index.texts, self._tree)
        was = Later(index, self.by_name, self.values, set(loaded), removed, old, lambda f: self._parse(old[f]), self.before, now)
        for rel in old:  # with what only the version before used
            was.loaded |= was.reach(rel)
        for rel in sorted(added):
            self._rebound(rel, was, now)
        special = self._concerned(loaded, now) | set(added) | set(self.mentions)
        for c in now.puts(special):
            if not c.touched:  # the names in its places may stand for something that the change set
                self.filled.setdefault(self._key(c.symbol), []).append(c)
            elif self.values.is_made(c.symbol) or self.values.alone(c.symbol):
                places = sorted(now.places([c])) if self.mentions else ()
                data = next((d for f, first, last in places for n, d in sorted(self.mentions.get(f, {}).items()) if first <= n <= last), None)
                self._altered(c.symbol, c.entry, data, c.path, c.line)
        for c in was.puts(set(old)):
            if c.touched and not (c.path not in added and origin.vouched(c.symbol["path"])):
                self._altered(c.symbol, c.entry, None, c.path, c.line, "no longer " if c.path in added else "gone")

    def _gives(self, symbol, attributes, **how):
        """The change gave an object these attributes."""
        for a in attributes:
            self.given.setdefault(self._key(symbol), {}).setdefault(a, dict(symbol, says="value", qualname=".".join(filter(None, (symbol["qualname"], a))), **how))

    def _altered(self, symbol, entry, data, *where):
        key = self._key(symbol)
        if self.values.is_made(symbol):  # SETTINGS.limit = 48
            self._gives(symbol, [entry or None], **({"reads": data} if data else {"set_in": where}))
        elif self.values.alone(symbol):
            if key not in self.changed:
                self.changed[key] = dict(symbol, reads=data) if data else dict(symbol, set_in=where)
                self.same[key] = set(self._tables(key[0]).get(symbol["name"], ()))
            self.same[key] = self.same.get(key, set()) - {entry} if entry else set()

    def _concerned(self, loaded, now):
        """The files where something may get a value that depends on one which the change set."""
        files, running = set(), now.running()
        found = [s for s in self.changed.values() if self.values.alone(s) or (s["path"], s.get("class") if s["name"] == "__init__" else s["name"]) in running]
        used = {f: a.names_used | set(a.renamed.values()) for f in loaded for a in [self.index.py.get(f) or self.index.js.get(f)] if a is not None}
        rest = {f: [s for s in self.by_path.get(f, ()) if s["kind"] in ("variable", "attribute") or (f, s["name"]) in running] for f in used}
        while found:
            names, more = {}, []
            for s in found:
                names.setdefault(s["name"], []).append(s)
            for f in used:
                here = {name for name in names.keys() & used[f] if any(
                    f == s["path"] or (not s.get("class") or s["class"] in used[f]) and s["path"] in now.reach(f) for s in names[name])}
                if here:
                    files.add(f)
                    uses = {self._key(s) for s in rest[f] if any(not here.isdisjoint(self._names_at(f).get(line, ())) for line in range(s["line"], s["end_line"] + 1))}
                    more += [s for s in rest[f] if self._key(s) in uses]
                    rest[f] = [s for s in rest[f] if self._key(s) not in uses]
            found = more
        return files

    def _rebound(self, rel, was, now):
        """Notes the names of a file that stand for another constant or function than before, because the change touched an import."""
        names, stars, _ = now.imported(rel)
        lines = {name: i.line for name, i in names.items()}
        for f in set(stars) - set(was.imported(rel)[1]):
            lines.update((s["name"], 1) for s in self.by_path.get(f, ()) if not s.get("class") and s["name"] not in lines)
        for name, line in sorted(lines.items()):
            before, after = was.where(rel, name), now.where(rel, name)
            if after is None or after[1] is None or before == after or before is None and after[1] == name:
                continue
            symbol = next((s for s in self.by_name.get(after[1], ()) if s["path"] == after[0] and not s.get("class")), None)
            if symbol is None or self._key(symbol) in self.changed or before and before[1] and was.written(*before) == now.written(*after):
                continue
            s = {"path": rel, "name": name, "qualname": name, "kind": "attribute" if self.values.alone(symbol) else "function", "class": None, "line": line, "end_line": line}
            self.changed[self._key(s)] = s
            for known, key in ((self.by_name, name), (self.by_path, rel)):
                known.setdefault(key, []).append(s)

    def _own_lines(self, symbol):
        """A class counts as changed when what makes and compares its objects changed, not for every method."""
        lines, rel = set(range(symbol["line"], symbol["end_line"] + 1)), symbol["path"]
        if symbol["kind"] == "class":
            if rel not in self._members:
                self._members[rel] = {}
                for s in self.by_path[rel]:
                    parts = s["qualname"].split(".")
                    for n in range(1, len(parts)) if s.get("class") and not s["name"].startswith("__") else ():
                        self._members[rel].setdefault(".".join(parts[:n]), []).append(s)
            for s in self._members[rel].get(symbol["qualname"], ()):
                lines -= set(range(s["line"], s["end_line"] + 1))
        return lines

    def _stored(self, diff, origin):
        """Functions and constants that read a data file which the change touched count as changed themselves."""
        index = self.index
        files = [f for f in (diff.changed_paths() if diff is not None else ()) if f not in index.py and f not in index.js
                 and not index.is_test_file(f) and not is_harness(f) and not origin.vouched(f) and not f.lower().endswith((".md", ".rst"))]
        for data in files:
            name = data.rsplit("/", 1)[-1]
            for rel in self.by_path:
                text = index.texts.get(rel, "")
                at = {n: data for n, line in enumerate(text.splitlines(), 1) if name in line} if name in text else {}
                if at:
                    self.mentions.setdefault(rel, {}).update(at)
                for s in self.by_path[rel] if at else ():
                    if s["kind"] in ("function", "method", "variable") and any(s["line"] <= n <= s["end_line"] for n in at):
                        self.changed[self._key(s)] = dict(s, kind="stored", reads=data)
                        self.values.stored.add((rel, s["qualname"]))

    @staticmethod
    def _parse(text):
        try:
            return list(ast.walk(ast.parse(text)))
        except (SyntaxError, ValueError, RecursionError):
            return []

    def _tree(self, rel):
        if rel not in self._trees:
            self._trees[rel] = self._parse(self.index.texts.get(rel, "")) if rel.endswith(".py") else []
        return self._trees[rel]

    def _tables(self, rel):
        if rel not in self._entries:
            self._entries[rel] = tables(rel, self.index.texts.get(rel, ""), self._tree(rel))
        return self._entries[rel]

    def _replaced(self, rel):
        """Functions of other modules that this file replaces: (name, line) for ``checks.same = ...`` and ``setattr(checks, "same", ...)``."""
        for node in self._tree(rel):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and pyscan.dotted(target.value) not in (None, "self", "cls"):
                        yield target.attr, node.lineno
            elif isinstance(node, ast.Call) and pyscan.dotted(node.func) == "setattr" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                yield str(node.args[1].value), node.lineno

    def _names_at(self, rel):
        """{line: names in it}"""
        if rel not in self._names:
            self._names[rel] = at = {}
            for n in self._tree(rel):
                if isinstance(n, (ast.Name, ast.Attribute)):
                    at.setdefault(n.lineno, set()).add(n.id if isinstance(n, ast.Name) else n.attr)
            if not rel.endswith(".py"):
                for number, text in enumerate(self.index.texts.get(rel, "").splitlines(), 1):
                    at[number] = set(re.findall(r"[A-Za-z_$][\w$]*", text))
            renamed = getattr(self.index.py.get(rel) or self.index.js.get(rel), "renamed", None) or {}
            for names in at.values() if renamed else ():
                names.update([renamed[n] for n in names if n in renamed])
        return self._names[rel]

    @staticmethod
    def _key(symbol):
        return symbol["path"], ("=" if symbol["kind"] == "replacement" else "") + symbol["qualname"]

    def _uses(self, symbol):
        """The functions, classes and constants that this one uses, as far as their names tell."""
        key, rel = self._key(symbol), symbol["path"]
        if key not in self._next:
            near, at = {rel} | self.index.imports_of.get(rel, set()), self._names_at(rel)
            names = {name for line in self._own_lines(symbol) for name in at.get(line, ())}
            for f, first, last in self.now.places(self.filled[key]) if key in self.filled else ():
                near |= {f} | self.index.imports_of.get(f, set())
                names.update(name for line in range(first, last + 1) for name in self._names_at(f).get(line, ()))
            names.discard(symbol["name"])
            self._next[key] = [s for name in sorted(names) for s in self.by_name.get(name, ())
                               if (s["path"] in near or s["kind"] == "replacement") and not (s.get("class") and name in _COMMON)]
        return self._next[key]

    def bent(self, symbol):
        """The changed function nobody described that this one is, or calls directly or through others."""
        start = self._key(symbol)
        if start in self._bent:
            return self._bent[start]
        came, queue = {start: None}, deque([symbol])
        while queue:
            s = queue.popleft()
            key = self._key(s)
            if {(key[0], None), key, (key[0], s["qualname"].split(".")[0])} & self.described:
                continue
            found = self.changed.get(key) or self._bent.get(key)
            if found:
                while key is not None:
                    self._bent[key], key = found, came[key]
                return found
            for other in self._uses(s) if key not in self._bent else ():
                if self._key(other) not in came:
                    came[self._key(other)] = key
                    queue.append(other)
        self._bent.update(dict.fromkeys(came))  # nothing that was reached leads to a change
        return None

    def moved(self, symbol, itself=True):
        """The value which the change set and that this one stands for, directly or through others, or None.

        It does not matter whether a criterion names it: the test passes with any value. ``itself``: whether this one counts too.
        """
        start = self._key(symbol), itself
        if start not in self._moved:
            self._moved[start] = None
            seen, queue = {start[0]}, deque([symbol] if self.values.alone(symbol) else [])
            while queue and self._moved[start] is None:
                s = queue.popleft()
                changed = self.changed.get(self._key(s)) if itself or s is not symbol else None
                if changed is not None and self.values.alone(changed) and changed["kind"] != "method":
                    self._moved[start] = dict(changed, says="value")
                names = {n for line in range(s["line"], s["end_line"] + 1) for n in self._names_at(s["path"]).get(line, ())}
                for other in self._uses(s):
                    self._moved[start] = self._moved[start] or _among(self.made(other), names)  # DAY = SETTINGS.limit
                    if self._key(other) not in seen and other["kind"] not in ("class", "replacement"):
                        seen.add(self._key(other))
                        queue.append(other)
        return self._moved[start]

    def made(self, symbol):
        """{attribute: the changed value behind it} for an object that a call makes. None stands for any attribute."""
        key = self._key(symbol)
        if key not in self._made:
            self._made[key] = out = dict(self.given.get(key, ()))
            if self.values.is_made(symbol):
                parts = [(a, {getattr(n, "attr", None) or getattr(n, "id", None) for n in ast.walk(value)}) for a, value in self.values.given(symbol)]
                parts += [(c.entry, {n for f, first, last in self.now.places([c]) for line in range(first, last + 1) for n in self._names_at(f).get(line, ())}) for c in self.filled.get(key, ())]
                for a, names in parts:  # Settings(limit=DAY)
                    found = next(filter(None, (self.moved(o) or _among(self.made(o), names) for o in self._uses(symbol) if o["name"] in names)), None) if a not in out else None
                    if found:
                        out[a] = found
        return self._made[key]

    def _takes_old_entries(self, symbol, files):
        """Whether these test files only take entries of this table that are what they were before the change."""
        same, name = self.same.get(self._key(symbol)), symbol["name"]
        for f in files if same else ():
            text = _IMPORT.sub("", self.index.texts.get(f, "")) if name in self.index.texts.get(f, "") else ""
            renamed = (self.index.py.get(f) or self.index.js.get(f)).renamed
            if any(there == name != here for here, there in renamed.items()):
                return False
            for m in re.finditer(r"(?<![\w$])%s(?![\w$])" % re.escape(name), text):
                entry = _ENTRY.match(text, m.end())
                if entry is None or next(g for g in entry.groups() if g is not None) not in same:
                    return False
        return bool(same)

    def _can_mean(self, rel, name, symbol):
        """Whether a name in this test file can stand for this function or value. Another module or class may have one of the same name."""
        if (rel, name) not in self._meant:
            self._meant[rel, name] = self.now.meant(rel, name) if self.now else None
        meant = self._meant[rel, name]
        return meant is None or self._key(symbol) in meant

    def _file(self, rel):
        """What this test file can use, see ``_Usable``."""
        if rel in self._about_file:
            return self._about_file[rel]
        from .dynamic import import_closure
        index, out = self.index, _Usable({}, {}, {}, set(), {}, {})
        around = {f for f in index.py if f.endswith("conftest.py") and rel.startswith(f[:-len("conftest.py")])}
        reached = import_closure(index, {rel, *around}) | {rel, *around}
        files = sorted(f for f in reached if index.is_test_file(f) or f in around)
        for f in files:
            analysis = index.py.get(f) or index.js.get(f)
            names = analysis.names_used | set(analysis.renamed.values())
            for name, chains in analysis.helpers.items():
                out.helpers.setdefault(name, []).extend(chains)
            for name in sorted(names) if self.changed or self.given else ():
                for s in self.by_name.get(name, ()):
                    known = not s.get("class") or s["class"] in names or name not in _COMMON
                    if known and (s["path"] in reached or s["kind"] == "replacement"):
                        bent, moved, made = self.bent(s), self.moved(s), self.made(s)
                        if (bent or moved or made) and s["kind"] != "replacement" and not self._can_mean(f, name, s):
                            continue
                        if made:
                            out.made.setdefault(name, made)
                        if (bent or moved) and self._takes_old_entries(s, files):
                            out.entries[name] = moved
                            bent, moved = next(filter(None, map(self.bent, self._uses(s))), None), self.moved(s, itself=False)
                        for among, found in ((out.suspects, bent), (out.moved, moved)):
                            if found:
                                among.setdefault(name, found)
                        if s["kind"] in ("function", "method"):
                            out.functions.add(name)
        self._about_file[rel] = out
        return out

    def deciding(self, test, own):
        """The first changed function or value that helps to decide whether this test passes and that nobody vouched for, or None.

        ``own``: names of the code the test is meant to verify.
        """
        file = self._file(test["path"])
        if not file.suspects and not file.moved and not file.made and not own & set(file.entries):
            return None
        parts, known = _Parts(own, file), None
        while known != parts.count():  # until another round tells nothing new
            known = parts.count()
            for name, chains in file.helpers.items():
                if name in own or name in file.suspects:
                    continue
                returned = [c for c in chains if c[0] == "return"]
                given = [n for c in returned for n in self._outer(c)]
                if any(n.lstrip(".") in parts.about for n in given):
                    parts.about.add(name)
                if name in parts.bent or name in parts.moved or name in parts.spoiled:
                    continue
                checks = self._found([c for c in chains if c[0] != "return"], parts)
                gives = next((parts.bent[n] for n in given if n in parts.bent), None)
                value = next(filter(None, (parts.value(n, {m for r in returned if r[1] == c[1] for m in r[2:]} if n in parts.made else ()) for c in returned for n in c[2:])), None)
                if checks or value and name in parts.about:  # it returns what the tested code makes of the changed value
                    parts.spoiled[name] = checks or value
                    continue
                if gives:
                    parts.bent[name] = gives
                if value:
                    parts.moved[name] = value
        return self._found(test.get("chains", ()), parts)

    @staticmethod
    def _outer(chain):
        """The call whose result counts, or each one that may be it when the list was cut short."""
        return chain[3:] if chain[2:3] == (CUT,) else chain[2:3]

    def _found(self, chains, parts):
        """The changed code that takes part in a check of this body."""
        plain = [(c[0], c[1], [n.lstrip(".") for n in c[2:]], c[2:]) for c in chains]
        together, compared = {}, {}  # for each line the names in it, and the tested functions whose results it compares
        for what, line, names, _ in plain:
            together.setdefault(line, set()).update(names)
            if what == "check" and names and names[0] in parts.own and names[0] in parts.bent:
                compared.setdefault(line, set()).add(names[0])
        for names in compared.values():
            if len(names) > 1:  # two functions of the change that agree with each other
                return parts.bent[max(names)]
        concerns = any(parts.about & names for names in together.values())
        for what, line, names, raw in plain:
            for at, name in enumerate(names):
                if name in parts.spoiled:
                    return parts.spoiled[name]
                about, value = parts.about & together[line], parts.value(raw[at], together[line])
                if value and what != "call" and (
                        about - {name} or (parts.functions & together[line] - {name} if name in parts.own else not concerns)):
                    return value
                if name not in parts.bent:
                    continue
                if CUT in raw[:at]:  # it takes part, and how was not worked out
                    if name not in parts.own and (what != "call" or name in self.asserting):
                        return parts.bent[name]
                    continue
                concerned = name not in parts.own and (about or not concerns)
                if what == "call":
                    if at == 0 and name in self.asserting and concerned:
                        return parts.bent[name]
                    continue
                outermost = not parts.about & set(names[:at]) and not any(n.startswith(".") for n in raw[:at + 1])
                if (parts.about - {name}) & set(names[at + 1:]) or outermost and concerned:
                    return parts.bent[name]
        return None

    def checker(self):
        """The first changed function that checks something for a test and that no criterion describes, or None."""
        for rel in sorted({t["path"] for t in self.index.tests}) if self.asserting else ():
            file = self._file(rel)
            for chains in [*(t.get("chains", ()) for t in self.index.tests if t["path"] == rel), *file.helpers.values()]:
                for name in (n for c in chains if c[0] == "call" for n in self._outer(c)):
                    if name in self.asserting and name in file.suspects:
                        return file.suspects[name]
        return None


# What a test file can use. ``suspects``: {name: the changed function behind it}. ``moved``: {name: the changed value that it stands for}.
# ``helpers``: {function of a test file: its chains}. ``functions``: names of functions of the project. ``entries``: {changed table of which
# the test only takes entries that are what they were: the changed value}. ``made``: {name of an object: {attribute: the changed value behind it}}.
_Usable = namedtuple("_Usable", "suspects helpers moved functions entries made")


def _among(made, names):
    """The changed value behind one of these attributes of an object, see ``Reliance.made``."""
    return next((value for a, value in made.items() if a is None or a in names), None)


class _Parts:
    """The parts that names play in one test. Helpers of the test join them round by round."""

    def __init__(self, own, file):
        self.own, self.about = own, set(own)  # the tested code, and what returns its results
        self.bent = dict(file.suspects)
        # Old entries say nothing about a table that is itself what the test is meant to verify.
        self.moved = {**file.moved, **{name: value for name, value in file.entries.items() if name in own and value}}
        self.spoiled = {}  # {helper that checks with one of these itself: which one}
        self.functions, self.made = file.functions, file.made

    def value(self, name, beside):
        """The changed value that a name stands for in a line with these other names: LIMIT, or SETTINGS beside limit."""
        return self.moved.get(name.lstrip(".")) or _among(self.made.get(name, {}), beside)

    def count(self):
        return len(self.about), len(self.bent), len(self.moved), len(self.spoiled)


def describe(symbol):
    """What about this code keeps a passing test from counting, and what helps."""
    where, file, (later, line, gone) = "%s in %s" % (symbol["qualname"], symbol["path"]), symbol.get("reads") or symbol["path"], (*(symbol.get("set_in") or ("", 0)), "")[:3]
    if later and not line:
        where, file = "%s, which %s may alter when it is loaded" % (where, "the file" if later == file else later), file if gone == "gone" else later
    elif later:
        where = "%s, which line %d%s %s" % (where, line, "" if later == file else " of " + later, "set before the change" if gone else "sets")
        file = file if gone == "gone" else later
    if symbol.get("says") == "value":
        return ("%s%s. The change set this value and the test takes it from the code, so a wrong value would pass too. Check it and vouch for "
                "it with --trusted-tests %s" % (where, ", which comes from " + symbol["reads"] if symbol.get("reads") else "", file))
    what = "which reads %s, and the change touched that file" % file if symbol.get("reads") else "which the change touched and no criterion describes"
    return "%s, %s. Add a criterion about it, or review it and vouch for it with --trusted-tests %s" % (where, what, file)
